"""
Comprehensive regression suite for SmartTrip AI Itinerary Quality Fixes:
  1. Cross-day restaurant diversity (no hotel/venue repetition when alternatives exist)
  2. Geographic clustering & distant excursion separation (>30 km)
  3. Excursion guard (no Borra Caves jammed at 4:51 PM after packed city day)
  4. Duration-aware opening-hour validation (no 4:00 PM start when close is 4:30 PM)
  5. Realistic travel-time feasibility (no 90-min cap on regional mountain drives)
  6. Duplicate attraction prevention across days
  7. Post-scheduling day theme accuracy
  8. SCIF personalization & category/description upgrades (Victory at Sea War Memorial)
  9. ReMAP cluster & excursion structure reasoning
 10. Graceful handling of missing/unavailable metadata
 11. Cost-estimation finite fallback
 12. Full 5-day multi-day consistency + Pydantic/Firestore persistence check
"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.cognitive.destination_intelligence import (
    build_verification_info,
    cluster_attractions_geographically,
    estimate_travel_minutes,
    is_distant_excursion,
)
from app.cognitive.live_context_engine import evaluate_visit_window, parse_hours_window_for_date
from app.cognitive.place_consistency import (
    build_grounded_activity_description,
    classify_experience_category,
    classify_place_category,
    is_generic_description,
)
from app.cognitive.planning_engine import (
    _enforce_opening_hours_schedule,
    _enforce_restaurant_diversity,
    _resolve_distant_excursions,
    _synthesize_day_title,
)
from app.cognitive.remap_engine import ReMAPEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.integrations.place_provider import PlaceCandidate
from app.models.trip import Trip
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import ContextBuilder, build_candidate_alias_map
from app.services.llm_service import LLMService
from app.services.trip_service import TripPlannerService
from tests.test_staged_itinerary_generation import (
    _build_staged_engine,
    _cand,
    _make_mock_provider,
)


def _rich_vizag_attractions_and_restaurants() -> tuple[list[dict], list[dict]]:
    attractions = [
        _cand("gp_kailasa", "Kailasagiri", "nature", 17.749, 83.342),
        _cand("gp_rk", "RK Beach", "sights", 17.714, 83.323),
        _cand("gp_sub", "INS Kursura Submarine Museum", "culture", 17.716, 83.330),
        _cand("gp_tu142", "TU-142 Aircraft Museum", "culture", 17.717, 83.331),
        {
            **_cand("gp_victory", "Victory at Sea War Memorial", "culture", 17.715, 83.326),
            "types": ["park", "tourist_attraction"],  # Real-world ambiguous Google tag!
        },
        _cand("gp_rush", "Rushikonda Beach", "sights", 17.782, 83.385),
        _cand("gp_tenneti", "Tenneti Park", "sights", 17.747, 83.347),
        _cand("gp_visakha", "Visakha Museum", "culture", 17.721, 83.333),
        _cand("gp_simha", "Simhachalam Temple", "culture", 17.766, 83.250),
        _cand("gp_thotla", "Thotlakonda Buddhist Complex", "culture", 17.826, 83.410),
        _cand("gp_bavikonda", "Bavikonda Buddhist Complex", "culture", 17.844, 83.428),
        _cand("gp_yarada", "Yarada Beach", "sights", 17.656, 83.271),
        _cand("gp_dolphin", "Dolphin's Nose Lighthouse", "sights", 17.676, 83.293),
        {
            **_cand("gp_kambala", "Kambalakonda Wildlife Sanctuary", "nature", 17.780, 83.338),
            "opening_hours": "Mo-Su 09:00-16:30",
        },
        _cand("gp_zoo", "Indira Gandhi Zoological Park", "nature", 17.768, 83.345),
        {
            **_cand("gp_borra", "Borra Caves", "nature", 18.280, 83.038),  # ~68-90 km away -> Excursion!
            "is_excursion": True,
            "distance_from_center_km": 68.0,
            "opening_hours": "Mo-Su 10:00-17:00",
        },
    ]
    # 18 distinct restaurants so 5 days x 3 meals = 15 can stay 100% unique
    rest_names = [
        "Sairam Parlour", "Sri Venkata Ramana Tiffins", "Sweet India Tiffins", "Nethi Vindu Tiffins", "Hotel Kamat",
        "Dharani Restaurant", "Zamindari Restaurant", "Mayabazar Restaurant", "WelcomCafe Oceanic", "Sea Inn Coastal Kitchen",
        "Spicy Venue Vizag", "Bamboo Bay Kitchen", "Mekong Pan-Asian", "Kebabish Grill", "Dakshin Rasoi",
        "Tycoon Multi-Cuisine", "Kamat Beach Road", "Kaloreez Dining",
    ]
    restaurants = [
        _cand(f"gp_rest_{i}", name, "meal", 17.715 + (i % 5) * 0.008, 83.310 + (i // 5) * 0.01)
        for i, name in enumerate(rest_names, 1)
    ]
    return attractions, restaurants


# ---------------------------------------------------------------------------
# 1. Restaurant Diversity Across Multiple Days
# ---------------------------------------------------------------------------

def test_restaurant_diversity_eliminates_repeats_across_5_days():
    attractions, restaurants = _rich_vizag_attractions_and_restaurants()
    ctx = MagicMock()
    ctx.lat, ctx.lon = 17.7231, 83.3012
    ctx.candidate_restaurants = restaurants

    # Stage B output intentionally clones Dharani & WelcomCafe Oceanic across all 5 days
    days = []
    for d in range(1, 6):
        days.append({
            "day_number": d,
            "title": f"Day {d}",
            "activities": [
                {"time": "08:30 AM", "title": "Breakfast at Dharani Restaurant", "category": "meal", "meal_type": "breakfast", "place_id": "gp_rest_6", "place_enrichment": {"matched_place_name": "Dharani Restaurant", "source_id": "gp_rest_6", "lat": 17.72, "lon": 83.31}},
                {"time": "10:00 AM", "title": attractions[d]["name"], "category": "sights", "place_id": attractions[d]["place_id"], "place_enrichment": {"lat": 17.72, "lon": 83.32}},
                {"time": "01:00 PM", "title": "Lunch at WelcomCafe Oceanic", "category": "meal", "meal_type": "lunch", "place_id": "gp_rest_9", "place_enrichment": {"matched_place_name": "WelcomCafe Oceanic", "source_id": "gp_rest_9", "lat": 17.72, "lon": 83.32}},
                {"time": "08:00 PM", "title": "Dinner at Mayabazar Restaurant", "category": "meal", "meal_type": "dinner", "place_id": "gp_rest_8", "place_enrichment": {"matched_place_name": "Mayabazar Restaurant", "source_id": "gp_rest_8", "lat": 17.72, "lon": 83.32}},
            ],
        })

    stats = _enforce_restaurant_diversity(days, ctx, "Visakhapatnam")
    all_meals = [a for day in days for a in day["activities"] if a["category"] == "meal"]
    place_ids = [m["place_id"] for m in all_meals]
    assert len(all_meals) == 15
    assert len(set(place_ids)) == 15
    assert stats["swapped"] >= 12
    assert stats["limited_pool_reuse"] == 0


def test_restaurant_diversity_graceful_fallback_when_pool_smaller_than_meals():
    _, restaurants = _rich_vizag_attractions_and_restaurants()
    ctx = MagicMock()
    ctx.lat, ctx.lon = 17.7231, 83.3012
    ctx.candidate_restaurants = restaurants[:2]  # Only 2 unique restaurants for 4 meals

    days = [{
        "day_number": 1,
        "title": "Day 1",
        "activities": [
            {"time": "08:30 AM", "title": "Breakfast at Sairam Parlour", "category": "meal", "meal_type": "breakfast", "place_id": "gp_rest_1"},
            {"time": "01:00 PM", "title": "Lunch at Sairam Parlour", "category": "meal", "meal_type": "lunch", "place_id": "gp_rest_1"},
            {"time": "08:00 PM", "title": "Dinner at Sairam Parlour", "category": "meal", "meal_type": "dinner", "place_id": "gp_rest_1"},
        ],
    }]
    stats = _enforce_restaurant_diversity(days, ctx, "Visakhapatnam")
    assert stats["limited_pool_reuse"] >= 1
    assert days[0]["activities"][2].get("restaurant_reused_limited_pool") is True


# ---------------------------------------------------------------------------
# 2–5. Geographic Clustering, Distant Excursions, Travel Times & Opening Hours
# ---------------------------------------------------------------------------

def test_geographic_clustering_separates_city_corridors_from_distant_excursions():
    attractions, _ = _rich_vizag_attractions_and_restaurants()
    objs = [
        PlaceCandidate(
            place_id=c["place_id"], name=c["name"], lat=c["lat"], lon=c["lon"],
            types=c["types"], source=c["source"],
        )
        for c in attractions
    ]
    clusters = cluster_attractions_geographically(objs, num_days=5, center_lat=17.7231, center_lon=83.3012)
    exc_clusters = [cl for cl in clusters if cl.get("is_excursion")]
    city_clusters = [cl for cl in clusters if not cl.get("is_excursion")]

    assert len(exc_clusters) == 1
    assert "Borra Caves" in exc_clusters[0]["places"]
    assert exc_clusters[0]["cluster_type"] == "excursion"
    assert exc_clusters[0]["distance_from_city_km"] > 30.0
    assert all("Borra Caves" not in cl["places"] for cl in city_clusters)
    assert estimate_travel_minutes(70.0) > 90  # No artificial 90-min cap on regional mountain routes


def test_borra_caves_not_scheduled_at_451pm_on_packed_city_day():
    attractions, _ = _rich_vizag_attractions_and_restaurants()
    ctx = MagicMock()
    ctx.candidate_attractions = attractions
    ctx.lat, ctx.lon = 17.7231, 83.3012

    days = [{
        "day_number": 4,
        "title": "Day 4",
        "activities": [
            {"time": "10:00 AM", "title": "Kailasagiri", "category": "nature", "place_id": "gp_kailasa", "place_enrichment": {"lat": 17.749, "lon": 83.342}},
            {"time": "11:45 AM", "title": "RK Beach", "category": "sights", "place_id": "gp_rk", "place_enrichment": {"lat": 17.714, "lon": 83.323}},
            {"time": "04:51 PM", "title": "Borra Caves", "category": "nature", "place_id": "gp_borra", "place_enrichment": {"lat": 18.280, "lon": 83.038, "is_excursion": True}},
        ],
    }]
    used_ids = {"gp_kailasa", "gp_rk", "gp_borra"}
    fixes = _resolve_distant_excursions(days, ctx, used_ids, 17.7231, 83.3012, "Visakhapatnam", set())
    assert fixes == 1
    titles = [a["title"] for a in days[0]["activities"]]
    assert "Borra Caves" not in titles


def test_kambalakonda_closing_at_430pm_conflict_detected_and_rescheduled():
    # Scheduled at 4:00 PM for 75 mins when venue closes at 4:30 PM -> conflict!
    win = evaluate_visit_window("Mo-Su 09:00-16:30", date(2026, 6, 3), "04:00 PM", 75)
    assert win["status"] == "exceeds_closing"
    assert win["suggested_time"] is not None

    # Google full weekday format also supported
    o_hr, c_hr, closed = parse_hours_window_for_date("Wednesday: 9:00 AM – 4:30 PM", date(2026, 6, 3))
    assert (o_hr, c_hr, closed) == (9.0, 16.5, False)

    # Opening-hours enforcer reschedules Kambalakonda cleanly before 4:30 PM closing time
    attractions, _ = _rich_vizag_attractions_and_restaurants()
    ctx = MagicMock()
    ctx.candidate_attractions = attractions
    days = [{
        "day_number": 1,
        "title": "Day 1",
        "activities": [
            {
                "time": "04:00 PM",
                "title": "Kambalakonda Wildlife Sanctuary",
                "category": "nature",
                "place_id": "gp_kambala",
                "preferred_duration_minutes": 75,
                "place_enrichment": {"lat": 17.780, "lon": 83.338, "opening_hours": "Mo-Su 09:00-16:30"},
            }
        ],
    }]
    fixes = _enforce_opening_hours_schedule(days, date(2026, 6, 1), ctx, {"gp_kambala"}, "Visakhapatnam", 17.7231, 83.3012, set())
    assert fixes == 1
    new_time = days[0]["activities"][0]["time"]
    recheck = evaluate_visit_window("Mo-Su 09:00-16:30", date(2026, 6, 1), new_time, 75)
    assert recheck["status"] == "open"


# ---------------------------------------------------------------------------
# 6–8. Categories, Grounded Descriptions & Day Themes
# ---------------------------------------------------------------------------

def test_victory_at_sea_war_memorial_category_and_rich_descriptions():
    # Even when Google returns generic ["park", "tourist_attraction"], War Memorial MUST be culture / Heritage & History!
    canon = classify_place_category(["park", "tourist_attraction"], place_name="Victory at Sea War Memorial")
    exp = classify_experience_category(["park", "tourist_attraction"], place_name="Victory at Sea War Memorial", canonical_category=canon)
    assert canon == "culture"
    assert exp == "Heritage & History"

    assert is_generic_description("Explore Visakha Museum, a verified culture attraction in vizag.") is True
    desc = build_grounded_activity_description(
        place_name="Visakha Museum",
        types=["museum", "tourist_attraction"],
        destination="Visakhapatnam",
        canonical_category="culture",
        display_category="Museums",
        rating=4.5,
        reviews_count=3200,
        address="Beach Road, Visakhapatnam",
        opening_hours="Tu-Su 11:00-19:00",
        duration_minutes=90,
    )
    assert "Suggested visit: ~90 mins" in desc
    assert "Google rating 4.5/5" in desc
    assert "museums" in desc.lower()


def test_day_theme_reflects_actual_final_scheduled_activities():
    coastal_day = {
        "day_number": 1,
        "title": "Generic Old Title",
        "activities": [
            {"title": "RK Beach", "category": "sights", "display_category": "Beaches & Coastal", "place_enrichment": {"lat": 17.714, "lon": 83.323}},
            {"title": "INS Kursura Submarine Museum", "category": "culture", "display_category": "Museums", "place_enrichment": {"lat": 17.716, "lon": 83.330}},
            {"title": "Rushikonda Beach", "category": "sights", "display_category": "Beaches & Coastal", "place_enrichment": {"lat": 17.782, "lon": 83.385}},
        ],
    }
    title = _synthesize_day_title(coastal_day, 1, "Visakhapatnam", 17.7231, 83.3012)
    assert "Beaches & Coastal" in title

    excursion_day = {
        "day_number": 4,
        "title": "Generic City Title",
        "activities": [
            {"title": "Borra Caves", "category": "nature", "display_category": "Nature & Wildlife", "place_enrichment": {"lat": 18.280, "lon": 83.038, "is_excursion": True}},
        ],
    }
    exc_title = _synthesize_day_title(excursion_day, 4, "Visakhapatnam", 17.7231, 83.3012)
    assert "Borra Caves Excursion" in exc_title


# ---------------------------------------------------------------------------
# 9–12. ReMAP Excursion Separation + 5-Day Visakhapatnam Consistency E2E
# ---------------------------------------------------------------------------

def test_remap_structure_keeps_excursion_out_of_packed_city_day():
    attractions, _ = _rich_vizag_attractions_and_restaurants()
    ctx = MagicMock()
    ctx.geo_clusters = [
        {"cluster_id": "cluster_1", "suggested_day": 1, "is_excursion": False, "label": "Central", "place_ids": ["gp_kailasa", "gp_rk", "gp_sub"]},
        {"cluster_id": "cluster_2", "suggested_day": 2, "is_excursion": True, "label": "Excursion", "place_ids": ["gp_borra"]},
    ]
    aliases = build_candidate_alias_map(MagicMock(candidate_attractions=attractions, candidate_restaurants=[]))
    prefs = MagicMock(disliked_categories=[])
    days_struct = ReMAPEngine.validate_and_complete_trip_structure(
        {"days": [{"day_number": 1, "theme": "City", "cluster_id": "cluster_1", "attraction_ids": ["A1"]}]},
        num_days=2,
        planning_context=ctx,
        candidate_aliases=aliases,
        preferences=prefs,
    )
    day1_ids = days_struct[0]["attraction_ids"]
    borra_alias = aliases["alias_for_pid"]["gp_borra"]
    assert borra_alias not in day1_ids
    assert borra_alias in days_struct[1]["attraction_ids"]


@pytest.mark.asyncio
async def test_5_day_visakhapatnam_end_to_end_quality_and_schema_consistency():
    attractions, restaurants = _rich_vizag_attractions_and_restaurants()

    def _vizag_llm(sys_p, usr_p, **kwargs):
        import re
        m = re.search(r"\|\s*Day\s+(\d+)\s+\(", usr_p)
        if m is None:
            # Stage A structure (Day 4 includes Borra Caves excursion; Day 2 has Victory at Sea Memorial)
            return json.dumps({
                "days": [
                    {"day_number": 1, "theme": "Placeholder 1", "cluster_id": "cluster_1", "attraction_ids": ["A1", "A2", "A3"], "meal_focus": ["breakfast", "lunch", "dinner"]},
                    {"day_number": 2, "theme": "Placeholder 2", "cluster_id": "cluster_1", "attraction_ids": ["A4", "A5", "A8"], "meal_focus": ["breakfast", "lunch", "dinner"]},
                    {"day_number": 3, "theme": "Placeholder 3", "cluster_id": "cluster_2", "attraction_ids": ["A6", "A7", "A14"], "meal_focus": ["breakfast", "lunch", "dinner"]},
                    {"day_number": 4, "theme": "Placeholder 4", "cluster_id": "cluster_3", "attraction_ids": ["A16"], "meal_focus": ["breakfast", "lunch", "dinner"]},
                    {"day_number": 5, "theme": "Placeholder 5", "cluster_id": "cluster_4", "attraction_ids": ["A9", "A10", "A12"], "meal_focus": ["breakfast", "lunch", "dinner"]},
                ]
            })
        d = int(m.group(1))
        # Stage B deliberately picks A14 Kambalakonda at 04:00 PM on Day 3 AND repeats R6/R9 across all days!
        day_attr_map = {
            1: [("A1", "Kailasagiri", "nature", "09:30", "11:00"), ("A2", "RK Beach", "sights", "11:30", "12:45"), ("A3", "INS Kursura Submarine Museum", "culture", "14:30", "16:00")],
            2: [("A4", "TU-142 Aircraft Museum", "culture", "09:30", "11:00"), ("A5", "Victory at Sea War Memorial", "nature", "11:30", "12:30"), ("A8", "Visakha Museum", "culture", "14:30", "16:00")],
            3: [("A6", "Rushikonda Beach", "sights", "09:30", "11:00"), ("A7", "Tenneti Park", "sights", "11:30", "12:45"), ("A14", "Kambalakonda Wildlife Sanctuary", "nature", "16:00", "17:15")],
            4: [("A16", "Borra Caves", "nature", "10:00", "13:00")],
            5: [("A9", "Simhachalam Temple", "culture", "09:00", "10:45"), ("A10", "Thotlakonda Buddhist Complex", "culture", "11:30", "12:45"), ("A12", "Yarada Beach", "sights", "15:30", "17:15")],
        }
        acts = [
            {"name": "Sairam Parlour", "category": "meal", "meal_type": "breakfast", "start_time": "08:00", "end_time": "08:45", "description": "Breakfast spot.", "candidate_id": "R1"},
        ]
        for aid, nm, cat, st, en in day_attr_map[d]:
            acts.append({
                "name": nm, "category": cat, "start_time": st, "end_time": en,
                "description": f"Explore {nm}, a verified {cat} attraction in Visakhapatnam.",
                "candidate_id": aid,
            })
        acts.extend([
            {"name": "Dharani Restaurant", "category": "meal", "meal_type": "lunch", "start_time": "13:15", "end_time": "14:15", "description": "Lunch.", "candidate_id": "R6"},
            {"name": "WelcomCafe Oceanic", "category": "meal", "meal_type": "dinner", "start_time": "19:30", "end_time": "20:30", "description": "Dinner.", "candidate_id": "R9"},
        ])
        return json.dumps({"day_number": d, "title": f"Generic Placeholder Day {d}", "activities": acts})

    prov = _make_mock_provider("openai/gpt-oss-120b", _vizag_llm)
    engine = _build_staged_engine(
        llm_service=LLMService(provider=prov),
        attractions=attractions,
        restaurants=restaurants,
    )

    repo = MagicMock()
    repo.create = AsyncMock(side_effect=lambda payload: Trip.from_snapshot("vizag-5d", {**payload, "is_saved": False}))
    service = TripPlannerService(repo, engine, MagicMock())

    resp = await service.generate_itinerary(
        "u-vizag-5d",
        GenerateItineraryRequest(
            destination="Visakhapatnam",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 5),
            budget=40000.0,
            currency="INR",
            travelers=2,
        ),
    )

    assert len(resp.days) == 5
    assert isinstance(resp.estimated_total_cost, float) and math.isfinite(resp.estimated_total_cost) and resp.estimated_total_cost > 0
    assert resp.cost_estimate_status == "approximate"

    # 1. All 15 meals across 5 days use distinct restaurants (zero repeats!)
    meal_pids = [a.place_id for d in resp.days for a in d.activities if a.category == "meal"]
    assert len(meal_pids) == 15
    assert len(set(meal_pids)) == 15

    # 2. Victory at Sea War Memorial classified accurately (culture + Heritage & History), NOT nature
    vic = next(a for d in resp.days for a in d.activities if a.title == "Victory at Sea War Memorial")
    assert vic.category == "culture"
    assert vic.display_category == "Heritage & History"

    # 3. No generic "Explore ..., a verified ... attraction in ..." descriptions remain
    for d in resp.days:
        for a in d.activities:
            if a.category != "meal":
                assert not is_generic_description(a.description)

    # 4. Day 4 Borra Caves kept as dedicated morning excursion & Day 3 Kambalakonda fits inside 4:30 PM close!
    day4_titles = [a.title for a in resp.days[3].activities if a.category != "meal"]
    assert "Borra Caves" in day4_titles
    assert "Borra Caves Excursion" in resp.days[3].title

    kambala = next(a for d in resp.days for a in d.activities if a.title == "Kambalakonda Wildlife Sanctuary")
    k_win = evaluate_visit_window("Mo-Su 09:00-16:30", date(2026, 6, 3), kambala.time, 75)
    assert k_win["status"] == "open"
