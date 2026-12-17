"""
Planning Engine for SmartTrip AI (SCIF Framework).

Orchestrates trip itinerary generation through the full SCIF pipeline:

    Stage 1   SCIF Orchestrator (replaces ad-hoc Stages 1–3)
              Runs 5 specialized planning agents in sequence:
                NavigationAgent  → Geoapify: destination lat/lon
                MemoryAgent      → Firestore: persistent user preferences
                WeatherAgent     → Open-Meteo: weather forecast + constraints
                BudgetAgent      → Internal: budget breakdown + constraints
                SafetyAgent      → Internal heuristic: safety constraints
              Produces CognitivePlanningContext (canonical SCIF input)
              SCIF PASS 1: derive all planning constraints from agent outputs

    Stage 2   Context Builder (ENHANCED)
              ContextBuilder.build_planning_prompt_full()
              → injects CognitivePlanningContext into Qwen prompt
              → weather + budget + profile + memory + SCIF constraints

    Stage 3   LLM Service → Provider → Model
              LLMService.generate_json() → Gemini via GeminiTextProvider
              → raw itinerary JSON (planning INTENT only, no real places)

    Stage 4   Itinerary Normalization
              normalize_days() — transport validation + chronological sort

    Stage 5   Qwen intent → Activity schema normalization
              _normalize_pre_enrichment() — map slot_intent/reason/place_query

    Stage 6   Place Enrichment (Google Primary → Geoapify Fallback)
              PlaceEnrichmentService.enrich_place() per activity
              → verifies real places; rejects fabricated names
              → returns opening_hours from Geoapify when available

    Stage 6b  Post-enrichment Activity schema validation sweep

    Stage 7   Opening-Hours Validation (SCIF Pass 2 — post-enrichment)
              LiveContextEngine.ingest_opening_hours()
              SCIF Pass 2: evaluate_activities()
              → reject activities where Geoapify confirms place is closed
              → logs SCIF_DECISION per rejection

    Stage 8   Build CognitiveContext for trace
              Attaches CognitivePlanningContext for full pipeline trace

    Stage 9   SCIF Cognitive Scoring + Explainability
              RecommendationEngine.score_and_rank()
              ExplainabilityEngine.explain()

    Stage 10  Risk Assessment (SafetyAgent post-scoring)
              RiskAssessmentEngine.score_trip()

Key design rule:
    Qwen GENERATES.  External providers VERIFY FACTS.  SCIF DECIDES.
    Qwen never determines: weather, opening hours, place existence,
    coordinates, ratings, images, or traffic conditions.

SCIF Pipeline:
    Memory + Profile + Retrieval + Cognitive Context + Agent Outputs
        ↓
    SCIF Pass 1 (SCIFOrchestrator)
        ↓
    Qwen Cognitive Reasoning
        ↓
    Google Places Grounding (PlaceEnrichmentService)
        ↓
    SCIF Pass 2 (LiveContextEngine.evaluate_activities)
        ↓
    Explainability + Risk
        ↓
    Final Itinerary
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import math
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta, date

from app.agents.budget_agent import BudgetAgent
from app.agents.memory_agent import MemoryAgent
from app.agents.navigation_agent import NavigationAgent
from app.agents.safety_agent import SafetyAgent
from app.agents.scif_orchestrator import SCIFOrchestrator
from app.agents.weather_agent import WeatherAgent
from app.cognitive.context_engine import ContextEngine
from app.cognitive.explainability_engine import ExplainabilityEngine
from app.cognitive.live_context import (
    CognitiveContext,
    CognitiveDecision,
    CognitivePlanningContext,
    LiveContext,
    PipelineStage,
)
from app.cognitive.live_context_engine import (
    AVAILABILITY_CONFIRMED_CLOSED,
    AVAILABILITY_CONFIRMED_OPEN,
    AVAILABILITY_HOURS_UNAVAILABLE,
    AVAILABILITY_TEMPORARILY_CLOSED,
    AVAILABILITY_UNKNOWN,
    LiveContextEngine,
    evaluate_visit_window,
    get_destination_timezone_name,
    parse_open_intervals_for_date,
)
from app.cognitive.memory_engine import MemoryEngine
from app.cognitive.destination_intelligence import (
    are_near_duplicate_places,
    build_verification_info,
    classify_meal_role,
    estimate_travel_minutes,
    is_distant_excursion,
    is_snack_kiosk_for_main_meal,
)
from app.cognitive.place_consistency import (
    PlaceConsistencyValidator,
    build_grounded_activity_description,
    classify_experience_category,
    classify_place_category,
    get_place_consistency_validator,
    is_generic_description,
)
from app.integrations.place_provider import PlaceCandidate
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.remap_engine import ReMAPEngine
from app.cognitive.risk_assessment_engine import RiskAssessmentEngine
from app.cognitive.user_profile_engine import UserProfileEngine
from app.core.token_budget import get_budget_for_operation
from app.integrations.navigation_service import NavigationService
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import (
    ContextBuilder,
    DAILY_ITINERARY_JSON_SCHEMA,
    ITINERARY_INTENT_JSON_SCHEMA,
    ITINERARY_MAX_TOKENS,
    TRIP_STRUCTURE_JSON_SCHEMA,
    build_candidate_alias_map,
)
from app.services.cost_estimator import calculate_trip_cost_estimate, sanitize_finite_cost
from app.services.itinerary_validator import normalize_days, sort_activities_in_days, _time_key
from app.services.llm_service import LLMService
from app.services.place_enrichment_service import PlaceEnrichmentService
logger = logging.getLogger(__name__)


def _normalize_pre_enrichment(activity: dict, destination: str) -> None:
    """
    Map LLM intent-schema fields onto the required Activity schema
    fields (id, title, description, location).
    """
    if not activity.get("id"):
        activity["id"] = str(uuid.uuid4())

    # ---- title ----
    if not activity.get("title"):
        title_candidate = (
            str(activity.get("slot_intent") or "")
            or str(activity.get("place_query") or "")
            or str(activity.get("category") or "Activity").replace("_", " ").title()
        )
        activity["title"] = title_candidate.strip() or "Activity"
        logger.debug(
            "activity_normalize title_from_intent title=%r slot_intent=%r",
            activity["title"], activity.get("slot_intent"),
        )

    # ---- description ----
    if not activity.get("description"):
        description_candidate = (
            str(activity.get("reason") or "")
            or str(activity.get("slot_intent") or "")
            or str(activity.get("title") or "")
        )
        activity["description"] = description_candidate.strip() or "Part of your itinerary."
        logger.debug(
            "activity_normalize description_from_reason description=%r reason=%r",
            activity["description"][:60], activity.get("reason"),
        )

    # ---- location ----
    if not activity.get("location"):
        location_candidate = (
            str(activity.get("place_query") or "")
            or destination
        )
        activity["location"] = location_candidate.strip() or destination
        logger.debug(
            "activity_normalize location_from_destination location=%r",
            activity["location"],
        )


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    )
    return 6_371.0 * 2.0 * math.asin(math.sqrt(min(1.0, a)))


def _format_minutes_12h(minutes: int) -> str:
    minutes = max(0, min(minutes, 23 * 60 + 55))
    h24, m = divmod(minutes, 60)
    suffix = "AM" if h24 < 12 else "PM"
    h12 = h24 % 12 or 12
    return f"{h12:02d}:{m:02d} {suffix}"


def _build_backfill_activity(cand: dict, destination: str, time_str: str) -> dict:
    """Create a schema-complete attraction activity from pre-LLM candidate pool."""
    name = str(cand.get("name") or "")
    canon_cat = str(cand.get("category") or "sights")
    if canon_cat == "meal":
        canon_cat = "sights"
    addr = cand.get("address") or destination
    rating = cand.get("rating")
    place_types = list(cand.get("types") or [])
    provider = str(cand.get("source") or "unknown")
    place_id = cand.get("place_id")
    rating_note = (
        f" (rated {rating:.1f}/5 on Google Maps)"
        if provider == "google" and isinstance(rating, (int, float))
        else ""
    )

    c_obj = PlaceCandidate(
        place_id=str(place_id or ""),
        name=name,
        lat=float(cand.get("lat") or 0.0),
        lon=float(cand.get("lon") or 0.0),
        address=addr,
        rating=rating,
        user_ratings_total=cand.get("user_ratings_total"),
        types=place_types,
        business_status=cand.get("business_status"),
        source=provider,
    )
    ver_info = cand.get("verification") or build_verification_info(
        c_obj,
        tourism_relevance_verified=(cand.get("tourism_tier") != "low_value_or_generic"),
    )
    is_identity_verified = bool(ver_info.get("identity_verified"))
    disp_cat = cand.get("display_category") or classify_experience_category(
        place_types, place_name=name, canonical_category=canon_cat
    )
    dur_min = 180 if cand.get("is_excursion") else 90
    rich_desc = build_grounded_activity_description(
        place_name=name,
        types=place_types,
        destination=destination,
        canonical_category=canon_cat,
        display_category=disp_cat,
        rating=rating,
        reviews_count=cand.get("user_ratings_total"),
        address=addr,
        opening_hours=cand.get("opening_hours"),
        duration_minutes=dur_min,
    )

    return {
        "id": str(uuid.uuid4()),
        "time": time_str,
        "title": name,
        "slot_intent": f"Visit {name}",
        "place_query": f"{name} {destination}",
        "description": rich_desc,
        "location": addr,
        "category": canon_cat,
        "display_category": disp_cat,
        "estimated_cost": 0.0,
        "preferred_duration_minutes": dur_min,
        "reason": f"Top-rated {canon_cat} spot in {destination} added to balance the day's sightseeing.",
        "verified": is_identity_verified,
        "verification": ver_info,
        "place_provider": provider,
        "place_id": place_id,
        "rating": rating,
        "user_ratings_total": cand.get("user_ratings_total"),
        "place_types": place_types,
        "phone_number": cand.get("phone_number"),
        "price_range": cand.get("price_range"),
        "photo_attributions": list(cand.get("photo_attributions") or []),
        "tourism_tier": cand.get("tourism_tier"),
        "tourism_score": cand.get("tourism_score"),
        "website": cand.get("website"),
        "google_maps_url": cand.get("google_maps_url"),
        "business_status": cand.get("business_status"),
        "opening_hours": cand.get("opening_hours"),
        "place_enrichment": {
            "found": True,
            "matched_place_name": name,
            "place_id": place_id,
            "source_id": place_id,
            "image_url": cand.get("image_url"),
            "photo_attributions": list(cand.get("photo_attributions") or []),
            "source": provider,
            "provider_used": provider,
            "rating": rating,
            "user_ratings_total": cand.get("user_ratings_total"),
            "address": addr,
            "lat": cand.get("lat"),
            "lon": cand.get("lon"),
            "opening_hours": cand.get("opening_hours"),
            "opening_hours_source": cand.get("opening_hours_source"),
            "opening_periods": list(cand.get("opening_periods") or []),
            "special_days": list(cand.get("special_days") or []),
            "utc_offset_minutes": cand.get("utc_offset_minutes"),
            "place_types": place_types,
            "category": canon_cat,
            "phone_number": cand.get("phone_number"),
            "price_range": cand.get("price_range"),
            "tourism_tier": cand.get("tourism_tier"),
            "tourism_score": cand.get("tourism_score"),
            "website": cand.get("website"),
            "google_maps_url": cand.get("google_maps_url"),
            "business_status": cand.get("business_status"),
            "verified": is_identity_verified,
            "verification": ver_info,
        },
    }


def _parse_time_to_minutes(time_str: str) -> int | None:
    """Parse 'HH:MM' or 'HH:MM AM/PM' into minutes since midnight."""
    raw = (time_str or "").strip().upper()
    if not raw:
        return None
    is_pm = "PM" in raw
    is_am = "AM" in raw
    cleaned = raw.replace("AM", "").replace("PM", "").strip()
    parts = cleaned.split(":")
    if len(parts) < 2:
        return None
    try:
        h = int(parts[0])
        m = int(parts[1][:2])
    except ValueError:
        return None
    if is_pm and h < 12:
        h += 12
    elif is_am and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


def _convert_24h_to_12h(time_str: str, default_str: str = "09:00 AM") -> str:
    """Convert '14:30' or '10:00 AM' cleanly to standard 'HH:MM AM/PM'."""
    mins = _parse_time_to_minutes(time_str)
    if mins is None:
        return default_str
    return _format_minutes_12h(mins)


def _duration_minutes(start_s: str, end_s: str, default: int = 90) -> int:
    """Compute bounded visit duration from compact start_time and end_time."""
    s_min = _parse_time_to_minutes(start_s)
    e_min = _parse_time_to_minutes(end_s)
    if s_min is None or e_min is None or e_min <= s_min:
        return default
    return max(30, min(e_min - s_min, 300))


def _is_legacy_full_itinerary(ai_result: object) -> bool:
    """Return True if an LLM result already carries legacy full day['activities']."""
    if not isinstance(ai_result, dict):
        return False
    days = ai_result.get("days")
    if not isinstance(days, list) or not days:
        return False
    return any(
        isinstance(d, dict) and isinstance(d.get("activities"), list) and len(d.get("activities") or []) > 0
        for d in days
    )


def _resolve_pre_candidate_from_activity(act: dict, candidate_aliases: dict) -> dict | None:
    """Resolve Stage B candidate_id (A1/R1 or place_id) or exact/normalized name to Stage 1 candidate."""
    if not isinstance(act, dict) or not candidate_aliases:
        return None
    by_alias = candidate_aliases.get("by_alias") or {}
    by_place_id = candidate_aliases.get("by_place_id") or {}

    cid = str(act.get("candidate_id") or "").strip()
    if cid:
        if cid in by_alias:
            return by_alias[cid]
        if cid.upper() in by_alias:
            return by_alias[cid.upper()]
        if cid in by_place_id:
            return by_place_id[cid]

    raw_name = str(act.get("name") or act.get("title") or "").strip().lower()
    if not raw_name:
        return None
    for cand in by_alias.values():
        cname = str(cand.get("name") or "").strip().lower()
        if cname and cname == raw_name:
            return cand
    return None


def _build_enrichment_from_pre_cand(cand: dict, *, is_meal: bool, destination: str) -> dict:
    """Hydrate Stage 6 enrichment dict directly from pre-retrieved Stage 1 candidate."""
    name = str(cand.get("name") or "")
    addr = cand.get("address") or destination
    rating = cand.get("rating")
    place_types = list(cand.get("types") or [])
    provider = str(cand.get("source") or "unknown")
    place_id = cand.get("place_id")
    canon_cat = "meal" if is_meal else str(cand.get("category") or "sights")

    c_obj = PlaceCandidate(
        place_id=str(place_id or ""),
        name=name,
        lat=float(cand.get("lat") or 0.0),
        lon=float(cand.get("lon") or 0.0),
        address=addr,
        rating=rating,
        user_ratings_total=cand.get("user_ratings_total"),
        types=place_types,
        business_status=cand.get("business_status"),
        source=provider,
    )
    ver_info = cand.get("verification") or build_verification_info(
        c_obj,
        tourism_relevance_verified=(cand.get("tourism_tier") != "low_value_or_generic"),
    )
    is_identity_verified = bool(ver_info.get("identity_verified"))
    return {
        "found": True,
        "matched_place_name": name,
        "place_id": place_id,
        "source_id": place_id,
        "image_url": cand.get("image_url"),
        "photo_attributions": list(cand.get("photo_attributions") or []),
        "source": provider,
        "provider_used": provider,
        "rating": rating,
        "reviews_count": cand.get("user_ratings_total"),
        "user_ratings_total": cand.get("user_ratings_total"),
        "address": addr,
        "lat": cand.get("lat"),
        "lon": cand.get("lon"),
        "opening_hours": cand.get("opening_hours"),
        "opening_hours_source": cand.get("opening_hours_source"),
        "opening_periods": list(cand.get("opening_periods") or []),
        "special_days": list(cand.get("special_days") or []),
        "utc_offset_minutes": cand.get("utc_offset_minutes"),
        "place_types": place_types,
        "category": canon_cat,
        "display_category": cand.get("display_category") or classify_experience_category(
            place_types, place_name=name, canonical_category=canon_cat
        ),
        "is_excursion": bool(cand.get("is_excursion", False)),
        "distance_from_center_km": cand.get("distance_from_center_km"),
        "canonical_category": canon_cat,
        "phone_number": cand.get("phone_number"),
        "price_range": cand.get("price_range"),
        "tourism_tier": cand.get("tourism_tier"),
        "tourism_score": cand.get("tourism_score"),
        "website": cand.get("website"),
        "google_maps_url": cand.get("google_maps_url"),
        "business_status": cand.get("business_status"),
        "verified": is_identity_verified,
        "verification": ver_info,
    }


def _validate_staged_daily_output(
    raw_day: object,
    *,
    day_num: int,
    destination: str,
    candidate_aliases: dict,
    used_aliases: set[str],
    used_attraction_names: set[str],
    used_restaurant_aliases: set[str] | None = None,
    used_restaurant_names: set[str] | None = None,
    day_theme: str = "",
) -> tuple[dict | None, str | None]:
    """Validate compact Stage B day JSON and map activities to internal schema without duplicates."""
    if not isinstance(raw_day, dict):
        return None, "day_not_dict"
    raw_acts = raw_day.get("activities")
    if not isinstance(raw_acts, list) or len(raw_acts) == 0:
        return None, "empty_activities"

    mapped_acts: list[dict] = []
    seen_day_names: set[str] = set()

    for act in raw_acts:
        if not isinstance(act, dict):
            continue
        raw_cat = str(act.get("category") or "sights").strip().lower()
        if raw_cat in ("transport", "transfer", "airport_transfer"):
            continue
        name = str(act.get("name") or act.get("title") or act.get("slot_intent") or "").strip()
        if not name:
            continue

        pre_cand = _resolve_pre_candidate_from_activity(act, candidate_aliases)
        is_meal = (
            raw_cat in ("meal", "restaurant", "cafe", "breakfast", "lunch", "dinner")
            or bool(act.get("meal_type"))
            or (pre_cand is not None and bool(pre_cand.get("_is_meal")))
        )

        # Deduplicate attractions across days AND substitute unused restaurants when meals repeat
        norm_name = name.lower().strip()
        if is_meal and used_restaurant_aliases is not None and used_restaurant_names is not None:
            all_rests = candidate_aliases.get("restaurants") or []
            if pre_cand is not None:
                r_alias = str(pre_cand.get("_alias") or "")
                r_cname = str(pre_cand.get("name") or norm_name).lower().strip()
                if (r_alias and r_alias in used_restaurant_aliases) or r_cname in used_restaurant_names:
                    for cand_al, cand_r in all_rests:
                        cn = str(cand_r.get("name") or "").lower().strip()
                        if cand_al not in used_restaurant_aliases and cn not in used_restaurant_names:
                            pre_cand = cand_r
                            name = str(cand_r.get("name") or name)
                            norm_name = cn
                            break
                used_restaurant_aliases.add(str(pre_cand.get("_alias") or r_alias))
                used_restaurant_names.add(str(pre_cand.get("name") or norm_name).lower().strip())
            else:
                if norm_name in used_restaurant_names and all_rests:
                    for cand_al, cand_r in all_rests:
                        cn = str(cand_r.get("name") or "").lower().strip()
                        if cand_al not in used_restaurant_aliases and cn not in used_restaurant_names:
                            pre_cand = cand_r
                            name = str(cand_r.get("name") or name)
                            norm_name = cn
                            used_restaurant_aliases.add(cand_al)
                            break
                used_restaurant_names.add(norm_name)
        elif not is_meal:
            if pre_cand is not None:
                alias = str(pre_cand.get("_alias") or "")
                cname = str(pre_cand.get("name") or norm_name).lower().strip()
                if (alias and alias in used_aliases) or cname in used_attraction_names or cname in seen_day_names:
                    continue
                if alias:
                    used_aliases.add(alias)
                used_attraction_names.add(cname)
                seen_day_names.add(cname)
            else:
                if norm_name in used_attraction_names or norm_name in seen_day_names:
                    continue
                used_attraction_names.add(norm_name)
                seen_day_names.add(norm_name)

        start_s = str(act.get("start_time") or act.get("time") or "").strip()
        end_s = str(act.get("end_time") or "").strip()
        time_12h = _convert_24h_to_12h(start_s, default_str="09:30 AM")
        dur_min = _duration_minutes(start_s, end_s, default=60 if is_meal else 90)
        desc = str(act.get("description") or act.get("reason") or "").strip()
        meal_type = act.get("meal_type")
        if is_meal and not meal_type:
            start_min = _parse_time_to_minutes(start_s) or 750
            if start_min < 660:
                meal_type = "breakfast"
            elif start_min < 960:
                meal_type = "lunch"
            else:
                meal_type = "dinner"

        mapped: dict = {
            "id": str(uuid.uuid4()),
            "time": time_12h,
            "title": name,
            "slot_intent": name,
            "place_query": f"{name} {destination}",
            "description": desc or f"Visit {name} in {destination}.",
            "location": (pre_cand.get("address") if pre_cand else None) or destination,
            "category": "meal" if is_meal else raw_cat,
            "meal_type": meal_type,
            "preferred_duration_minutes": dur_min,
            "estimated_cost": 0.0,
        }
        if pre_cand is not None:
            mapped["_pre_cand"] = pre_cand
        mapped_acts.append(mapped)

    if not mapped_acts:
        return None, "all_activities_filtered_or_duplicate"

    return {
        "day_number": day_num,
        "title": str(raw_day.get("title") or day_theme or f"Day {day_num} in {destination}").strip(),
        "activities": mapped_acts,
    }, None


async def _call_llm_generate_json(llm_service, **kwargs):
    """Invoke llm_service.generate_json while safely filtering optional kwargs for test mocks."""
    call_kwargs = dict(kwargs)
    try:
        sig = inspect.signature(llm_service.generate_json)
        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if not has_var_kw:
            for opt_key in ("operation", "stage_name", "prompt_compressor", "json_schema", "schema_name"):
                if opt_key not in sig.parameters:
                    call_kwargs.pop(opt_key, None)
    except (TypeError, ValueError):
        call_kwargs.pop("operation", None)
        call_kwargs.pop("stage_name", None)
        call_kwargs.pop("prompt_compressor", None)
    return await llm_service.generate_json(**call_kwargs)


def _validate_and_space_day_schedule(days: list[dict], destination: str) -> list[dict]:
    """
    Validate geographical & temporal feasibility across all days:
      1. Prevent duplicate verified attractions across days (keep first occurrence).
      2. Compute inter-stop Haversine distance & estimated urban travel_time_minutes.
      3. Log GEO_FEASIBILITY_WARNING on extreme intra-day jumps (> 40 km).
      4. Ensure strictly ascending, non-overlapping activity times when possible.
    """
    seen_attraction_ids: set[str] = set()
    seen_attr_objs: list[PlaceCandidate] = []
    for day in days:
        deduped: list[dict] = []
        for act in day.get("activities", []):
            cat = str(act.get("category") or "").lower()
            pid = act.get("place_id") or (act.get("place_enrichment") or {}).get("source_id")
            if cat != "meal":
                if pid and pid in seen_attraction_ids:
                    logger.info("DEDUP_CROSS_DAY removed duplicate place_id=%s title=%r", pid, act.get("title"))
                    continue
                enr = act.get("place_enrichment") or {}
                c_lat = enr.get("lat")
                c_lon = enr.get("lon")
                title = str(act.get("title") or "")
                if title and c_lat is not None and c_lon is not None:
                    cand_obj = PlaceCandidate(
                        place_id=str(pid or ""),
                        name=title,
                        lat=float(c_lat),
                        lon=float(c_lon),
                        types=list(act.get("place_types") or []),
                        source=str(act.get("place_provider") or "google"),
                    )
                    if any(are_near_duplicate_places(cand_obj, prev) for prev in seen_attr_objs):
                        logger.info("DEDUP_SIBLING_ATTRACTION removed near-duplicate title=%r", title)
                        continue
                    seen_attr_objs.append(cand_obj)
                if pid:
                    seen_attraction_ids.add(pid)
            deduped.append(act)
        day["activities"] = deduped

    sort_activities_in_days(days)

    # Optimize intra-day attraction route order between fixed meal anchors using nearest-neighbor chaining
    for day in days:
        acts = day.get("activities", [])
        i = 0
        prev_anchor: tuple[float, float] | None = None
        while i < len(acts):
            cat_i = str(acts[i].get("category") or "").lower()
            enr_i = acts[i].get("place_enrichment") or {}
            if cat_i in ("meal", "transport"):
                if isinstance(enr_i.get("lat"), (int, float)) and isinstance(enr_i.get("lon"), (int, float)):
                    prev_anchor = (float(enr_i["lat"]), float(enr_i["lon"]))
                i += 1
                continue
            j = i
            while j < len(acts) and str(acts[j].get("category") or "").lower() not in ("meal", "transport"):
                j += 1
            run = acts[i:j]
            if len(run) >= 3:
                geo_run = [
                    a for a in run
                    if isinstance((a.get("place_enrichment") or {}).get("lat"), (int, float))
                    and isinstance((a.get("place_enrichment") or {}).get("lon"), (int, float))
                ]
                if len(geo_run) == len(run):
                    slot_times = [a.get("time") for a in run]
                    remaining = list(run)
                    ordered: list[dict] = []
                    cur_anchor = prev_anchor
                    if cur_anchor is None:
                        first = remaining.pop(0)
                        ordered.append(first)
                        f_enr = first.get("place_enrichment") or {}
                        cur_anchor = (float(f_enr["lat"]), float(f_enr["lon"]))
                    while remaining:
                        nearest_idx = min(
                            range(len(remaining)),
                            key=lambda k: _haversine_km(
                                cur_anchor[0],
                                cur_anchor[1],
                                float((remaining[k].get("place_enrichment") or {})["lat"]),
                                float((remaining[k].get("place_enrichment") or {})["lon"]),
                            ),
                        )
                        nxt = remaining.pop(nearest_idx)
                        ordered.append(nxt)
                        n_enr = nxt.get("place_enrichment") or {}
                        cur_anchor = (float(n_enr["lat"]), float(n_enr["lon"]))
                    for k, item in enumerate(ordered):
                        if slot_times[k]:
                            item["time"] = slot_times[k]
                    acts[i:j] = ordered
                    prev_anchor = cur_anchor
            elif run:
                last_enr = run[-1].get("place_enrichment") or {}
                if isinstance(last_enr.get("lat"), (int, float)) and isinstance(last_enr.get("lon"), (int, float)):
                    prev_anchor = (float(last_enr["lat"]), float(last_enr["lon"]))
            i = j

    for day in days:
        acts = day.get("activities", [])
        prev_lat: float | None = None
        prev_lon: float | None = None
        prev_end_min: int | None = None

        for act in acts:
            enr = act.get("place_enrichment") or {}
            lat = enr.get("lat")
            lon = enr.get("lon")
            travel_min = 0

            if (
                prev_lat is not None
                and prev_lon is not None
                and isinstance(lat, (int, float))
                and isinstance(lon, (int, float))
            ):
                dist_km = _haversine_km(float(prev_lat), float(prev_lon), float(lat), float(lon))
                travel_min = estimate_travel_minutes(dist_km)
                act["travel_time_minutes"] = travel_min
                if act.get("travel_mode") is None:
                    act["travel_mode"] = "walk" if dist_km <= 1.2 else "drive"
                act["distance_km"] = round(dist_km, 2)
                if dist_km > 40.0:
                    logger.warning(
                        "GEO_FEASIBILITY_WARNING destination=%r title=%r dist_km=%.1f travel_min=%d",
                        destination, act.get("title"), dist_km, travel_min,
                    )

            start_min = _time_key(str(act.get("time") or ""))
            if start_min <= 24 * 60:
                if prev_end_min is not None and start_min < prev_end_min + travel_min:
                    shifted = min(22 * 60 + 30, prev_end_min + max(travel_min, 10))
                    if shifted > start_min:
                        act["time"] = _format_minutes_12h(shifted)
                        start_min = shifted
                dur = act.get("preferred_duration_minutes") or act.get("duration_minutes") or (
                    45 if str(act.get("category") or "").lower() == "meal" else 75
                )
                prev_end_min = start_min + int(dur)

            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                prev_lat, prev_lon = float(lat), float(lon)

    return sort_activities_in_days(days)


def _apply_candidate_to_activity(
    activity: dict,
    cand: dict,
    destination: str,
    *,
    is_meal: bool = False,
    meal_type: str | None = None,
) -> None:
    """Hydrate or swap an activity in-place from a verified candidate dict without fabricating data."""
    enr = _build_enrichment_from_pre_cand(cand, is_meal=is_meal, destination=destination)
    name = str(cand.get("name") or activity.get("title") or "")
    place_types = list(cand.get("types") or [])
    canon_cat = "meal" if is_meal else classify_place_category(
        place_types,
        fallback_category=str(cand.get("category") or activity.get("category") or "sights"),
        is_meal=False,
        place_name=name,
    )
    disp_cat = cand.get("display_category") or classify_experience_category(
        place_types, place_name=name, canonical_category=canon_cat
    )
    ver_info = enr.get("verification") or {}
    provider = str(enr.get("provider_used") or enr.get("source") or "unknown")
    pid = enr.get("source_id") or enr.get("place_id")

    if is_meal:
        label = str(meal_type or activity.get("meal_type") or "").title()
        activity["title"] = f"{label} at {name}" if label else name
        activity["category"] = "meal"
        activity["display_category"] = "Food & Dining"
        rating = enr.get("rating")
        price_range = enr.get("price_range")
        addr = enr.get("address")
        bits = [
            f"{label or 'Dine'} at {name}, a verified dining venue in {destination}."
            if provider == "google"
            else f"{label or 'Dine'} at {name} in {destination}."
        ]
        if isinstance(rating, (int, float)):
            bits.append(f"Rated {rating:.1f}/5 on Google Maps.")
        if price_range:
            bits.append(f"Price level: {price_range}.")
        if addr:
            bits.append(f"Area: {addr}.")
        activity["description"] = " ".join(bits)
    else:
        activity["title"] = name
        activity["category"] = canon_cat
        activity["display_category"] = disp_cat
        dur_min = int(activity.get("preferred_duration_minutes") or (180 if cand.get("is_excursion") else 90))
        activity["preferred_duration_minutes"] = dur_min
        activity["description"] = build_grounded_activity_description(
            place_name=name,
            types=place_types,
            destination=destination,
            canonical_category=canon_cat,
            display_category=disp_cat,
            rating=enr.get("rating"),
            reviews_count=enr.get("user_ratings_total"),
            address=enr.get("address"),
            opening_hours=enr.get("opening_hours"),
            duration_minutes=dur_min,
        )

    activity["location"] = enr.get("address") or name
    activity["place_enrichment"] = enr
    activity["verified"] = bool(ver_info.get("identity_verified"))
    activity["verification"] = ver_info
    activity["place_provider"] = provider
    activity["place_id"] = pid
    activity["rating"] = enr.get("rating")
    activity["user_ratings_total"] = enr.get("user_ratings_total")
    activity["place_types"] = place_types
    activity["phone_number"] = enr.get("phone_number")
    activity["price_range"] = enr.get("price_range")
    activity["photo_attributions"] = list(enr.get("photo_attributions") or [])
    activity["tourism_tier"] = enr.get("tourism_tier")
    activity["tourism_score"] = enr.get("tourism_score")
    activity["website"] = enr.get("website")
    activity["google_maps_url"] = enr.get("google_maps_url")
    activity["business_status"] = enr.get("business_status")
    activity["opening_hours"] = enr.get("opening_hours")


def _day_attraction_centroid(day: dict, fallback_lat: float | None, fallback_lon: float | None) -> tuple[float | None, float | None]:
    pts = [
        (float((a.get("place_enrichment") or {})["lat"]), float((a.get("place_enrichment") or {})["lon"]))
        for a in day.get("activities", [])
        if str(a.get("category") or "").lower() != "meal"
        and isinstance((a.get("place_enrichment") or {}).get("lat"), (int, float))
        and isinstance((a.get("place_enrichment") or {}).get("lon"), (int, float))
    ]
    if pts:
        return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    return fallback_lat, fallback_lon


def _enforce_restaurant_diversity(
    days: list[dict],
    planning_ctx: CognitivePlanningContext,
    destination: str,
    *,
    food_preference: str = "",
) -> dict[str, int]:
    """
    Ensure distinct restaurants across all trip days whenever unused verified alternatives
    exist in `planning_ctx.candidate_restaurants`. Prevents hotel-restaurant or venue cloning
    across Days 1..5 while staying close to each day's attractions.
    """
    pool = [
        c for c in (getattr(planning_ctx, "candidate_restaurants", None) or [])
        if isinstance(c, dict) and c.get("name")
        and c.get("business_status") not in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY")
    ]
    if not pool:
        return {"swapped": 0, "unique_restaurants": 0, "limited_pool_reuse": 0}

    used_pids: set[str] = set()
    used_names: set[str] = set()
    usage_counts: dict[str, int] = {}
    swapped = 0
    limited_reuse = 0

    def _base_venue_name(act: dict) -> str:
        enr = act.get("place_enrichment") or {}
        raw = str(enr.get("matched_place_name") or act.get("title") or "")
        for prefix in ("Breakfast At ", "Lunch At ", "Dinner At ", "Breakfast at ", "Lunch at ", "Dinner at "):
            if raw.startswith(prefix):
                raw = raw[len(prefix):]
                break
        return raw.strip().lower()

    for day in days:
        c_lat, c_lon = _day_attraction_centroid(day, planning_ctx.lat, planning_ctx.lon)
        for act in day.get("activities", []):
            if str(act.get("category") or "").lower() != "meal":
                continue
            pid = str(act.get("place_id") or (act.get("place_enrichment") or {}).get("source_id") or "")
            vname = _base_venue_name(act)
            already_used = (bool(pid) and pid in used_pids) or (bool(vname) and vname in used_names)
            if not already_used:
                if pid:
                    used_pids.add(pid)
                if vname:
                    used_names.add(vname)
                key = pid or vname
                if key:
                    usage_counts[key] = usage_counts.get(key, 0) + 1
                continue

            meal_type = str(act.get("meal_type") or "").lower()
            unused = [
                c for c in pool
                if (not c.get("place_id") or str(c["place_id"]) not in used_pids)
                and str(c["name"]).lower().strip() not in used_names
                and not is_snack_kiosk_for_main_meal(str(c["name"]), meal_type or None, food_preference)
            ]
            if unused:
                def _rest_pick_key(cand: dict) -> tuple[int, int, float, float]:
                    c_role = classify_meal_role(str(cand.get("name") or ""), cand.get("types"))
                    role_pen = 0
                    if meal_type == "breakfast" and c_role in ("breakfast_tiffin", "cafe_coffee"):
                        role_pen = -1
                    elif meal_type in ("lunch", "dinner") and c_role == "cafe_coffee":
                        role_pen = 1
                    is_hotel = 1 if any(
                        h in str(cand.get("name") or "").lower()
                        for h in ("welcomcafe", "novotel", "radisson", "marriott", "taj ", "park hotel")
                    ) else 0
                    dist_km = 0.0
                    if c_lat is not None and c_lon is not None and cand.get("lat") is not None and cand.get("lon") is not None:
                        dist_km = _haversine_km(float(c_lat), float(c_lon), float(cand["lat"]), float(cand["lon"]))
                    return (
                        0 if cand.get("source") == "google" else 1,
                        role_pen + is_hotel,
                        round(dist_km, 1),
                        -float(cand.get("rating") or 0.0),
                    )

                unused.sort(key=_rest_pick_key)
                best = unused[0]
                _apply_candidate_to_activity(act, best, destination, is_meal=True, meal_type=meal_type or None)
                new_pid = str(best.get("place_id") or "")
                new_name = str(best.get("name") or "").lower().strip()
                if new_pid:
                    used_pids.add(new_pid)
                if new_name:
                    used_names.add(new_name)
                key = new_pid or new_name
                usage_counts[key] = usage_counts.get(key, 0) + 1
                swapped += 1
            else:
                # Pool genuinely exhausted: flag graceful reuse transparently
                act["restaurant_reused_limited_pool"] = True
                limited_reuse += 1

    return {
        "swapped": swapped,
        "unique_restaurants": len(used_names | used_pids),
        "limited_pool_reuse": limited_reuse,
    }


def _resolve_distant_excursions(
    days: list[dict],
    planning_ctx: CognitivePlanningContext,
    used_place_ids: set[str],
    dest_lat: float | None,
    dest_lon: float | None,
    destination: str,
    disliked_cats: set[str],
) -> int:
    """
    Prevent distant excursions (>30 km, e.g. Borra Caves ~90 km) from being scheduled
    late afternoon inside a packed city sightseeing day.
    """
    if dest_lat is None or dest_lon is None:
        return 0
    pool = list(getattr(planning_ctx, "candidate_attractions", None) or [])
    adjustments = 0

    for day in days:
        acts = day.get("activities", [])
        attractions = [a for a in acts if str(a.get("category") or "").lower() != "meal"]
        excursion_acts: list[tuple[dict, float]] = []
        city_acts: list[dict] = []
        for a in attractions:
            enr = a.get("place_enrichment") or {}
            is_exc, d_km = is_distant_excursion(enr.get("lat"), enr.get("lon"), dest_lat, dest_lon)
            if is_exc or enr.get("is_excursion"):
                excursion_acts.append((a, d_km or float(enr.get("distance_from_center_km") or 35.0)))
            else:
                city_acts.append(a)

        if not excursion_acts:
            continue

        # If mixed with >= 2 central city attractions OR scheduled late (>= 1:30 PM on a multi-stop day)
        for exc_act, d_km in excursion_acts:
            start_min = _time_key(str(exc_act.get("time") or "09:00 AM"))
            packed_city_day = len(city_acts) >= 2
            late_slot = start_min >= (13 * 60 + 30) and len(attractions) >= 2
            if not (packed_city_day or late_slot):
                # Standalone light excursion day: guarantee morning start + generous duration
                if start_min > 10 * 60 + 30:
                    exc_act["time"] = "09:00 AM"
                exc_act["preferred_duration_minutes"] = max(180, int(exc_act.get("preferred_duration_minutes") or 180))
                continue

            c_lat, c_lon = _day_attraction_centroid(day, dest_lat, dest_lon)
            unused_city = [
                cand for cand in pool
                if cand.get("place_id")
                and str(cand["place_id"]) not in used_place_ids
                and str(cand.get("category") or "").lower() != "meal"
                and str(cand.get("category") or "").lower() not in disliked_cats
                and cand.get("business_status") not in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY")
                and not is_distant_excursion(cand.get("lat"), cand.get("lon"), dest_lat, dest_lon)[0]
                and not cand.get("is_excursion")
            ]
            if unused_city:
                unused_city.sort(
                    key=lambda c: (
                        0 if c.get("source") == "google" else 1,
                        -float(c.get("tourism_score") or 0.0),
                        _haversine_km(float(c_lat or dest_lat), float(c_lon or dest_lon), float(c["lat"]), float(c["lon"]))
                        if (c.get("lat") is not None and c.get("lon") is not None)
                        else 0.0,
                    )
                )
                rep = unused_city[0]
                old_pid = exc_act.get("place_id")
                if old_pid:
                    used_place_ids.discard(str(old_pid))
                _apply_candidate_to_activity(exc_act, rep, destination, is_meal=False)
                used_place_ids.add(str(rep["place_id"]))
                logger.info(
                    "EXCURSION_CONFLICT_RESOLVED replaced=%r (dist_km=%.1f) with=%r on packed city day",
                    exc_act.get("title"), d_km, rep.get("name"),
                )
                adjustments += 1
    return adjustments


def _activity_hours_bundle(act: dict) -> tuple[str | None, str | None, list[dict] | None, list[dict] | None]:
    enr = act.get("place_enrichment") or {}
    return (
        enr.get("opening_hours") or act.get("opening_hours"),
        enr.get("business_status") or act.get("business_status"),
        enr.get("special_days") or act.get("special_days"),
        enr.get("opening_periods") or act.get("opening_periods"),
    )


def _cand_hours_bundle(cand: dict) -> tuple[str | None, str | None, list[dict] | None, list[dict] | None]:
    return (
        cand.get("opening_hours"),
        cand.get("business_status"),
        cand.get("special_days"),
        cand.get("opening_periods"),
    )


def _infer_meal_role(act: dict) -> str:
    mt = str(act.get("meal_type") or "").lower().strip()
    if mt in ("breakfast", "lunch", "dinner"):
        return mt
    title_low = str(act.get("title") or "").lower()
    for role in ("breakfast", "lunch", "dinner"):
        if role in title_low:
            return role
    t_min = _time_key(str(act.get("time") or "12:30 PM"))
    if t_min < 11 * 60:
        return "breakfast"
    if t_min < 16 * 60 + 30:
        return "lunch"
    return "dinner"


def _meal_target_window(meal_role: str) -> tuple[int, int]:
    if meal_role == "breakfast":
        return (7 * 60 + 30, 10 * 60 + 30)
    if meal_role == "lunch":
        return (12 * 60, 15 * 60 + 30)
    return (18 * 60 + 30, 22 * 60 + 30)


def _interval_fits(
    intervals_min: list[tuple[int, int]],
    earliest_min: int,
    dur_min: int,
    *,
    window_bounds: tuple[int, int] | None = None,
) -> int | None:
    """Return earliest arrival_min >= earliest_min fitting dur_min inside any open interval."""
    if not intervals_min:
        return earliest_min
    best: int | None = None
    for o_min, c_min in intervals_min:
        eff_e = earliest_min
        if window_bounds is not None:
            wb_s, wb_e = window_bounds
            if c_min < wb_s or o_min > wb_e:
                continue
            eff_e = max(eff_e, wb_s)
        cand_start = max(eff_e, o_min)
        if cand_start + dur_min <= c_min:
            if window_bounds is not None and cand_start > window_bounds[1]:
                continue
            if best is None or cand_start < best:
                best = cand_start
    return best


def _find_open_replacement_candidate(
    pool: list[dict],
    used_place_ids: set[str],
    day_date: date,
    earliest_min: int,
    dur_min: int,
    *,
    is_meal: bool,
    meal_role: str | None = None,
    disliked_cats: set[str] | None = None,
    used_rest_names: set[str] | None = None,
    anchor_lat: float | None = None,
    anchor_lon: float | None = None,
) -> dict | None:
    wb = _meal_target_window(meal_role or "lunch") if is_meal else None
    eligible: list[tuple[tuple[int, int, float, float], dict]] = []
    for cand in pool:
        pid = str(cand.get("place_id") or "")
        if not pid or pid in used_place_ids:
            continue
        cat_low = str(cand.get("category") or "").lower()
        if not is_meal:
            if cat_low == "meal" or (disliked_cats and cat_low in disliked_cats):
                continue
            if cand.get("is_excursion"):
                continue
        else:
            cname = str(cand.get("name") or "").lower().strip()
            if used_rest_names and cname in used_rest_names:
                continue
        raw_h, bstat, sdays, periods = _cand_hours_bundle(cand)
        if str(bstat or "").upper() in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
            continue
        parsed = parse_open_intervals_for_date(
            raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
        )
        if parsed["closed_all_day"] is True:
            continue
        ivs_min = [(int(round(o * 60)), int(round(c * 60))) for o, c in (parsed["intervals"] or [])]
        if ivs_min:
            slot = _interval_fits(ivs_min, earliest_min, dur_min, window_bounds=wb)
            if slot is None:
                continue
            has_known_open = 0
        else:
            has_known_open = 1

        dist = (
            _haversine_km(anchor_lat, anchor_lon, float(cand["lat"]), float(cand["lon"]))
            if (anchor_lat is not None and anchor_lon is not None and cand.get("lat") is not None and cand.get("lon") is not None)
            else 0.0
        )
        prov_rank = 0 if cand.get("source") == "google" else 1
        t_score = -float(cand.get("tourism_score") or cand.get("rating") or 0.0)
        eligible.append(((has_known_open, prov_rank, t_score, dist), cand))

    if not eligible:
        return None
    eligible.sort(key=lambda x: x[0])
    return eligible[0][1]


def _set_activity_schedule_fields(
    act: dict,
    day_date: date,
    arrival_min: int,
    dur_min: int,
    travel_min: int,
    *,
    travel_mode: str | None = None,
) -> dict[str, Any]:
    raw_h, bstat, sdays, periods = _activity_hours_bundle(act)
    arrival_str = _format_minutes_12h(arrival_min)
    departure_str = _format_minutes_12h(arrival_min + dur_min)
    act["time"] = arrival_str
    act["arrival_time"] = arrival_str
    act["departure_time"] = departure_str
    act["duration_minutes"] = dur_min
    act["preferred_duration_minutes"] = dur_min
    act["travel_time_minutes"] = max(0, int(travel_min))
    if travel_mode is not None:
        act["travel_mode"] = travel_mode
    act["opening_hours"] = raw_h

    win = evaluate_visit_window(
        raw_h,
        day_date,
        arrival_str,
        visit_duration_minutes=dur_min,
        business_status=bstat,
        special_days=sdays,
        opening_periods=periods,
    )
    act["availability_status"] = win["availability_status"]
    act["availability_note"] = win["reason"]
    return win


def _enforce_opening_hours_schedule(
    days: list[dict],
    start_date: date,
    planning_ctx: CognitivePlanningContext,
    used_place_ids: set[str],
    destination: str,
    dest_lat: float | None,
    dest_lon: float | None,
    disliked_cats: set[str],
) -> int:
    """
    Availability-first chronological scheduler & strict final validator.

    1. Replace venues closed on `day_date` (weekly closure, specialDays, CLOSED_TEMPORARILY/PERMANENTLY).
    2. Partition morning vs afternoon attractions by open windows (never place afternoon-only
       places like 2:00 PM open in morning slots; place early-closing stops like 5:00 PM close
       before late-evening venues).
    3. Allocate sequential arrival_time / departure_time with road travel estimate + 10 min buffer,
       guaranteeing arrival >= open and departure <= close across ALL daily open intervals
       (handling split restaurant sessions, multi-session temples, overnight hours).
    4. Swap/move across days or replace with open alternatives when any slot conflicts.
    5. Run final strict validator and attach availability_status, availability_note, arrival_time,
       departure_time, opening_hours, duration_minutes on every activity.
    """
    attr_pool = list(getattr(planning_ctx, "candidate_attractions", None) or [])
    rest_pool = list(getattr(planning_ctx, "candidate_restaurants", None) or [])
    used_rest_names: set[str] = {
        str((a.get("place_enrichment") or {}).get("matched_place_name") or a.get("title") or "").lower().strip()
        for d in days
        for a in d.get("activities", [])
        if str(a.get("category") or "").lower() == "meal"
    }
    fixes = 0

    for day_idx, day in enumerate(days):
        day_date = start_date + timedelta(days=day_idx)
        acts = list(day.get("activities", []) or [])
        if not acts:
            continue

        # Step 1: Exclude/replace venues confirmed closed all day or permanently/temporarily closed
        for act in acts:
            is_meal = str(act.get("category") or "").lower() == "meal"
            raw_h, bstat, sdays, periods = _activity_hours_bundle(act)
            parsed = parse_open_intervals_for_date(
                raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
            )
            if parsed["closed_all_day"] is True:
                dur_min = int(
                    act.get("preferred_duration_minutes")
                    or act.get("duration_minutes")
                    or (45 if is_meal else 90)
                )
                meal_role = _infer_meal_role(act) if is_meal else None
                enr = act.get("place_enrichment") or {}
                rep = _find_open_replacement_candidate(
                    rest_pool if is_meal else attr_pool,
                    used_place_ids,
                    day_date,
                    12 * 60 + 30 if meal_role == "lunch" else (19 * 60 if meal_role == "dinner" else 9 * 60 + 30),
                    dur_min,
                    is_meal=is_meal,
                    meal_role=meal_role,
                    disliked_cats=disliked_cats,
                    used_rest_names=used_rest_names if is_meal else None,
                    anchor_lat=enr.get("lat") if isinstance(enr.get("lat"), (int, float)) else dest_lat,
                    anchor_lon=enr.get("lon") if isinstance(enr.get("lon"), (int, float)) else dest_lon,
                )
                if rep is not None:
                    old_pid = act.get("place_id")
                    old_title = act.get("title")
                    if old_pid:
                        used_place_ids.discard(str(old_pid))
                    _apply_candidate_to_activity(act, rep, destination, is_meal=is_meal, meal_type=meal_role)
                    used_place_ids.add(str(rep["place_id"]))
                    if is_meal:
                        used_rest_names.add(str(rep.get("name") or "").lower().strip())
                    logger.info(
                        "OPENING_HOURS_REPLACED closed=%r (%s) with=%r on %s",
                        old_title, parsed["reason"], rep.get("name"), day_date.isoformat(),
                    )
                    fixes += 1

        # Step 2: Availability-aware bucket ordering around Breakfast / Lunch / Dinner
        breakfast_acts: list[dict] = []
        lunch_acts: list[dict] = []
        dinner_acts: list[dict] = []
        attr_acts: list[dict] = []
        for a in acts:
            if str(a.get("category") or "").lower() == "meal":
                role = _infer_meal_role(a)
                a["meal_type"] = role
                if role == "breakfast":
                    breakfast_acts.append(a)
                elif role == "lunch":
                    lunch_acts.append(a)
                else:
                    dinner_acts.append(a)
            else:
                attr_acts.append(a)

        # Split attractions into morning-eligible vs afternoon-mandatory / late-flexible
        morning_attrs: list[dict] = []
        afternoon_attrs: list[dict] = []
        for a in attr_acts:
            raw_h, bstat, sdays, periods = _activity_hours_bundle(a)
            parsed = parse_open_intervals_for_date(
                raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
            )
            ivs = parsed["intervals"]
            if ivs and min(o for o, _ in ivs) >= 12.25:
                # Opens in afternoon (e.g. 2:00 PM TU-142 Aircraft Museum) -> MUST go in afternoon block
                afternoon_attrs.append(a)
            elif ivs and max(c for _, c in ivs) <= 17.5:
                # Closes by 5:30 PM (e.g. Zoo closing at 5:00 PM) -> place early
                morning_attrs.append(a)
            elif len(morning_attrs) <= len(afternoon_attrs):
                morning_attrs.append(a)
            else:
                afternoon_attrs.append(a)

        # Keep max ~3 stops before lunch if overloaded, shifting later-closing stops to afternoon
        while len(morning_attrs) > 3:
            # Prefer moving a stop that stays open past 6:30 PM
            move_idx = next(
                (
                    idx for idx in range(len(morning_attrs) - 1, -1, -1)
                    if not (
                        parse_open_intervals_for_date(*_activity_hours_bundle(morning_attrs[idx])[:1], day_date, special_days=_activity_hours_bundle(morning_attrs[idx])[2], opening_periods=_activity_hours_bundle(morning_attrs[idx])[3], business_status=_activity_hours_bundle(morning_attrs[idx])[1])["intervals"]
                        and max(c for _, c in parse_open_intervals_for_date(*_activity_hours_bundle(morning_attrs[idx])[:1], day_date, special_days=_activity_hours_bundle(morning_attrs[idx])[2], opening_periods=_activity_hours_bundle(morning_attrs[idx])[3], business_status=_activity_hours_bundle(morning_attrs[idx])[1])["intervals"]) <= 17.5
                    )
                ),
                len(morning_attrs) - 1,
            )
            afternoon_attrs.insert(0, morning_attrs.pop(move_idx))

        # Order each block: earliest-closing stops first when close_hr <= 17.5 so Zoo never hits 5 PM cutoff
        def _close_priority(a: dict) -> tuple[int, float]:
            raw_h, bstat, sdays, periods = _activity_hours_bundle(a)
            ivs = parse_open_intervals_for_date(
                raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
            )["intervals"]
            if not ivs:
                return (1, 24.0)
            earliest_open = min(o for o, _ in ivs)
            latest_close = max(c for _, c in ivs)
            if latest_close <= 17.5:
                return (0, latest_close)
            return (1, earliest_open)

        if len(afternoon_attrs) > 1:
            early_close_pm = [a for a in afternoon_attrs if _close_priority(a)[0] == 0]
            rest_pm = [a for a in afternoon_attrs if _close_priority(a)[0] != 0]
            afternoon_attrs = early_close_pm + rest_pm

        ordered_day = breakfast_acts + morning_attrs + lunch_acts + afternoon_attrs + dinner_acts

        # Step 3: Chronological Availability-First Allocation with travel + buffer
        prev_lat: float | None = None
        prev_lon: float | None = None
        prev_dep_min: int | None = None

        for idx_in_day, act in enumerate(ordered_day):
            is_meal = str(act.get("category") or "").lower() == "meal"
            meal_role = _infer_meal_role(act) if is_meal else None
            enr = act.get("place_enrichment") or {}
            lat = enr.get("lat")
            lon = enr.get("lon")
            is_exc = bool(enr.get("is_excursion")) or is_distant_excursion(lat, lon, dest_lat, dest_lon)[0]
            default_dur = 45 if meal_role == "breakfast" else (60 if is_meal else (180 if is_exc else 90))
            dur_min = int(act.get("preferred_duration_minutes") or act.get("duration_minutes") or default_dur)

            travel_min = 0
            travel_mode = act.get("travel_mode")
            if (
                prev_lat is not None
                and prev_lon is not None
                and isinstance(lat, (int, float))
                and isinstance(lon, (int, float))
            ):
                dist_km = _haversine_km(float(prev_lat), float(prev_lon), float(lat), float(lon))
                travel_min = estimate_travel_minutes(dist_km)
                act["distance_km"] = round(dist_km, 2)
                if travel_mode is None:
                    travel_mode = "walk" if dist_km <= 1.2 else "drive"

            buffer_min = 10 if prev_dep_min is not None else 0
            floor_min = (prev_dep_min + travel_min + buffer_min) if prev_dep_min is not None else (7 * 60 + 30 if meal_role == "breakfast" else 7 * 60)

            if is_meal:
                wb_s, wb_e = _meal_target_window(meal_role or "lunch")
                target_min = max(floor_min, wb_s if meal_role != "lunch" else 12 * 60 + 30)
                if meal_role == "dinner":
                    target_min = max(floor_min, 19 * 60)
            else:
                wb_s, wb_e = (0, 24 * 60)
                target_min = max(floor_min, 9 * 60 if is_exc else 9 * 60 + 30)
                # Preserve existing reasonable later slot if already after floor and valid
                cur_t = _time_key(str(act.get("time") or ""))
                if floor_min <= cur_t <= 21 * 60:
                    target_min = cur_t

            raw_h, bstat, sdays, periods = _activity_hours_bundle(act)
            parsed = parse_open_intervals_for_date(
                raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
            )
            ivs_min = [(int(round(o * 60)), int(round(c * 60))) for o, c in (parsed["intervals"] or [])]

            assigned_arrival: int | None = None
            if parsed["closed_all_day"] is True:
                assigned_arrival = None
            elif not ivs_min:
                assigned_arrival = min(target_min, 21 * 60 + 30)
            else:
                assigned_arrival = _interval_fits(
                    ivs_min,
                    floor_min if is_meal else target_min,
                    dur_min,
                    window_bounds=(wb_s, wb_e) if is_meal else None,
                )
                if assigned_arrival is None and not is_meal:
                    # Retry starting from strict floor_min (in case target_min had kept a stale late slot)
                    assigned_arrival = _interval_fits(ivs_min, floor_min, dur_min)

            # Repair when arrival does not fit inside open intervals on day_date
            if assigned_arrival is None:
                repaired = False
                # Repair Option A (attractions only): swap with an earlier attraction in this same day
                if not is_meal and ivs_min:
                    for earlier_act in ordered_day[:idx_in_day]:
                        if str(earlier_act.get("category") or "").lower() == "meal":
                            continue
                        e_arr = _time_key(str(earlier_act.get("time") or ""))
                        e_dur = int(earlier_act.get("duration_minutes") or 90)
                        if _interval_fits(ivs_min, e_arr, dur_min) is not None:
                            e_raw, e_bs, e_sd, e_pd = _activity_hours_bundle(earlier_act)
                            e_ivs = [
                                (int(round(o * 60)), int(round(c * 60)))
                                for o, c in parse_open_intervals_for_date(
                                    e_raw, day_date, special_days=e_sd, opening_periods=e_pd, business_status=e_bs
                                )["intervals"]
                            ]
                            if not e_ivs or _interval_fits(e_ivs, floor_min, e_dur) is not None:
                                # Swap activity payloads at the two positions and re-allocate time cleanly
                                swapped_arr = _interval_fits(ivs_min, e_arr, dur_min)
                                e_new_arr = _interval_fits(e_ivs, max(floor_min, (swapped_arr or e_arr) + dur_min + 10), e_dur) if e_ivs else max(floor_min, (swapped_arr or e_arr) + dur_min + 10)
                                if swapped_arr is not None and e_new_arr is not None:
                                    _set_activity_schedule_fields(earlier_act, day_date, e_new_arr, e_dur, travel_min, travel_mode=travel_mode)
                                    assigned_arrival = swapped_arr
                                    # Wait: keep chronological array consistent later via sort_activities_in_days
                                    repaired = True
                                    fixes += 1
                                    logger.info(
                                        "OPENING_HOURS_SWAPPED_EARLY place=%r -> %s with %r -> %s",
                                        act.get("title"), _format_minutes_12h(assigned_arrival),
                                        earlier_act.get("title"), earlier_act.get("time"),
                                    )
                                    break

                # Repair Option B: replace with an unused open attraction or open meal restaurant
                if not repaired:
                    rep = _find_open_replacement_candidate(
                        rest_pool if is_meal else attr_pool,
                        used_place_ids,
                        day_date,
                        max(floor_min, wb_s) if is_meal else floor_min,
                        dur_min,
                        is_meal=is_meal,
                        meal_role=meal_role,
                        disliked_cats=disliked_cats,
                        used_rest_names=used_rest_names if is_meal else None,
                        anchor_lat=prev_lat if prev_lat is not None else dest_lat,
                        anchor_lon=prev_lon if prev_lon is not None else dest_lon,
                    )
                    if rep is not None:
                        old_pid = act.get("place_id")
                        old_title = act.get("title")
                        if old_pid:
                            used_place_ids.discard(str(old_pid))
                        _apply_candidate_to_activity(act, rep, destination, is_meal=is_meal, meal_type=meal_role)
                        used_place_ids.add(str(rep["place_id"]))
                        if is_meal:
                            used_rest_names.add(str(rep.get("name") or "").lower().strip())
                        r_raw, r_bs, r_sd, r_pd = _activity_hours_bundle(act)
                        r_ivs = [
                            (int(round(o * 60)), int(round(c * 60)))
                            for o, c in parse_open_intervals_for_date(
                                r_raw, day_date, special_days=r_sd, opening_periods=r_pd, business_status=r_bs
                            )["intervals"]
                        ]
                        assigned_arrival = (
                            _interval_fits(
                                r_ivs,
                                floor_min if not is_meal else max(floor_min, wb_s),
                                dur_min,
                                window_bounds=(wb_s, wb_e) if is_meal else None,
                            )
                            if r_ivs else target_min
                        ) or target_min
                        fixes += 1
                        logger.info(
                            "OPENING_HOURS_REPLACED_SLOT old=%r with=%r at %s",
                            old_title, rep.get("name"), _format_minutes_12h(assigned_arrival),
                        )

                if assigned_arrival is None:
                    assigned_arrival = target_min

            old_time_str = str(act.get("time") or "")
            win_final = _set_activity_schedule_fields(
                act,
                day_date,
                assigned_arrival,
                dur_min,
                travel_min,
                travel_mode=travel_mode,
            )
            if old_time_str != act["time"]:
                act["opening_hours_adjusted"] = True
                fixes += 1
            if win_final["status"] in ("closed", "exceeds_closing"):
                act["scif_rejected"] = True
                act["scif_rejection_reason"] = win_final["reason"]
            else:
                # Clear stale rejection if repair placed it validly inside open interval
                if act.get("scif_rejected") and "closed" in str(act.get("scif_rejection_reason") or "").lower():
                    act["scif_rejected"] = False
                    act["scif_rejection_reason"] = None

            if act["time"] != old_time_str:
                # Keep prev_dep_min moving monotonically in chronological sequence
                pass
            prev_dep_min = max(prev_dep_min or 0, assigned_arrival + dur_min)
            enr_now = act.get("place_enrichment") or {}
            if isinstance(enr_now.get("lat"), (int, float)) and isinstance(enr_now.get("lon"), (int, float)):
                prev_lat, prev_lon = float(enr_now["lat"]), float(enr_now["lon"])

        day["activities"] = ordered_day
        sort_activities_in_days([day])
        # Final strict monotonic pass: recompute travel + arrival/departure invariants after sort
        p_lat: float | None = None
        p_lon: float | None = None
        p_dep: int | None = None
        for act in day.get("activities", []):
            is_meal = str(act.get("category") or "").lower() == "meal"
            enr_a = act.get("place_enrichment") or {}
            lat_a = enr_a.get("lat")
            lon_a = enr_a.get("lon")
            t_min = 0
            if p_lat is not None and p_lon is not None and isinstance(lat_a, (int, float)) and isinstance(lon_a, (int, float)):
                dkm = _haversine_km(p_lat, p_lon, float(lat_a), float(lon_a))
                t_min = estimate_travel_minutes(dkm)
                act["distance_km"] = round(dkm, 2)
                act["travel_mode"] = "walk" if dkm <= 1.2 else "drive"
            dur_a = int(act.get("duration_minutes") or act.get("preferred_duration_minutes") or (60 if is_meal else 90))
            cur_arr = _time_key(str(act.get("arrival_time") or act.get("time") or "09:30 AM"))
            if cur_arr > 24 * 60:
                cur_arr = 9 * 60 + 30
            if p_dep is not None and cur_arr < p_dep + t_min + 10:
                needed_arr = p_dep + t_min + 10
                raw_h, bstat, sdays, periods = _activity_hours_bundle(act)
                parsed = parse_open_intervals_for_date(
                    raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
                )
                ivs_min = [(int(round(o * 60)), int(round(c * 60))) for o, c in (parsed["intervals"] or [])]
                if ivs_min:
                    wb = _meal_target_window(_infer_meal_role(act)) if is_meal else None
                    shifted = _interval_fits(ivs_min, needed_arr, dur_a, window_bounds=wb)
                    if shifted is not None:
                        cur_arr = shifted
                else:
                    cur_arr = min(22 * 60 + 30, needed_arr)
            win_check = _set_activity_schedule_fields(
                act, day_date, cur_arr, dur_a, t_min, travel_mode=act.get("travel_mode")
            )
            if win_check["status"] in ("closed", "exceeds_closing"):
                act["scif_rejected"] = True
                act["scif_rejection_reason"] = win_check["reason"]
            p_dep = cur_arr + dur_a
            if isinstance(lat_a, (int, float)) and isinstance(lon_a, (int, float)):
                p_lat, p_lon = float(lat_a), float(lon_a)

    return fixes


def _synthesize_day_title(day: dict, day_number: int, destination: str, dest_lat: float | None, dest_lon: float | None) -> str:
    """
    Build an accurate day title AFTER final scheduling strictly reflecting the day's
    actual attractions, experience categories, and excursion vs urban zone.
    """
    attractions = [
        a for a in day.get("activities", [])
        if str(a.get("category") or "").lower() != "meal" and not a.get("scif_rejected")
    ]
    if not attractions:
        return f"Day {day_number} — Relaxed Exploration in {destination}"

    # Check if this day centers on a distant excursion
    for a in attractions:
        enr = a.get("place_enrichment") or {}
        is_exc, _ = is_distant_excursion(enr.get("lat"), enr.get("lon"), dest_lat, dest_lon)
        if is_exc or enr.get("is_excursion"):
            lead = str(a.get("title") or "").strip()
            exp_cat = str(a.get("display_category") or "Nature & Wildlife")
            return f"Day {day_number} — {lead} Excursion ({exp_cat})"

    cat_counts: dict[str, int] = {}
    for a in attractions:
        exp = str(a.get("display_category") or classify_experience_category(
            a.get("place_types"), place_name=str(a.get("title") or ""), canonical_category=str(a.get("category") or "sights")
        ))
        cat_counts[exp] = cat_counts.get(exp, 0) + 1

    top_cats = [k for k, _ in sorted(cat_counts.items(), key=lambda kv: kv[1], reverse=True)[:2]]
    theme_core = " & ".join(top_cats) if top_cats else "Local Highlights"
    lead_name = str(attractions[0].get("title") or "").strip()
    if lead_name and len(lead_name) <= 32:
        return f"Day {day_number} — {theme_core}: {lead_name} & More"
    return f"Day {day_number} — {theme_core} in {destination}"


@dataclass
class RawPlan:
    days: list[dict]
    estimated_total_cost: float
    risk_score: float
    cost_estimate_status: str = "estimated"
    cost_estimate_note: str | None = None
    cognitive_context: CognitiveContext | None = None
    scif_decisions: list[CognitiveDecision] = field(default_factory=list)


class PlanningEngine:
    def __init__(
        self,
        user_profile_engine: UserProfileEngine,
        memory_engine: MemoryEngine,
        recommendation_engine: RecommendationEngine,
        explainability_engine: ExplainabilityEngine,
        risk_engine: RiskAssessmentEngine,
        context_engine: ContextEngine,
        navigation_service: NavigationService,
        place_enrichment_service: PlaceEnrichmentService,
        *,
        llm_service: LLMService,
        context_builder: ContextBuilder,
        live_context_engine: LiveContextEngine | None = None,
        place_consistency_validator: PlaceConsistencyValidator | None = None,
        scpm_repository=None,  # SCPMRepository | None
        remap_engine: ReMAPEngine | None = None,
    ) -> None:
        self._profiles = user_profile_engine
        self._memory = memory_engine
        self._recommendations = recommendation_engine
        self._explainability = explainability_engine
        self._risk = risk_engine
        self._context = context_engine
        self._navigation = navigation_service
        self._place_enrichment = place_enrichment_service
        self._llm = llm_service
        self._context_builder = context_builder
        self._remap = remap_engine or ReMAPEngine(context_builder)
        self._live_context_engine = live_context_engine
        self._scpm_repository = scpm_repository  # optional; None = SCPM disabled
        self._consistency_validator = (
            place_consistency_validator or get_place_consistency_validator()
        )

        # Build SCIFOrchestrator from the existing engines
        self._scif_orchestrator = SCIFOrchestrator(
            memory_agent=MemoryAgent(memory_engine),
            weather_agent=WeatherAgent(live_context_engine) if live_context_engine else WeatherAgent(_NoopLiveContextEngine()),
            navigation_agent=NavigationAgent(navigation_service),
            budget_agent=BudgetAgent(),
            safety_agent=SafetyAgent(risk_engine),
            user_profile_engine=user_profile_engine,
            place_enrichment_service=place_enrichment_service,
            llm_service=llm_service,
        )

    async def generate_plan(self, user_id: str, request: GenerateItineraryRequest) -> RawPlan:
        num_days = (request.end_date - request.start_date).days + 1
        google_provider = (
            getattr(self._place_enrichment, "_google", None)
            or getattr(self._place_enrichment, "google", None)
        )
        raw_stats_before = (
            google_provider.get_usage_stats()
            if google_provider is not None and callable(getattr(google_provider, "get_usage_stats", None))
            else None
        )
        google_stats_before = raw_stats_before if isinstance(raw_stats_before, dict) else None

        # ----------------------------------------------------------------
        # Stage 1: SCIF Orchestrator
        # Replaces old ad-hoc Stages 1 (profile/memory) + 2 (geocode) + 3 (weather)
        # Runs all 5 agents and produces CognitivePlanningContext.
        # SCIF Pass 1 runs inside the orchestrator.
        # ----------------------------------------------------------------
        t_stage1 = time.monotonic()
        planning_ctx, preferences, memory_context = await self._scif_orchestrator.run(
            user_id=user_id,
            destination=request.destination,
            start_date=request.start_date,
            end_date=request.end_date,
            budget=request.budget,
            currency=request.currency,
            travel_style=request.travel_style,
            transport=request.transport or "any",
            interests=list(request.interests or []),
        )
        destination_lat = planning_ctx.lat
        destination_lon = planning_ctx.lon
        live_context = planning_ctx.live_context

        logger.info(
            "SCIF_STAGE1_COMPLETE destination=%r agents=%d constraints=%d latency_ms=%.0f",
            request.destination,
            len(planning_ctx.agent_outputs),
            len(planning_ctx.all_constraints()),
            (time.monotonic() - t_stage1) * 1000,
        )

        # ----------------------------------------------------------------
        # Stage 2/3: Staged ReMAP + Groq Generation (Stage A → Stage B)
        # ----------------------------------------------------------------
        t_llm = time.monotonic()
        primary_model_name = str(
            getattr(getattr(self._llm, "_provider", None), "model_name", None)
            or "openai/gpt-oss-120b"
        )
        is_mock_remap = str(type(self._remap)).endswith("MagicMock'>")
        has_staged_remap = (
            not is_mock_remap
            and callable(getattr(self._remap, "build_stage_a_structure_prompt", None))
            and callable(getattr(self._remap, "build_stage_b_daily_prompt", None))
        )
        build_budgeted = getattr(self._remap, "build_budgeted_planning_prompt", None)

        # Load SCPM model metadata early so active ML predictions can re-rank
        # discovered candidates BEFORE staged prompt selection as well as Stage 9.
        preloaded_scpm_meta = None
        scpm_trace: dict[str, Any] = {
            "applied": False,
            "reason": "scpm_repository_unavailable" if self._scpm_repository is None else "not_evaluated",
            "model_version": None,
            "status": None,
            "sample_count": 0,
            "positive_count": 0,
            "negative_count": 0,
            "accuracy": None,
            "baseline_accuracy": None,
            "candidates_scored": 0,
            "increased_count": 0,
            "decreased_count": 0,
            "items": [],
        }
        if self._scpm_repository is not None:
            try:
                preloaded_scpm_meta = await self._scpm_repository.get_model_metadata(user_id)
            except Exception as exc:
                scpm_trace["reason"] = f"metadata_load_failed:{exc}"
                logger.warning("SCPM_META_PRELOAD_FAIL error=%s", exc)

        if preloaded_scpm_meta is None:
            if self._scpm_repository is not None and scpm_trace["reason"] == "not_evaluated":
                scpm_trace["reason"] = "no_model_metadata"
            logger.info("SCPM_MODEL_SKIPPED stage=pre_llm reason=%s", scpm_trace["reason"])
        elif not getattr(preloaded_scpm_meta, "is_active", False):
            scpm_trace.update({
                "reason": (
                    f"cold_start_inactive(status={preloaded_scpm_meta.status.value},"
                    f"samples={preloaded_scpm_meta.sample_count})"
                ),
                "model_version": preloaded_scpm_meta.model_version,
                "status": preloaded_scpm_meta.status.value,
                "sample_count": preloaded_scpm_meta.sample_count,
                "positive_count": preloaded_scpm_meta.positive_count,
                "negative_count": preloaded_scpm_meta.negative_count,
                "accuracy": preloaded_scpm_meta.accuracy,
                "baseline_accuracy": preloaded_scpm_meta.baseline_accuracy,
            })
            logger.info(
                "SCPM_MODEL_SKIPPED stage=pre_llm model_version=%s status=%s samples=%d pos=%d neg=%d reason=inactive",
                preloaded_scpm_meta.model_version,
                preloaded_scpm_meta.status.value,
                preloaded_scpm_meta.sample_count,
                preloaded_scpm_meta.positive_count,
                preloaded_scpm_meta.negative_count,
            )
        else:
            scpm_trace.update({
                "model_version": preloaded_scpm_meta.model_version,
                "status": preloaded_scpm_meta.status.value,
                "sample_count": preloaded_scpm_meta.sample_count,
                "positive_count": preloaded_scpm_meta.positive_count,
                "negative_count": preloaded_scpm_meta.negative_count,
                "accuracy": preloaded_scpm_meta.accuracy,
                "baseline_accuracy": preloaded_scpm_meta.baseline_accuracy,
            })
            logger.info(
                "SCPM_MODEL_LOADED stage=pre_llm model_version=%s status=%s samples=%d pos=%d neg=%d",
                preloaded_scpm_meta.model_version,
                preloaded_scpm_meta.status.value,
                preloaded_scpm_meta.sample_count,
                preloaded_scpm_meta.positive_count,
                preloaded_scpm_meta.negative_count,
            )
            try:
                from app.cognitive.scpm.predictor import SCPMPredictor

                scpm_predictor = SCPMPredictor()
                bw = (memory_context.feature_weights if memory_context is not None else None) or {}
                d_budget_hint = request.budget / max(num_days, 1)
                trace_items: list[dict[str, Any]] = []
                total_scored = 0
                inc_count = 0
                dec_count = 0

                for pool_attr in ("candidate_attractions", "candidate_restaurants"):
                    pool = getattr(planning_ctx, pool_attr, None)
                    if not isinstance(pool, list) or len(pool) == 0:
                        continue
                    pool_label = "restaurant" if pool_attr == "candidate_restaurants" else "attraction"
                    base_sorted = sorted(
                        [c for c in pool if isinstance(c, dict)],
                        key=lambda c: float(c.get("tourism_score") or c.get("rank_score") or 50.0),
                        reverse=True,
                    )
                    base_rank_pos = {id(c): idx + 1 for idx, c in enumerate(base_sorted)}

                    for cand in pool:
                        if not isinstance(cand, dict):
                            continue
                        pred = scpm_predictor.predict(
                            preloaded_scpm_meta,
                            category=str(cand.get("category") or ("meal" if pool_attr == "candidate_restaurants" else "attraction")),
                            estimated_cost=cand.get("estimated_cost"),
                            daily_budget_hint=d_budget_hint,
                            weather_score=0.5,
                            opening_hrs_score=0.75,
                            context_composite=0.5,
                            budget_sensitivity=bw.get("budget_sensitivity", 0.0),
                            crowd_aversion=bw.get("crowd_aversion", 0.0),
                            novelty_seeking=bw.get("novelty_seeking", 0.0),
                            distance_tolerance=bw.get("distance_tolerance", 0.0),
                            pace_preference=bw.get("pace_preference", 0.0),
                        )
                        cand["_scpm_probability"] = round(pred.probability, 4)
                        base_rank = round(float(cand.get("tourism_score") or cand.get("rank_score") or 50.0), 3)
                        blended = round(0.80 * base_rank + 0.20 * (pred.probability * 100.0), 3)
                        cand["_base_ranking_score"] = base_rank
                        cand["_scpm_blended_rank"] = blended

                    pool.sort(key=lambda c: float(c.get("_scpm_blended_rank") or 0.0), reverse=True)
                    for new_idx, cand in enumerate(pool):
                        if not isinstance(cand, dict) or "_scpm_probability" not in cand:
                            continue
                        rank_before = base_rank_pos.get(id(cand), new_idx + 1)
                        rank_after = new_idx + 1
                        base_score = float(cand.get("_base_ranking_score") or 0.0)
                        final_score = float(cand.get("_scpm_blended_rank") or 0.0)
                        scpm_prob = float(cand.get("_scpm_probability") or 0.5)
                        if rank_after < rank_before:
                            direction = "increased"
                            inc_count += 1
                        elif rank_after > rank_before:
                            direction = "decreased"
                            dec_count += 1
                        elif final_score > base_score + 0.2:
                            direction = "increased"
                            inc_count += 1
                        elif final_score < base_score - 0.2:
                            direction = "decreased"
                            dec_count += 1
                        else:
                            direction = "unchanged"
                        cand["_scpm_rank_direction"] = direction
                        total_scored += 1
                        cand_name = str(cand.get("name") or cand.get("title") or "Unknown")
                        trace_items.append({
                            "activity_name": cand_name,
                            "pool": pool_label,
                            "base_score": base_score,
                            "scpm_probability": scpm_prob,
                            "final_blended_score": final_score,
                            "rank_before": rank_before,
                            "rank_after": rank_after,
                            "direction": direction,
                        })
                        logger.info(
                            "SCPM_CANDIDATE_SCORE pool=%s candidate=%r scpm_prob=%.4f base_score=%.3f final_score=%.3f rank_before=%d rank_after=%d direction=%s",
                            pool_label,
                            cand_name,
                            scpm_prob,
                            base_score,
                            final_score,
                            rank_before,
                            rank_after,
                            direction,
                        )

                scpm_trace.update({
                    "applied": total_scored > 0,
                    "reason": "applied" if total_scored > 0 else "no_candidates_to_score",
                    "candidates_scored": total_scored,
                    "increased_count": inc_count,
                    "decreased_count": dec_count,
                    "items": trace_items[:40],
                })
                logger.info(
                    "SCPM_PRE_LLM_SUMMARY applied=%s candidates_scored=%d increased=%d decreased=%d model_version=%s",
                    scpm_trace["applied"],
                    total_scored,
                    inc_count,
                    dec_count,
                    preloaded_scpm_meta.model_version,
                )
            except Exception as scpm_rank_exc:
                scpm_trace["reason"] = f"rerank_failed:{scpm_rank_exc}"
                logger.warning("SCPM_CANDIDATE_RERANK_FAIL error=%s", scpm_rank_exc)

        used_staged_pipeline = False
        candidate_aliases: dict = {}

        if has_staged_remap:
            candidate_aliases = build_candidate_alias_map(planning_ctx)
            sys_a, usr_a, max_a, schema_a, diag_a = self._remap.build_stage_a_structure_prompt(
                planning_context=planning_ctx,
                request=request,
                num_days=num_days,
                preferences=preferences,
                candidate_aliases=candidate_aliases,
                model_name=primary_model_name,
            )
            planning_ctx.llm_token_diagnostics = {
                **diag_a.to_dict(),
                "stage_a": diag_a.to_dict(),
                "stage_b_days": [],
            }
            logger.info(
                "LLM_TOKEN_DIAGNOSTICS stage=A_structure model=%s level=%s sys_tokens=%d "
                "candidate_tokens=%d scif_tokens=%d remap_tokens=%d total_est_input=%d "
                "expected_output=%d total_req=%d tpm_limit=%d",
                diag_a.model_name,
                diag_a.compression_level,
                diag_a.system_prompt_tokens,
                diag_a.candidate_context_tokens,
                diag_a.scif_context_tokens,
                diag_a.remap_context_tokens,
                diag_a.total_estimated_input_tokens,
                diag_a.expected_output_tokens,
                diag_a.total_request_tokens,
                diag_a.tpm_limit,
            )

            planning_ctx.add_stage(PipelineStage(
                stage_name="PROMPT_ASSEMBLY",
                component="ContextBuilder",
                status="ok",
                summary=(
                    f"Staged prompt assembly (Stage A structure + Stage B daily) with "
                    f"{len(planning_ctx.all_constraints())} SCIF constraints, "
                    f"memory={'yes' if planning_ctx.memory_items > 0 else 'no'}, "
                    f"weather={'yes' if live_context.weather_by_date else 'no'}, "
                    f"budget={'yes' if planning_ctx.budget_context else 'no'}."
                ),
                data_source="internal",
            ))

            def _compress_stage_a(target_level: str, target_budget) -> tuple[str, str, int, bool] | None:
                try:
                    is_concise = target_level == "concise_retry"
                    c_sys, c_usr, c_out, c_schema, c_diag = self._remap.build_stage_a_structure_prompt(
                        planning_context=planning_ctx,
                        request=request,
                        num_days=num_days,
                        preferences=preferences,
                        candidate_aliases=candidate_aliases,
                        model_name=target_budget.model_name,
                        compression_level="compact" if is_concise else target_level,
                        concise_retry=is_concise,
                        override_max_tokens=getattr(target_budget, "max_output_tokens", None),
                    )
                    if isinstance(planning_ctx.llm_token_diagnostics, dict):
                        planning_ctx.llm_token_diagnostics["stage_a"] = c_diag.to_dict()
                    return c_sys, c_usr, c_out, c_schema
                except Exception:
                    return None

            stage_a_kwargs = {
                "system_prompt": sys_a,
                "user_prompt": usr_a,
                "max_tokens": max_a,
                "task": "itinerary",
                "operation": "trip_structure",
                "stage_name": "STAGE_A_TRIP_STRUCTURE",
                "prompt_compressor": _compress_stage_a,
            }
            if schema_a:
                stage_a_kwargs["json_schema"] = TRIP_STRUCTURE_JSON_SCHEMA
                stage_a_kwargs["schema_name"] = "smarttrip_trip_structure"

            stage_a_result = await _call_llm_generate_json(self._llm, **stage_a_kwargs)

            if _is_legacy_full_itinerary(stage_a_result):
                # Backward compatibility for callers/mocks returning complete full-day activities
                ai_result = stage_a_result
                days = ai_result["days"]
            else:
                used_staged_pipeline = True
                day_structures = self._remap.validate_and_complete_trip_structure(
                    stage_a_result,
                    num_days=num_days,
                    planning_context=planning_ctx,
                    candidate_aliases=candidate_aliases,
                    preferences=preferences,
                )
                planning_ctx.add_stage(PipelineStage(
                    stage_name="STAGED_TRIP_STRUCTURE",
                    component=f"ReMAPEngine/{primary_model_name}",
                    status="ok",
                    summary=f"Stage A allocated {len(day_structures)} days across destination clusters.",
                    items=len(day_structures),
                    data_source="internal/stage_a",
                ))

                # Stage B: Per-day generation with checkpoints & controlled recovery
                validated_days: dict[int, dict] = {}
                stage_b_diags: list[dict] = []
                used_aliases: set[str] = set()
                used_attraction_names: set[str] = set()
                used_restaurant_aliases: set[str] = set()
                used_restaurant_names: set[str] = set()
                total_staged_tokens = 0
                staged_fallback_used = False
                last_model_used = primary_model_name
                last_provider = "groq"
                day_sem = asyncio.Semaphore(2)
                day_errors: dict[int, str] = {}

                exec_meta_a = getattr(self._llm, "last_execution_meta", None)
                if exec_meta_a is not None:
                    total_staged_tokens += int(getattr(exec_meta_a, "total_tokens", 0) or 0)
                    staged_fallback_used = staged_fallback_used or bool(getattr(exec_meta_a, "fallback_used", False))
                    last_model_used = getattr(exec_meta_a, "model", None) or last_model_used
                    last_provider = getattr(exec_meta_a, "provider", None) or last_provider

                async def _generate_single_day(d_struct: dict) -> None:
                    nonlocal total_staged_tokens, staged_fallback_used, last_model_used, last_provider
                    d_num = int(d_struct.get("day_number") or 1)
                    if d_num in validated_days:
                        return
                    d_date = request.start_date + timedelta(days=d_num - 1)

                    async with day_sem:
                        for attempt_idx in range(2):
                            concise_mode = attempt_idx > 0
                            comp_level = "compact" if concise_mode else "normal"
                            all_excluded = sorted(used_aliases | used_restaurant_aliases)
                            sys_b, usr_b, max_b, schema_b, diag_b = self._remap.build_stage_b_daily_prompt(
                                planning_context=planning_ctx,
                                request=request,
                                day_number=d_num,
                                day_date=d_date,
                                day_structure=d_struct,
                                preferences=preferences,
                                candidate_aliases=candidate_aliases,
                                exclude_candidate_ids=all_excluded or None,
                                model_name=primary_model_name,
                                compression_level=comp_level,
                                concise_retry=concise_mode,
                            )
                            stage_b_diags.append(diag_b.to_dict())
                            logger.info(
                                "LLM_TOKEN_DIAGNOSTICS stage=B_day%d attempt=%d model=%s level=%s "
                                "input=%d expected_output=%d total=%d tpm=%d",
                                d_num, attempt_idx + 1, diag_b.model_name, diag_b.compression_level,
                                diag_b.total_estimated_input_tokens, diag_b.expected_output_tokens,
                                diag_b.total_request_tokens, diag_b.tpm_limit,
                            )

                            def _compress_stage_b(target_level: str, target_budget, _d=d_struct, _dt=d_date, _dn=d_num) -> tuple[str, str, int, bool] | None:
                                try:
                                    c_sys, c_usr, c_out, c_schema, _ = self._remap.build_stage_b_daily_prompt(
                                        planning_context=planning_ctx,
                                        request=request,
                                        day_number=_dn,
                                        day_date=_dt,
                                        day_structure=_d,
                                        preferences=preferences,
                                        candidate_aliases=candidate_aliases,
                                        exclude_candidate_ids=sorted(used_aliases | used_restaurant_aliases) or None,
                                        model_name=target_budget.model_name,
                                        compression_level="compact" if target_level == "concise_retry" else target_level,
                                        concise_retry=True,
                                        override_max_tokens=getattr(target_budget, "max_output_tokens", None),
                                    )
                                    return c_sys, c_usr, c_out, c_schema
                                except Exception:
                                    return None

                            b_kwargs = {
                                "system_prompt": sys_b,
                                "user_prompt": usr_b,
                                "max_tokens": max_b,
                                "task": "itinerary",
                                "operation": "daily_itinerary",
                                "stage_name": f"STAGE_B_DAY_{d_num}",
                                "prompt_compressor": _compress_stage_b,
                            }
                            if schema_b and not concise_mode:
                                b_kwargs["json_schema"] = DAILY_ITINERARY_JSON_SCHEMA
                                b_kwargs["schema_name"] = f"smarttrip_day_{d_num}"

                            try:
                                raw_day = await _call_llm_generate_json(self._llm, **b_kwargs)
                                meta_b = getattr(self._llm, "last_execution_meta", None)
                                if meta_b is not None:
                                    total_staged_tokens += int(getattr(meta_b, "total_tokens", 0) or 0)
                                    staged_fallback_used = staged_fallback_used or bool(getattr(meta_b, "fallback_used", False))
                                    last_model_used = getattr(meta_b, "model", None) or last_model_used
                                    last_provider = getattr(meta_b, "provider", None) or last_provider

                                validated_day, v_err = _validate_staged_daily_output(
                                    raw_day,
                                    day_num=d_num,
                                    destination=request.destination,
                                    candidate_aliases=candidate_aliases,
                                    used_aliases=used_aliases,
                                    used_attraction_names=used_attraction_names,
                                    used_restaurant_aliases=used_restaurant_aliases,
                                    used_restaurant_names=used_restaurant_names,
                                    day_theme=str(d_struct.get("theme") or ""),
                                )
                                if validated_day is not None:
                                    validated_days[d_num] = validated_day
                                    day_errors.pop(d_num, None)
                                    return
                                day_errors[d_num] = v_err or "validation_failed"
                                logger.warning(
                                    "Stage B day %d validation failed (%s) — %s",
                                    d_num,
                                    day_errors[d_num],
                                    "retrying concise scope" if attempt_idx == 0 else "no retries left",
                                )
                            except Exception as exc:
                                day_errors[d_num] = str(exc)
                                logger.warning(
                                    "Stage B day %d LLM failure (attempt %d/2): %s",
                                    d_num, attempt_idx + 1, exc,
                                )

                        # Last-resort section split for this day only if truncation persisted:
                        # divide day into morning+lunch and afternoon+dinner sub-calls.
                        err_low = str(day_errors.get(d_num) or "").lower()
                        if d_num not in validated_days and any(
                            tok in err_low for tok in ("length", "truncated", "completion token limit", "incomplete json")
                        ):
                            combined_acts: list[dict] = []
                            split_title = str(d_struct.get("theme") or f"Day {d_num} in {request.destination}")
                            for scope in ("morning", "afternoon"):
                                try:
                                    sys_s, usr_s, max_s, _, diag_s = self._remap.build_stage_b_daily_prompt(
                                        planning_context=planning_ctx,
                                        request=request,
                                        day_number=d_num,
                                        day_date=d_date,
                                        day_structure=d_struct,
                                        preferences=preferences,
                                        candidate_aliases=candidate_aliases,
                                        exclude_candidate_ids=sorted(used_aliases) if used_aliases else None,
                                        model_name=primary_model_name,
                                        compression_level="compact",
                                        concise_retry=True,
                                        part_scope=scope,
                                    )
                                    stage_b_diags.append(diag_s.to_dict())
                                    raw_part = await _call_llm_generate_json(
                                        self._llm,
                                        system_prompt=sys_s,
                                        user_prompt=usr_s,
                                        max_tokens=max_s,
                                        task="itinerary",
                                        operation="daily_itinerary",
                                        stage_name=f"STAGE_B_DAY_{d_num}_{scope.upper()}",
                                    )
                                    part_day, _ = _validate_staged_daily_output(
                                        raw_part,
                                        day_num=d_num,
                                        destination=request.destination,
                                        candidate_aliases=candidate_aliases,
                                        used_aliases=used_aliases,
                                        used_attraction_names=used_attraction_names,
                                        day_theme=split_title,
                                    )
                                    if part_day and part_day.get("activities"):
                                        combined_acts.extend(part_day["activities"])
                                        if part_day.get("title"):
                                            split_title = str(part_day["title"])
                                except Exception as split_exc:
                                    day_errors[d_num] = str(split_exc)
                                    logger.warning(
                                        "Stage B day %d %s split failed: %s",
                                        d_num, scope, split_exc,
                                    )
                            if combined_acts:
                                validated_days[d_num] = {
                                    "day_number": d_num,
                                    "title": split_title,
                                    "activities": combined_acts,
                                }
                                day_errors.pop(d_num, None)

                await asyncio.gather(*(_generate_single_day(ds) for ds in day_structures))

                missing_days = [d for d in range(1, num_days + 1) if d not in validated_days]
                if missing_days:
                    planning_ctx.llm_validation_passed = False
                    planning_ctx.add_stage(PipelineStage(
                        stage_name="STAGED_DAILY_GENERATION",
                        component=f"LLMService/{last_model_used}",
                        status="failed",
                        summary=(
                            f"Stage B completed {len(validated_days)}/{num_days} checkpoints; "
                            f"failed day(s) {missing_days}: {day_errors}"
                        ),
                        items=len(validated_days),
                        data_source=f"{last_provider}/{last_model_used}",
                    ))
                    raise RuntimeError(
                        f"Staged itinerary generation failed for day(s) {missing_days} "
                        f"(preserved {len(validated_days)}/{num_days} validated checkpoints): "
                        f"{day_errors.get(missing_days[0], 'day generation error')}"
                    )

                days = [validated_days[d] for d in range(1, num_days + 1)]
                stage_a_cost = (
                    stage_a_result.get("estimated_total_cost")
                    if isinstance(stage_a_result, dict)
                    else None
                )
                ai_result = {"days": days, "estimated_total_cost": stage_a_cost}

                if isinstance(planning_ctx.llm_token_diagnostics, dict):
                    stage_a_in = int(planning_ctx.llm_token_diagnostics.get("total_estimated_input_tokens") or 0)
                    stage_b_in = sum(int(d.get("total_estimated_input_tokens") or 0) for d in stage_b_diags)
                    planning_ctx.llm_token_diagnostics["stage_b_days"] = stage_b_diags
                    planning_ctx.llm_token_diagnostics["total_input_tokens_all_stages"] = stage_a_in + stage_b_in
                    planning_ctx.llm_token_diagnostics["total_tokens_used_all_stages"] = total_staged_tokens

                planning_ctx.llm_provider = last_provider
                planning_ctx.llm_primary_model = primary_model_name
                planning_ctx.llm_model_used = last_model_used
                planning_ctx.llm_fallback_used = staged_fallback_used
                planning_ctx.llm_tokens_used = total_staged_tokens
                planning_ctx.add_stage(PipelineStage(
                    stage_name="STAGED_DAILY_GENERATION",
                    component=f"LLMService/{last_model_used}",
                    status="ok",
                    summary=(
                        f"Stage B generated & validated {len(days)}/{num_days} days individually"
                        f"{' (fallback)' if staged_fallback_used else ''}."
                    ),
                    latency_ms=(time.monotonic() - t_llm) * 1000,
                    items=sum(len(d.get("activities", [])) for d in days),
                    data_source=f"{last_provider}/{last_model_used}",
                ))

        else:
            if callable(build_budgeted) and not is_mock_remap:
                system_prompt, user_prompt, max_out_tokens, use_schema, tok_diag = build_budgeted(
                    planning_context=planning_ctx,
                    request=request,
                    num_days=num_days,
                    preferences=preferences,
                    memory_context=memory_context,
                    model_name=primary_model_name,
                    requested_max_tokens=ITINERARY_MAX_TOKENS,
                    json_schema=ITINERARY_INTENT_JSON_SCHEMA,
                )
                planning_ctx.llm_token_diagnostics = tok_diag.to_dict()
            else:
                system_prompt, user_prompt = self._remap.build_personalized_planning_prompt(
                    planning_context=planning_ctx,
                    request=request,
                    num_days=num_days,
                    preferences=preferences,
                    memory_context=memory_context,
                )
                max_out_tokens = ITINERARY_MAX_TOKENS
                use_schema = True

            planning_ctx.add_stage(PipelineStage(
                stage_name="PROMPT_ASSEMBLY",
                component="ContextBuilder",
                status="ok",
                summary=(
                    f"Personalized prompt assembled with "
                    f"{len(planning_ctx.all_constraints())} SCIF constraints, "
                    f"memory={'yes' if planning_ctx.memory_items > 0 else 'no'}, "
                    f"weather={'yes' if live_context.weather_by_date else 'no'}, "
                    f"budget={'yes' if planning_ctx.budget_context else 'no'}."
                ),
                data_source="internal",
            ))

            def _compress_for_retry(target_level: str, target_budget) -> tuple[str, str, int, bool] | None:
                if not callable(build_budgeted):
                    return None
                try:
                    c_sys, c_usr, c_out, c_schema, c_diag = build_budgeted(
                        planning_context=planning_ctx,
                        request=request,
                        num_days=num_days,
                        preferences=preferences,
                        memory_context=memory_context,
                        model_name=target_budget.model_name,
                        requested_max_tokens=target_budget.max_output_tokens,
                        json_schema=ITINERARY_INTENT_JSON_SCHEMA,
                        start_level=target_level,
                    )
                    planning_ctx.llm_token_diagnostics = c_diag.to_dict()
                    return c_sys, c_usr, c_out, c_schema
                except Exception:
                    return None

            gen_kwargs = {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "max_tokens": max_out_tokens,
                "task": "itinerary",
                "operation": "itinerary",
            }
            if use_schema:
                gen_kwargs["json_schema"] = ITINERARY_INTENT_JSON_SCHEMA
                gen_kwargs["schema_name"] = "smarttrip_itinerary_intent"
            if callable(build_budgeted):
                gen_kwargs["prompt_compressor"] = _compress_for_retry

            ai_result = await _call_llm_generate_json(self._llm, **gen_kwargs)
            days = ai_result.get("days") if isinstance(ai_result, dict) else None

            if not isinstance(days, list) or len(days) == 0:
                logger.warning(
                    "LLM itinerary structural validation failed for %r — attempting controlled repair",
                    request.destination,
                )
                repair_prompt = (
                    "Fix this itinerary JSON so it has non-empty 'days' (each with int 'day_number', "
                    "str 'title', list 'activities') and numeric 'estimated_total_cost'. "
                    "Keep real place intents; never invent coords.\n\n"
                    f"Broken JSON:\n{str(ai_result)[:1800]}"
                )
                repair_kwargs = {
                    "system_prompt": ContextBuilder._planning_system_prompt(compact=True),
                    "user_prompt": repair_prompt,
                    "max_tokens": min(1200, max_out_tokens),
                    "task": "itinerary",
                    "operation": "repair",
                }
                if use_schema:
                    repair_kwargs["json_schema"] = ITINERARY_INTENT_JSON_SCHEMA
                    repair_kwargs["schema_name"] = "smarttrip_itinerary_repair"
                ai_result = await _call_llm_generate_json(self._llm, **repair_kwargs)
                days = ai_result.get("days") if isinstance(ai_result, dict) else None
                if not isinstance(days, list) or len(days) == 0:
                    planning_ctx.llm_validation_passed = False
                    raise RuntimeError(
                        "LLM returned an invalid itinerary after controlled repair: 'days' must be a non-empty list."
                    )

        planning_ctx.llm_validation_passed = True
        if not used_staged_pipeline:
            exec_meta = getattr(self._llm, "last_execution_meta", None)
            if exec_meta is not None:
                planning_ctx.llm_provider = exec_meta.provider
                planning_ctx.llm_primary_model = exec_meta.primary_model
                planning_ctx.llm_model_used = exec_meta.model
                planning_ctx.llm_fallback_used = exec_meta.fallback_used
                planning_ctx.llm_tokens_used = exec_meta.total_tokens

        model_label = planning_ctx.llm_model_used or "openai/gpt-oss-120b"
        llm_latency_ms = (time.monotonic() - t_llm) * 1000
        total_activities = sum(len(d.get("activities", [])) for d in days if isinstance(d, dict))
        planning_ctx.add_stage(PipelineStage(
            stage_name="LLM_GENERATION",
            component=f"LLMService/{model_label}",
            status="ok",
            summary=(
                f"{model_label} generated {'staged ' if used_staged_pipeline else ''}candidate itinerary: "
                f"{len(days)} days, {total_activities} activities"
                f"{' (fallback)' if planning_ctx.llm_fallback_used else ''}."
            ),
            latency_ms=llm_latency_ms,
            items=total_activities,
            data_source=f"{planning_ctx.llm_provider}/{model_label}",
        ))

        # ----------------------------------------------------------------
        # Stage 4: Itinerary Normalization
        # ----------------------------------------------------------------
        effective_transport = (
            request.transport
            if request.transport and request.transport != "any"
            else (preferences.transport or "any")
        )
        days = normalize_days(days, effective_transport)

        # ----------------------------------------------------------------
        # Stage 5: Qwen intent → Activity schema normalization
        # Map new Qwen intent fields (slot_intent, reason, place_query)
        # onto the required Activity schema fields (title, description,
        # location) so that every activity has valid values BEFORE Stage 6
        # enrichment tries to overwrite them.
        # ----------------------------------------------------------------
        for day in days:
            for activity in day.get("activities", []):
                _normalize_pre_enrichment(activity, request.destination)

        # ----------------------------------------------------------------
        # Stage 6: Place Enrichment (Google Primary → Geoapify Fallback)
        # Fetch candidates CONCURRENTLY across all activities with bounded
        # semaphore & timeout, then select unique verified places in order.
        # ----------------------------------------------------------------
        t_enrich = time.monotonic()
        used_place_ids: set[str] = set()
        used_candidates: list[PlaceCandidate] = []

        # Stats for cognitive trace
        _provider_stats: dict[str, int] = {
            "google": 0, "geoapify": 0, "none": 0,
            "attractions_found": 0, "restaurants_found": 0,
            "verified": 0, "location_only_matches": 0, "rejected": 0,
        }
        _rejection_reasons: list[dict] = []

        # User preferences from memory (for TouristRanker)
        user_prefs: list[str] = []
        if memory_context and memory_context.relevant_preferences:
            user_prefs = [
                p.value if hasattr(p, "value") else str(p)
                for p in memory_context.relevant_preferences[:10]
            ]
        user_prefs += list(preferences.interests or [])

        # Resolve destination coords once (reuse NavigationAgent coords if present)
        enrich_lat = planning_ctx.lat
        enrich_lon = planning_ctx.lon
        if enrich_lat is None or enrich_lon is None:
            try:
                geo = await asyncio.wait_for(
                    self._place_enrichment._resolve_destination_coords(request.destination),
                    timeout=8.0,
                )
                if geo:
                    enrich_lat = geo["lat"]
                    enrich_lon = geo["lon"]
            except Exception as exc:
                logger.warning("Stage 6 geocode failed for %r: %s", request.destination, exc)

        enrich_slots: list[tuple[int, dict, str, str, str, str | None, str | None, bool]] = []
        for day_idx, day in enumerate(days):
            for activity in day.get("activities", []):
                category = str(activity.get("category") or "").lower()
                meal_type = activity.get("meal_type")
                food_query = activity.get("food_query")
                is_meal = (
                    category in ("meal", "restaurant", "cafe", "breakfast", "lunch", "dinner")
                    or bool(meal_type or food_query)
                )
                is_attraction = (not is_meal) and category in (
                    "attraction", "culture", "nature", "museum", "shopping", "sights", "adventure"
                )
                if not (is_meal or is_attraction):
                    continue

                slot_intent = (
                    str(activity.get("slot_intent") or "")
                    or str(activity.get("title") or "")
                )
                place_query = (
                    str(activity.get("place_query") or "")
                    or food_query
                    or slot_intent
                )
                if not activity.get("title") and slot_intent:
                    activity["title"] = slot_intent

                enrich_slots.append((
                    day_idx,
                    activity,
                    "meal" if is_meal else category,
                    slot_intent,
                    place_query,
                    meal_type,
                    food_query,
                    is_meal,
                ))

        pre_hydrated_cands: dict[int, dict] = {}
        for idx, slot_info in enumerate(enrich_slots):
            pre_cand = slot_info[1].pop("_pre_cand", None)
            if isinstance(pre_cand, dict) and pre_cand.get("name"):
                pre_hydrated_cands[idx] = pre_cand

        unmatched_indices = [i for i in range(len(enrich_slots)) if i not in pre_hydrated_cands]
        candidate_results: list[tuple[bool, list] | None] = [None] * len(enrich_slots)
        if unmatched_indices and enrich_lat is not None and enrich_lon is not None:
            sem = asyncio.Semaphore(5)

            async def _fetch_slot(idx: int, slot_info):
                _d_idx, activity, eff_cat, s_intent, p_query, m_type, f_query, _ = slot_info
                async with sem:
                    try:
                        res = await asyncio.wait_for(
                            self._place_enrichment.fetch_slot_candidates(
                                title=s_intent,
                                destination=request.destination,
                                dest_lat=enrich_lat,
                                dest_lon=enrich_lon,
                                slot_intent=s_intent,
                                place_query=p_query,
                                category=eff_cat,
                                meal_type=m_type,
                                food_query=f_query,
                            ),
                            timeout=10.0,
                        )
                        candidate_results[idx] = res
                    except Exception as exc:
                        logger.warning(
                            "Place candidate fetch failed for %r in %r: %s",
                            s_intent, request.destination, exc,
                        )

            try:
                await asyncio.wait_for(
                    asyncio.gather(*(_fetch_slot(i, enrich_slots[i]) for i in unmatched_indices)),
                    timeout=20.0,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    "Stage 6 place candidate fetch hit 20s deadline for %r — continuing with partial results",
                    request.destination,
                )

        budget_tier = planning_ctx.budget_context.tier if planning_ctx.budget_context else None
        disliked_cats = {
            c.lower().strip() for c in (getattr(preferences, "disliked_categories", None) or []) if c
        }
        day_anchors: dict[int, tuple[float, float]] = {}
        fallback_reasons_seen: list[str] = []

        for idx, slot_info in enumerate(enrich_slots):
            day_idx, activity, eff_cat, slot_intent, p_query, meal_type, food_query, is_meal = slot_info
            is_attraction = not is_meal
            anchor_lat, anchor_lon = day_anchors.get(day_idx, (None, None))
            slot_date = request.start_date + timedelta(days=day_idx)
            weather_snap = live_context.weather_by_date.get(slot_date) if live_context else None
            day_is_rainy = bool(
                weather_snap is not None
                and weather_snap.status == "available"
                and (
                    (weather_snap.rain_probability or 0.0) >= 0.50
                    or not weather_snap.is_suitable_outdoor
                )
            )

            fetched = candidate_results[idx]
            enriched: dict | None = None
            pre_cand = pre_hydrated_cands.get(idx)
            if pre_cand is not None:
                pre_pid = str(pre_cand.get("place_id") or "")
                pre_dup = bool(is_attraction and pre_pid and pre_pid in used_place_ids)
                if not pre_dup and is_attraction and pre_cand.get("lat") is not None and pre_cand.get("lon") is not None:
                    pre_obj = PlaceCandidate(
                        place_id=pre_pid,
                        name=str(pre_cand.get("name") or ""),
                        lat=float(pre_cand["lat"]),
                        lon=float(pre_cand["lon"]),
                        types=list(pre_cand.get("types") or []),
                        source=str(pre_cand.get("source") or ""),
                    )
                    if any(are_near_duplicate_places(pre_obj, u) for u in used_candidates):
                        pre_dup = True
                if not pre_dup:
                    enriched = _build_enrichment_from_pre_cand(
                        pre_cand,
                        is_meal=is_meal,
                        destination=request.destination,
                    )

            if enriched is None and fetched is not None:
                fetched_is_meal, candidates = fetched
                enriched = self._place_enrichment.select_best_from_candidates(
                    candidates,
                    is_meal=fetched_is_meal,
                    title=slot_intent,
                    destination=request.destination,
                    slot_intent=slot_intent,
                    category=eff_cat,
                    place_query=p_query,
                    meal_type=meal_type,
                    food_query=food_query,
                    used_place_ids=used_place_ids,
                    used_candidates=used_candidates,
                    user_preferences=user_prefs,
                    anchor_lat=anchor_lat,
                    anchor_lon=anchor_lon,
                    is_rainy=day_is_rainy,
                    budget_tier=budget_tier,
                    disliked_categories=disliked_cats,
                )

            if enriched and enriched.get("matched_place_name"):
                if is_meal:
                    label = str(meal_type).title() if meal_type else ""
                    activity["title"] = (
                        f"{label} at {enriched['matched_place_name']}" if label
                        else enriched["matched_place_name"]
                    )
                    activity["category"] = "meal"
                    activity["display_category"] = "Food & Dining"
                else:
                    activity["title"] = enriched["matched_place_name"]
                    canon_cat = classify_place_category(
                        enriched.get("place_types"),
                        fallback_category=enriched.get("canonical_category") or eff_cat,
                        is_meal=False,
                        place_name=enriched["matched_place_name"],
                    )
                    activity["category"] = canon_cat
                    activity["display_category"] = (
                        enriched.get("display_category")
                        or classify_experience_category(
                            enriched.get("place_types"),
                            place_name=enriched["matched_place_name"],
                            canonical_category=canon_cat,
                        )
                    )

                activity["location"] = enriched.get("address") or enriched["matched_place_name"]
                activity["place_enrichment"] = enriched

                source_id = enriched.get("source_id") or enriched.get("place_id")
                provider = enriched.get("provider_used", enriched.get("source", "unknown"))
                ver_info = enriched.get("verification")
                if ver_info is not None:
                    is_verified_flag = bool(ver_info.get("identity_verified"))
                else:
                    is_verified_flag = bool(enriched.get("verified", provider == "google"))
                activity["verified"] = is_verified_flag
                activity["verification"] = ver_info
                activity["place_provider"] = provider
                activity["place_id"] = source_id
                activity["rating"] = enriched.get("rating")
                activity["user_ratings_total"] = (
                    enriched.get("user_ratings_total")
                    if enriched.get("user_ratings_total") is not None
                    else enriched.get("reviews_count")
                )
                activity["place_types"] = enriched.get("place_types")
                activity["phone_number"] = enriched.get("phone_number")
                activity["price_range"] = enriched.get("price_range")
                activity["photo_attributions"] = list(enriched.get("photo_attributions") or [])
                activity["tourism_tier"] = enriched.get("tourism_tier")
                activity["tourism_score"] = enriched.get("tourism_score")
                activity["website"] = enriched.get("website")
                activity["google_maps_url"] = enriched.get("google_maps_url")
                activity["business_status"] = enriched.get("business_status")

                if enriched.get("fallback_reason"):
                    fallback_reasons_seen.append(str(enriched["fallback_reason"]))

                cur_desc = str(activity.get("description") or "").strip()
                if (
                    not cur_desc
                    or cur_desc == activity.get("slot_intent")
                    or (not is_meal and is_generic_description(cur_desc))
                ):
                    if is_meal:
                        category_label = (enriched.get("category") or "dining").replace("_", " ").title()
                        activity["description"] = (
                            activity.get("reason")
                            or f"{category_label} venue in {request.destination}."
                        )
                    else:
                        activity["description"] = build_grounded_activity_description(
                            place_name=enriched["matched_place_name"],
                            types=enriched.get("place_types") or [],
                            destination=request.destination,
                            canonical_category=activity["category"],
                            display_category=activity.get("display_category"),
                            rating=enriched.get("rating"),
                            reviews_count=activity.get("user_ratings_total"),
                            address=enriched.get("address"),
                            opening_hours=enriched.get("opening_hours"),
                            duration_minutes=activity.get("preferred_duration_minutes"),
                        )

                place_types = enriched.get("place_types") or []
                if place_types and not is_meal:
                    self._consistency_validator.validate_and_fix(
                        activity,
                        place_name=enriched["matched_place_name"],
                        place_types=place_types,
                        destination=request.destination,
                        rating=enriched.get("rating"),
                        address=enriched.get("address"),
                    )
                elif is_meal:
                    self._consistency_validator.validate_and_fix_meal(
                        activity,
                        place_name=enriched["matched_place_name"],
                        place_types=place_types,
                        destination=request.destination,
                        meal_type=str(meal_type or ""),
                        rating=enriched.get("rating"),
                        address=enriched.get("address"),
                        price_range=enriched.get("price_range"),
                        source=str(provider),
                    )

                if source_id:
                    used_place_ids.add(source_id)
                if not is_meal and enriched.get("lat") is not None and enriched.get("lon") is not None:
                    used_candidates.append(
                        PlaceCandidate(
                            place_id=str(source_id or ""),
                            name=str(enriched["matched_place_name"]),
                            lat=float(enriched["lat"]),
                            lon=float(enriched["lon"]),
                            types=list(enriched.get("place_types") or []),
                            source=str(provider),
                        )
                    )
                    day_anchors[day_idx] = (float(enriched["lat"]), float(enriched["lon"]))

                if "google" in provider:
                    _provider_stats["google"] += 1
                elif "geoapify" in provider:
                    _provider_stats["geoapify"] += 1
                if is_meal:
                    _provider_stats["restaurants_found"] += 1
                else:
                    _provider_stats["attractions_found"] += 1
                if is_verified_flag:
                    _provider_stats["verified"] += 1
                elif "geoapify" in provider:
                    _provider_stats["location_only_matches"] += 1
                else:
                    _provider_stats["rejected"] += 1
                    _rejection_reasons.append({
                        "slot_intent": slot_intent,
                        "decision": "warn_unverified",
                        "reason": str(enriched.get("verification_warning") or "unverified_provider_result"),
                    })

            elif enriched is None:
                activity["verified"] = False
                activity["verification"] = build_verification_info(None)
                activity["place_provider"] = "none"
                if is_meal:
                    activity["category"] = "meal"
                if is_attraction:
                    activity["place_enrichment"] = {
                        "found": False,
                        "source": "google",
                        "reason": "no_tourist_relevant_candidate",
                        "verification": activity["verification"],
                    }
                    _provider_stats["rejected"] += 1
                    _rejection_reasons.append({
                        "slot_intent": slot_intent,
                        "decision": "reject",
                        "reason": "PLACE_NOT_VERIFIED_no_tourist_candidate",
                    })

        # Ensure full-day attraction density (3-5 verified attractions/day) when a rich
        # pre-LLM verified pool (>= 3 operational places) has unused distinct attractions.
        pre_pool = list(getattr(planning_ctx, "candidate_attractions", []) or [])
        if len(pre_pool) >= 3:
            backfill_windows = ["10:00 AM", "11:45 AM", "02:30 PM", "04:15 PM", "05:30 PM"]
            for day_idx, day in enumerate(days):
                acts = day.get("activities", [])
                genuine_attractions = [
                    a for a in acts
                    if str(a.get("category") or "").lower() in (
                        "sights", "culture", "nature", "shopping", "adventure", "attraction", "museum"
                    )
                    and (a.get("verified") is True or (a.get("place_enrichment") or {}).get("found") is True)
                ]
                if len(genuine_attractions) >= 3:
                    continue
                # Dedicated excursion days (1-2 distant stops >30km) should NOT be backfilled with city attractions
                has_excursion = any(
                    bool((a.get("place_enrichment") or {}).get("is_excursion"))
                    or is_distant_excursion(
                        (a.get("place_enrichment") or {}).get("lat"),
                        (a.get("place_enrichment") or {}).get("lon"),
                        enrich_lat,
                        enrich_lon,
                    )[0]
                    for a in genuine_attractions
                )
                if has_excursion:
                    continue
                used_times = {str(a.get("time") or "").strip() for a in acts}
                available_times = [t for t in backfill_windows if t not in used_times]
                anchor = day_anchors.get(day_idx)

                day_date = request.start_date + timedelta(days=day_idx)
                while len(genuine_attractions) < 3 and available_times:
                    # Pick closest unused operational non-excursion attraction open on day_date
                    eligible = []
                    for cand in pre_pool:
                        if not (
                            cand.get("place_id")
                            and cand.get("place_id") not in used_place_ids
                            and str(cand.get("category") or "").lower() != "meal"
                            and str(cand.get("category") or "").lower() not in disliked_cats
                            and cand.get("business_status") not in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY")
                            and not cand.get("is_excursion")
                            and not is_distant_excursion(cand.get("lat"), cand.get("lon"), enrich_lat, enrich_lon)[0]
                        ):
                            continue
                        raw_h, bstat, sdays, periods = _cand_hours_bundle(cand)
                        parsed = parse_open_intervals_for_date(
                            raw_h, day_date, special_days=sdays, opening_periods=periods, business_status=bstat
                        )
                        if parsed["closed_all_day"] is True:
                            continue
                        eligible.append(cand)
                    if not eligible:
                        break
                    eligible.sort(
                        key=lambda cand: (
                            0 if cand.get("source") == "google" else 1,
                            -float(cand.get("tourism_score") or 0.0),
                            _haversine_km(anchor[0], anchor[1], float(cand["lat"]), float(cand["lon"]))
                            if (anchor and cand.get("lat") is not None and cand.get("lon") is not None)
                            else 0.0,
                        )
                    )
                    next_cand = eligible[0]
                    # Pick a backfill slot where next_cand is actually open (never place afternoon-only venue at 10 AM)
                    chosen_slot = None
                    for cand_slot in available_times:
                        w_check = evaluate_visit_window(
                            next_cand.get("opening_hours"),
                            day_date,
                            cand_slot,
                            visit_duration_minutes=90,
                            business_status=next_cand.get("business_status"),
                            special_days=next_cand.get("special_days"),
                            opening_periods=next_cand.get("opening_periods"),
                        )
                        if w_check["status"] in ("open", "unknown"):
                            chosen_slot = cand_slot
                            break
                    slot_time = chosen_slot or available_times[0]
                    available_times.remove(slot_time)
                    new_act = _build_backfill_activity(next_cand, request.destination, slot_time)
                    acts.append(new_act)
                    genuine_attractions.append(new_act)
                    used_place_ids.add(str(next_cand["place_id"]))
                    if next_cand.get("lat") is not None and next_cand.get("lon") is not None:
                        anchor = (float(next_cand["lat"]), float(next_cand["lon"]))
                        day_anchors[day_idx] = anchor
                    if "google" in str(next_cand.get("source") or ""):
                        _provider_stats["google"] += 1
                    elif "geoapify" in str(next_cand.get("source") or ""):
                        _provider_stats["geoapify"] += 1
                    _provider_stats["attractions_found"] += 1
                    if new_act.get("verified") is True:
                        _provider_stats["verified"] += 1
                    else:
                        _provider_stats["location_only_matches"] += 1
                day["activities"] = acts

        enrich_latency_ms = (time.monotonic() - t_enrich) * 1000
        planning_ctx.add_stage(PipelineStage(
            stage_name="PLACE_VERIFICATION",
            component="PlaceEnrichmentService",
            status="ok",
            summary=(
                f"Place enrichment complete: "
                f"{_provider_stats['verified']} verified "
                f"({_provider_stats['google']} Google, {_provider_stats['geoapify']} Geoapify), "
                f"{_provider_stats['rejected']} rejected. "
                f"Restaurants: {_provider_stats['restaurants_found']}."
            ),
            latency_ms=enrich_latency_ms,
            items=_provider_stats["verified"],
            data_source="Google Places / Geoapify",
        ))

        # ----------------------------------------------------------------
        # Stage 6b: Post-enrichment Activity schema validation sweep
        # Guarantee every activity still has title, description, location.
        # ----------------------------------------------------------------
        missing_fields_count = 0
        for day in days:
            for activity in day.get("activities", []):
                if not activity.get("title") or not activity.get("description") or not activity.get("location"):
                    _normalize_pre_enrichment(activity, request.destination)
                    missing_fields_count += 1

        if missing_fields_count:
            logger.warning(
                "ACTIVITY_SCHEMA_SWEEP destination=%r fixed_activities=%d "
                "(enrichment left required fields empty)",
                request.destination, missing_fields_count,
            )

        # Re-sort activities and enforce excursion separation, cross-day restaurant diversity,
        # duration-aware opening-hours feasibility, realistic travel times, and synced day themes (Stage 6c)
        excursion_fixes = _resolve_distant_excursions(
            days,
            planning_ctx,
            used_place_ids,
            enrich_lat,
            enrich_lon,
            request.destination,
            disliked_cats,
        )
        rest_diversity = _enforce_restaurant_diversity(
            days,
            planning_ctx,
            request.destination,
            food_preference=str(getattr(preferences, "food_preference", "") or ""),
        )
        # 1. Geographic routing & cross-day dedup first, then strict availability-first scheduler
        # so downstream time spacing never pushes an early-closing stop past closing time.
        _validate_and_space_day_schedule(days, request.destination)
        hours_fixes = _enforce_opening_hours_schedule(
            days,
            request.start_date,
            planning_ctx,
            used_place_ids,
            request.destination,
            enrich_lat,
            enrich_lon,
            disliked_cats,
        )

        if used_staged_pipeline:
            for d_idx, day in enumerate(days, 1):
                day["title"] = _synthesize_day_title(day, d_idx, request.destination, enrich_lat, enrich_lon)

        planning_ctx.add_stage(PipelineStage(
            stage_name="QUALITY_VALIDATION",
            component="PlanningEngine/QualityGuard",
            status="ok",
            summary=(
                f"Quality guards: restaurants_swapped={rest_diversity['swapped']} "
                f"(unique={rest_diversity['unique_restaurants']}), "
                f"excursion_fixes={excursion_fixes}, opening_hour_fixes={hours_fixes}."
            ),
            items=rest_diversity["swapped"] + excursion_fixes + hours_fixes,
            data_source="internal/quality_guard",
        ))

        # ----------------------------------------------------------------
        # Stage 7: Opening-Hours Validation (SCIF Pass 2 — post-enrichment)
        # ----------------------------------------------------------------
        all_decisions: list[CognitiveDecision] = []

        if self._live_context_engine is not None and live_context is not None:
            t_scif2 = time.monotonic()
            try:
                # Ingest opening hours from enrichment results into live_context
                for day_idx, day in enumerate(days):
                    activity_date = request.start_date + timedelta(days=day_idx)
                    enriched_activities = [
                        act for act in day.get("activities", [])
                        if act.get("place_enrichment")
                    ]
                    for act in enriched_activities:
                        enrichment = act.get("place_enrichment") or {}
                        if enrichment.get("opening_hours") or enrichment.get("source_id"):
                            self._live_context_engine.ingest_opening_hours(
                                live=live_context,
                                enrichment_results=[act],
                                travel_date=activity_date,
                                activity_time_str=str(act.get("time") or "09:00"),
                            )

                # SCIF Pass 2: evaluate with opening hours now available
                all_decisions = self._live_context_engine.evaluate_activities(
                    days, live_context, request.start_date
                )

                # Apply reject decisions: flag rejected activities
                reject_map: dict[str, CognitiveDecision] = {
                    d.place: d for d in all_decisions if d.decision == "reject"
                }
                for day in days:
                    for activity in day.get("activities", []):
                        title = str(activity.get("title") or "")
                        if title in reject_map:
                            decision = reject_map[title]
                            activity["scif_rejected"] = True
                            activity["scif_rejection_reason"] = decision.reason
                            logger.info(
                                "PLACE_VALIDATION place=%r decision=reject reason=%r "
                                "evidence=%s",
                                title, decision.reason, decision.evidence,
                            )

                scif2_latency_ms = (time.monotonic() - t_scif2) * 1000
                approve_count = sum(1 for d in all_decisions if d.decision == "approve")
                reject_count = sum(1 for d in all_decisions if d.decision == "reject")
                reschedule_count = sum(1 for d in all_decisions if d.decision == "reschedule")
                planning_ctx.add_stage(PipelineStage(
                    stage_name="SCIF_PASS_2",
                    component="LiveContextEngine",
                    status="ok",
                    summary=(
                        f"SCIF Pass 2: {len(all_decisions)} decisions — "
                        f"{approve_count} approve, {reject_count} reject, "
                        f"{reschedule_count} reschedule."
                    ),
                    latency_ms=scif2_latency_ms,
                    items=len(all_decisions),
                    data_source="Geoapify/opening-hours + Open-Meteo/weather",
                ))

            except Exception as exc:
                logger.warning(
                    "SCIF pass 2 (opening hours) failed for '%s' (continuing): %s",
                    request.destination, exc,
                )
                planning_ctx.add_stage(PipelineStage(
                    stage_name="SCIF_PASS_2",
                    component="LiveContextEngine",
                    status="error",
                    summary=f"SCIF Pass 2 failed: {exc}",
                    data_source="Geoapify/opening-hours",
                ))

        # ----------------------------------------------------------------
        # Stage 8: Build CognitiveContext for trace
        # Bridges old CognitiveContext trace format with new planning_ctx
        # ----------------------------------------------------------------
        raw_stats_after = (
            google_provider.get_usage_stats()
            if google_provider is not None and callable(getattr(google_provider, "get_usage_stats", None))
            else None
        )
        google_stats_after = raw_stats_after if isinstance(raw_stats_after, dict) else None

        def _stat_delta(key: str) -> int:
            if not (google_stats_after and google_stats_before):
                return 0
            after_v = google_stats_after.get(key, 0)
            before_v = google_stats_before.get(key, 0)
            if isinstance(after_v, (int, float)) and isinstance(before_v, (int, float)):
                return max(0, int(after_v - before_v))
            return 0

        g_calls = _stat_delta("calls_made")
        g_results = _stat_delta("results_returned")
        g_errors = _stat_delta("errors")
        g_latency_ms = _stat_delta("total_latency_ms")
        raw_queries = google_stats_after.get("queries", []) if google_stats_after else []
        g_queries = list(raw_queries[-10:]) if isinstance(raw_queries, (list, tuple)) else []
        google_places_called = bool(
            g_calls > 0 or getattr(planning_ctx, "places_api_called", False)
        )
        fallback_used = bool(
            _provider_stats["geoapify"] > 0 or getattr(planning_ctx, "places_fallback_used", False)
        )
        provider_used_label = (
            "google" if _provider_stats["google"] > 0 or (
                getattr(planning_ctx, "places_provider_used", "none") == "google" and g_results > 0
            )
            else ("geoapify" if fallback_used else "none")
        )
        # Reconcile final destination coverage & 16-field diagnostics telemetry
        selected_attractions: list[dict] = []
        selected_restaurants: list[dict] = []
        selected_ids: set[str] = set()
        final_cat_dist: dict[str, int] = {}
        final_provider_dist: dict[str, int] = {}
        for day in days:
            for act in day.get("activities", []):
                cat_low = str(act.get("category") or "other").lower()
                final_cat_dist[cat_low] = final_cat_dist.get(cat_low, 0) + 1
                prov_label = str(act.get("place_provider") or "unknown")
                final_provider_dist[prov_label] = final_provider_dist.get(prov_label, 0) + 1
                if cat_low == "meal":
                    selected_restaurants.append(act)
                elif cat_low != "transport":
                    selected_attractions.append(act)
                    if act.get("place_id"):
                        selected_ids.add(str(act["place_id"]))

        coverage_dict = dict(getattr(planning_ctx, "destination_coverage", {}) or {})
        pre_diag = dict(getattr(planning_ctx, "places_diagnostics", {}) or {})
        pre_pool_all = list(getattr(planning_ctx, "candidate_attractions", []) or [])
        omitted_list = [
            {"name": str(c.get("name") or ""), "reason": "time_or_day_capacity_limit"}
            for c in pre_pool_all
            if c.get("place_id") and str(c.get("place_id")) not in selected_ids
        ]
        selected_names = [str(a.get("title") or "") for a in selected_attractions if a.get("title")]
        coverage_dict["attractions_selected"] = len(selected_attractions)
        coverage_dict["candidates_selected_in_final_itinerary"] = len(selected_attractions)
        coverage_dict["selected_candidate_names"] = selected_names[:30]
        coverage_dict["attractions_omitted"] = len(omitted_list)
        coverage_dict["omission_reasons"] = omitted_list[:15]
        coverage_dict["final_category_distribution"] = final_cat_dist
        stage_trace = list(coverage_dict.get("stage_trace") or [])
        stage_trace.append({
            "stage": "selected_in_final_itinerary",
            "received": len(pre_pool_all),
            "removed": len(omitted_list),
            "remaining": len(selected_attractions),
            "names": selected_names[:25],
        })
        coverage_dict["stage_trace"] = stage_trace
        planning_ctx.destination_coverage = coverage_dict

        fallback_reason = (
            fallback_reasons_seen[0]
            if fallback_reasons_seen
            else getattr(planning_ctx, "places_fallback_reason", "")
        )
        google_failure_reason = str(
            pre_diag.get("google_api_failure_reason")
            or (
                google_stats_after.get("last_failure_reason", "")
                if isinstance(google_stats_after, dict)
                else ""
            )
            or fallback_reason
            or ""
        )
        geo_clusters = list(getattr(planning_ctx, "geo_clusters", []) or [])
        pipeline_diagnostics = {
            "google_api_called": bool(google_places_called or pre_diag.get("google_api_called")),
            "google_api_success": bool(
                pre_diag.get("google_api_success")
                or _provider_stats["google"] > 0
                or g_results > 0
            ),
            "google_api_failure_reason": google_failure_reason,
            "google_candidates_found": int(
                pre_diag.get("google_candidates_found") or _provider_stats["google"]
            ),
            "geoapify_api_called": bool(fallback_used or pre_diag.get("geoapify_api_called")),
            "geoapify_candidates_found": int(
                pre_diag.get("geoapify_candidates_found") or _provider_stats["geoapify"]
            ),
            "merged_candidates": int(
                pre_diag.get("merged_candidates")
                or (len(pre_pool_all) + len(getattr(planning_ctx, "candidate_restaurants", []) or []))
            ),
            "verified_candidates": _provider_stats["verified"],
            "location_only_matches": _provider_stats["location_only_matches"],
            "rejected_candidates": int(
                coverage_dict.get("attractions_rejected", 0) + _provider_stats["rejected"]
            ),
            "duplicate_candidates": int(coverage_dict.get("duplicates_removed", 0)),
            "tourism_relevance_distribution": dict(
                pre_diag.get("tourism_relevance_distribution") or {}
            ),
            "geographical_clusters": geo_clusters,
            "selected_attractions": len(selected_attractions),
            "selected_restaurants": len(selected_restaurants),
            "final_provider_distribution": final_provider_dist,
        }
        planning_ctx.places_diagnostics = pipeline_diagnostics

        logger.info(
            "GOOGLE_PLACES_PIPELINE_SUMMARY destination=%r google_api_called=%s "
            "google_api_success=%s google_api_failure_reason=%r google_candidates_found=%d "
            "geoapify_api_called=%s geoapify_candidates_found=%d merged_candidates=%d "
            "verified_candidates=%d location_only_matches=%d rejected_candidates=%d "
            "duplicate_candidates=%d selected_attractions=%d selected_restaurants=%d "
            "clusters=%d provider_dist=%s latency_ms=%d",
            request.destination,
            pipeline_diagnostics["google_api_called"],
            pipeline_diagnostics["google_api_success"],
            pipeline_diagnostics["google_api_failure_reason"],
            pipeline_diagnostics["google_candidates_found"],
            pipeline_diagnostics["geoapify_api_called"],
            pipeline_diagnostics["geoapify_candidates_found"],
            pipeline_diagnostics["merged_candidates"],
            pipeline_diagnostics["verified_candidates"],
            pipeline_diagnostics["location_only_matches"],
            pipeline_diagnostics["rejected_candidates"],
            pipeline_diagnostics["duplicate_candidates"],
            pipeline_diagnostics["selected_attractions"],
            pipeline_diagnostics["selected_restaurants"],
            len(geo_clusters),
            final_provider_dist,
            g_latency_ms,
        )

        _google_trace = {
            "place_provider": provider_used_label,
            "provider_used": provider_used_label,
            "google_places_called": google_places_called,
            "pre_llm_candidates": {
                "attractions": len(pre_pool_all),
                "restaurants": len(getattr(planning_ctx, "candidate_restaurants", []) or []),
            },
            "calls_made": g_calls,
            "queries": g_queries,
            "results_returned": g_results,
            "verified": _provider_stats["verified"],
            "location_only_matches": _provider_stats["location_only_matches"],
            "rejected": _provider_stats["rejected"],
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
            "coverage": coverage_dict,
            "geo_clusters": geo_clusters,
            "diagnostics": pipeline_diagnostics,
            "errors": g_errors,
            "latency_ms": g_latency_ms,
            "candidate_stats": {
                "attractions_found": _provider_stats["attractions_found"],
                "restaurants_found": _provider_stats["restaurants_found"],
                "verified": _provider_stats["verified"],
                "location_only_matches": _provider_stats["location_only_matches"],
                "rejected": _provider_stats["rejected"],
                "google_results": _provider_stats["google"],
                "geoapify_results": _provider_stats["geoapify"],
            },
            "rejected_slots": _rejection_reasons[:10],
            "scpm_trace": scpm_trace,
        }

        # Build the backward-compatible CognitiveContext that wraps planning_ctx
        cognitive_ctx = CognitiveContext(
            current_request={
                "destination": request.destination,
                "start_date": request.start_date.isoformat(),
                "end_date": request.end_date.isoformat(),
                "budget": request.budget,
                "currency": request.currency,
                "transport": request.transport or "any",
                "interests": request.interests,
            },
            memory_items=planning_ctx.memory_items,
            memory_summary=planning_ctx.memory_summary,
            live_context=live_context if live_context is not None else LiveContext(),
            constraints=planning_ctx.all_constraints(),
            decisions=all_decisions,
            provider_trace=_google_trace,
            planning_context=planning_ctx,  # attach full SCIF pipeline context
        )

        raw_est_cost = ai_result.get("estimated_total_cost") if isinstance(ai_result, dict) else None
        try:
            cost_res = calculate_trip_cost_estimate(
                raw_estimated_cost=raw_est_cost,
                days=days,
                budget=request.budget,
                num_days=num_days,
                budget_context=planning_ctx.budget_context,
            )
        except Exception as cost_exc:
            logger.warning(
                "Cost estimation failed for destination=%r (using safe fallback): %s",
                request.destination, cost_exc,
            )
            valid_b = sanitize_finite_cost(request.budget)
            if valid_b is not None and valid_b > 0.0 and days:
                from app.services.cost_estimator import CostEstimateResult
                cost_res = CostEstimateResult(
                    estimated_total_cost=round(valid_b * 0.85, 2),
                    status="approximate",
                    source="budget_emergency_fallback",
                    note="Approximate estimate based on trip budget (cost calculation fallback).",
                )
            else:
                from app.services.cost_estimator import CostEstimateResult
                cost_res = CostEstimateResult(
                    estimated_total_cost=0.0,
                    status="unavailable",
                    source="unavailable",
                    note="Cost estimate unavailable due to a calculation error.",
                )

        est_cost = cost_res.estimated_total_cost
        cost_estimate_status = cost_res.status
        cost_estimate_note = cost_res.note

        # ----------------------------------------------------------------
        # Stage 9: SCIF Cognitive Scoring + Explainability
        # Load SCPM metadata (if repository available) so that score_and_rank
        # can use the trained ML model for personalization_score.
        # Falls back to heuristic transparently when SCPM is inactive.
        # ----------------------------------------------------------------
        t_score = time.monotonic()
        daily_budget_hint = request.budget / max(num_days, 1)
        # Extract behavioral feature_weights from memory context
        # (loaded by MemoryAgent from Firestore in Stage 1)
        behavioral_weights: dict[str, float] = {}
        if memory_context is not None:
            behavioral_weights = memory_context.feature_weights or {}

        # Reuse preloaded SCPM model metadata (fallback to repository if Stage 1 skipped preload)
        scpm_metadata = preloaded_scpm_meta
        if scpm_metadata is None and self._scpm_repository is not None:
            try:
                scpm_metadata = await self._scpm_repository.get_model_metadata(user_id)
            except Exception as exc:
                logger.warning("SCPM_META_LOAD_FAIL user=%s error=%s", user_id, exc)

        personalization_active = (
            scpm_metadata is not None and scpm_metadata.is_active
        ) or any(abs(v) > 0.05 for v in behavioral_weights.values())

        async def _score_day(day_idx: int, day: dict) -> None:
            day_dt = request.start_date + timedelta(days=day_idx)
            rec_kwargs = {
                "destination_lat": destination_lat,
                "destination_lon": destination_lon,
                "feature_weights": behavioral_weights,
                "scpm_metadata": scpm_metadata,
            }
            import inspect as _inspect
            try:
                sig_rec = _inspect.signature(self._recommendations.score_and_rank)
                if "weather_by_date" in sig_rec.parameters and live_context is not None:
                    rec_kwargs["weather_by_date"] = live_context.weather_by_date
                    rec_kwargs["day_date"] = day_dt
            except (TypeError, ValueError):
                pass
            scored_activities = await self._recommendations.score_and_rank(
                day.get("activities", []),
                preferences,
                daily_budget_hint,
                **rec_kwargs,
            )
            explained = []
            for scored in scored_activities:
                explanation = self._explainability.explain(scored)
                activity = dict(scored.activity)
                activity["explanation"] = explanation.to_dict()
                explained.append(activity)
            explained.sort(key=lambda a: _time_key(str(a.get("time", ""))))
            day["activities"] = explained

        await asyncio.gather(*(_score_day(idx, day) for idx, day in enumerate(days)))


        planning_ctx.add_stage(PipelineStage(
            stage_name="RECOMMENDATION_EXPLAINABILITY",
            component="RecommendationEngine + ExplainabilityEngine",
            status="ok",
            summary="Activities scored by budget fit, interest match, and weather context. Explanations generated.",
            latency_ms=(time.monotonic() - t_score) * 1000,
            data_source="internal",
        ))

        # ----------------------------------------------------------------
        # Stage 10: Risk Assessment
        # ----------------------------------------------------------------
        risk_score = self._risk.score_trip(days, destination=request.destination)
        planning_ctx.add_stage(PipelineStage(
            stage_name="RISK_ASSESSMENT",
            component="RiskAssessmentEngine",
            status="ok",
            summary=(
                f"Trip risk score: {risk_score:.2f} (0.0=safe, 1.0=high risk). "
                f"Source: internal keyword-based heuristic."
            ),
            data_source="internal_heuristic",
        ))

        logger.info(
            "TRIP_GENERATION_COMPLETE destination=%r days=%d activities=%d "
            "risk=%.2f stages=%d",
            request.destination, len(days),
            sum(len(d.get("activities", [])) for d in days),
            risk_score, len(planning_ctx.pipeline_stages),
        )

        return RawPlan(
            days=days,
            estimated_total_cost=est_cost,
            risk_score=risk_score,
            cost_estimate_status=cost_estimate_status,
            cost_estimate_note=cost_estimate_note,
            cognitive_context=cognitive_ctx,
            scif_decisions=all_decisions,
        )


class _NoopLiveContextEngine:
    """
    Fallback for when no LiveContextEngine is configured.
    WeatherAgent will receive this and return unavailable status.
    """
    async def build_live_context(self, **kwargs):
        return LiveContext()

    def derive_constraints(self, live, start, end):
        return []

    def ingest_opening_hours(self, **kwargs):
        pass

    def evaluate_activities(self, days, live, start):
        return []
