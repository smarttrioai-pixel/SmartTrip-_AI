"""
Destination Discovery Engine regression & 4-day multi-city tests (mocked):
  1. Validates Google Places API (New) Table A includedTypes (no jain_temple/place_of_worship).
  2. Regression test for Visakhapatnam 16-landmark discovery vs noise filtering
     (Surgical World, Civic Exnora, Telugu Translation Bible Monument, Tea Time)
     and sibling museum deduplication (Sea King / Sea Harrier vs TU-142 / Kursura).
  3. Strict Geoapify verification check (never verified blindly from text match).
  4. Geographical clustering (coastal vs hilltop/excursion zones).
  5. 4-day end-to-end mocked itineraries for Visakhapatnam, Hyderabad, Bengaluru, Tirupati
     verifying DestinationCoverageReport telemetry, travel feasibility, and category accuracy.

Note: External API calls are mocked cleanly since local API keys are absent.
"""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.cognitive.destination_intelligence import (
    cluster_attractions_geographically,
    compute_destination_bounds,
    deduplicate_candidates_smart,
    is_noise_place,
    verify_place_candidate,
)
from app.cognitive.live_context import LiveContext
from app.cognitive.place_consistency import PlaceConsistencyValidator, is_food_place
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.integrations.google_places_provider import ATTRACTION_INCLUDED_TYPES
from app.integrations.place_provider import PlaceCandidate
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import ContextBuilder
from app.services.place_enrichment_service import PlaceEnrichmentService


def _c(
    pid: str,
    name: str,
    types: list[str],
    lat: float,
    lon: float,
    *,
    rating: float | None = 4.5,
    reviews: int | None = 8000,
    source: str = "google",
    address: str | None = "Main Road",
    hours: str = "Mo-Su 09:00-18:00",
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
        business_status="OPERATIONAL",
        distance_m=2000.0,
        source=source,
        website=f"https://example.com/{pid}",
        google_maps_url=f"https://maps.google.com/?cid={pid}",
    )


def _visakhapatnam_16() -> list[PlaceCandidate]:
    return [
        _c("v1", "Kailasagiri", ["park", "observation_deck", "tourist_attraction"], 17.7492, 83.3423, rating=4.5, reviews=45000),
        _c("v2", "RK Beach", ["beach", "tourist_attraction"], 17.7143, 83.3236, rating=4.5, reviews=60000),
        _c("v3", "INS Kursura Submarine Museum", ["museum", "tourist_attraction"], 17.7172, 83.3301, rating=4.6, reviews=32000),
        _c("v4", "TU-142 Aircraft Museum", ["museum", "tourist_attraction"], 17.7180, 83.3318, rating=4.6, reviews=25000),
        _c("v5", "Victory at Sea Memorial", ["historical_landmark", "tourist_attraction"], 17.7165, 83.3292, rating=4.5, reviews=12000),
        _c("v6", "Rushikonda Beach", ["beach", "tourist_attraction"], 17.7825, 83.3853, rating=4.5, reviews=38000),
        _c("v7", "Yarada Beach", ["beach", "tourist_attraction"], 17.6552, 83.2683, rating=4.6, reviews=22000),
        _c("v8", "Tenneti Park", ["park", "beach", "tourist_attraction"], 17.7478, 83.3489, rating=4.5, reviews=19000),
        _c("v9", "Dolphin's Nose Lighthouse", ["observation_deck", "tourist_attraction"], 17.6776, 83.2939, rating=4.5, reviews=14000),
        _c("v10", "Simhachalam Temple", ["hindu_temple", "tourist_attraction"], 17.7663, 83.2505, rating=4.8, reviews=55000),
        _c("v11", "Indira Gandhi Zoological Park", ["zoo", "national_park"], 17.7689, 83.3446, rating=4.4, reviews=29000),
        _c("v12", "Thotlakonda Buddhist Complex", ["historical_landmark", "buddhist_temple"], 17.8260, 83.4090, rating=4.4, reviews=6500),
        _c("v13", "Bavikonda Buddhist Complex", ["historical_landmark", "buddhist_temple"], 17.8350, 83.4210, rating=4.3, reviews=3200),
        _c("v14", "VUDA Park", ["park", "tourist_attraction"], 17.7211, 83.3372, rating=4.3, reviews=15000),
        _c("v15", "Visakha Museum", ["museum", "cultural_center"], 17.7196, 83.3338, rating=4.3, reviews=4800),
        _c("v16", "Bheemili Beach", ["beach", "tourist_attraction"], 17.8902, 83.4552, rating=4.5, reviews=18000),
    ]


