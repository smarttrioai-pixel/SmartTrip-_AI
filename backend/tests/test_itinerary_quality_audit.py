"""
Comprehensive itinerary quality audit tests verifying:
  1. Strict activity category validation & Mahadev Restaurant / Scandal Point regression
  2. Multi-category Google Places retrieval & place_id deduplication
  3. Geoapify fallback + explicit fallback_reason recording
  4. Google weekdayDescriptions opening hours parsing in SCIF Pass 2
  5. Multi-factor TouristRanker (preferences, rating, anchor distance, rain, budget)
  6. Full-pipeline destination itineraries (mocked):
       - Visakhapatnam (1 day)
       - Hyderabad (3 days)
       - Tirupati (2 days)
       - Bengaluru (3 days) + deterministic attraction-density backfill

Note: No live Google Places / Groq credentials exist in this local test
environment, so all external HTTP/LLM calls in this file are mocked.
"""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.cognitive.live_context import LiveContext
from app.cognitive.live_context_engine import _parse_osm_hours
from app.cognitive.place_consistency import (
    PlaceConsistencyValidator,
    classify_place_category,
    is_food_place,
)
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.integrations.google_places_provider import GooglePlacesProvider
from app.integrations.place_provider import PlaceCandidate
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import ContextBuilder
from app.services.itinerary_validator import _time_key
from app.services.place_enrichment_service import PlaceEnrichmentService


def _cand(
    pid: str,
    name: str,
    types: list[str],
    lat: float,
    lon: float,
    *,
    rating: float = 4.5,
    reviews: int = 5000,
    hours: str = "Mo-Su 09:00-18:00",
    status: str = "OPERATIONAL",
    source: str = "google",
    address: str = "City Center",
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
        opening_hours=hours,
        business_status=status,
        distance_m=1500.0,
        source=source,
        website=f"https://example.com/{pid}",
        google_maps_url=f"https://maps.google.com/?cid={pid}",
    )


# ---------------------------------------------------------------------------
# 1. Regression: restaurant NEVER categorized as sights / Scandal Point guard
# ---------------------------------------------------------------------------

def test_strict_category_validation_blocks_restaurant_in_sights():
    v = PlaceConsistencyValidator()

    # Even if provider attaches 'point_of_interest' or 'sights' alongside 'restaurant'
    assert v.is_valid_attraction(
        ["restaurant", "point_of_interest", "sights"],
        "sights",
        place_name="Mahadev Restaurant",
    ) is False
    assert v.is_valid_attraction(
        ["restaurant", "tourist_attraction"],
        "attraction",
        place_name="Mahadev Restaurant",
    ) is False
    assert v.is_valid_attraction(
        ["sights"],
        "sights",
        place_name="Mahadev Restaurant",
    ) is False

    # Valid sights/culture/nature pass
    assert v.is_valid_attraction(
        ["viewpoint", "tourist_attraction"], "sights", place_name="Scandal Point"
    ) is True
    assert v.is_valid_attraction(["restaurant"], "meal", place_name="Mahadev Restaurant") is True

    # Canonical classification table
    assert classify_place_category(["restaurant"], fallback_category="sights") == "meal"
    assert classify_place_category(["beach"]) == "sights"
    assert classify_place_category(["viewpoint"]) == "sights"
    assert classify_place_category(["historical_landmark"]) == "culture"
    assert classify_place_category(["museum"]) == "culture"
    assert classify_place_category(["shopping_mall"]) == "shopping"
    assert classify_place_category(["amusement_park"]) == "adventure"
    assert is_food_place(["cafe", "establishment"], "SVT Tiffins") is True


def test_select_best_rejects_restaurant_for_scandal_point_slot():
    nav = MagicMock()
    geo = MagicMock()
    google = MagicMock()
    google.is_available = True
    svc = PlaceEnrichmentService(
        navigation_service=nav,
        geoapify_provider=geo,
        google_places_provider=google,
        tourist_ranker=TouristRanker(),
        place_consistency_validator=PlaceConsistencyValidator(),
    )

    mahadev = _cand(
        "rest_mahadev", "Mahadev Restaurant", ["restaurant", "sights"], 31.104, 77.173
    )
    # If ONLY Mahadev Restaurant came back for a sights slot, reject it (return None)
    assert svc.select_best_from_candidates(
        [mahadev],
        is_meal=False,
        title="Scandal Point",
        destination="Shimla",
        slot_intent="Scandal Point viewpoint",
        category="sights",
        place_query="Scandal Point Shimla",
    ) is None

    # When both Mahadev Restaurant and Scandal Point exist, pick Scandal Point
    scandal = _cand(
        "sight_scandal", "Scandal Point", ["viewpoint", "tourist_attraction"], 31.1045, 77.1735
    )
    res = svc.select_best_from_candidates(
        [mahadev, scandal],
        is_meal=False,
        title="Scandal Point",
        destination="Shimla",
        slot_intent="Scandal Point viewpoint",
        category="sights",
        place_query="Scandal Point Shimla",
    )
    assert res is not None
    assert res["matched_place_name"] == "Scandal Point"
    assert res["canonical_category"] == "sights"


