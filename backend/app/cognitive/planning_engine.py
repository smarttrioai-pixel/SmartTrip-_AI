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
from app.cognitive.live_context_engine import LiveContextEngine
from app.cognitive.memory_engine import MemoryEngine
from app.cognitive.destination_intelligence import (
    are_near_duplicate_places,
    build_verification_info,
)
from app.cognitive.place_consistency import (
    PlaceConsistencyValidator,
    classify_place_category,
    get_place_consistency_validator,
)
from app.integrations.place_provider import PlaceCandidate
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.remap_engine import ReMAPEngine
from app.cognitive.risk_assessment_engine import RiskAssessmentEngine
from app.cognitive.user_profile_engine import UserProfileEngine
from app.integrations.navigation_service import NavigationService
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import (
    ContextBuilder,
    ITINERARY_INTENT_JSON_SCHEMA,
    ITINERARY_MAX_TOKENS,
)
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
    desc_prefix = "a verified" if is_identity_verified else "a location-matched"

    return {
        "id": str(uuid.uuid4()),
        "time": time_str,
        "title": name,
        "slot_intent": f"Visit {name}",
        "place_query": f"{name} {destination}",
        "description": f"Explore {name}, {desc_prefix} {canon_cat} attraction in {destination}{rating_note}.",
        "location": addr,
        "category": canon_cat,
        "estimated_cost": 0.0,
        "preferred_duration_minutes": 90,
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
                travel_min = max(5, min(90, round((dist_km / 25.0) * 60) + 5))
                if act.get("travel_time_minutes") is None:
                    act["travel_time_minutes"] = travel_min
                if act.get("travel_mode") is None:
                    act["travel_mode"] = "walk" if dist_km <= 1.2 else "drive"
                if act.get("distance_km") is None:
                    act["distance_km"] = round(dist_km, 2)
                if dist_km > 40.0:
                    logger.warning(
                        "GEO_FEASIBILITY_WARNING destination=%r title=%r dist_km=%.1f",
                        destination, act.get("title"), dist_km,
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


@dataclass
class RawPlan:
    days: list[dict]
    estimated_total_cost: float
    risk_score: float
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
        # Stage 2: ReMAP Reasoning + Budgeted Context Compression → Groq prompt
        # ----------------------------------------------------------------
        primary_model_name = str(
            getattr(getattr(self._llm, "_provider", None), "model_name", None)
            or "openai/gpt-oss-120b"
        )
        build_budgeted = getattr(self._remap, "build_budgeted_planning_prompt", None)
        if callable(build_budgeted) and isinstance(
            getattr(self._remap, "__class__", object), type
        ) and not str(type(self._remap)).endswith("MagicMock'>"):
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
            logger.info(
                "LLM_TOKEN_DIAGNOSTICS model=%s level=%s sys_tokens=%d user_tokens=%d "
                "candidate_tokens=%d memory_tokens=%d weather_tokens=%d "
                "total_est_input=%d max_output=%d tpm_limit=%d safe_budget=%d",
                tok_diag.model_name,
                tok_diag.compression_level,
                tok_diag.system_prompt_tokens,
                tok_diag.user_prompt_tokens,
                tok_diag.candidate_context_tokens,
                tok_diag.memory_context_tokens,
                tok_diag.weather_context_tokens,
                tok_diag.total_estimated_input_tokens,
                tok_diag.max_output_tokens,
                tok_diag.tpm_limit,
                tok_diag.safe_total_budget,
            )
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

        # ----------------------------------------------------------------
        # Stage 3: LLM Service → Groq GPT-OSS 120B (Qwen 3.8 27B fallback)
        # ----------------------------------------------------------------
        t_llm = time.monotonic()
        gen_kwargs = {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "max_tokens": max_out_tokens,
            "task": "itinerary",
        }
        if use_schema:
            gen_kwargs["json_schema"] = ITINERARY_INTENT_JSON_SCHEMA
            gen_kwargs["schema_name"] = "smarttrip_itinerary_intent"
        if callable(build_budgeted):
            gen_kwargs["prompt_compressor"] = _compress_for_retry

        # Respect mock LLMService signatures that may not declare prompt_compressor
        import inspect as _inspect
        try:
            sig = _inspect.signature(self._llm.generate_json)
            if (
                "prompt_compressor" not in sig.parameters
                and not any(p.kind == _inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            ):
                gen_kwargs.pop("prompt_compressor", None)
        except (TypeError, ValueError):
            gen_kwargs.pop("prompt_compressor", None)

        ai_result = await self._llm.generate_json(**gen_kwargs)
        days = ai_result.get("days") if isinstance(ai_result, dict) else None

        # Controlled repair if structure is invalid (1 attempt max, compact repair prompt)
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
                "max_tokens": min(2048, max_out_tokens),
                "task": "itinerary",
            }
            if use_schema:
                repair_kwargs["json_schema"] = ITINERARY_INTENT_JSON_SCHEMA
                repair_kwargs["schema_name"] = "smarttrip_itinerary_repair"
            ai_result = await self._llm.generate_json(**repair_kwargs)
            days = ai_result.get("days") if isinstance(ai_result, dict) else None
            if not isinstance(days, list) or len(days) == 0:
                planning_ctx.llm_validation_passed = False
                raise RuntimeError(
                    "LLM returned an invalid itinerary after controlled repair: 'days' must be a non-empty list."
                )

        planning_ctx.llm_validation_passed = True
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
                f"{model_label} generated candidate itinerary: "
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

        candidate_results: list[tuple[bool, list] | None] = [None] * len(enrich_slots)
        if enrich_slots and enrich_lat is not None and enrich_lon is not None:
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
                    asyncio.gather(*(_fetch_slot(i, s) for i, s in enumerate(enrich_slots))),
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
            if fetched is not None:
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
                else:
                    activity["title"] = enriched["matched_place_name"]
                    canon_cat = enriched.get("canonical_category") or classify_place_category(
                        enriched.get("place_types"),
                        fallback_category=eff_cat,
                        is_meal=False,
                        place_name=enriched["matched_place_name"],
                    )
                    activity["category"] = canon_cat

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

                if not activity.get("description") or activity.get("description") == activity.get("slot_intent"):
                    category_label = (
                        enriched.get("category") or ""
                    ).replace("_", " ").title()
                    activity["description"] = (
                        activity.get("reason")
                        or f"{category_label} in {request.destination}.".strip()
                        or f"Visit {enriched['matched_place_name']} in {request.destination}."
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
                used_times = {str(a.get("time") or "").strip() for a in acts}
                available_times = [t for t in backfill_windows if t not in used_times]
                anchor = day_anchors.get(day_idx)

                while len(genuine_attractions) < 3 and available_times:
                    # Pick closest unused operational attraction from pre_pool (Google + high tier first)
                    eligible = [
                        cand for cand in pre_pool
                        if cand.get("place_id")
                        and cand.get("place_id") not in used_place_ids
                        and str(cand.get("category") or "").lower() != "meal"
                        and cand.get("business_status") not in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY")
                    ]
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

                    slot_time = available_times.pop(0)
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

        # Re-sort activities and validate geographical/temporal feasibility (Stage 6c)
        _validate_and_space_day_schedule(days, request.destination)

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
        coverage_dict["attractions_selected"] = len(selected_attractions)
        coverage_dict["attractions_omitted"] = len(omitted_list)
        coverage_dict["omission_reasons"] = omitted_list[:15]
        coverage_dict["final_category_distribution"] = final_cat_dist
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

        est_cost = ai_result.get("estimated_total_cost", request.budget)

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

        # Load SCPM model metadata for this user
        scpm_metadata = None
        if self._scpm_repository is not None:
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