# ---------------------------------------------------------------------------
# 1. Table A Google Places Validation (Fixes live HTTP 400 fallback)
# ---------------------------------------------------------------------------

def test_google_places_included_types_are_valid_table_a():
    assert "jain_temple" not in ATTRACTION_INCLUDED_TYPES
    assert "place_of_worship" not in ATTRACTION_INCLUDED_TYPES
    assert {"tourist_attraction", "historical_landmark", "museum", "beach", "observation_deck"}.issubset(
        set(ATTRACTION_INCLUDED_TYPES)
    )


# ---------------------------------------------------------------------------
# 2. Visakhapatnam Discovery Regression: 16 Icons vs Noise & Museum Dedup
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_visakhapatnam_discovery_filters_noise_and_deduplicates_siblings():
    # Include the 16 true landmarks + the exact real-world bad noise/duplicates
    bad_noise = [
        _c("n1", "The Surgical World", ["shopping_mall", "sights"], 17.711, 83.302, rating=None, reviews=None, source="geoapify"),
        _c("n2", "Telugu Translation of the Bible Monument", ["monument", "sights"], 17.714, 83.305, rating=None, reviews=12, source="geoapify"),
        _c("n3", "Civic Exnora Dasapalla Hills", ["park", "sights"], 17.716, 83.308, rating=None, reviews=None, source="geoapify"),
        _c("n4", "Tea Time", ["cafe", "restaurant"], 17.717, 83.310, rating=4.1, reviews=120, source="google"),
        # Sibling/overlapping duplicates
        _c("d1", "Sea Harrier Museum", ["museum", "tourist_attraction"], 17.7181, 83.3319, rating=4.3, reviews=900, source="google"),
        _c("d2", "Ramakrishna Beach Promenade", ["sights"], 17.7144, 83.3237, rating=None, reviews=None, source="geoapify"),
    ]
    pool = _visakhapatnam_16() + bad_noise

    google = MagicMock()
    google.is_available = True
    google.get_unavailable_reason = MagicMock(return_value="none")
    google.search_attractions = AsyncMock(return_value=pool)
    google.search_restaurants = AsyncMock(return_value=[
        _c("r1", "Sea Inn Restaurant", ["restaurant"], 17.715, 83.322, rating=4.4, reviews=3500),
        _c("r2", "Dharani", ["restaurant"], 17.719, 83.318, rating=4.3, reviews=4200),
        _c("r3", "Tea Time", ["cafe", "restaurant"], 17.717, 83.310, rating=4.1, reviews=120),
    ])

    geo = MagicMock()
    geo.search_places = AsyncMock(return_value=[])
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
    settings.GEOAPIFY_API_KEY = "geo"
    svc._settings = settings

    res = await svc.retrieve_destination_candidates(
        destination="Visakhapatnam",
        dest_lat=17.7231,
        dest_lon=83.3012,
        num_days=4,
        boundingbox=["17.55", "17.92", "83.18", "83.47"],
    )

    names = [c.name for c in res["attractions"]]
    cov = res["coverage"]

    # Noise items strictly rejected
    for noise_name in (
        "The Surgical World",
        "Telugu Translation of the Bible Monument",
        "Civic Exnora Dasapalla Hills",
        "Tea Time",
    ):
        assert noise_name not in names

    # Duplicates removed (Sea Harrier near TU-142, Ramakrishna Beach Promenade near RK Beach)
    assert "Sea Harrier Museum" not in names
    assert "Ramakrishna Beach Promenade" not in names
    assert cov["duplicates_removed"] >= 2

    # Key iconic attractions retained (including TU-142 AND INS Kursura as distinct museums!)
    for icon in (
        "Kailasagiri",
        "RK Beach",
        "INS Kursura Submarine Museum",
        "TU-142 Aircraft Museum",
        "Simhachalam Temple",
        "Rushikonda Beach",
        "Yarada Beach",
        "Dolphin's Nose Lighthouse",
    ):
        assert icon in names, f"Missing expected icon: {icon}"

    # Verify Tea Time is NOT picked as coastal seafood dinner
    meal_choice = svc.select_best_from_candidates(
        [
            _c("t1", "Tea Time", ["cafe", "restaurant"], 17.717, 83.310, rating=4.5, reviews=900),
            _c("s1", "Sea Inn Seafood Restaurant", ["restaurant"], 17.715, 83.322, rating=4.3, reviews=3500),
        ],
        is_meal=True,
        title="Coastal seafood dinner",
        destination="Visakhapatnam",
        slot_intent="Coastal seafood dinner",
        category="meal",
        meal_type="dinner",
        food_query="coastal seafood restaurant Visakhapatnam",
    )
    assert meal_choice is not None
    assert meal_choice["matched_place_name"] == "Sea Inn Seafood Restaurant"