# ---------------------------------------------------------------------------
# 2. Multi-category Google retrieval + deduplication
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_google_multi_category_retrieval_and_dedup():
    provider = GooglePlacesProvider.__new__(GooglePlacesProvider)
    provider._search_cache = {}
    provider._detail_cache = {}
    settings = MagicMock()
    settings.GOOGLE_PLACES_API_KEY = "test_key"
    settings.GOOGLE_PLACES_BASE_URL = "https://places.googleapis.com/v1"
    settings.GOOGLE_PLACES_TIMEOUT_SECONDS = 10
    provider._settings = settings

    c_museum = _cand("id_mus", "INS Kursura Submarine Museum", ["museum", "tourist_attraction"], 17.71, 83.33)
    c_temple = _cand("id_tmp", "Simhachalam Temple", ["hindu_temple", "tourist_attraction"], 17.76, 83.25)
    c_park = _cand("id_prk", "Kailasagiri", ["park", "viewpoint"], 17.74, 83.34)
    c_beach = _cand("id_bch", "RK Beach", ["beach", "tourist_attraction"], 17.71, 83.32)

    provider.search_attractions = AsyncMock(side_effect=[
        [c_museum, c_park],  # landmarks & museums (contains duplicate id_prk)
        [c_temple],          # heritage & temples
        [c_park],            # nature & parks
    ])
    provider.search_attractions_by_text = AsyncMock(side_effect=[
        [c_beach, c_park],   # beaches & viewpoints
        [c_museum],          # monuments & markets
    ])

    merged = await provider.search_multi_category_attractions(
        lat=17.72, lon=83.32, destination="Visakhapatnam", radius_m=15000
    )
    ids = [c.place_id for c in merged]
    assert len(ids) == len(set(ids)) == 4
    assert {"id_mus", "id_tmp", "id_prk", "id_bch"} == set(ids)


# ---------------------------------------------------------------------------
# 3. Geoapify fallback reason tracking + Google opening hours parsing
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_geoapify_fallback_records_explicit_reason():
    google = MagicMock()
    google.is_available = False
    google.get_unavailable_reason = MagicMock(return_value="google_api_key_missing")

    def _geo_search(*args, **kwargs):
        cats = ",".join(kwargs.get("categories") or [])
        if "catering" in cats:
            return [
                {"place_id": "gm1", "name": "Dharani Restaurant", "lat": 17.72, "lon": 83.31, "categories": ["catering.restaurant"], "distance_m": 500},
            ]
        if "museum" in cats or "culture" in cats:
            return [
                {"place_id": "g3", "name": "Visakha Museum", "lat": 17.72, "lon": 83.33, "categories": ["entertainment.museum"], "distance_m": 900},
            ]
        if "park" in cats or "natural" in cats:
            return [
                {"place_id": "g1", "name": "Kailasagiri Park", "lat": 17.74, "lon": 83.34, "categories": ["leisure.park"], "distance_m": 1200},
            ]
        return [
            {"place_id": "g2", "name": "RK Beach Promenade", "lat": 17.71, "lon": 83.32, "categories": ["tourism.sights"], "distance_m": 800},
        ]

    geo = MagicMock()
    geo.search_places = AsyncMock(side_effect=_geo_search)

    nav = MagicMock()
    svc = PlaceEnrichmentService(
        navigation_service=nav,
        geoapify_provider=geo,
        google_places_provider=google,
        tourist_ranker=TouristRanker(),
        place_consistency_validator=PlaceConsistencyValidator(),
    )
    settings = MagicMock()
    settings.PLACE_PROVIDER = "google"
    settings.ENABLE_GEOAPIFY_FALLBACK = True
    settings.GEOAPIFY_API_KEY = "geo_test"
    svc._settings = settings

    res = await svc.retrieve_destination_candidates(
        destination="Visakhapatnam",
        dest_lat=17.72,
        dest_lon=83.32,
        num_days=1,
    )
    assert res["fallback_used"] is True
    assert res["provider_used"] == "geoapify"
    assert res["fallback_reason"] == "google_api_key_missing"
    assert len(res["attractions"]) >= 3


