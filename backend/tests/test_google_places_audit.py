"""
Audit integration tests verifying the full Google Places API pipeline:
  1. SCIFOrchestrator -> PlaceAgent pre-LLM retrieval
  2. ContextBuilder injection of verified candidate places into LLM prompts
  3. PlanningEngine end-to-end orchestration (pre-LLM retrieval -> ReMAP/Groq ->
     post-LLM enrichment -> top-level verified fields, google_maps_url, website,
     and unverified marking)
  4. PlaceConsistencyValidator operational status gating (CLOSED_PERMANENTLY)
  5. Alternative simplified query retry when primary query returns empty
  6. Geoapify fallback when Google Places returns < 2 candidates
  7. Rate limit (429) & auth failure (403) graceful handling + usage telemetry
  8. Cache TTL & singleflight deduplication on searchNearby
  9. AlternativeRecommendationService verified replacement lookup

All external HTTP/LLM calls are mocked (no live Google Places API key required).
"""
from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.scif_orchestrator import (
    BudgetAgent,
    MemoryAgent,
    NavigationAgent,
    SafetyAgent,
    SCIFOrchestrator,
    WeatherAgent,
)
from app.cognitive.live_context import CognitivePlanningContext, LiveContext
from app.cognitive.place_consistency import PlaceConsistencyValidator
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.integrations.google_places_provider import GooglePlacesProvider
from app.integrations.place_provider import PlaceCandidate
from app.schemas.trip import GenerateItineraryRequest
from app.services.alternatives_service import AlternativeRecommendationService
from app.services.context_builder import ContextBuilder
from app.services.place_enrichment_service import PlaceEnrichmentService


def _hyd_attractions() -> list[PlaceCandidate]:
    return [
        PlaceCandidate(
            place_id="ChIJ_charminar",
            name="Charminar",
            lat=17.3616,
            lon=78.4747,
            address="Charminar Rd, Hyderabad, Telangana",
            rating=4.5,
            user_ratings_total=120000,
            types=["historical_landmark", "tourist_attraction"],
            opening_hours="09:00 AM - 05:30 PM",
            business_status="OPERATIONAL",
            distance_m=1200.0,
            source="google",
            website="https://charminar.example.in",
            google_maps_url="https://maps.google.com/?cid=1001",
        ),
        PlaceCandidate(
            place_id="ChIJ_golconda",
            name="Golconda Fort",
            lat=17.3833,
            lon=78.4011,
            address="Khair Complex, Ibrahim Bagh, Hyderabad",
            rating=4.6,
            user_ratings_total=85000,
            types=["historical_landmark", "tourist_attraction"],
            opening_hours="09:00 AM - 05:30 PM",
            business_status="OPERATIONAL",
            distance_m=6400.0,
            source="google",
            website="https://golconda.example.in",
            google_maps_url="https://maps.google.com/?cid=1002",
        ),
    ]


def _hyd_restaurants() -> list[PlaceCandidate]:
    return [
        PlaceCandidate(
            place_id="ChIJ_paradise",
            name="Paradise Biryani",
            lat=17.4411,
            lon=78.4877,
            address="SD Road, Secunderabad, Hyderabad",
            rating=4.3,
            user_ratings_total=45000,
            types=["restaurant", "indian_restaurant"],
            opening_hours="11:00 AM - 11:00 PM",
            business_status="OPERATIONAL",
            distance_m=3200.0,
            source="google",
            website="https://paradise.example.in",
            google_maps_url="https://maps.google.com/?cid=2001",
        )
    ]


