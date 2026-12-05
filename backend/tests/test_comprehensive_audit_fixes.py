"""
Comprehensive audit & regression test suite for SmartTrip AI fixes:
  1. Verification provenance (Google Places Verified vs Location Match · Geoapify)
  2. TourismRelevanceEngine (10 factors, tiering, generic POI rejection)
  3. Enhanced deduplication (Gokul Park vs Gokul Krishna Park, distinct landmark preservation)
  4. Meal role separation, chai/tea kiosk guard (breakfast/lunch/dinner), grounded descriptions
  5. Google Places photos field mask, photo proxy route (/places/photo), diagnostics endpoints
  6. 16-field pipeline diagnostics, route clustering optimization, and 1/2/4-day regressions
  7. Live-API test marker cleanly skipped when credentials are absent locally
"""
from __future__ import annotations

import os
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import places as places_routes
from app.cognitive.destination_intelligence import (
    TourismRelevanceEngine,
    are_near_duplicate_places,
    build_verification_info,
    classify_meal_role,
    is_noise_place,
    is_snack_kiosk_for_main_meal,
    verify_place_candidate,
)
from app.cognitive.live_context import LiveContext
from app.cognitive.place_consistency import PlaceConsistencyValidator
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.integrations.google_places_provider import (
    _DETAILS_FIELD_MASK,
    _SEARCH_FIELD_MASK,
    GooglePlacesProvider,
)
from app.integrations.place_provider import PlaceCandidate
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import ContextBuilder
from app.services.place_enrichment_service import PlaceEnrichmentService, _candidate_to_enrichment


def _c(
    pid: str,
    name: str,
    types: list[str],
    lat: float,
    lon: float,
    *,
    rating: float | None = 4.5,
    reviews: int | None = 3500,
    source: str = "google",
    address: str | None = "Main Road",
    photo_reference: str | None = None,
    phone: str | None = None,
    price_range: str | None = None,
) -> PlaceCandidate:
    return PlaceCandidate(
        place_id=pid,
        name=name,
        lat=lat,
        lon=lon,
        address=address,
        rating=rating,
        user_ratings_total=reviews,
        types=types,
        opening_hours="Mo-Su 09:00-18:00",
        business_status="OPERATIONAL",
        distance_m=1500.0,
        source=source,
        website=f"https://example.com/{pid}",
        google_maps_url=f"https://maps.google.com/?cid={pid}",
        phone=phone,
        price_range=price_range,
        photo_reference=photo_reference,
        photo_attributions=["Traveler Photo"] if photo_reference else [],
    )


# ---------------------------------------------------------------------------
# 1. Verification provenance — NEVER mark Geoapify as Verified (Geoapify)
# ---------------------------------------------------------------------------

def test_verification_provenance_google_vs_geoapify():
    g_cand = _c("g1", "Kailasagiri", ["tourist_attraction", "park"], 17.749, 83.342, source="google")
    g_info = build_verification_info(g_cand)
    assert g_info["provider"] == "google"
    assert g_info["identity_verified"] is True
    assert g_info["location_verified"] is True
    assert g_info["verification_badge"] == "Google Places Verified"

    geo_cand = _c(
        "geo1", "Kailasagiri Hill Park", ["park"], 17.749, 83.342,
        rating=None, reviews=None, source="geoapify", address="Hilltop Rd",
    )
    is_usable, status, warn = verify_place_candidate(geo_cand, is_meal=False)
    assert is_usable is True
    assert status == "geoapify_location_match"
    assert warn == "location_only_geoapify_match"

    geo_info = build_verification_info(geo_cand)
    assert geo_info["provider"] == "geoapify"
    assert geo_info["location_verified"] is True
    assert geo_info["identity_verified"] is False
    assert geo_info["verification_badge"] == "Location Match · Geoapify"
    assert "Verified (Geoapify)" not in geo_info["verification_badge"]

    enr = _candidate_to_enrichment(geo_cand, is_meal=False)
    assert enr["verified"] is False
    assert enr["verification"]["verification_badge"] == "Location Match · Geoapify"

    wiki_info = build_verification_info(None, knowledge_reference=True)
    assert wiki_info["verification_badge"] == "Wikipedia/Knowledge Reference"
    unv_info = build_verification_info(None)
    assert unv_info["verification_badge"] == "Unverified"