# ---------------------------------------------------------------------------
# 3. Strict Geoapify Verification & Geographical Clustering
# ---------------------------------------------------------------------------

def test_geoapify_text_match_not_blindly_verified():
    weak_geo = _c(
        "geo_weak", "Random Roadside Corner", ["sights"], 17.71, 83.31,
        rating=None, reviews=None, source="geoapify", address=None,
    )
    noise_flag, _ = is_noise_place(weak_geo.name, weak_geo.types, source=weak_geo.source, rating=None)
    assert noise_flag is True
    ver, tier, warn = verify_place_candidate(weak_geo, is_meal=False)
    assert ver is False
    assert warn is not None

    # Bounds dynamically expand to cover coastal/regional excursions (~30 km)
    bounds = compute_destination_bounds(17.7231, 83.3012, ["17.55", "17.92", "83.18", "83.47"])
    assert bounds.radius_m >= 25_000


def test_geographical_clustering_groups_visakhapatnam_zones():
    clusters = cluster_attractions_geographically(
        _visakhapatnam_16(),
        num_days=4,
        center_lat=17.7231,
        center_lon=83.3012,
        max_cluster_radius_km=6.0,
    )
    assert len(clusters) >= 3
    all_clustered_names = [p for cl in clusters for p in cl["places"]]
    assert "Kailasagiri" in all_clustered_names
    assert "Simhachalam Temple" in all_clustered_names


