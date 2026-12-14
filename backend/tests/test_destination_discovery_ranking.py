"""
Destination Discovery, Knowledge-Aware Retrieval, Ranking, Coverage Diagnostics,
and AI Chat vs AI Planner Comparison tests (Phase 1-8).
"""
from __future__ import annotations

import json
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.cognitive.context_engine import ContextEngine
from app.cognitive.destination_intelligence import (
    DestinationCoverageReport,
    TourismRelevanceEngine,
    deduplicate_candidates_smart,
    discover_wikipedia_landmarks,
)
from app.cognitive.explainability_engine import ExplainabilityEngine
from app.cognitive.memory_engine import MemoryContext
from app.cognitive.place_consistency import PlaceConsistencyValidator
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.risk_assessment_engine import RiskAssessmentEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.integrations.google_places_provider import GooglePlacesProvider
from app.integrations.place_provider import PlaceCandidate
from app.models.user import UserPreferences
from app.schemas.chat import SendMessageRequest
from app.schemas.trip import GenerateItineraryRequest
from app.services.chat_service import ChatService
from app.services.context_builder import ContextBuilder
from app.services.llm_service import LLMService
from app.services.place_enrichment_service import (
    PlaceEnrichmentService,
    _diversify_attractions,
)


def _cand(
    pid: str,
    name: str,
    types: list[str],
    lat: float,
    lon: float,
    *,
    rating: float | None = 4.5,
    reviews: int | None = 5000,
    source: str = "google",
    summary: str | None = None,
    knowledge_discovered: bool = False,
) -> PlaceCandidate:
    extra = {}
    if summary:
        extra["summary"] = summary
    if knowledge_discovered:
        extra["knowledge_discovered"] = True
    return PlaceCandidate(
        place_id=pid,
        name=name,
        lat=lat,
        lon=lon,
        address=f"{name}, Visakhapatnam",
        rating=rating,
        user_ratings_total=reviews,
        types=types,
        business_status="OPERATIONAL",
        opening_hours="Monday: 9:00 AM – 8:00 PM; Tuesday: 9:00 AM – 8:00 PM; Wednesday: 9:00 AM – 8:00 PM",
        source=source,
        summary=summary,
        extra=extra,
    )


@pytest.mark.asyncio
async def test_multi_category_google_search_aggregates_all_categories_and_seeds():
    """Verify GooglePlacesProvider.search_multi_category_attractions invokes both nearby & text searches across categories."""
    gp = GooglePlacesProvider()
    gp._settings = MagicMock(
        GOOGLE_PLACES_API_KEY="test-key",
        GOOGLE_PLACES_BASE_URL="https://places.googleapis.com/v1",
        GOOGLE_PLACES_TIMEOUT_SECONDS=5.0,
    )

    recorded_queries: list[str] = []

    async def fake_nearby(*, lat, lon, included_types, radius_m, limit, operation_label):
        recorded_queries.append(operation_label)
        if "beach" in included_types:
            return [_cand("g_rk", "RK Beach", ["beach"], 17.714, 83.324, reviews=60000)]
        return []

    async def fake_text(*, lat, lon, query, radius_m=15000, limit=20):
        recorded_queries.append(f"text:{query}")
        if "kailasagiri" in query.lower() or "viewpoints hills" in query.lower():
            return [_cand("g_kaila", "Kailasagiri", ["park", "tourist_attraction"], 17.749, 83.342, reviews=48000)]
        if "museums" in query.lower() or "landmarks" in query.lower():
            return [_cand("g_sub", "INS Kursura Submarine Museum", ["museum"], 17.717, 83.330, reviews=32000)]
        return []

    with patch.object(gp, "_nearby_search", side_effect=fake_nearby), patch.object(
        gp, "search_attractions_by_text", side_effect=fake_text
    ):
        res = await gp.search_multi_category_attractions(
            lat=17.723,
            lon=83.301,
            destination="Visakhapatnam",
            interests=["budget", "relaxed"],
            radius_m=25000,
            seed_queries=["Kailasagiri", "Simhachalam Temple"],
        )

    names = {c.name for c in res}
    assert "Kailasagiri" in names
    assert "RK Beach" in names
    assert "INS Kursura Submarine Museum" in names
    kaila = next(c for c in res if c.name == "Kailasagiri")
    assert kaila.extra.get("knowledge_discovered") is True
    # Must NOT stop after search_nearby — both nearby and category text searches executed
    assert any(q.startswith("text:best viewpoints hills") for q in recorded_queries)
    assert any("seed" in q or "Kailasagiri" in q for q in recorded_queries)