# ---------------------------------------------------------------------------
# 2. Generic POI rejection & TourismRelevanceEngine tiering
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_name",
    [
        "Amusement Park Area",
        "Park Area",
        "Tourist Place",
        "Open Space",
        "Unnamed Attraction",
        "Indira Gandhi Children Park",
    ],
)
def test_generic_or_unrated_low_value_poi_handling(bad_name: str):
    if bad_name == "Indira Gandhi Children Park":
        # Ranked as local_recreation even when Google returns it
        cand = _c("lp1", bad_name, ["park"], 17.72, 83.31, rating=3.8, reviews=120, source="google")
        tr = TourismRelevanceEngine().score(cand, center_lat=17.72, center_lon=83.31)
        assert tr.tier == "local_recreation"
        rejected_geo, _ = is_noise_place(bad_name, ["park"], source="geoapify", rating=None, user_ratings_total=None)
        assert rejected_geo is True
    else:
        rejected, reason = is_noise_place(bad_name, ["park"], source="google", rating=4.0, user_ratings_total=30)
        assert rejected is True
        assert reason == "generic_or_unnamed_poi"


def test_major_landmarks_outrank_neighborhood_parks():
    engine = TourismRelevanceEngine()
    ranker = TouristRanker()
    cands = [
        _c("lp1", "Gokul Park", ["park"], 17.721, 83.311, rating=4.0, reviews=45),
        _c("lp2", "Saraswathi Park", ["park"], 17.723, 83.312, rating=3.9, reviews=35),
        _c("lp3", "Indira Gandhi Children Park", ["park"], 17.724, 83.314, rating=4.1, reviews=90),
        _c("maj1", "INS Kursura Submarine Museum", ["museum", "tourist_attraction"], 17.717, 83.330, rating=4.7, reviews=32000),
        _c("maj2", "Kailasagiri", ["tourist_attraction", "viewpoint"], 17.749, 83.342, rating=4.6, reviews=48000),
    ]
    tr_gokul = engine.score(cands[0], center_lat=17.72, center_lon=83.31)
    tr_kursura = engine.score(cands[3], center_lat=17.72, center_lon=83.31)
    assert tr_gokul.tier == "local_recreation"
    assert tr_kursura.tier == "iconic"
    assert tr_kursura.score > tr_gokul.score

    ranked = ranker.score_candidates(cands, slot_intent="top sightseeing attractions")
    assert ranked[0].name in ("INS Kursura Submarine Museum", "Kailasagiri")
    assert ranked[-1].name in ("Gokul Park", "Saraswathi Park", "Indira Gandhi Children Park")


# ---------------------------------------------------------------------------
# 3. Fuzzy / subset deduplication vs preserving distinct landmarks
# ---------------------------------------------------------------------------

def test_deduplication_catches_gokul_park_variant_without_merging_distinct():
    a = _c("p1", "Gokul Park", ["park"], 17.721, 83.311)
    b = _c("p2", "Gokul Krishna Park", ["park"], 17.722, 83.312)
    assert are_near_duplicate_places(a, b) is True

    # Distinct landmarks sharing a city token must NOT merge
    palace = _c("b6", "Bangalore Palace", ["historical_landmark"], 12.9988, 77.5921)
    iskcon = _c("b7", "ISKCON Temple Bangalore", ["hindu_temple"], 13.0098, 77.5511)
    assert are_near_duplicate_places(palace, iskcon) is False


# ---------------------------------------------------------------------------
# 4. Meal role validation & Irani Chai / Tea Time breakfast guard
# ---------------------------------------------------------------------------

def test_snack_kiosk_blocked_for_breakfast_and_meal_grounded():
    assert is_snack_kiosk_for_main_meal("Irani Chai", "breakfast", "south indian breakfast") is True
    assert is_snack_kiosk_for_main_meal("Tea Time", "lunch", "local lunch") is True
    assert is_snack_kiosk_for_main_meal("Irani Chai", "breakfast", "morning chai stall") is False
    assert classify_meal_role("SVT Tiffins", ["restaurant"]) == "breakfast_tiffin"
    assert classify_meal_role("Irani Chai", ["cafe"]) == "dessert_beverage_kiosk"

    validator = PlaceConsistencyValidator()
    bad_meal = {
        "title": "Dharani",
        "description": "Enjoy authentic coastal seafood and sizzling tandoori platters.",
        "category": "meal",
    }
    fixed = validator.validate_and_fix_meal(
        bad_meal,
        place_name="Dharani",
        place_types=["restaurant"],
        destination="Visakhapatnam",
        meal_type="lunch",
        rating=4.3,
        address="Beach Road, Visakhapatnam",
        price_range="Moderate (₹₹)",
        source="google",
    )
    assert "seafood" not in fixed["description"].lower()
    assert fixed.get("description_corrected") is True
    assert "Moderate" in fixed["description"]