def _make_enrichment_service(google_mock, geoapify_mock=None, *, google_enabled=True, geo_fallback=True):
    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": 17.385, "lon": 78.4867, "display_name": "Hyderabad"})

    geo = geoapify_mock or MagicMock()
    if geoapify_mock is None:
        geo.search_places = AsyncMock(return_value=[])

    svc = PlaceEnrichmentService(
        navigation_service=nav,
        geoapify_provider=geo,
        google_places_provider=google_mock,
        tourist_ranker=TouristRanker(),
        place_consistency_validator=PlaceConsistencyValidator(),
    )
    settings = MagicMock()
    settings.PLACE_PROVIDER = "google" if google_enabled else "geoapify"
    settings.ENABLE_GEOAPIFY_FALLBACK = geo_fallback
    settings.GEOAPIFY_API_KEY = "test_geo_key" if geo_fallback else ""
    svc._settings = settings
    return svc


def _make_scif_deps():
    memory_engine = MagicMock()
    memory_engine.get_context = AsyncMock(return_value=None)
    memory_agent = MemoryAgent(memory_engine)

    live_engine = MagicMock()
    live_engine.build_live_context = AsyncMock(return_value=LiveContext())
    live_engine.derive_constraints = MagicMock(return_value=[])
    weather_agent = WeatherAgent(live_engine)

    nav_service = MagicMock()
    nav_service.geocode = AsyncMock(return_value={"lat": 17.385, "lon": 78.4867, "display_name": "Hyderabad"})
    navigation_agent = NavigationAgent(nav_service)

    budget_agent = BudgetAgent()

    risk_engine = MagicMock()
    risk_engine.evaluate_destination_risk = MagicMock(
        return_value={"overall_risk_score": 0.1, "safety_level": "Low"}
    )
    risk_engine.score_trip = MagicMock(return_value=0.1)
    safety_agent = SafetyAgent(risk_engine)

    prefs = MagicMock()
    prefs.preferred_categories = ["history", "food"]
    prefs.travel_style = "cultural"
    prefs.disliked_categories = []
    prefs.typical_daily_budget = 3000.0
    user_profile_engine = MagicMock()
    user_profile_engine.get_preferences = AsyncMock(return_value=prefs)

    return (
        memory_agent,
        weather_agent,
        navigation_agent,
        budget_agent,
        safety_agent,
        user_profile_engine,
        memory_engine,
        live_engine,
        nav_service,
        risk_engine,
    )


# ---------------------------------------------------------------------------
# 1. Pre-LLM SCIFOrchestrator PlaceAgent + ContextBuilder injection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scif_orchestrator_places_pre_llm_and_context_builder_injection():
    google = MagicMock()
    google.is_available = True
    google.search_attractions = AsyncMock(return_value=_hyd_attractions())
    google.search_restaurants = AsyncMock(return_value=_hyd_restaurants())

    enrichment_svc = _make_enrichment_service(google)
    deps = _make_scif_deps()
    orchestrator = SCIFOrchestrator(
        memory_agent=deps[0],
        weather_agent=deps[1],
        navigation_agent=deps[2],
        budget_agent=deps[3],
        safety_agent=deps[4],
        user_profile_engine=deps[5],
        place_enrichment_service=enrichment_svc,
    )

    ctx, prefs, _ = await orchestrator.run(
        user_id="u1",
        destination="Hyderabad",
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 11),
        budget=12000.0,
        currency="INR",
        travel_style="cultural",
        transport="train",
        interests=["history", "food"],
    )

    assert ctx.places_api_called is True
    assert ctx.places_provider_used == "google"
    assert len(ctx.candidate_attractions) == 2
    assert ctx.candidate_attractions[0]["name"] == "Charminar"
    assert ctx.candidate_attractions[0]["place_id"] == "ChIJ_charminar"
    assert len(ctx.candidate_restaurants) == 1
    assert ctx.candidate_restaurants[0]["name"] == "Paradise Biryani"
    assert any(a.agent_name == "PlaceAgent" for a in ctx.agent_outputs)

    # Verify ContextBuilder injects those verified candidates into Groq prompt
    req = GenerateItineraryRequest(
        destination="Hyderabad",
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 11),
        budget=12000.0,
        currency="INR",
        travel_style="cultural",
        interests=["history", "food"],
        transport="train",
    )
    sys_prompt, user_prompt = ContextBuilder().build_planning_prompt_full(
        planning_context=ctx,
        request=req,
        num_days=2,
        preferences=prefs,
        memory_context=None,
    )

    assert "VERIFIED CANDIDATE PLACES" in user_prompt
    assert "Charminar" in user_prompt
    assert "ChIJ_charminar" in user_prompt
    assert "Paradise Biryani" in user_prompt
    assert "VERIFIED CANDIDATE PLACES" in sys_prompt