@pytest.mark.asyncio
async def test_wikipedia_discovers_non_english_suffix_landmark_via_alias():
    """Verify 'Vizag' + resolved 'Visakhapatnam' discovers Kailasagiri on Wikipedia even without '-Hill' suffix."""
    class FakeResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_get(url, params=None, headers=None):
        if params.get("prop") == "links":
            return FakeResp({
                "query": {
                    "pages": {
                        "1": {
                            "links": [
                                {"title": "Kailasagiri"},
                                {"title": "Rushikonda Beach"},
                                {"title": "Visakhapatnam Airport"},
                            ]
                        }
                    }
                }
            })
        return FakeResp({
            "query": {
                "search": [
                    {"title": "Kailasagiri"},
                    {"title": "Simhachalam"},
                ]
            }
        })

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.get = AsyncMock(side_effect=fake_get)

    with patch("app.cognitive.destination_intelligence.httpx.AsyncClient", return_value=fake_client):
        seeds = await discover_wikipedia_landmarks("Vizag", resolved_city="Visakhapatnam, India")

    assert "Kailasagiri" in seeds
    assert "Rushikonda Beach" in seeds
    assert "Visakhapatnam Airport" not in seeds


@pytest.mark.asyncio
async def test_knowledge_assisted_discovery_verifies_real_and_excludes_unresolvable():
    """Knowledge-suggested names are verified against Google Places; unresolvable names are excluded, never fabricated."""
    google = MagicMock()
    google.is_available = True
    google.get_unavailable_reason = MagicMock(return_value="none")
    google.search_attractions = AsyncMock(return_value=[
        _cand("g_rk", "RK Beach", ["beach"], 17.714, 83.324, reviews=60000),
    ])

    async def fake_by_text(*, lat, lon, query, radius_m=25000, limit=5):
        if "kailasagiri" in query.lower():
            return [_cand("g_kaila", "Kailasagiri", ["park", "tourist_attraction"], 17.749, 83.342, reviews=48000)]
        # Non-existent / hallucinated attraction returns [] from Google Places
        return []

    google.search_attractions_by_text = AsyncMock(side_effect=fake_by_text)
    google.search_restaurants = AsyncMock(return_value=[
        _cand("g_r1", "Dharani", ["restaurant"], 17.72, 83.31, reviews=2000),
    ])

    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[])
    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": 17.7231, "lon": 83.3012})

    svc = PlaceEnrichmentService(
        navigation_service=nav,
        geoapify_provider=geo,
        google_places_provider=google,
        tourist_ranker=TouristRanker(),
        place_consistency_validator=PlaceConsistencyValidator(),
    )
    svc._settings = MagicMock(PLACE_PROVIDER="google", ENABLE_GEOAPIFY_FALLBACK=False)

    res = await svc.retrieve_destination_candidates(
        destination="Vizag",
        dest_lat=17.7231,
        dest_lon=83.3012,
        interests=["budget", "relaxed"],
        num_days=3,
        resolved_city="Visakhapatnam",
        knowledge_seeds=["Kailasagiri", "Hallucinated Sky Palace"],
    )

    attr_names = [a.name for a in res["attractions"]]
    assert "Kailasagiri" in attr_names
    assert "Hallucinated Sky Palace" not in attr_names
    cov = res["coverage"]
    assert cov["knowledge_discovered_candidates"] == 2
    assert "Kailasagiri" in cov["knowledge_verified_names"]
    assert "Hallucinated Sky Palace" not in cov["verified_candidate_names"]