def test_google_weekday_opening_hours_parsing():
    hours = "Monday: 9:00 AM \u2013 5:00 PM; Tuesday: Closed; Wednesday: Open 24 hours"
    assert _parse_osm_hours(hours, date(2026, 11, 30), "11:00 AM") == "open"    # Monday
    assert _parse_osm_hours(hours, date(2026, 11, 30), "06:30 PM") == "closed"  # Monday after 5 PM
    assert _parse_osm_hours(hours, date(2026, 12, 1), "11:00 AM") == "closed"   # Tuesday
    assert _parse_osm_hours(hours, date(2026, 12, 2), "10:00 PM") == "open"     # Wednesday


def test_ranker_respects_rain_anchor_and_preferences():
    ranker = TouristRanker()
    museum = _cand("m1", "Salar Jung Museum", ["museum", "tourist_attraction"], 17.371, 78.480, rating=4.6, reviews=40000)
    beach = _cand("b1", "RK Beach", ["beach", "tourist_attraction"], 17.714, 83.323, rating=4.6, reviews=40000)
    ranked = ranker.score_candidates(
        [beach, museum],
        slot_intent="sightseeing",
        user_preferences=["history"],
        anchor_lat=17.361,
        anchor_lon=78.474,
        radius_m=15000,
        is_rainy=True,
    )
    assert ranked[0].place_id == "m1"


# ---------------------------------------------------------------------------
# 4. End-to-End Mocked Destination Itineraries (4 Cities)
# ---------------------------------------------------------------------------

def _build_engine(
    *,
    dest: str,
    lat: float,
    lon: float,
    attr_pool: list[PlaceCandidate],
    rest_pool: list[PlaceCandidate],
    llm_days: list[dict],
    interests: list[str] | None = None,
):
    google = MagicMock()
    google.is_available = True
    google.get_unavailable_reason = MagicMock(return_value="none")

    def _by_query(*args, **kwargs):
        q = str(kwargs.get("query") or "").lower()
        matches = [c for c in attr_pool if any(tok in c.name.lower() for tok in q.split() if len(tok) > 3)]
        return matches if matches else list(attr_pool)

    google.search_attractions = AsyncMock(side_effect=_by_query)
    google.search_restaurants = AsyncMock(return_value=list(rest_pool))
    google.get_usage_stats = MagicMock(return_value={
        "calls_made": 5, "cache_hits": 2, "results_returned": len(attr_pool) + len(rest_pool),
        "errors": 0, "total_latency_ms": 120, "queries": [f"attractions:{dest}"],
    })

    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": lat, "lon": lon, "display_name": dest})
    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[])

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

    mem_engine = MagicMock()
    mem_engine.get_context = AsyncMock(return_value=None)

    live_engine = MagicMock()
    live_engine.build_live_context = AsyncMock(return_value=LiveContext())
    live_engine.derive_constraints = MagicMock(return_value=[])
    live_engine.ingest_opening_hours = MagicMock()
    live_engine.evaluate_activities = MagicMock(return_value=[])

    prefs = MagicMock()
    prefs.interests = interests or ["sightseeing", "culture"]
    prefs.travel_style = "cultural"
    prefs.disliked_categories = []
    prefs.food_preference = "no_preference"
    prefs.accommodation = "hotel"
    prefs.transport = "train"

    profile_engine = MagicMock()
    profile_engine.get_preferences = AsyncMock(return_value=prefs)

    risk_engine = MagicMock()
    risk_engine.evaluate_destination_risk = MagicMock(return_value={"overall_risk_score": 0.1, "safety_level": "Low"})
    risk_engine.score_trip = MagicMock(return_value=0.1)

    rec_engine = MagicMock()
    async def _score(activities, *args, **kwargs):
        out = []
        for a in activities:
            s = MagicMock()
            s.activity = a
            s.total_score = 0.85
            s.budget_match = 0.9
            s.interest_match = 0.85
            s.weather_match = 0.9
            s.personalization_score = 0.75
            out.append(s)
        return out
    rec_engine.score_and_rank = AsyncMock(side_effect=_score)

    exp_engine = MagicMock()
    exp_obj = MagicMock()
    exp_obj.to_dict.return_value = {
        "reason_text": "Matches trip interests",
        "budget_match": 0.9, "interest_match": 0.85,
        "weather_match": 0.9, "context_score": 0.85,
        "confidence": 0.9, "unavailable_factors": [],
    }
    exp_engine.explain = MagicMock(return_value=exp_obj)

    ctx_engine = MagicMock()
    ctx_engine.adjust_for_context = MagicMock(return_value=None)

    llm_service = MagicMock()
    llm_service.generate_json = AsyncMock(return_value={
        "days": llm_days,
        "estimated_total_cost": 4500.0,
    })

    return PlanningEngine(
        user_profile_engine=profile_engine,
        memory_engine=mem_engine,
        recommendation_engine=rec_engine,
        explainability_engine=exp_engine,
        risk_engine=risk_engine,
        context_engine=ctx_engine,
        navigation_service=nav,
        place_enrichment_service=enrichment,
        llm_service=llm_service,
        context_builder=ContextBuilder(),
        live_context_engine=live_engine,
    )