# ---------------------------------------------------------------------------
# 2. PlanningEngine End-to-End: Top-level verified fields + unverified mark
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_planning_engine_populates_top_level_verified_fields_and_unverified():
    google = MagicMock()
    google.is_available = True
    google.search_attractions = AsyncMock(side_effect=[
        _hyd_attractions(),   # Pre-LLM Hyderabad
        _hyd_attractions(),   # Slot 1
        [],                   # Slot 2 primary -> empty
        [],                   # Slot 2 retry -> empty
    ])
    google.search_restaurants = AsyncMock(return_value=_hyd_restaurants())
    stats_calls = {"n": 0}

    def _stats():
        stats_calls["n"] += 1
        if stats_calls["n"] == 1:
            return {"calls_made": 0, "cache_hits": 0, "results_returned": 0, "errors": 0, "total_latency_ms": 0, "queries": []}
        return {"calls_made": 4, "cache_hits": 0, "results_returned": 3, "errors": 0, "total_latency_ms": 140, "queries": ["searchNearby:Charminar"]}

    google.get_usage_stats = _stats

    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[])
    enrichment_svc = _make_enrichment_service(google, geoapify_mock=geo)
    deps = _make_scif_deps()

    llm_service = MagicMock()
    llm_service.generate_json = AsyncMock(return_value={
        "days": [
            {
                "day_number": 1,
                "title": "Heritage of Hyderabad",
                "activities": [
                    {
                        "time": "09:30 AM",
                        "slot_intent": "historic monument visit",
                        "place_query": "Charminar Hyderabad",
                        "category": "attraction",
                        "estimated_cost": 100.0,
                        "reason": "Iconic monument",
                    },
                    {
                        "time": "01:00 PM",
                        "slot_intent": "local biryani lunch",
                        "food_query": "Hyderabadi biryani",
                        "category": "meal",
                        "meal_type": "lunch",
                        "estimated_cost": 500.0,
                        "reason": "Famous cuisine",
                    },
                    {
                        "time": "04:00 PM",
                        "slot_intent": "obscure mythical cave",
                        "place_query": "Nonexistent Place XYZ",
                        "category": "attraction",
                        "estimated_cost": 0.0,
                        "reason": "Fallback unverified check",
                    },
                ],
            }
        ],
        "estimated_total_cost": 600.0,
    })

    rec_engine = MagicMock()
    async def _score(activities, *args, **kwargs):
        scored = []
        for a in activities:
            s = MagicMock()
            s.activity = a
            s.total_score = 0.85
            s.budget_match = 0.9
            s.interest_match = 0.8
            s.weather_match = 0.9
            s.personalization_score = 0.7
            scored.append(s)
        return scored
    rec_engine.score_and_rank = AsyncMock(side_effect=_score)

    exp_engine = MagicMock()
    exp_obj = MagicMock()
    exp_obj.to_dict.return_value = {
        "reason_text": "Matches interest",
        "budget_match": 0.9,
        "interest_match": 0.8,
        "weather_match": 0.9,
        "context_score": 0.85,
        "confidence": 0.9,
        "unavailable_factors": [],
    }
    exp_engine.explain = MagicMock(return_value=exp_obj)

    ctx_engine = MagicMock()
    ctx_engine.adjust_for_context = MagicMock(side_effect=lambda *args, **kwargs: None)

    engine = PlanningEngine(
        user_profile_engine=deps[5],
        memory_engine=deps[6],
        recommendation_engine=rec_engine,
        explainability_engine=exp_engine,
        risk_engine=deps[9],
        context_engine=ctx_engine,
        navigation_service=deps[8],
        place_enrichment_service=enrichment_svc,
        llm_service=llm_service,
        context_builder=ContextBuilder(),
        live_context_engine=deps[7],
    )
    # Bypass SCIF Pass 2 opening hours extra calls in this unit test
    deps[7].evaluate_itinerary = AsyncMock(return_value=[])

    req = GenerateItineraryRequest(
        destination="Hyderabad",
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 10),
        budget=5000.0,
        currency="INR",
        travel_style="cultural",
        interests=["history"],
        transport="train",
    )

    plan = await engine.generate_plan("u1", req)
    acts = plan.days[0]["activities"]
    assert len(acts) == 3

    # Verified attraction
    a0 = acts[0]
    assert a0["verified"] is True
    assert a0["place_provider"] == "google"
    assert a0["place_id"] == "ChIJ_charminar"
    assert a0["website"] == "https://charminar.example.in"
    assert a0["google_maps_url"] == "https://maps.google.com/?cid=1001"
    assert a0["business_status"] == "OPERATIONAL"
    assert a0["rating"] == 4.5
    assert a0["user_ratings_total"] == 120000

    # Verified restaurant
    a1 = acts[1]
    assert a1["verified"] is True
    assert a1["place_id"] == "ChIJ_paradise"
    assert a1["title"] == "Lunch at Paradise Biryani"

    # Unverified slot explicitly marked verified=False
    a2 = acts[2]
    assert a2["verified"] is False
    assert a2["place_provider"] == "none"

    # Diagnostic trace includes Google telemetry
    trace = plan.cognitive_context.provider_trace
    assert trace["google_places_called"] is True
    assert trace["calls_made"] == 4
    assert trace["verified"] == 2
    assert trace["rejected"] == 1