def test_tourism_relevance_ranking_and_diversification_preserve_iconic_landmarks():
    """Iconic landmarks (e.g. Kailasagiri) must outrank tiny high-rated parks & low-tier malls."""
    kaila = _cand(
        "g_kaila", "Kailasagiri", ["park", "tourist_attraction"], 17.749, 83.342,
        rating=4.5, reviews=48000, summary="Hilltop scenic park overlooking Bay of Bengal",
        knowledge_discovered=True,
    )
    sub = _cand("g_sub", "INS Kursura Submarine Museum", ["museum", "tourist_attraction"], 17.717, 83.330, rating=4.6, reviews=32000)
    temple = _cand("g_sim", "Simhachalam Temple", ["hindu_temple", "tourist_attraction"], 17.766, 83.250, rating=4.7, reviews=55000)
    tiny_park = _cand("g_tiny", "Colony Children Park", ["park"], 17.722, 83.302, rating=4.9, reviews=25)
    mall = _cand("g_mall", "Local Metro Mall", ["shopping_mall"], 17.724, 83.304, rating=4.1, reviews=600)
    generic = _cand("g_gen", "Park Area", ["park"], 17.720, 83.301, rating=4.0, reviews=10)

    ranker = TouristRanker()
    ranked = ranker.score_candidates(
        [tiny_park, generic, mall, sub, kaila, temple],
        slot_intent="budget-friendly relaxed attractions in Vizag",
        user_preferences=["budget", "relaxed"],
        anchor_lat=17.723,
        anchor_lon=83.301,
        wiki_titles_lower={"kailasagiri"},
    )
    ordered_names = [c.name for c in ranked]
    assert ordered_names.index("Kailasagiri") < ordered_names.index("Local Metro Mall")
    assert ordered_names.index("Kailasagiri") < ordered_names.index("Colony Children Park")
    assert tiny_park.extra["tourism_tier"] in ("local_recreation", "low_value_or_generic")
    assert generic.tourist_relevance == 0.0

    # Even with tight limit=3, iconic tier-preserving diversification keeps 3 iconic landmarks over mall
    div = _diversify_attractions([c for c in ranked if c.tourist_relevance >= 0.35], limit=3)
    assert "Kailasagiri" in {c.name for c in div}
    assert "Local Metro Mall" not in {c.name for c in div}


def test_deduplication_and_coverage_report_accounting():
    rk_a = _cand("g_rk1", "RK Beach", ["beach"], 17.714, 83.324, reviews=60000)
    rk_dup = _cand("geo_rk2", "Ramakrishna Beach", ["beach"], 17.7141, 83.3242, rating=None, reviews=None, source="geoapify")
    tu = _cand("g_tu", "TU-142 Aircraft Museum", ["museum"], 17.718, 83.331, reviews=19000)
    deduped, removed = deduplicate_candidates_smart([rk_dup, rk_a, tu])
    assert len(deduped) == 2
    assert any(c.source == "google" and c.name == "RK Beach" for c in deduped)
    assert removed[0]["reason"] in ("duplicate_lower_authority", "duplicate_venue")

    rep = DestinationCoverageReport(
        destination="Vizag",
        google_results=2,
        geoapify_results=1,
        duplicates_removed=1,
        google_candidate_names=["RK Beach", "TU-142 Aircraft Museum"],
        geoapify_candidate_names=["Ramakrishna Beach"],
        knowledge_seed_queries=["Kailasagiri", "RK Beach"],
        knowledge_verified_names=["Kailasagiri"],
        verified_candidate_names=["Kailasagiri", "RK Beach", "TU-142 Aircraft Museum"],
        remap_candidate_names=["Kailasagiri", "RK Beach", "TU-142 Aircraft Museum"],
        selected_candidate_names=["Kailasagiri", "RK Beach"],
    ).to_dict()
    assert rep["total_candidates_discovered"] == 3
    assert rep["google_candidates"] == 2
    assert rep["geoapify_candidates"] == 1
    assert rep["knowledge_discovered_candidates"] == 2
    assert rep["verified_candidates"] == 3
    assert rep["candidates_passed_to_remap"] == 3
    assert rep["candidates_selected_in_final_itinerary"] == 2


