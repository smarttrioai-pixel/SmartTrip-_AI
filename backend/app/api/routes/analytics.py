"""
Analytics & Intelligence Router for SmartTrip AI.

Phase 3B: every number here is now computed from the current user's real
Firestore data (TripRepository, MemoryEngine). The previous version
returned a fully hardcoded response (fixed "8 trips", "94.2% recommendation
accuracy," etc.) for any authenticated user regardless of their actual
data — Phase 3A fixed who could call this; this pass fixes what it returns.

Some metrics genuinely can't be computed yet because the underlying data
isn't tracked anywhere in the system (per-category expense breakdown, real
walking distance, carbon footprint — no Expense Tracker or GPS-tracking
module exists yet). Those are explicitly reported as unavailable rather
than fabricated. "recommendation_accuracy" is omitted entirely: it
requires ground-truth user feedback and an evaluation harness that doesn't
exist yet — a missing metric is honest, a fabricated one is not.
"""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import time
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response

from app.api.deps import (
    CurrentUser,
    get_memory_engine,
    get_scpm_repository,
    get_trip_repository,
)
from app.cognitive.memory_engine import MemoryEngine
from app.integrations.geoapify_provider import get_geoapify_provider
from app.integrations.navigation_service import get_navigation_service
from app.integrations.weather_service import WeatherService
from app.repositories.scpm_repository import SCPMRepository
from app.repositories.trip_repository import TripRepository
from app.services.place_enrichment_service import get_place_enrichment_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/analytics", tags=["Analytics"])

_TRAVEL_TIP_TTL_SECONDS = 900.0
_travel_tip_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _extract_validated_preference_match(trips: list[Any], scpm_status: dict[str, Any]) -> tuple[float | None, str | None]:
    scores: list[float] = []
    for trip in trips:
        for day in getattr(trip, "days", None) or []:
            activities = day.get("activities", []) if isinstance(day, dict) else []
            for act in activities or []:
                if not isinstance(act, dict):
                    continue
                exp = act.get("explanation")
                if not isinstance(exp, dict):
                    continue
                raw = exp.get("interest_match")
                if isinstance(raw, (int, float)) and 0.0 <= float(raw) <= 1.0:
                    scores.append(float(raw))
    if scores:
        return round((sum(scores) / len(scores)) * 100.0, 1), "activity_explanations"

    scpm_acc = scpm_status.get("accuracy")
    if isinstance(scpm_acc, (int, float)) and 0.0 <= float(scpm_acc) <= 1.0:
        return round(float(scpm_acc) * 100.0, 1), "scpm_evaluation"
    return None, None