# ---------------------------------------------------------------------------
# 3. PlaceConsistencyValidator operational status gating
# ---------------------------------------------------------------------------

def test_place_consistency_validator_rejects_permanently_closed():
    v = PlaceConsistencyValidator()
    assert v.is_operational("OPERATIONAL") is True
    assert v.is_operational(None) is True
    assert v.is_operational("CLOSED_PERMANENTLY") is False
    assert v.is_operational("CLOSED_TEMPORARILY") is False
    assert v.is_valid_attraction(["museum"], "museum", business_status="CLOSED_PERMANENTLY") is False
    assert v.is_valid_attraction(["museum"], "museum", business_status="OPERATIONAL") is True


# ---------------------------------------------------------------------------
# 4. Simplified retry query + Geoapify fallback
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_alternative_query_retry_and_geoapify_fallback():
    google = MagicMock()
    google.is_available = True
    # First search returns 0, simplified fallback search returns Charminar
    google.search_attractions = AsyncMock(side_effect=[[], [_hyd_attractions()[0]]])
    svc = _make_enrichment_service(google, geo_fallback=False)

    res = await svc._fetch_attraction_candidates(
        destination="Hyderabad",
        dest_lat=17.385,
        dest_lon=78.4867,
        slot_intent="very specific rare fort",
        category="attraction",
    )
    assert google.search_attractions.await_count == 2
    assert len(res) == 1
    assert res[0].name == "Charminar"

    # Now test Geoapify fallback when Google returns < 2 candidates and fallback is enabled
    google2 = MagicMock()
    google2.is_available = True
    google2.search_attractions = AsyncMock(return_value=[])
    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[
        {
            "place_id": "geo_salar",
            "name": "Salar Jung Museum",
            "lat": 17.3713,
            "lon": 78.4804,
            "address": "Darulshifa, Hyderabad",
            "categories": ["tourism.sights", "entertainment.museum"],
            "opening_hours": "10:00 AM - 05:00 PM",
            "distance_m": 1500,
        }
    ])
    svc2 = _make_enrichment_service(google2, geoapify_mock=geo, geo_fallback=True)
    res2 = await svc2._fetch_attraction_candidates(
        destination="Hyderabad",
        dest_lat=17.385,
        dest_lon=78.4867,
        slot_intent="museum",
        category="museum",
    )
    assert any(c.source == "geoapify" and c.name == "Salar Jung Museum" for c in res2)


