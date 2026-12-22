"""
Tests for dynamic dashboard analytics, validated preference match,
contextual travel tip caching/fallback, and paginated trip listing.
"""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.deps as deps
from app.api.routes import analytics as analytics_routes
from app.api.routes import trips as trips_routes
from app.models.trip import Trip
from app.models.user import User


class _FakeTripRepo:
    def __init__(self, trips: list[Trip]) -> None:
        self._trips = trips
        self.calls: list[dict] = []

    async def list_for_user(
        self,
        user_id: str,
        *,
        saved_only: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Trip]:
        self.calls.append({"user_id": user_id, "saved_only": saved_only, "limit": limit, "offset": offset})
        items = [t for t in self._trips if t.user_id == user_id and (not saved_only or t.is_saved)]
        if offset > 0:
            items = items[offset:]
        if limit is not None:
            items = items[:limit]
        return items


class _FakeMemoryEngine:
    def __init__(self, insights: dict) -> None:
        self._insights = insights

    async def get_insights(self, _user_id: str) -> dict:
        return self._insights


class _FakeScpmRepo:
    def __init__(self, active: bool = False, accuracy: float | None = None) -> None:
        self._active = active
        self._accuracy = accuracy

    async def get_model_metadata(self, _user_id: str):
        return SimpleNamespace(
            is_active=self._active,
            status=SimpleNamespace(value="active" if self._active else "inactive"),
            accuracy=self._accuracy,
            baseline_accuracy=0.5,
            f1=None,
            trained_at=None,
            model_version="v1" if self._active else None,
            records_since_last_train=0,
        )

    async def count_training_records(self, _user_id: str) -> tuple[int, int, int]:
        return (0, 0, 0)


def _build_client(user: User, trip_repo: _FakeTripRepo, mem_engine: _FakeMemoryEngine, scpm_repo: _FakeScpmRepo) -> TestClient:
    app = FastAPI()
    app.include_router(analytics_routes.router, prefix="/api/v1")
    app.include_router(trips_routes.router, prefix="/api/v1")

    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[deps.get_trip_repository] = lambda: trip_repo
    app.dependency_overrides[deps.get_memory_engine] = lambda: mem_engine
    app.dependency_overrides[deps.get_scpm_repository] = lambda: scpm_repo
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear_tip_cache():
    analytics_routes._travel_tip_cache.clear()
    yield
    analytics_routes._travel_tip_cache.clear()


def test_dashboard_empty_user_has_zero_stats_and_no_fake_match():
    user = User(id="u-new", email="new@example.com", full_name="New Traveler")
    other_trip = Trip(
        id="t-other",
        user_id="u-other",
        destination="Paris",
        start_date="2026-12-25",
        end_date="2026-12-28",
        budget=1000.0,
        currency="USD",
        travel_style="balanced",
        days=[{"day_number": 1, "title": "Day 1", "activities": []}],
        estimated_total_cost=900.0,
        is_saved=True,
    )
    client = _build_client(
        user,
        _FakeTripRepo([other_trip]),
        _FakeMemoryEngine({"preferences": [], "inferred_preferences": [], "feature_weights": {}}),
        _FakeScpmRepo(active=False, accuracy=None),
    )

    res = client.get("/api/v1/analytics/dashboard")
    assert res.status_code == 200
    data = res.json()
    assert data["travel_statistics"]["total_trips_planned"] == 0
    assert data["travel_statistics"]["total_destinations"] == 0
    assert data["travel_statistics"]["total_days_planned"] == 0
    assert data["travel_statistics"]["preference_match_pct"] is None
    assert data["scif_status"] == "ready"


def test_dashboard_computes_real_stats_and_activity_preference_match():
    user = User(id="u-1", email="traveler@example.com", full_name="Navaneeth")
    t1 = Trip(
        id="t1",
        user_id="u-1",
        destination="Visakhapatnam",
        start_date="2026-12-25",
        end_date="2026-12-26",
        budget=5000.0,
        currency="INR",
        travel_style="relaxed",
        days=[
            {
                "day_number": 1,
                "title": "Coast",
                "activities": [{"title": "RK Beach", "explanation": {"interest_match": 0.8}}],
            },
            {
                "day_number": 2,
                "title": "Hills",
                "activities": [{"title": "Kailasagiri", "explanation": {"interest_match": 0.9}}],
            },
        ],
        estimated_total_cost=4200.0,
        is_saved=True,
    )
    t2 = Trip(
        id="t2",
        user_id="u-1",
        destination="Jaipur",
        start_date="2027-01-10",
        end_date="2027-01-10",
        budget=3000.0,
        currency="INR",
        travel_style="cultural",
        days=[{"day_number": 1, "title": "Forts", "activities": []}],
        estimated_total_cost=2800.0,
        is_saved=False,
    )
    inferred = [SimpleNamespace(id="i1", statement="Prefers scenic viewpoints", confidence=0.82, supporting_event_count=3, status="active")]
    prefs = [SimpleNamespace(id="p1", source_text="Beaches", source_type="explicit", weight=1.0)]

    client = _build_client(
        user,
        _FakeTripRepo([t1, t2]),
        _FakeMemoryEngine({"preferences": prefs, "inferred_preferences": inferred, "feature_weights": {"nature_preference": 0.5}}),
        _FakeScpmRepo(active=True, accuracy=None),
    )
    res = client.get("/api/v1/analytics/dashboard")
    assert res.status_code == 200
    data = res.json()
    assert data["travel_statistics"]["total_trips_planned"] == 2
    assert data["travel_statistics"]["total_destinations"] == 2
    assert data["travel_statistics"]["total_days_planned"] == 3
    assert data["travel_statistics"]["preference_match_pct"] == 85.0
    assert data["travel_statistics"]["preference_match_source"] == "activity_explanations"
    assert data["scif_status"] == "active"