async def _build_dashboard(current_user, trip_repository: TripRepository, memory_engine: MemoryEngine, scpm_repository=None) -> dict[str, Any]:
    trips = await trip_repository.list_for_user(current_user.id)

    total_trips = len(trips)
    distinct_destinations = {t.destination for t in trips}
    total_days = sum(len(t.days) for t in trips)
    total_budget = sum(t.budget for t in trips)
    total_estimated_cost = sum(t.estimated_total_cost for t in trips)
    savings_rate_pct = (
        round(((total_budget - total_estimated_cost) / total_budget) * 100, 2) if total_budget > 0 else None
    )

    insights = await memory_engine.get_insights(current_user.id)

    # SCPM model status (if repository available)
    scpm_status: dict[str, Any] = {"available": False}
    if scpm_repository is not None:
        try:
            meta = await scpm_repository.get_model_metadata(current_user.id)
            total_records, pos_records, neg_records = await scpm_repository.count_training_records(current_user.id)
            scpm_status = {
                "available": True,
                "active": meta.is_active,
                "status": meta.status.value,
                "sample_count": total_records,
                "positive_count": pos_records,
                "negative_count": neg_records,
                "accuracy": round(meta.accuracy, 4) if meta.accuracy is not None else None,
                "baseline_accuracy": round(meta.baseline_accuracy, 4) if meta.baseline_accuracy is not None else None,
                "f1": round(meta.f1, 4) if meta.f1 is not None else None,
                "trained_at": meta.trained_at.isoformat() if meta.trained_at else None,
                "model_version": meta.model_version,
                "records_since_last_train": meta.records_since_last_train,
                "personalization_source": "SCPM (trained ML model)" if meta.is_active else "heuristic (cold-start)",
            }
        except Exception:
            scpm_status = {"available": True, "error": "Failed to load SCPM status"}

    preference_match_pct, preference_match_source = _extract_validated_preference_match(trips, scpm_status)
    active_inferred_count = len(insights.get("inferred_preferences", []))
    declared_interests = [p.source_text for p in insights.get("preferences", [])]
    if scpm_status.get("active") or active_inferred_count > 0:
        scif_status = "active"
    elif declared_interests or total_trips > 0:
        scif_status = "initializing"
    else:
        scif_status = "ready"

    category_distribution: dict[str, int] = {}
    destination_buckets: dict[str, dict[str, Any]] = {}
    monthly_buckets: dict[str, dict[str, Any]] = {}
    budget_vs_estimated: list[dict[str, Any]] = []

    for t in trips:
        dest_name = str(getattr(t, "destination", "") or "").strip()
        if dest_name:
            dest_key = dest_name.lower()
            entry = destination_buckets.setdefault(dest_key, {"destination": dest_name, "trips": 0, "days": 0})
            entry["trips"] += 1
            entry["days"] += len(getattr(t, "days", None) or [])

        start_str = str(getattr(t, "start_date", "") or "")
        month_key = start_str[:7] if len(start_str) >= 7 and start_str[4] == "-" else "Unknown"
        m_entry = monthly_buckets.setdefault(
            month_key,
            {"month": month_key, "trips": 0, "budget": 0.0, "estimated_cost": 0.0},
        )
        m_entry["trips"] += 1
        m_entry["budget"] = round(m_entry["budget"] + float(getattr(t, "budget", 0) or 0), 2)
        m_entry["estimated_cost"] = round(
            m_entry["estimated_cost"] + float(getattr(t, "estimated_total_cost", 0) or 0), 2
        )

        if len(budget_vs_estimated) < 10:
            budget_vs_estimated.append(
                {
                    "destination": dest_name or "Trip",
                    "budget": round(float(getattr(t, "budget", 0) or 0), 2),
                    "estimated_cost": round(float(getattr(t, "estimated_total_cost", 0) or 0), 2),
                    "currency": getattr(t, "currency", "USD"),
                }
            )

        for day in getattr(t, "days", None) or []:
            activities = day.get("activities", []) if isinstance(day, dict) else []
            for act in activities or []:
                if not isinstance(act, dict):
                    continue
                cat = str(act.get("display_category") or act.get("category") or "other").strip().lower()
                if cat:
                    category_distribution[cat] = category_distribution.get(cat, 0) + 1

    destination_distribution = sorted(
        destination_buckets.values(),
        key=lambda x: (-x["trips"], x["destination"]),
    )
    trips_over_time = sorted(
        [m for m in monthly_buckets.values() if m["month"] != "Unknown"],
        key=lambda x: x["month"],
    )

    return {
        "user_id": current_user.id,
        "travel_statistics": {
            "total_trips_planned": total_trips,
            "total_destinations": len(distinct_destinations),
            "total_days_planned": total_days,
            "preference_match_pct": preference_match_pct,
            "preference_match_source": preference_match_source,
            "distance_and_carbon_tracking": "not yet available — requires live trip GPS tracking (future phase)",
        },
        "budget_analysis": {
            "total_budget_allocated": round(total_budget, 2),
            "total_estimated_cost": round(total_estimated_cost, 2),
            "savings_rate_pct": savings_rate_pct,
            "note": "estimated_cost reflects AI-generated itinerary estimates, not tracked actual spending (Expense Tracker module not yet built)",
            "category_split": "derived_from_activities" if category_distribution else "not yet available — plan a trip to populate activity categories",
        },
        "category_distribution": category_distribution,
        "destination_distribution": destination_distribution,
        "trips_over_time": trips_over_time,
        "budget_vs_estimated": budget_vs_estimated,
        "declared_interests": declared_interests,
        "scif_status": scif_status,
        "memory_evolution": {
            "active_inferred_preferences": active_inferred_count,
            "behavioral_feature_weights": insights.get("feature_weights", {}),
        },
        "personalization_model": scpm_status,
        "recommendation_accuracy": None,
        "recommendation_accuracy_note": (
            "Not measurable yet — requires an evaluation harness with ground-truth user feedback."
        ),
    }


