"""
Regression tests for `estimated_total_cost` calculation, sanitization,
Pydantic schema strictness, Firestore persistence protection, and staged
itinerary generation integration (TRIP_RESPONSE_VALIDATION_FAILED fix).
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.cognitive.live_context import BudgetContext
from app.models.trip import Trip
from app.schemas.trip import GenerateItineraryRequest, TripResponse
from app.services.cost_estimator import (
    calculate_trip_cost_estimate,
    sanitize_finite_cost,
)
from app.services.llm_service import LLMService
from app.services.trip_service import TripPlannerService
from tests.test_staged_itinerary_generation import (
    _build_staged_engine,
    _make_mock_provider,
    _vizag_candidate_pool,
)


def _sample_days(*, act_cost: float = 0.0, meal_cost: float = 0.0) -> list[dict]:
    return [
        {
            "day_number": 1,
            "title": "Day 1 Coastal",
            "activities": [
                {
                    "id": "a1",
                    "time": "08:30 AM",
                    "title": "Sairam Parlour",
                    "description": "Breakfast spot.",
                    "location": "Dwaraka Nagar, Visakhapatnam",
                    "category": "meal",
                    "estimated_cost": meal_cost,
                },
                {
                    "id": "a2",
                    "time": "10:00 AM",
                    "title": "Kailasagiri",
                    "description": "Hilltop park.",
                    "location": "Kailasagiri Hilltop, Visakhapatnam",
                    "category": "nature",
                    "estimated_cost": act_cost,
                },
                {
                    "id": "a3",
                    "time": "01:00 PM",
                    "title": "Dharani Restaurant",
                    "description": "Lunch restaurant.",
                    "location": "Jagadamba Rd, Visakhapatnam",
                    "category": "meal",
                    "estimated_cost": meal_cost,
                },
            ],
        }
    ]


def test_normal_numeric_cost_preserved():
    res = calculate_trip_cost_estimate(
        raw_estimated_cost=12500.5,
        days=_sample_days(),
        budget=15000.0,
        num_days=2,
    )
    assert res.estimated_total_cost == 12500.5
    assert res.status == "estimated"
    assert res.source == "llm_estimate"


def test_missing_cost_none_uses_budget_fallback_and_marks_approximate():
    res = calculate_trip_cost_estimate(
        raw_estimated_cost=None,
        days=_sample_days(act_cost=0.0, meal_cost=0.0),
        budget=20000.0,
        num_days=2,
    )
    assert res.estimated_total_cost == 17000.0  # 20000 * 0.85
    assert math.isfinite(res.estimated_total_cost)
    assert res.status == "approximate"
    assert "unavailable" in (res.note or "").lower()


def test_missing_individual_activity_and_restaurant_prices_handled_safely():
    # Case A: activities priced, restaurant prices missing
    days_partial = _sample_days(act_cost=500.0, meal_cost=0.0)
    res_partial = calculate_trip_cost_estimate(
        raw_estimated_cost=None,
        days=days_partial,
        budget=10000.0,
        num_days=1,
    )
    assert res_partial.estimated_total_cost > 0.0
    assert math.isfinite(res_partial.estimated_total_cost)
    assert res_partial.status == "approximate"

    # Case B: all activities & restaurants have None / missing prices
    days_none = [
        {
            "day_number": 1,
            "title": "No Prices",
            "activities": [
                {"id": "1", "title": "RK Beach", "description": "Beach.", "location": "Vizag", "category": "nature"},
                {"id": "2", "title": "Lunch Spot", "description": "Meal.", "location": "Vizag", "category": "meal", "estimated_cost": None},
            ],
        }
    ]
    res_none = calculate_trip_cost_estimate(
        raw_estimated_cost=None,
        days=days_none,
        budget=8000.0,
        num_days=1,
        budget_context=BudgetContext(8000.0, "INR", 1, 8000.0, 2000.0, 2800.0, 1600.0, 1600.0, "mid_range"),
    )
    assert res_none.estimated_total_cost == 6800.0
    assert res_none.status == "approximate"
    assert res_none.source == "scif_budget_context"


def test_empty_itinerary_marks_cost_unavailable_never_accurate_zero():
    res_empty_days = calculate_trip_cost_estimate(
        raw_estimated_cost=12000.0,
        days=[],
        budget=12000.0,
        num_days=1,
    )
    assert res_empty_days.estimated_total_cost == 0.0
    assert res_empty_days.status == "unavailable"

    res_empty_acts = calculate_trip_cost_estimate(
        raw_estimated_cost=None,
        days=[{"day_number": 1, "title": "Empty", "activities": []}],
        budget=12000.0,
    )
    assert res_empty_acts.estimated_total_cost == 0.0
    assert res_empty_acts.status == "unavailable"


def test_invalid_and_non_finite_cost_values_sanitized_and_pydantic_stays_strict():
    assert sanitize_finite_cost(None) is None
    assert sanitize_finite_cost(True) is None
    assert sanitize_finite_cost("not-a-number") is None
    assert sanitize_finite_cost(-250.0) is None
    assert sanitize_finite_cost(float("nan")) is None
    assert sanitize_finite_cost(float("inf")) is None
    assert sanitize_finite_cost(float("-inf")) is None
    assert sanitize_finite_cost("₹14,500.50") == 14500.5

    # If both raw cost and budget are invalid/non-finite -> unavailable (0.0 + unavailable status)
    res_bad = calculate_trip_cost_estimate(
        raw_estimated_cost=float("nan"),
        days=_sample_days(),
        budget="bad_budget",
    )
    assert res_bad.estimated_total_cost == 0.0
    assert res_bad.status == "unavailable"

    # Pydantic TripResponse MUST remain strict (never accept None, NaN, or inf directly)
    base_kwargs = dict(
        id="t1",
        destination="vizag",
        start_date="2026-06-01",
        end_date="2026-06-02",
        budget=15000.0,
        currency="INR",
        travel_style="balanced",
        days=_sample_days(),
        is_saved=False,
    )
    for bad_val in (None, float("nan"), float("inf"), -10.0, "abc"):
        with pytest.raises(ValidationError):
            TripResponse(estimated_total_cost=bad_val, **base_kwargs)


@pytest.mark.asyncio
async def test_staged_vizag_generation_without_llm_cost_produces_finite_response_and_firestore_record():
    """Reproduce exact Stage A missing estimated_total_cost scenario for Visakhapatnam."""
    attr_list, rest_list = _vizag_candidate_pool()

    def _no_cost_staged(sys_p, usr_p, **kwargs):
        import re
        m_day = re.search(r"\|\s*Day\s+(\d+)\s+\(", usr_p)
        if m_day is None:
            # Stage A omits estimated_total_cost (previously yielded None -> HTTP 503!)
            return json.dumps({
                "days": [
                    {
                        "day_number": 1,
                        "theme": "Coast",
                        "cluster_id": "cluster_0",
                        "attraction_ids": ["A1", "A2", "A3"],
                        "meal_focus": ["breakfast", "lunch", "dinner"],
                    }
                ]
            })
        return json.dumps({
            "day_number": 1,
            "title": "Day 1 Coastal",
            "activities": [
                {"name": "Sairam Parlour", "category": "meal", "meal_type": "breakfast", "start_time": "08:30", "end_time": "09:15", "description": "Breakfast.", "candidate_id": "R1"},
                {"name": "Kailasagiri", "category": "nature", "start_time": "10:00", "end_time": "11:30", "description": "Hilltop.", "candidate_id": "A1"},
                {"name": "Dharani Restaurant", "category": "meal", "meal_type": "lunch", "start_time": "13:00", "end_time": "14:00", "description": "Lunch.", "candidate_id": "R2"},
                {"name": "RK Beach", "category": "nature", "start_time": "16:30", "end_time": "18:00", "description": "Beach.", "candidate_id": "A2"},
            ],
        })

    prov = _make_mock_provider("openai/gpt-oss-120b", _no_cost_staged)
    llm = LLMService(provider=prov)
    engine = _build_staged_engine(llm_service=llm, attractions=attr_list, restaurants=rest_list)

    saved_payloads = []
    trip_repo = MagicMock()

    async def _create_trip(payload: dict) -> Trip:
        saved_payloads.append(payload)
        return Trip(
            id="trip-vizag-1",
            user_id=payload["user_id"],
            destination=payload["destination"],
            start_date=payload["start_date"],
            end_date=payload["end_date"],
            budget=payload["budget"],
            currency=payload["currency"],
            travel_style=payload["travel_style"],
            days=payload["days"],
            estimated_total_cost=payload["estimated_total_cost"],
            cost_estimate_status=payload.get("cost_estimate_status", "estimated"),
            cost_estimate_note=payload.get("cost_estimate_note"),
            is_saved=False,
        )

    trip_repo.create = AsyncMock(side_effect=_create_trip)
    service = TripPlannerService(
        trip_repository=trip_repo,
        planning_engine=engine,
        adaptive_learning_engine=MagicMock(),
    )

    resp = await service.generate_itinerary(
        "user-vizag",
        GenerateItineraryRequest(
            destination="vizag",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 1),
            budget=15000.0,
            currency="INR",
            travelers=2,
        ),
    )
    assert isinstance(resp.estimated_total_cost, float)
    assert math.isfinite(resp.estimated_total_cost)
    assert resp.estimated_total_cost > 0.0
    assert resp.cost_estimate_status == "approximate"
    assert saved_payloads[0]["estimated_total_cost"] == resp.estimated_total_cost


@pytest.mark.asyncio
async def test_cost_estimation_service_failure_and_legacy_none_snapshot_handled():
    # 1. Cost estimation helper failure inside PlanningEngine falls back safely instead of crashing
    attr_list, rest_list = _vizag_candidate_pool()
    prov = _make_mock_provider(
        "openai/gpt-oss-120b",
        lambda sys_p, usr_p, **k: json.dumps({
            "days": [{"day_number": 1, "theme": "Coast", "cluster_id": "cluster_0", "attraction_ids": ["A1", "A2", "A3"], "meal_focus": []}]
        }) if "| Day " not in usr_p else json.dumps({
            "day_number": 1,
            "title": "Day 1",
            "activities": [
                {"name": "Sairam Parlour", "category": "meal", "meal_type": "breakfast", "start_time": "08:30", "end_time": "09:15", "description": "Breakfast.", "candidate_id": "R1"},
                {"name": "Kailasagiri", "category": "nature", "start_time": "10:00", "end_time": "11:30", "description": "Hilltop.", "candidate_id": "A1"},
            ],
        }),
    )
    engine = _build_staged_engine(llm_service=LLMService(provider=prov), attractions=attr_list, restaurants=rest_list)
    with patch("app.cognitive.planning_engine.calculate_trip_cost_estimate", side_effect=RuntimeError("estimator down")):
        plan = await engine.generate_plan(
            "u-err",
            GenerateItineraryRequest(
                destination="vizag",
                start_date=date(2026, 6, 1),
                end_date=date(2026, 6, 1),
                budget=10000.0,
                currency="INR",
                travelers=2,
            ),
        )
    assert plan.estimated_total_cost == 8500.0
    assert plan.cost_estimate_status == "approximate"

    # 2. Legacy Firestore snapshot containing estimated_total_cost=None deserializes safely
    snap_trip = Trip.from_snapshot(
        "legacy-1",
        {
            "user_id": "u1",
            "destination": "vizag",
            "start_date": "2026-06-01",
            "end_date": "2026-06-01",
            "budget": 10000.0,
            "currency": "INR",
            "travel_style": "balanced",
            "days": _sample_days(),
            "estimated_total_cost": None,
            "created_at": datetime.now(timezone.utc),
        },
    )
    assert snap_trip.estimated_total_cost == 8500.0
    assert snap_trip.cost_estimate_status == "approximate"

    # 3. TripPlannerService sanitizes RawPlan(estimated_total_cost=None) BEFORE Firestore create
    mock_engine = MagicMock()
    mock_engine.generate_plan = AsyncMock(
        return_value=SimpleNamespace(
            days=_sample_days(),
            estimated_total_cost=None,
            cost_estimate_status="estimated",
            cost_estimate_note=None,
            cognitive_context=None,
        )
    )
    saved = []
    repo = MagicMock()
    repo.create = AsyncMock(side_effect=lambda d: (saved.append(d) or Trip.from_snapshot("id-2", {**d, "is_saved": False})))
    svc = TripPlannerService(repo, mock_engine, MagicMock())
    out = await svc.generate_itinerary(
        "u1",
        GenerateItineraryRequest(
            destination="vizag",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 1),
            budget=12000.0,
            currency="INR",
        ),
    )
    assert saved[0]["estimated_total_cost"] > 0.0
    assert math.isfinite(out.estimated_total_cost)
    assert out.cost_estimate_status == "approximate"