def test_travel_tip_empty_user_returns_non_fabricated_fallback():
    user = User(id="u-empty", email="empty@example.com", full_name="Empty User")
    client = _build_client(
        user,
        _FakeTripRepo([]),
        _FakeMemoryEngine({"preferences": [], "inferred_preferences": [], "feature_weights": {}}),
        _FakeScpmRepo(),
    )
    res = client.get("/api/v1/analytics/travel-tip")
    assert res.status_code == 200
    body = res.json()
    assert body["available"] is False
    assert body["context_source"] == "none"
    assert body["rating"] is None
    assert body["weather"] is None


def test_travel_tip_uses_real_enrichment_weather_and_caches(monkeypatch):
    user = User(id="u-trip", email="trip@example.com", full_name="Traveler")
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    end_day = (date.today() + timedelta(days=4)).isoformat()
    upcoming = Trip(
        id="t-up",
        user_id="u-trip",
        destination="Kyoto",
        start_date=tomorrow,
        end_date=end_day,
        budget=1200.0,
        currency="USD",
        travel_style="cultural",
        days=[],
        estimated_total_cost=1000.0,
        is_saved=True,
    )

    enrich_calls = {"count": 0}

    class _FakeEnricher:
        async def enrich_place(self, *_args, **_kwargs):
            enrich_calls["count"] += 1
            return {
                "matched_place_name": "Kiyomizu-dera",
                "image_url": "/api/v1/places/photo?ref=abc",
                "category": "sights",
                "rating": 4.8,
                "opening_hours": "06:00 - 18:00",
                "address": "Kyoto, Japan",
                "wikipedia_summary": "Historic wooden temple overlooking Kyoto.",
                "lat": 34.9949,
                "lon": 135.7850,
                "source": "google",
            }

    class _FakeWeather:
        async def get_forecast(self, _lat: float, _lon: float):
            return {"status": "ok", "condition": "Clear", "temperature": 19.4, "windspeed": 7.0}

    monkeypatch.setattr(analytics_routes, "get_place_enrichment_service", lambda *_a: _FakeEnricher())
    monkeypatch.setattr(analytics_routes, "WeatherService", lambda: _FakeWeather())

    client = _build_client(
        user,
        _FakeTripRepo([upcoming]),
        _FakeMemoryEngine({"preferences": [], "inferred_preferences": [], "feature_weights": {}}),
        _FakeScpmRepo(),
    )

    res1 = client.get("/api/v1/analytics/travel-tip")
    res2 = client.get("/api/v1/analytics/travel-tip")
    assert res1.status_code == 200
    assert res2.status_code == 200
    assert enrich_calls["count"] == 1  # served from TTL cache on second call
    payload = res1.json()
    assert payload["available"] is True
    assert payload["context_source"] == "upcoming_trip"
    assert payload["place_name"] == "Kiyomizu-dera"
    assert payload["weather"]["condition"] == "Clear"


def test_travel_tip_handles_external_failure_gracefully(monkeypatch):
    user = User(id="u-err", email="err@example.com", full_name="Traveler")
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    upcoming = Trip(
        id="t-up",
        user_id="u-err",
        destination="Goa",
        start_date=tomorrow,
        end_date=tomorrow,
        budget=5000.0,
        currency="INR",
        travel_style="relaxed",
        days=[],
        estimated_total_cost=4000.0,
        is_saved=True,
    )

    class _FailingEnricher:
        async def enrich_place(self, *_args, **_kwargs):
            raise RuntimeError("Upstream Places unavailable")

    monkeypatch.setattr(analytics_routes, "get_place_enrichment_service", lambda *_a: _FailingEnricher())

    client = _build_client(
        user,
        _FakeTripRepo([upcoming]),
        _FakeMemoryEngine({"preferences": [], "inferred_preferences": [], "feature_weights": {}}),
        _FakeScpmRepo(),
    )
    res = client.get("/api/v1/analytics/travel-tip")
    assert res.status_code == 200
    assert res.json()["available"] is False
    assert res.json()["destination"] == "Goa"


def test_trips_endpoint_supports_pagination():
    user = User(id="u-1", email="u1@example.com", full_name="Traveler")
    trips = [
        Trip(
            id=f"t-{i}",
            user_id="u-1",
            destination=f"City {i}",
            start_date="2026-12-25",
            end_date="2026-12-26",
            budget=1000.0,
            currency="USD",
            travel_style="balanced",
            days=[],
            estimated_total_cost=900.0,
            is_saved=True,
        )
        for i in range(4)
    ]
    repo = _FakeTripRepo(trips)
    app = FastAPI()
    app.include_router(trips_routes.router, prefix="/api/v1")
    app.dependency_overrides[deps.get_current_user] = lambda: user

    from app.services.trip_service import TripPlannerService
    fake_service = TripPlannerService(
        trip_repository=repo,  # type: ignore[arg-type]
        planning_engine=None,  # type: ignore[arg-type]
        adaptive_learning_engine=None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[deps.get_trip_planner_service] = lambda: fake_service

    client = TestClient(app)
    res = client.get("/api/v1/trips?limit=2&offset=1")
    assert res.status_code == 200
    assert [item["id"] for item in res.json()] == ["t-1", "t-2"]