@router.get("/dashboard", summary="Fetch real travel statistics for the current user")
async def get_analytics_dashboard(
    current_user: CurrentUser,
    trip_repository: Annotated[TripRepository, Depends(get_trip_repository)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
    scpm_repo: Annotated[SCPMRepository, Depends(get_scpm_repository)],
) -> dict[str, Any]:
    return await _build_dashboard(current_user, trip_repository, memory_engine, scpm_repository=scpm_repo)


@router.get("/travel-tip", summary="Fetch contextual travel tip backed by Places and Weather services")
async def get_contextual_travel_tip(
    current_user: CurrentUser,
    trip_repository: Annotated[TripRepository, Depends(get_trip_repository)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
) -> dict[str, Any]:
    """
    Build a contextual travel tip grounded in the authenticated user's upcoming/recent
    trips or SCIF preferences, enriched via Google Places (with Geoapify/Wikipedia fallback)
    and cached Open-Meteo weather. Never fabricates data when unavailable.
    """
    trips = await trip_repository.list_for_user(current_user.id, limit=10)
    insights = await memory_engine.get_insights(current_user.id)

    today_iso = date.today().isoformat()
    upcoming = [t for t in trips if getattr(t, "end_date", "") >= today_iso]
    upcoming.sort(key=lambda t: getattr(t, "start_date", "9999-12-31"))

    target_destination: str | None = None
    context_source = "none"
    context_label = ""
    query_hint = ""

    if upcoming:
        target_destination = upcoming[0].destination
        context_source = "upcoming_trip"
        context_label = f"Based on your upcoming {target_destination} trip"
        query_hint = f"top landmark {target_destination}"
    elif trips:
        target_destination = trips[0].destination
        context_source = "recent_trip"
        context_label = f"Inspired by your {target_destination} itinerary"
        query_hint = f"popular attraction {target_destination}"
    elif insights.get("preferences"):
        top_pref = insights["preferences"][0].source_text
        target_destination = top_pref
        context_source = "scif_preference"
        context_label = f"Matched to your interest in {top_pref}"
        query_hint = f"{top_pref} tourist attraction"

    if not target_destination:
        return {
            "available": False,
            "context_source": "none",
            "context_label": "Waiting for your first trip or interest",
            "destination": None,
            "place_name": None,
            "description": "Plan a trip or save travel interests in Cognitive Memory to unlock personalized attraction and weather insights.",
            "image_url": None,
            "category": None,
            "rating": None,
            "opening_hours": None,
            "address": None,
            "weather": None,
            "provider": None,
        }

    cache_key = f"{target_destination.strip().lower()}::{today_iso}"
    cached = _travel_tip_cache.get(cache_key)
    now = time.monotonic()
    if cached and (now - cached[0]) < _TRAVEL_TIP_TTL_SECONDS:
        payload = dict(cached[1])
        payload["context_source"] = context_source
        payload["context_label"] = context_label
        return payload

    place_data: dict[str, Any] | None = None
    weather_data: dict[str, Any] | None = None

    try:
        enrichment_service = get_place_enrichment_service(
            get_navigation_service(),
            get_geoapify_provider(),
        )
        place_data = await asyncio.wait_for(
            enrichment_service.enrich_place(
                query_hint,
                target_destination,
                target_destination,
                category="sights",
            ),
            timeout=3.5,
        )
    except Exception as exc:
        logger.debug("travel_tip_place_enrichment_unavailable reason=%s", type(exc).__name__)
        place_data = None

    if place_data and place_data.get("lat") is not None and place_data.get("lon") is not None:
        try:
            weather_service = WeatherService()
            forecast = await asyncio.wait_for(
                weather_service.get_forecast(float(place_data["lat"]), float(place_data["lon"])),
                timeout=2.5,
            )
            if isinstance(forecast, dict) and forecast.get("status") != "unavailable":
                weather_data = {
                    "condition": forecast.get("condition"),
                    "temperature_c": forecast.get("temperature"),
                    "windspeed_kmh": forecast.get("windspeed"),
                }
        except Exception as exc:
            logger.debug("travel_tip_weather_unavailable reason=%s", type(exc).__name__)

    if not place_data:
        return {
            "available": False,
            "context_source": context_source,
            "context_label": context_label,
            "destination": target_destination,
            "place_name": target_destination,
            "description": f"Live place details for {target_destination} are currently unavailable. Open Explore Mode to inspect landmarks directly.",
            "image_url": None,
            "category": None,
            "rating": None,
            "opening_hours": None,
            "address": None,
            "weather": weather_data,
            "provider": None,
        }

    result: dict[str, Any] = {
        "available": True,
        "context_source": context_source,
        "context_label": context_label,
        "destination": target_destination,
        "place_name": place_data.get("matched_place_name") or target_destination,
        "description": place_data.get("wikipedia_summary") or place_data.get("address") or f"Verified highlight in {target_destination}.",
        "image_url": place_data.get("image_url"),
        "category": place_data.get("category"),
        "rating": place_data.get("rating"),
        "opening_hours": place_data.get("opening_hours"),
        "address": place_data.get("address"),
        "weather": weather_data,
        "provider": place_data.get("source"),
    }
    _travel_tip_cache[cache_key] = (now, result)
    return result


@router.get("/export-csv", summary="Export real travel statistics as CSV")
async def export_analytics_csv(
    current_user: CurrentUser,
    trip_repository: Annotated[TripRepository, Depends(get_trip_repository)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
    scpm_repo: Annotated[SCPMRepository, Depends(get_scpm_repository)],
) -> Response:
    dashboard = await _build_dashboard(current_user, trip_repository, memory_engine, scpm_repository=scpm_repo)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Category", "Metric", "Value"])
    writer.writerow(["Travel", "Total Trips Planned", dashboard["travel_statistics"]["total_trips_planned"]])
    writer.writerow(["Travel", "Total Destinations", dashboard["travel_statistics"]["total_destinations"]])
    writer.writerow(["Travel", "Total Days Planned", dashboard["travel_statistics"]["total_days_planned"]])
    writer.writerow(["Budget", "Total Allocated", dashboard["budget_analysis"]["total_budget_allocated"]])
    writer.writerow(["Budget", "Total Estimated Cost", dashboard["budget_analysis"]["total_estimated_cost"]])
    writer.writerow(["Memory", "Active Inferred Preferences", dashboard["memory_evolution"]["active_inferred_preferences"]])

    return Response(
        content=buffer.getvalue().encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=SmartTrip_Analytics_{current_user.id}.csv"},
    )