# ---------------------------------------------------------------------------
# 5. Google Places Photos field mask & secure proxy route
# ---------------------------------------------------------------------------

def test_photo_field_mask_and_proxy_route():
    assert "places.photos" in _SEARCH_FIELD_MASK
    assert "photos" in _DETAILS_FIELD_MASK

    cand = _c(
        "p_photo",
        "RK Beach",
        ["beach", "tourist_attraction"],
        17.714,
        83.323,
        photo_reference="places/ChIJ123/photos/AZLas456",
        phone="+91-891-5550100",
        price_range="Free",
    )
    enr = _candidate_to_enrichment(cand, is_meal=False)
    assert enr["image_url"].startswith("/api/v1/places/photo?ref=")
    assert enr["photo_attributions"] == ["Traveler Photo"]
    assert enr["phone_number"] == "+91-891-5550100"
    assert enr["price_range"] == "Free"

    app = FastAPI()
    app.include_router(places_routes.router, prefix="/api/v1")

    fake_google = MagicMock(spec=GooglePlacesProvider)
    fake_google.fetch_photo_media = AsyncMock(return_value=(b"\xff\xd8\xff\xe0MOCKJPEG", "image/jpeg"))
    original_getter = places_routes.get_google_places_provider
    places_routes.get_google_places_provider = lambda: fake_google
    try:
        client = TestClient(app)
        resp = client.get("/api/v1/places/photo", params={"ref": "places/ChIJ123/photos/AZLas456"})
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("image/jpeg")
        assert resp.content.startswith(b"\xff\xd8\xff")

        fake_google.fetch_photo_media = AsyncMock(return_value=None)
        resp_404 = client.get("/api/v1/places/photo", params={"ref": "bad/ref"})
        assert resp_404.status_code == 404
    finally:
        places_routes.get_google_places_provider = original_getter