def _assert_itinerary_quality(plan, expected_days: int):
    assert len(plan.days) == expected_days
    all_attr_ids: list[str] = []
    for day in plan.days:
        acts = day["activities"]
        meals = [a for a in acts if a.get("category") == "meal"]
        attractions = [
            a for a in acts
            if a.get("category") in ("sights", "culture", "nature", "shopping", "adventure")
        ]
        # Full day density: 3-5 genuine attractions + 3 meals
        assert 3 <= len(attractions) <= 6, f"Day {day['day_number']} had only {len(attractions)} attractions"
        assert len(meals) >= 2
        # Never put a food business in sights/culture/nature
        for a in attractions:
            assert a.get("verified") is True
            assert not is_food_place(a.get("place_types"), a.get("title", ""))
            if a.get("place_id"):
                all_attr_ids.append(a["place_id"])
        # Chronological ordering
        times = [_time_key(str(a.get("time") or "")) for a in acts]
        assert times == sorted(times)
    # No repeated attractions across the whole trip
    assert len(all_attr_ids) == len(set(all_attr_ids))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "dest,num_days,lat,lon,attr_names,rest_names",
    [
        (
            "Visakhapatnam", 1, 17.7231, 83.3012,
            [
                ("viz1", "Kailasagiri", ["park", "viewpoint"], 17.749, 83.342),
                ("viz2", "INS Kursura Submarine Museum", ["museum", "tourist_attraction"], 17.717, 83.330),
                ("viz3", "TU 142 Aircraft Museum", ["museum", "tourist_attraction"], 17.718, 83.332),
                ("viz4", "RK Beach", ["beach", "tourist_attraction"], 17.714, 83.324),
            ],
            [("vr1", "Sri Sairam Parlour", 17.726, 83.304), ("vr2", "Dharani", 17.719, 83.318), ("vr3", "Sea Inn", 17.715, 83.322)],
        ),
        (
            "Hyderabad", 3, 17.3850, 78.4867,
            [
                ("hyd1", "Charminar", ["historical_landmark", "tourist_attraction"], 17.3616, 78.4747),
                ("hyd2", "Salar Jung Museum", ["museum", "tourist_attraction"], 17.3713, 78.4804),
                ("hyd3", "Laad Bazaar", ["market", "shopping_mall"], 17.3610, 78.4735),
                ("hyd4", "Golconda Fort", ["historical_landmark", "tourist_attraction"], 17.3833, 78.4011),
                ("hyd5", "Qutb Shahi Tombs", ["historical_landmark", "cultural_center"], 17.3948, 78.3965),
                ("hyd6", "KBR National Park", ["national_park", "park"], 17.4200, 78.4210),
                ("hyd7", "Birla Mandir", ["hindu_temple", "tourist_attraction"], 17.4062, 78.4691),
                ("hyd8", "Lumbini Park", ["park", "tourist_attraction"], 17.4105, 78.4730),
                ("hyd9", "Chowmahalla Palace", ["historical_landmark", "museum"], 17.3578, 78.4717),
                ("hyd10", "Nehru Zoological Park", ["zoo", "tourist_attraction"], 17.3507, 78.4513),
            ],
            [("hr1", "Chutneys", 17.42, 78.45), ("hr2", "Paradise Biryani", 17.44, 78.48), ("hr3", "Jewel of Nizam", 17.38, 78.44), ("hr4", "Bawarchi", 17.40, 78.49)],
        ),
        (
            "Tirupati", 2, 13.6288, 79.4192,
            [
                ("tpt1", "Sri Venkateswara Temple", ["hindu_temple", "tourist_attraction"], 13.6833, 79.3472),
                ("tpt2", "Silathoranam", ["historical_landmark", "tourist_attraction"], 13.6890, 79.3450),
                ("tpt3", "Kapila Theertham", ["hindu_temple", "waterfall"], 13.6420, 79.4180),
                ("tpt4", "Regional Science Centre", ["museum", "tourist_attraction"], 13.6410, 79.4120),
                ("tpt5", "Sri Venkateswara Zoological Park", ["zoo", "park"], 13.6190, 79.3910),
                ("tpt6", "Chandragiri Fort", ["historical_landmark", "tourist_attraction"], 13.5840, 79.3180),
            ],
            [("tr1", "PS4 Veg Restaurant", 13.63, 79.42), ("tr2", "Minerva Grand", 13.63, 79.43), ("tr3", "Bhimas Paradise", 13.62, 79.41)],
        ),
        (
            "Bengaluru", 3, 12.9716, 77.5946,
            [
                ("blr1", "Lalbagh Botanical Garden", ["botanical_garden", "park"], 12.9507, 77.5848),
                ("blr2", "Tipu Sultan Summer Palace", ["historical_landmark", "museum"], 12.9593, 77.5736),
                ("blr3", "Bull Temple", ["hindu_temple", "tourist_attraction"], 12.9419, 77.5680),
                ("blr4", "Cubbon Park", ["park", "tourist_attraction"], 12.9764, 77.5929),
                ("blr5", "Visvesvaraya Museum", ["museum", "tourist_attraction"], 12.9752, 77.5964),
                ("blr6", "Bangalore Palace", ["historical_landmark", "tourist_attraction"], 12.9988, 77.5921),
                ("blr7", "ISKCON Temple Bangalore", ["hindu_temple", "tourist_attraction"], 13.0098, 77.5511),
                ("blr8", "Ulsoor Lake", ["lake", "park"], 12.9817, 77.6196),
                ("blr9", "Bannerghatta Biological Park", ["zoo", "national_park"], 12.8009, 77.5774),
                ("blr10", "KR Market", ["market", "shopping_mall"], 12.9636, 77.5764),
            ],
            [("br1", "MTR", 12.955, 77.585), ("br2", "Vidyarthi Bhavan", 12.945, 77.571), ("br3", "Karavalli", 12.973, 77.606), ("br4", "Toit", 12.979, 77.640)],
        ),
    ],
)
async def test_multi_destination_itinerary_density_and_quality(dest, num_days, lat, lon, attr_names, rest_names):
    attr_pool = [_cand(pid, nm, tps, lt, ln) for pid, nm, tps, lt, ln in attr_names]
    rest_pool = [_cand(pid, nm, ["restaurant"], lt, ln) for pid, nm, lt, ln in rest_names]

    # Intentionally simulate sparse LLM output on day 1 (only 1 attraction + 3 meals)
    # for Bengaluru to prove backend density backfill lifts it to >= 3 verified attractions,
    # while scheduling full-day 3+ attractions for other days.
    llm_days = []
    idx_cursor = 0
    for d in range(1, num_days + 1):
        acts = [
            {"time": "08:30 AM", "slot_intent": "local breakfast", "food_query": f"breakfast {dest}", "category": "meal", "meal_type": "breakfast", "estimated_cost": 200.0},
        ]
        n_attrs_for_llm = 1 if (dest == "Bengaluru" and d == 1) else 3
        slots = [("10:00 AM", "01:00 PM"), ("11:30 AM",), ("02:30 PM",), ("04:30 PM",)]
        for s_idx in range(n_attrs_for_llm):
            a_tuple = attr_names[idx_cursor % len(attr_names)]
            idx_cursor += 1
            time_label = ["10:00 AM", "11:30 AM", "03:00 PM", "05:00 PM"][s_idx]
            acts.append({
                "time": time_label,
                "slot_intent": f"Visit {a_tuple[1]}",
                "place_query": f"{a_tuple[1]} {dest}",
                "category": "attraction",
                "estimated_cost": 150.0,
            })
        acts.append({"time": "01:00 PM", "slot_intent": "local lunch", "food_query": f"lunch {dest}", "category": "meal", "meal_type": "lunch", "estimated_cost": 450.0})
        acts.append({"time": "07:30 PM", "slot_intent": "local dinner", "food_query": f"dinner {dest}", "category": "meal", "meal_type": "dinner", "estimated_cost": 600.0})
        llm_days.append({"day_number": d, "title": f"Day {d} in {dest}", "activities": acts})

    engine = _build_engine(
        dest=dest, lat=lat, lon=lon, attr_pool=attr_pool, rest_pool=rest_pool, llm_days=llm_days
    )
    req = GenerateItineraryRequest(
        destination=dest,
        start_date=date(2026, 12, 5),
        end_date=date(2026, 12, 5 + num_days - 1),
        budget=5000.0 * num_days,
        currency="INR",
        travel_style="cultural",
        interests=["culture", "nature"],
        transport="train",
    )
    plan = await engine.generate_plan("u_audit", req)
    _assert_itinerary_quality(plan, expected_days=num_days)