# ---------------------------------------------------------------------------
# 4. 4-Day Full-Itinerary Regression Tests across 4 Destinations (Mocked)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "dest,lat,lon,bbox,pool",
    [
        ("Visakhapatnam", 17.7231, 83.3012, ["17.55", "17.92", "83.18", "83.47"], _visakhapatnam_16()),
        (
            "Hyderabad", 17.3850, 78.4867, ["17.25", "17.55", "78.30", "78.62"],
            [
                _c("h1", "Charminar", ["historical_landmark", "tourist_attraction"], 17.3616, 78.4747, reviews=120000),
                _c("h2", "Salar Jung Museum", ["museum"], 17.3713, 78.4804, reviews=65000),
                _c("h3", "Chowmahalla Palace", ["historical_landmark", "museum"], 17.3578, 78.4717, reviews=40000),
                _c("h4", "Laad Bazaar", ["market", "shopping_mall"], 17.3610, 78.4735, reviews=30000),
                _c("h5", "Golconda Fort", ["historical_landmark", "tourist_attraction"], 17.3833, 78.4011, reviews=95000),
                _c("h6", "Qutb Shahi Tombs", ["historical_landmark"], 17.3948, 78.3965, reviews=25000),
                _c("h7", "KBR National Park", ["national_park", "park"], 17.4200, 78.4210, reviews=18000),
                _c("h8", "Birla Mandir", ["hindu_temple"], 17.4062, 78.4691, reviews=48000),
                _c("h9", "Lumbini Park", ["park", "tourist_attraction"], 17.4105, 78.4730, reviews=31000),
                _c("h10", "Hussain Sagar Lake", ["lake", "tourist_attraction"], 17.4239, 78.4738, reviews=55000),
                _c("h11", "Nehru Zoological Park", ["zoo", "national_park"], 17.3507, 78.4513, reviews=70000),
                _c("h12", "Nizam Museum", ["museum"], 17.3673, 78.4810, reviews=9000),
                _c("h13", "Shilparamam Cultural Village", ["cultural_center", "market"], 17.4526, 78.3782, reviews=35000),
                _c("h14", "Botanical Garden Kondapur", ["botanical_garden", "park"], 17.4590, 78.3638, reviews=19000),
            ],
        ),
        (
            "Bengaluru", 12.9716, 77.5946, ["12.80", "13.12", "77.45", "77.75"],
            [
                _c("b1", "Lalbagh Botanical Garden", ["botanical_garden", "park"], 12.9507, 77.5848, reviews=90000),
                _c("b2", "Tipu Sultan Summer Palace", ["historical_landmark", "museum"], 12.9593, 77.5736, reviews=28000),
                _c("b3", "Bull Temple", ["hindu_temple"], 12.9419, 77.5680, reviews=36000),
                _c("b4", "Cubbon Park", ["park", "tourist_attraction"], 12.9764, 77.5929, reviews=95000),
                _c("b5", "Visvesvaraya Museum", ["museum"], 12.9752, 77.5964, reviews=42000),
                _c("b6", "Bangalore Palace", ["historical_landmark", "tourist_attraction"], 12.9988, 77.5921, reviews=68000),
                _c("b7", "ISKCON Temple Bangalore", ["hindu_temple"], 13.0098, 77.5511, reviews=85000),
                _c("b8", "Ulsoor Lake", ["lake", "park"], 12.9817, 77.6196, reviews=22000),
                _c("b9", "National Gallery of Modern Art", ["art_gallery", "museum"], 12.9896, 77.5881, reviews=14000),
                _c("b10", "Bannerghatta Biological Park", ["zoo", "national_park"], 12.8009, 77.5774, reviews=74000),
                _c("b11", "Commercial Street", ["market", "shopping_mall"], 12.9822, 77.6083, reviews=45000),
                _c("b12", "Sankey Tank", ["lake", "park"], 13.0102, 77.5740, reviews=25000),
                _c("b13", "HAL Aerospace Museum", ["museum"], 12.9547, 77.6808, reviews=27000),
                _c("b14", "KR Market", ["market"], 12.9636, 77.5764, reviews=39000),
            ],
        ),
        (
            "Tirupati", 13.6288, 79.4192, ["13.55", "13.72", "79.30", "79.52"],
            [
                _c("t1", "Sri Venkateswara Temple", ["hindu_temple", "tourist_attraction"], 13.6833, 79.3472, reviews=150000),
                _c("t2", "Silathoranam", ["historical_landmark", "tourist_attraction"], 13.6890, 79.3450, reviews=16000),
                _c("t3", "Akasa Ganga Waterfall", ["waterfall", "tourist_attraction"], 13.6960, 79.3440, reviews=12000),
                _c("t4", "Papavinasam Dam", ["lake", "tourist_attraction"], 13.7090, 79.3420, reviews=14000),
                _c("t5", "Kapila Theertham", ["hindu_temple", "waterfall"], 13.6420, 79.4180, reviews=28000),
                _c("t6", "ISKCON Tirupati", ["hindu_temple"], 13.6418, 79.4195, reviews=21000),
                _c("t7", "Regional Science Centre Tirupati", ["museum"], 13.6410, 79.4120, reviews=9500),
                _c("t8", "Sri Govindaraja Swamy Temple", ["hindu_temple"], 13.6305, 79.4165, reviews=34000),
                _c("t9", "Sri Venkateswara Zoological Park", ["zoo", "national_park"], 13.6190, 79.3910, reviews=24000),
                _c("t10", "Chandragiri Fort", ["historical_landmark", "museum"], 13.5840, 79.3180, reviews=18000),
                _c("t11", "Sri Padmavathi Ammavari Temple", ["hindu_temple"], 13.6062, 79.4508, reviews=45000),
                _c("t12", "Talakona Waterfall", ["waterfall", "national_park"], 13.8120, 79.2150, reviews=11000),
            ],
        ),
    ],
)
async def test_four_day_destination_itineraries_coverage_and_clustering(dest, lat, lon, bbox, pool):
    # Inject city-agnostic noise & sibling duplicates to ensure end-to-end filtering holds
    pool_with_noise = list(pool) + [
        _c("nz1", "Surgical Supply Center", ["shopping_mall"], lat + 0.005, lon + 0.005, rating=None, reviews=None, source="geoapify"),
        _c("nz2", "Tea Time", ["cafe", "restaurant"], lat + 0.002, lon + 0.002, rating=4.0, reviews=100, source="google"),
    ]
    rests = [
        _c("r1", f"{dest} Breakfast Tiffins", ["cafe", "restaurant"], lat, lon),
        _c("r2", f"{dest} Heritage Dining", ["restaurant"], lat + 0.01, lon),
        _c("r3", f"{dest} Spice Kitchen", ["restaurant"], lat, lon + 0.01),
        _c("r4", f"{dest} Coastal Flavours", ["restaurant"], lat - 0.01, lon),
        _c("r5", "Tea Time", ["cafe"], lat + 0.002, lon + 0.002),
    ]

    google = MagicMock()
    google.is_available = True
    google.get_unavailable_reason = MagicMock(return_value="none")

    def _by_q(*args, **kwargs):
        q = str(kwargs.get("query") or "").lower().replace(dest.lower(), "")
        if "attractions in" in str(kwargs.get("query") or "").lower():
            return pool_with_noise
        hits = [c for c in pool_with_noise if any(tok in c.name.lower() for tok in q.split() if len(tok) > 3)]
        return hits if hits else pool_with_noise

    google.search_attractions = AsyncMock(side_effect=_by_q)
    google.search_restaurants = AsyncMock(return_value=rests)
    google.get_usage_stats = MagicMock(return_value={
        "calls_made": 10, "cache_hits": 4, "results_returned": len(pool_with_noise),
        "errors": 0, "total_latency_ms": 180, "queries": [dest],
    })

    nav = MagicMock()
    nav.geocode = AsyncMock(return_value={"lat": lat, "lon": lon, "display_name": dest, "boundingbox": bbox})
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

    mem = MagicMock()
    mem.get_context = AsyncMock(return_value=None)
    live = MagicMock()
    live.build_live_context = AsyncMock(return_value=LiveContext())
    live.derive_constraints = MagicMock(return_value=[])
    live.ingest_opening_hours = MagicMock()
    live.evaluate_activities = MagicMock(return_value=[])

    prefs = MagicMock()
    prefs.interests = ["culture", "nature", "history"]
    prefs.travel_style = "cultural"
    prefs.disliked_categories = []
    prefs.food_preference = "no_preference"
    prefs.accommodation = "hotel"
    prefs.transport = "train"
    prof = MagicMock()
    prof.get_preferences = AsyncMock(return_value=prefs)

    risk = MagicMock()
    risk.evaluate_destination_risk = MagicMock(return_value={"overall_risk_score": 0.1, "safety_level": "Low"})
    risk.score_trip = MagicMock(return_value=0.1)

    rec = MagicMock()
    async def _score(activities, *args, **kwargs):
        out = []
        for a in activities:
            s = MagicMock()
            s.activity = a
            s.total_score = 0.85
            s.budget_match = 0.9
            s.interest_match = 0.85
            s.weather_match = 0.9
            s.personalization_score = 0.8
            out.append(s)
        return out
    rec.score_and_rank = AsyncMock(side_effect=_score)

    exp = MagicMock()
    eobj = MagicMock()
    eobj.to_dict.return_value = {
        "reason_text": "Verified interest fit", "budget_match": 0.9, "interest_match": 0.85,
        "weather_match": 0.9, "context_score": 0.85, "confidence": 0.9, "unavailable_factors": [],
    }
    exp.explain = MagicMock(return_value=eobj)
    ctx_eng = MagicMock()
    ctx_eng.adjust_for_context = MagicMock(return_value=None)

    # Mock LLM choosing 3 distinct attractions + 3 meals across 4 days
    llm_days = []
    for d in range(4):
        day_attrs = [pool[(d * 3 + k) % len(pool)] for k in range(3)]
        llm_days.append({
            "day_number": d + 1,
            "title": f"Day {d + 1} Exploring {dest}",
            "activities": [
                {"time": "08:30 AM", "slot_intent": "local breakfast", "food_query": f"breakfast {dest}", "category": "meal", "meal_type": "breakfast", "estimated_cost": 200.0},
                {"time": "09:45 AM", "slot_intent": f"Visit {day_attrs[0].name}", "place_query": f"{day_attrs[0].name} {dest}", "category": "attraction", "estimated_cost": 100.0},
                {"time": "11:30 AM", "slot_intent": f"Visit {day_attrs[1].name}", "place_query": f"{day_attrs[1].name} {dest}", "category": "attraction", "estimated_cost": 100.0},
                {"time": "01:00 PM", "slot_intent": "local lunch", "food_query": f"lunch {dest}", "category": "meal", "meal_type": "lunch", "estimated_cost": 450.0},
                {"time": "03:00 PM", "slot_intent": f"Visit {day_attrs[2].name}", "place_query": f"{day_attrs[2].name} {dest}", "category": "attraction", "estimated_cost": 150.0},
                {"time": "07:30 PM", "slot_intent": "local dinner", "food_query": f"coastal dinner {dest}", "category": "meal", "meal_type": "dinner", "estimated_cost": 600.0},
            ],
        })

    llm = MagicMock()
    llm.generate_json = AsyncMock(return_value={"days": llm_days, "estimated_total_cost": 12000.0})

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
        destination=dest,
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 13),
        budget=20000.0,
        currency="INR",
        travel_style="cultural",
        interests=["culture", "nature"],
        transport="train",
    )

    plan = await engine.generate_plan("u_4day", req)
    assert len(plan.days) == 4

    seen_pids: set[str] = set()
    for day in plan.days:
        acts = day["activities"]
        attrs = [a for a in acts if a.get("category") != "meal"]
        meals = [a for a in acts if a.get("category") == "meal"]
        assert len(attrs) >= 3
        assert len(meals) >= 2
        for a in attrs:
            assert a.get("verified") is True
            assert not is_food_place(a.get("place_types"), a.get("title", ""))
            assert "Surgical" not in a.get("title", "")
            assert a["place_id"] not in seen_pids
            seen_pids.add(a["place_id"])
        for m in meals:
            if m.get("meal_type") in ("lunch", "dinner"):
                assert "Tea Time" not in m.get("title", "")

    trace = plan.cognitive_context.provider_trace
    cov = trace["coverage"]
    assert cov["major_attractions_discovered"] >= 12
    assert cov["major_attractions_verified"] >= 12
    assert cov["attractions_selected"] >= 12
    assert cov["google_results"] >= 12
    assert cov["attractions_rejected"] >= 1
    assert len(trace["geo_clusters"]) >= 2
    assert sum(cov["final_category_distribution"].values()) >= 20