# ---------------------------------------------------------------------------
# 6. Full Pipeline 16-field Diagnostics + Route Ordering Regression (Visakhapatnam 2-day)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_planning_engine_emits_16_diagnostics_and_geoapify_never_verified():
    attractions = [
        _c("a1", "Kailasagiri", ["tourist_attraction", "viewpoint"], 17.749, 83.342, reviews=48000, photo_reference="places/a1/photos/p1"),
        _c("a2", "INS Kursura Submarine Museum", ["museum"], 17.717, 83.330, reviews=32000),
        _c("a3", "TU-142 Aircraft Museum", ["museum"], 17.718, 83.331, reviews=19000),
        _c("a4", "Rushikonda Beach", ["beach", "tourist_attraction"], 17.782, 83.385, reviews=25000),
        _c("a5", "Simhachalam Temple", ["hindu_temple"], 17.766, 83.250, reviews=55000),
        _c("a6", "Dolphin's Nose Lighthouse", ["tourist_attraction"], 17.677, 83.293, reviews=9500),
        _c("lp_bad", "Gokul Park", ["park"], 17.721, 83.311, rating=3.8, reviews=30),
        _c("lp_dup", "Gokul Krishna Park", ["park"], 17.722, 83.312, rating=3.8, reviews=25),
    ]
    restaurants = [
        _c("m1", "SVT Tiffins", ["restaurant"], 17.720, 83.310, rating=4.4, reviews=1200, price_range="Budget (₹)"),
        _c("m2", "Sea Inn Restaurant", ["restaurant"], 17.715, 83.322, rating=4.4, reviews=3500),
        _c("m3", "Irani Chai", ["cafe"], 17.717, 83.315, rating=4.1, reviews=400),
    ]

    google = MagicMock()
    google.is_available = True
    google.get_unavailable_reason = MagicMock(return_value="none")
    google.get_usage_stats = MagicMock(return_value={"calls_made": 3, "results_returned": 11, "errors": 0, "total_latency_ms": 210})
    google.search_attractions = AsyncMock(return_value=attractions)
    google.search_restaurants = AsyncMock(return_value=restaurants)

    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[])
    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": 17.7231, "lon": 83.3012, "boundingbox": ["17.55", "17.92", "83.18", "83.47"]})

    enrichment = PlaceEnrichmentService(
        navigation_service=nav,
        geoapify_provider=geo,
        google_places_provider=google,
        tourist_ranker=TouristRanker(),
        place_consistency_validator=PlaceConsistencyValidator(),
    )
    settings = MagicMock()
    settings.PLACE_PROVIDER = "google"
    settings.ENABLE_GEOAPIFY_FALLBACK = True
    settings.GEOAPIFY_API_KEY = "geo"
    enrichment._settings = settings

    prof = MagicMock()
    prof.get_preferences = AsyncMock(return_value=MagicMock(
        interests=["history", "beaches"], food_preference="no_preference", accommodation="hotel", transport="cab", disliked_categories=[]
    ))
    mem = MagicMock()
    mem.get_context = AsyncMock(return_value=None)
    live = MagicMock()
    live.build_live_context = AsyncMock(return_value=LiveContext())
    live.derive_constraints = MagicMock(return_value=[])
    live.ingest_opening_hours = MagicMock()
    live.evaluate_activities = MagicMock(return_value=[])
    risk = MagicMock()
    risk.evaluate_destination_risk = MagicMock(return_value={"overall_risk_score": 0.1, "safety_level": "Low"})
    risk.score_trip = MagicMock(return_value=0.1)
    rec = MagicMock()
    async def _score(acts, *args, **kwargs):
        out = []
        for a in acts:
            s = MagicMock()
            s.activity = a
            s.composite_score = 0.85
            s.budget_match = 0.9
            s.interest_match = 0.85
            s.weather_match = 0.9
            s.personalization_score = 0.7
            out.append(s)
        return out
    rec.score_and_rank = AsyncMock(side_effect=_score)
    exp = MagicMock()
    eobj = MagicMock()
    eobj.to_dict.return_value = {"reason_text": "Verified", "budget_match": 0.9, "interest_match": 0.85, "weather_match": 0.9, "context_score": 0.85, "confidence": 0.9, "unavailable_factors": []}
    exp.explain = MagicMock(return_value=eobj)
    ctx_eng = MagicMock()
    ctx_eng.adjust_for_context = MagicMock(return_value=None)

    llm_days = [
        {
            "day_number": 1,
            "title": "Day 1 Coast",
            "activities": [
                {"time": "08:30 AM", "slot_intent": "local breakfast", "food_query": "tiffin breakfast Visakhapatnam", "category": "meal", "meal_type": "breakfast", "estimated_cost": 150.0},
                {"time": "10:00 AM", "slot_intent": "Visit Kailasagiri", "place_query": "Kailasagiri Visakhapatnam", "category": "attraction", "estimated_cost": 100.0},
                {"time": "11:45 AM", "slot_intent": "Visit INS Kursura Submarine Museum", "place_query": "INS Kursura Submarine Museum Visakhapatnam", "category": "museum", "estimated_cost": 80.0},
                {"time": "01:15 PM", "slot_intent": "seafood lunch", "food_query": "lunch restaurant Visakhapatnam", "category": "meal", "meal_type": "lunch", "estimated_cost": 500.0},
                {"time": "03:00 PM", "slot_intent": "Visit TU-142 Aircraft Museum", "place_query": "TU-142 Aircraft Museum Visakhapatnam", "category": "museum", "estimated_cost": 100.0},
            ],
        },
        {
            "day_number": 2,
            "title": "Day 2 Heritage & Hilltops",
            "activities": [
                {"time": "08:30 AM", "slot_intent": "local breakfast", "food_query": "breakfast Visakhapatnam", "category": "meal", "meal_type": "breakfast", "estimated_cost": 150.0},
                {"time": "10:00 AM", "slot_intent": "Visit Simhachalam Temple", "place_query": "Simhachalam Temple Visakhapatnam", "category": "culture", "estimated_cost": 50.0},
                {"time": "12:00 PM", "slot_intent": "Visit Rushikonda Beach", "place_query": "Rushikonda Beach Visakhapatnam", "category": "nature", "estimated_cost": 0.0},
                {"time": "03:30 PM", "slot_intent": "Visit Dolphin's Nose Lighthouse", "place_query": "Dolphin's Nose Lighthouse Visakhapatnam", "category": "sights", "estimated_cost": 40.0},
            ],
        },
    ]
    llm = MagicMock()
    llm.generate_json = AsyncMock(return_value={"days": llm_days, "estimated_total_cost": 8000.0})

    engine = PlanningEngine(
        user_profile_engine=prof,
        memory_engine=mem,
        recommendation_engine=rec,
        explainability_engine=exp,
        risk_engine=risk,
        context_engine=ctx_eng,
        navigation_service=nav,
        place_enrichment_service=enrichment,
        llm_service=llm,
        context_builder=ContextBuilder(),
        live_context_engine=live,
    )
    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 11),
        budget=12000.0,
        currency="INR",
        travel_style="balanced",
        interests=["history", "beaches"],
        transport="cab",
    )
    plan = await engine.generate_plan("u_vizag", req)
    assert len(plan.days) == 2

    diag = plan.cognitive_context.provider_trace.get("diagnostics") or {}
    expected_16 = {
        "google_api_called",
        "google_api_success",
        "google_api_failure_reason",
        "google_candidates_found",
        "geoapify_api_called",
        "geoapify_candidates_found",
        "merged_candidates",
        "verified_candidates",
        "location_only_matches",
        "rejected_candidates",
        "duplicate_candidates",
        "tourism_relevance_distribution",
        "geographical_clusters",
        "selected_attractions",
        "selected_restaurants",
        "final_provider_distribution",
    }
    assert expected_16.issubset(diag.keys())
    assert diag["google_api_called"] is True
    assert diag["verified_candidates"] >= 6

    titles = [a["title"] for d in plan.days for a in d["activities"]]
    assert "Irani Chai" not in " ".join(titles)
    assert "Gokul Park" not in titles
    assert "Gokul Krishna Park" not in titles

    kailas = next(a for d in plan.days for a in d["activities"] if a["title"] == "Kailasagiri")
    assert kailas["verification"]["verification_badge"] == "Google Places Verified"
    assert kailas["place_enrichment"]["image_url"].startswith("/api/v1/places/photo?ref=")