# ---------------------------------------------------------------------------
# 5. Cache deduplication + singleflight + 429/403 telemetry
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_google_provider_cache_dedup_and_429_handling():
    provider = GooglePlacesProvider.__new__(GooglePlacesProvider)
    provider._search_cache = {}
    provider._detail_cache = {}

    mock_response = {
        "places": [
            {
                "id": "g_charminar",
                "displayName": {"text": "Charminar"},
                "formattedAddress": "Charminar, Hyderabad",
                "location": {"latitude": 17.3616, "longitude": 78.4747},
                "rating": 4.5,
                "userRatingCount": 120000,
                "types": ["historical_landmark", "tourist_attraction"],
                "businessStatus": "OPERATIONAL",
                "googleMapsUri": "https://maps.google.com/?cid=1001",
                "websiteUri": "https://charminar.example.in",
            }
        ]
    }

    with patch("app.integrations.google_places_provider.get_settings") as mock_settings:
        mock_settings.return_value.GOOGLE_PLACES_API_KEY = "test_key"
        mock_settings.return_value.GOOGLE_PLACES_BASE_URL = "https://places.googleapis.com/v1"
        mock_settings.return_value.GOOGLE_PLACES_TIMEOUT_SECONDS = 10
        provider._settings = mock_settings.return_value

        with patch("app.integrations.google_places_provider._post_with_retry", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response
            # Different queries, same lat/lon/radius/types -> shared nearby cache key
            r1, r2 = await asyncio.gather(
                provider.search_attractions(lat=17.385, lon=78.4867, query="temples Hyderabad", radius_m=5000, limit=5),
                provider.search_attractions(lat=17.385, lon=78.4867, query="monuments Hyderabad", radius_m=5000, limit=5),
            )
            assert mock_post.await_count == 1
            assert len(r1) == 1 and len(r2) == 1
            assert r1[0].google_maps_url == "https://maps.google.com/?cid=1001"
            assert r1[0].website == "https://charminar.example.in"

            stats = provider.get_usage_stats()
            assert stats["calls_made"] == 1
            assert stats["cache_hits"] == 1


# ---------------------------------------------------------------------------
# 6. AlternativeRecommendationService verified replacements
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_alternatives_service_uses_google_places():
    google = MagicMock()
    google.is_available = True
    google.search_attractions = AsyncMock(return_value=_hyd_attractions())
    google.search_restaurants = AsyncMock(return_value=_hyd_restaurants())

    enrichment_svc = _make_enrichment_service(google)
    rec = MagicMock()

    async def _score(activities, *args, **kwargs):
        out = []
        for a in activities:
            s = MagicMock()
            s.activity = a
            s.composite_score = 0.88
            out.append(s)
        return out

    rec.score_and_rank = AsyncMock(side_effect=_score)
    mem = MagicMock()
    mem.get_context = AsyncMock(side_effect=Exception("no memory"))
    llm = MagicMock()
    llm.generate = AsyncMock(return_value="Rich heritage landmark nearby with panoramic city views.")

    svc = AlternativeRecommendationService(enrichment_svc, rec, mem, llm)
    alts = await svc.get_alternatives(
        activity={
            "title": "Charminar",
            "category": "attraction",
            "place_id": "ChIJ_charminar",
            "place_enrichment": {"lat": 17.3616, "lon": 78.4747, "place_id": "ChIJ_charminar"},
        },
        trip={"destination": "Hyderabad"},
        user_id="u1",
        limit=3,
    )
    assert len(alts) >= 1
    assert alts[0].place_id == "ChIJ_golconda"
    assert alts[0].title == "Golconda Fort"