@pytest.mark.asyncio
async def test_ai_chat_vs_ai_planner_e2e_vizag_comparison():
    """
    Compare AI Chat vs Dedicated AI Planner on:
    'Plan a 3-day budget-friendly trip to Vizag at a relaxed pace.'
    Both must include Kailasagiri and high-significance landmarks, with full stage diagnostics.
    """
    # 1. AI Chat flow (Groq 20B chat)
    chat_repo = MagicMock()
    chat_repo.ensure_chat = AsyncMock()
    chat_repo.get_history = AsyncMock(return_value=[])
    chat_repo.add_message = AsyncMock()

    chat_llm = MagicMock()
    chat_llm.chat = AsyncMock(
        return_value=(
            "Day 1: Morning at RK Beach and INS Kursura Submarine Museum, sunset at Kailasagiri Hilltop Park.\n"
            "Day 2: Rushikonda Beach and Tenneti Park.\n"
            "Day 3: Simhachalam Temple and VUDA Park."
        )
    )
    chat_svc = ChatService(
        chat_repository=chat_repo,
        memory_engine=None,
        llm_service=chat_llm,
        context_builder=ContextBuilder(),
    )
    chat_resp = await chat_svc.send_message(
        "u_cmp",
        SendMessageRequest(message="Plan a 3-day budget-friendly trip to Vizag at a relaxed pace."),
    )
    assert "kailasagiri" in chat_resp.reply.lower()

    # 2. Dedicated AI Planner flow (SCIF + ReMAP + Staged Generation + Availability Scheduler)
    user_profile = MagicMock()
    user_profile.get_preferences = AsyncMock(
        return_value=UserPreferences(food_preference="no_preference", interests=["budget", "relaxed"])
    )
    mem = MagicMock()
    mem.get_context = AsyncMock(return_value=MemoryContext(recent_conversation=[], relevant_preferences=[], feature_weights={}))
    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": 17.7231, "lon": 83.3012, "display_name": "Visakhapatnam, Andhra Pradesh, India"})

    # Google Places returns iconic attractions + commercial park noise
    vizag_nearby = [
        _cand("g_rk", "RK Beach", ["beach", "tourist_attraction"], 17.714, 83.324, reviews=60000),
        _cand("g_sub", "INS Kursura Submarine Museum", ["museum", "tourist_attraction"], 17.717, 83.330, reviews=32000),
        _cand("g_tu", "TU-142 Aircraft Museum", ["museum", "tourist_attraction"], 17.718, 83.331, reviews=19000),
        _cand("g_sim", "Simhachalam Temple", ["hindu_temple", "tourist_attraction"], 17.766, 83.250, reviews=55000),
        _cand("g_rushi", "Rushikonda Beach", ["beach", "tourist_attraction"], 17.782, 83.385, reviews=25000),
        _cand("g_ten", "Tenneti Park", ["park", "viewpoint"], 17.746, 83.347, reviews=12000),
        _cand("g_noise", "Civic Commercial Builders", ["real_estate_agency"], 17.721, 83.305, reviews=300),
        _cand("g_tiny", "Sector Children Park", ["park"], 17.722, 83.306, rating=4.9, reviews=18),
    ]
    vizag_rests = [
        _cand("g_r1", "Dharani", ["restaurant"], 17.72, 83.31, reviews=2000),
        _cand("g_r2", "Sea Inn", ["restaurant"], 17.715, 83.322, reviews=3500),
        _cand("g_r3", "Sri Sairam Parlour", ["restaurant"], 17.725, 83.312, reviews=8000),
        _cand("g_r4", "House of Spice", ["restaurant"], 17.728, 83.315, reviews=1900),
        _cand("g_r5", "Zamindari Restaurant", ["restaurant"], 17.729, 83.318, reviews=1600),
        _cand("g_r6", "Mekong", ["restaurant"], 17.716, 83.328, reviews=1200),
    ]

    google = GooglePlacesProvider()
    google._settings = MagicMock(GOOGLE_PLACES_API_KEY="test-key", GOOGLE_PLACES_BASE_URL="https://places.googleapis.com/v1", GOOGLE_PLACES_TIMEOUT_SECONDS=5.0)

    async def fake_nearby(*, lat, lon, included_types, radius_m, limit, operation_label):
        return vizag_nearby

    async def fake_text(*, lat, lon, query, radius_m=25000, limit=5):
        if "kailasagiri" in query.lower() or "viewpoints" in query.lower():
            return [_cand("g_kaila", "Kailasagiri", ["park", "tourist_attraction"], 17.749, 83.342, rating=4.5, reviews=48000, summary="Famous hilltop viewpoint & ropeway park")]
        return []

    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[])

    # Real LLMService with mocked primary/chat providers so discover_landmark_queries + staged Stage A/B both execute
    primary_p = MagicMock()
    primary_p.provider_name = "groq"
    primary_p.model_name = "openai/gpt-oss-120b"
    primary_p.last_finish_reason = "stop"
    primary_p.last_usage = {"prompt_tokens": 300, "completion_tokens": 250}

    stage_a = json.dumps({
        "days": [
            {"day_number": 1, "theme": "Hilltop & Coast", "cluster_id": "C1", "attraction_ids": ["A1", "A2", "A3"], "meal_focus": "Coastal"},
            {"day_number": 2, "theme": "Beaches & Heritage", "cluster_id": "C2", "attraction_ids": ["A4", "A5"], "meal_focus": "Local"},
            {"day_number": 3, "theme": "Temples & Scenic", "cluster_id": "C1", "attraction_ids": ["A6"], "meal_focus": "Traditional"},
        ],
        "estimated_total_cost": 9000.0,
    })
    day1 = json.dumps({"day_number": 1, "title": "Hilltop & Coast", "activities": [
        {"name": "Breakfast", "category": "meal", "meal_type": "breakfast", "start_time": "08:30", "end_time": "09:15", "description": "Breakfast.", "candidate_id": "R1"},
        {"name": "Kailasagiri", "category": "sights", "start_time": "09:30", "end_time": "11:00", "description": "Hilltop viewpoint.", "candidate_id": "A1"},
        {"name": "Lunch", "category": "meal", "meal_type": "lunch", "start_time": "12:30", "end_time": "13:30", "description": "Lunch.", "candidate_id": "R2"},
        {"name": "RK Beach", "category": "sights", "start_time": "15:00", "end_time": "16:30", "description": "Coastal beach.", "candidate_id": "A2"},
    ]})
    day2 = json.dumps({"day_number": 2, "title": "Museums", "activities": [
        {"name": "INS Kursura", "category": "culture", "start_time": "10:00", "end_time": "11:30", "description": "Submarine museum.", "candidate_id": "A3"},
        {"name": "Lunch", "category": "meal", "meal_type": "lunch", "start_time": "12:30", "end_time": "13:30", "description": "Lunch.", "candidate_id": "R3"},
        {"name": "Rushikonda Beach", "category": "sights", "start_time": "15:00", "end_time": "16:30", "description": "Beach.", "candidate_id": "A4"},
    ]})
    day3 = json.dumps({"day_number": 3, "title": "Heritage", "activities": [
        {"name": "Simhachalam Temple", "category": "culture", "start_time": "09:30", "end_time": "11:00", "description": "Temple.", "candidate_id": "A5"},
        {"name": "Dinner", "category": "meal", "meal_type": "dinner", "start_time": "19:00", "end_time": "20:00", "description": "Dinner.", "candidate_id": "R4"},
    ]})
    primary_p.generate_json = AsyncMock(side_effect=[stage_a, day1, day2, day3])

    chat_p = MagicMock()
    chat_p.provider_name = "groq"
    chat_p.model_name = "openai/gpt-oss-20b"
    chat_p.generate_text = AsyncMock(return_value='{"landmarks": ["Kailasagiri", "RK Beach", "Simhachalam Temple"]}')

    llm_svc = LLMService(primary_p, chat_provider=chat_p)
    weather_svc = MagicMock()
    weather_svc.get_forecast = AsyncMock(return_value={"status": "unavailable", "suitability_score": 0.5})
    ctx_engine = ContextEngine(weather_service=weather_svc, navigation_service=nav)

    with patch.object(google, "_nearby_search", side_effect=fake_nearby), patch.object(
        google, "search_attractions_by_text", side_effect=fake_text
    ), patch.object(google, "search_restaurants", AsyncMock(return_value=vizag_rests)), patch(
        "app.cognitive.destination_intelligence.discover_wikipedia_landmarks",
        AsyncMock(return_value=["Kailasagiri"]),
    ):
        pe_svc = PlaceEnrichmentService(
            navigation_service=nav,
            geoapify_provider=geo,
            google_places_provider=google,
            tourist_ranker=TouristRanker(),
            place_consistency_validator=PlaceConsistencyValidator(),
        )
        pe_svc._settings = MagicMock(PLACE_PROVIDER="google", ENABLE_GEOAPIFY_FALLBACK=False)
        engine = PlanningEngine(
            user_profile,
            mem,
            RecommendationEngine(ctx_engine),
            ExplainabilityEngine(),
            RiskAssessmentEngine(),
            ctx_engine,
            nav,
            pe_svc,
            llm_service=llm_svc,
            context_builder=ContextBuilder(),
        )
        req = GenerateItineraryRequest(
            destination="Vizag",
            start_date=date(2026, 7, 10),
            end_date=date(2026, 7, 12),
            budget=9000.0,
            currency="INR",
            travel_style="relaxed",
            interests=["budget", "relaxed"],
        )
        plan = await engine.generate_plan("u_cmp", req)

    planner_titles = [
        a["title"] for d in plan.days for a in d["activities"] if a.get("category") != "meal"
    ]
    assert "Kailasagiri" in planner_titles
    cov = plan.cognitive_context.to_trace_dict()["scif_pipeline"]["places"]["coverage"]
    assert cov["total_candidates_discovered"] >= 8
    assert cov["knowledge_discovered_candidates"] >= 1
    assert "Kailasagiri" in cov["remap_candidate_names"]
    assert "Kailasagiri" in cov["selected_candidate_names"]
    assert any(r["name"] == "Civic Commercial Builders" for r in cov["rejection_reasons"])
    assert any(st["stage"] == "passed_to_remap" for st in cov["stage_trace"])
    assert any(st["stage"] == "selected_in_final_itinerary" for st in cov["stage_trace"])