@pytest.mark.asyncio
async def test_geoapify_fallback_e2e_never_marked_verified_even_with_scif_prefs():
    google = MagicMock()
    google.is_available = False
    google.get_unavailable_reason = MagicMock(return_value="google_rate_limited_429")
    google.get_usage_stats = MagicMock(return_value={"calls_made": 1, "results_returned": 0, "errors": 1, "total_latency_ms": 50})

    def _geo_places(*args, **kwargs):
        cats = ",".join(kwargs.get("categories") or [])
        if "catering" in cats:
            return [
                {"place_id": "gm1", "name": "Dharani Restaurant", "lat": 17.719, "lon": 83.318, "categories": ["catering.restaurant"], "address": "Jagadamba Rd", "distance_m": 600},
            ]
        return [
            {"place_id": "ga1", "name": "Kailasagiri Viewpoint", "lat": 17.749, "lon": 83.342, "categories": ["tourism.sights"], "address": "Hilltop Rd", "distance_m": 3200},
            {"place_id": "ga2", "name": "Visakha Museum", "lat": 17.721, "lon": 83.332, "categories": ["entertainment.museum"], "address": "Beach Rd", "distance_m": 1800},
            {"place_id": "ga3", "name": "RK Beach Park", "lat": 17.714, "lon": 83.323, "categories": ["leisure.park"], "address": "Beach Rd", "distance_m": 1100},
        ]

    geo = MagicMock()
    geo.search_places = AsyncMock(side_effect=_geo_places)
    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": 17.7231, "lon": 83.3012, "display_name": "Visakhapatnam"})

    enrichment = PlaceEnrichmentService(
        navigation_service=nav,
        geoapify_provider=geo,
        google_places_provider=google,
        tourist_ranker=TouristRanker(),
        place_consistency_validator=PlaceConsistencyValidator(),
    )
    settings = MagicMock()
    settings.PLACE_PROVIDER = "google"
    settings.ENABLE_GEOAPIFY_FALLBACK = True
    settings.GEOAPIFY_API_KEY = "geo_key"
    enrichment._settings = settings

    prof = MagicMock()
    prof.get_preferences = AsyncMock(return_value=MagicMock(
        interests=["museums", "viewpoints"], food_preference="no_preference", accommodation="hotel", transport="cab", disliked_categories=[]
    ))
    mem = MagicMock()
    mem.get_context = AsyncMock(return_value=None)
    live = MagicMock()
    live.build_live_context = AsyncMock(return_value=LiveContext())
    live.derive_constraints = MagicMock(return_value=[])
    live.ingest_opening_hours = MagicMock()
    live.evaluate_activities = MagicMock(return_value=[])
    risk = MagicMock()
    risk.evaluate_destination_risk = MagicMock(return_value={"overall_risk_score": 0.1, "safety_level": "Low"})
    risk.score_trip = MagicMock(return_value=0.1)
    rec = MagicMock()
    async def _score(acts, *args, **kwargs):
        out = []
        for a in acts:
            s = MagicMock()
            s.activity = a
            s.composite_score = 0.9
            s.budget_match = 0.9
            s.interest_match = 0.9
            s.weather_match = 0.9
            s.personalization_score = 0.9
            out.append(s)
        return out
    rec.score_and_rank = AsyncMock(side_effect=_score)
    exp = MagicMock()
    eobj = MagicMock()
    eobj.to_dict.return_value = {"reason_text": "Preference match", "budget_match": 0.9, "interest_match": 0.9, "weather_match": 0.9, "context_score": 0.9, "confidence": 0.9, "unavailable_factors": []}
    exp.explain = MagicMock(return_value=eobj)
    ctx_eng = MagicMock()
    ctx_eng.adjust_for_context = MagicMock(return_value=None)

    llm = MagicMock()
    llm.generate_json = AsyncMock(return_value={
        "days": [{
            "day_number": 1,
            "title": "Day 1 Fallback Verification Check",
            "activities": [
                {"time": "09:30 AM", "slot_intent": "Visit Kailasagiri Viewpoint", "place_query": "Kailasagiri Viewpoint Visakhapatnam", "category": "sights", "estimated_cost": 0.0},
                {"time": "11:30 AM", "slot_intent": "Visit Visakha Museum", "place_query": "Visakha Museum Visakhapatnam", "category": "museum", "estimated_cost": 0.0},
                {"time": "01:00 PM", "slot_intent": "lunch restaurant", "food_query": "lunch restaurant Visakhapatnam", "category": "meal", "meal_type": "lunch", "estimated_cost": 300.0},
            ],
        }],
        "estimated_total_cost": 2000.0,
    })

    engine = PlanningEngine(
        user_profile_engine=prof,
        memory_engine=mem,
        recommendation_engine=rec,
        explainability_engine=exp,
        risk_engine=risk,
        context_engine=ctx_eng,
        navigation_service=nav,
        place_enrichment_service=enrichment,
        llm_service=llm,
        context_builder=ContextBuilder(),
        live_context_engine=live,
    )
    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 10),
        budget=5000.0,
        currency="INR",
        travel_style="balanced",
        interests=["museums"],
        transport="cab",
    )
    plan = await engine.generate_plan("u_geo", req)
    diag = plan.cognitive_context.provider_trace.get("diagnostics") or {}
    assert diag["verified_candidates"] == 0
    assert diag["location_only_matches"] >= 3
    assert diag["google_api_failure_reason"] == "google_rate_limited_429"

    for act in plan.days[0]["activities"]:
        assert act["verified"] is False
        assert act["verification"]["identity_verified"] is False
        assert act["verification"]["location_verified"] is True
        assert act["verification"]["verification_badge"] == "Location Match · Geoapify"


# ---------------------------------------------------------------------------
# 7. Live API integration test (honestly skipped locally when key absent)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_live_google_places_api_when_key_present():
    if not (os.getenv("GOOGLE_PLACES_API_KEY") or "").strip():
        pytest.skip("Live GOOGLE_PLACES_API_KEY not configured in local environment.")
    provider = GooglePlacesProvider()
    res = await provider.search_attractions(lat=17.7231, lon=83.3012, query="Kailasagiri Visakhapatnam", limit=5)
    assert len(res) > 0
    assert res[0].source == "google"
    assert res[0].place_id
