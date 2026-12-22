"""
Business logic for the AI Trip Planner.

Phase 4: generation now goes through PlanningEngine (which internally
orchestrates the 7 Cognitive Engines) instead of calling Gemini directly.
Trip save now goes through AdaptiveLearningEngine instead of calling
MemoryEngine directly. This service's job is now purely persistence +
DTO shaping - all planning/scoring/explaining logic lives in app/cognitive/.
"""
from __future__ import annotations

import asyncio
import logging

from pydantic import ValidationError

from app.cognitive.adaptive_learning_engine import AdaptiveLearningEngine
from app.cognitive.planning_engine import PlanningEngine
from app.core.config import get_settings
from app.repositories.trip_repository import TripRepository
from app.schemas.trip import GenerateItineraryRequest, TripResponse
from app.services.cost_estimator import calculate_trip_cost_estimate, sanitize_finite_cost

logger = logging.getLogger(__name__)


class TripPlannerService:
    def __init__(
        self,
        trip_repository: TripRepository,
        planning_engine: PlanningEngine,
        adaptive_learning_engine: AdaptiveLearningEngine,
    ) -> None:
        self._trips = trip_repository
        self._planning = planning_engine
        self._adaptive_learning = adaptive_learning_engine

    async def generate_itinerary(self, user_id: str, request: GenerateItineraryRequest) -> TripResponse:
        num_days = (request.end_date - request.start_date).days + 1
        try:
            timeout_s = float(getattr(get_settings(), "TRIP_GENERATION_TIMEOUT_SECONDS", 110.0))
        except Exception:
            timeout_s = 110.0

        logger.info(
            "TRIP_GENERATE_START user_id=%s destination=%r days=%d budget=%.0f timeout=%.0fs",
            user_id, request.destination, num_days, request.budget, timeout_s,
        )

        try:
            plan = await asyncio.wait_for(
                self._planning.generate_plan(user_id, request),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError as exc:
            logger.error(
                "TRIP_GENERATE_TIMEOUT user_id=%s destination=%r timeout=%.0fs",
                user_id, request.destination, timeout_s,
            )
            raise RuntimeError(
                f"Itinerary generation exceeded the server deadline ({int(timeout_s)}s). Please try again."
            ) from exc

        # Strictly reject incomplete / partial multi-day plans — NEVER save partial trips to Firestore
        if not plan.days or len(plan.days) < num_days or any(
            not isinstance(d, dict) or not d.get("activities") for d in plan.days
        ):
            logger.error(
                "TRIP_GENERATE_INCOMPLETE_ABORT destination=%r expected_days=%d actual_days=%d (not saving to Firestore)",
                request.destination, num_days, len(plan.days or []),
            )
            raise RuntimeError(
                f"Generated itinerary was incomplete for '{request.destination}' "
                f"({len(plan.days or [])}/{num_days} days). No partial trip saved."
            )

        logger.info(
            "TRIP_GENERATE_PLAN_OK destination=%r days=%d activities_total=%d",
            request.destination,
            len(plan.days),
            sum(len(d.get("activities", [])) for d in plan.days),
        )

        # Guarantee finite non-negative estimated_total_cost BEFORE Pydantic validation or Firestore persistence
        raw_plan_cost = getattr(plan, "estimated_total_cost", None)
        plan_status = getattr(plan, "cost_estimate_status", None)
        plan_note = getattr(plan, "cost_estimate_note", None)
        valid_plan_cost = sanitize_finite_cost(raw_plan_cost)
        if valid_plan_cost is not None and valid_plan_cost > 0.0:
            safe_cost = valid_plan_cost
            safe_status = plan_status if plan_status in ("estimated", "approximate", "unavailable") else "estimated"
            safe_note = plan_note if isinstance(plan_note, str) else None
        else:
            cost_res = calculate_trip_cost_estimate(
                raw_estimated_cost=raw_plan_cost,
                days=plan.days,
                budget=request.budget,
                num_days=num_days,
            )
            safe_cost = cost_res.estimated_total_cost
            safe_status = cost_res.status
            safe_note = cost_res.note

        # Build non-sensitive cognitive trace for response
        cognitive_trace: dict | None = None
        if getattr(plan, "cognitive_context", None) is not None:
            cognitive_trace = plan.cognitive_context.to_trace_dict()

        # Pre-validate response DTO BEFORE saving to Firestore so corrupt payloads never persist
        try:
            TripResponse(
                id="pre_persist_validation",
                destination=request.destination,
                start_date=request.start_date.isoformat(),
                end_date=request.end_date.isoformat(),
                budget=request.budget,
                currency=request.currency,
                travel_style=request.travel_style,
                days=plan.days,
                estimated_total_cost=safe_cost,
                cost_estimate_status=safe_status,
                cost_estimate_note=safe_note,
                is_saved=False,
                cognitive_trace=cognitive_trace,
            )
        except ValidationError as exc:
            logger.error(
                "TRIP_RESPONSE_VALIDATION_FAILED destination=%r errors=%d detail=%s",
                request.destination, exc.error_count(), exc.json(indent=2),
            )
            for day_idx, day in enumerate(plan.days):
                for act_idx, act in enumerate(day.get("activities", [])):
                    missing = [
                        f for f in ("title", "description", "location")
                        if not act.get(f)
                    ]
                    if missing:
                        logger.error(
                            "MISSING_FIELDS day=%d activity=%d missing=%s keys_present=%s",
                            day_idx, act_idx, missing, list(act.keys()),
                        )
            raise RuntimeError(
                f"Itinerary response failed schema validation for "
                f"'{request.destination}': {exc.error_count()} errors. "
                f"Check server logs for detail."
            ) from exc

        trip = await self._trips.create(
            {
                "user_id": user_id,
                "destination": request.destination,
                "start_date": request.start_date.isoformat(),
                "end_date": request.end_date.isoformat(),
                "budget": request.budget,
                "currency": request.currency,
                "travel_style": request.travel_style,
                "days": plan.days,
                "estimated_total_cost": safe_cost,
                "cost_estimate_status": safe_status,
                "cost_estimate_note": safe_note,
            }
        )

        trip_cost = sanitize_finite_cost(getattr(trip, "estimated_total_cost", None))
        if trip_cost is None:
            trip_cost = safe_cost

        try:
            return TripResponse(
                id=trip.id,
                destination=trip.destination,
                start_date=trip.start_date,
                end_date=trip.end_date,
                budget=trip.budget,
                currency=trip.currency,
                travel_style=trip.travel_style,
                days=trip.days,
                estimated_total_cost=trip_cost,
                cost_estimate_status=getattr(trip, "cost_estimate_status", safe_status) or safe_status,
                cost_estimate_note=getattr(trip, "cost_estimate_note", safe_note),
                is_saved=trip.is_saved,
                cognitive_trace=cognitive_trace,
            )
        except ValidationError as exc:
            logger.error(
                "TRIP_RESPONSE_VALIDATION_FAILED destination=%r errors=%d detail=%s",
                request.destination, exc.error_count(), exc.json(indent=2),
            )
            raise RuntimeError(
                f"Itinerary response failed schema validation for "
                f"'{request.destination}': {exc.error_count()} errors. "
                f"Check server logs for detail."
            ) from exc



    async def list_trips(
        self,
        user_id: str,
        *,
        saved_only: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[TripResponse]:
        trips = await self._trips.list_for_user(
            user_id,
            saved_only=saved_only,
            limit=limit,
            offset=offset,
        )
        responses: list[TripResponse] = []
        for t in trips:
            cost_res = calculate_trip_cost_estimate(
                raw_estimated_cost=getattr(t, "estimated_total_cost", None),
                days=getattr(t, "days", None),
                budget=getattr(t, "budget", None),
            )
            raw_status = getattr(t, "cost_estimate_status", None)
            responses.append(
                TripResponse(
                    id=t.id,
                    destination=t.destination,
                    start_date=t.start_date,
                    end_date=t.end_date,
                    budget=t.budget,
                    currency=t.currency,
                    travel_style=t.travel_style,
                    days=t.days,
                    estimated_total_cost=cost_res.estimated_total_cost,
                    cost_estimate_status=raw_status if raw_status in ("estimated", "approximate", "unavailable") else cost_res.status,
                    cost_estimate_note=getattr(t, "cost_estimate_note", None) or cost_res.note,
                    is_saved=t.is_saved,
                )
            )
        return responses

    async def set_saved(self, user_id: str, trip_id: str, is_saved: bool) -> None:
        await self._trips.set_saved(trip_id, is_saved)

        if not is_saved:
            return

        trip = await self._trips.get_by_id(trip_id)
        if trip is None:
            return

        await self._adaptive_learning.on_trip_saved(user_id, trip)

    async def delete_trip(self, trip_id: str) -> None:
        await self._trips.delete(trip_id)
