"""
Comprehensive availability-first opening-hours and schedule validation tests.

Covers all 15 required scenarios:
 1. Museum opening at 10:00 AM (no 9:30 AM scheduling).
 2. Attraction opening at 2:00 PM (TU-142 pattern — never placed at 9:45 AM).
 3. Attraction closing at 5:00 PM (Zoo pattern — never placed at 5:45 PM or past close).
 4. Restaurant split hours (12:00 PM-4:00 PM, 7:00 PM-11:00 PM).
 5. Temple multiple daily sessions (4 intervals).
 6. Overnight operating hours (10:00 PM-2:00 AM).
 7. Weekly closing days (Monday Closed / Tu-Su OSM).
 8. Date-specific special closures (Google specialDays & Temporarily Closed).
 9. Unknown/missing opening hours (never fabricated as Confirmed Open).
10. India timezone conversion (Asia/Kolkata).
11. Travel time + buffer causing a missed closing window.
12. Activity duration exceeding closing time.
13. Restaurant lunch vs dinner session scheduling.
14. Valid schedules NOT falsely rejected (House of Spice 7:29 PM, Mayabazar 7:00 PM).
15. Multi-day availability-first scheduling & strict invariants + TripResponse validation.
"""
from datetime import date, datetime, timezone

from app.cognitive.live_context import LiveContext
from app.cognitive.live_context_engine import (
    AVAILABILITY_CONFIRMED_CLOSED,
    AVAILABILITY_CONFIRMED_OPEN,
    AVAILABILITY_HOURS_UNAVAILABLE,
    AVAILABILITY_TEMPORARILY_CLOSED,
    AVAILABILITY_UNKNOWN,
    LiveContextEngine,
    convert_to_destination_datetime,
    evaluate_visit_window,
    get_destination_timezone_name,
    parse_open_intervals_for_date,
)
from app.cognitive.planning_engine import (
    _enforce_opening_hours_schedule,
    _parse_time_to_minutes,
)
from app.integrations.google_places_provider import _parse_opening_hours_metadata
from app.schemas.trip import TripResponse


def _make_ctx(attractions=None, restaurants=None):
    class _Ctx:
        candidate_attractions = attractions or []
        candidate_restaurants = restaurants or []
    return _Ctx()


# 1. Museum opening at 10:00 AM
def test_01_museum_10am_rescheduled_not_930am():
    hours = "Monday: 10:00 AM – 8:00 PM; Tuesday: 10:00 AM – 8:00 PM"
    mon = date(2026, 6, 15)  # Monday
    win_early = evaluate_visit_window(hours, mon, "09:30 AM", 90)
    assert win_early["status"] == "closed"
    assert win_early["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED

    days = [{
        "day_number": 1,
        "title": "Coast",
        "activities": [{
            "id": "a1",
            "time": "09:30 AM",
            "title": "Submarine Museum",
            "category": "culture",
            "place_id": "g_sub",
            "preferred_duration_minutes": 90,
            "place_enrichment": {
                "found": True,
                "source_id": "g_sub",
                "matched_place_name": "Submarine Museum",
                "opening_hours": hours,
                "lat": 17.717,
                "lon": 83.330,
            },
        }],
    }]
    _enforce_opening_hours_schedule(days, mon, _make_ctx(), {"g_sub"}, "Vizag", 17.71, 83.31, set())
    act = days[0]["activities"][0]
    arr_min = _parse_time_to_minutes(act["arrival_time"])
    dep_min = _parse_time_to_minutes(act["departure_time"])
    assert arr_min is not None and arr_min >= 10 * 60
    assert dep_min is not None and dep_min <= 20 * 60 and dep_min > arr_min
    assert act["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 2. Attraction opening at 2:00 PM (TU-142 pattern)
def test_02_afternoon_2pm_attraction_never_scheduled_945am():
    tu_hours = "Monday: 2:00 PM – 8:00 PM; Tuesday: 2:00 PM – 8:00 PM"
    beach_hours = "Monday: Open 24 hours; Tuesday: Open 24 hours"
    mon = date(2026, 6, 15)
    days = [{
        "day_number": 1,
        "title": "Museums & Coast",
        "activities": [
            {
                "id": "a1",
                "time": "09:45 AM",
                "title": "Aircraft Museum",
                "category": "culture",
                "place_id": "g_air",
                "preferred_duration_minutes": 90,
                "place_enrichment": {
                    "found": True,
                    "source_id": "g_air",
                    "matched_place_name": "Aircraft Museum",
                    "opening_hours": tu_hours,
                    "lat": 17.718,
                    "lon": 83.332,
                },
            },
            {
                "id": "m_lunch",
                "time": "12:30 PM",
                "title": "Lunch at Coastal Kitchen",
                "category": "meal",
                "meal_type": "lunch",
                "place_id": "g_lunch",
                "place_enrichment": {
                    "found": True,
                    "source_id": "g_lunch",
                    "opening_hours": "Monday: 12:00 PM – 4:00 PM",
                    "lat": 17.716,
                    "lon": 83.329,
                },
            },
            {
                "id": "a2",
                "time": "02:30 PM",
                "title": "City Beach",
                "category": "nature",
                "place_id": "g_beach",
                "preferred_duration_minutes": 90,
                "place_enrichment": {
                    "found": True,
                    "source_id": "g_beach",
                    "matched_place_name": "City Beach",
                    "opening_hours": beach_hours,
                    "lat": 17.714,
                    "lon": 83.325,
                },
            },
        ],
    }]
    _enforce_opening_hours_schedule(days, mon, _make_ctx(), {"g_air", "g_beach", "g_lunch"}, "Vizag", 17.71, 83.31, set())
    air = next(a for a in days[0]["activities"] if a["place_id"] == "g_air")
    arr = _parse_time_to_minutes(air["arrival_time"])
    assert arr is not None and arr >= 14 * 60
    assert air["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 3. Attraction closing at 5:00 PM (Zoo pattern)
def test_03_zoo_5pm_close_never_scheduled_545pm():
    zoo_hours = "Monday: 9:00 AM – 5:00 PM"
    park_hours = "Monday: Open 24 hours"
    mon = date(2026, 6, 15)
    assert evaluate_visit_window(zoo_hours, mon, "05:45 PM", 90)["status"] == "closed"

    days = [{
        "day_number": 1,
        "title": "Wildlife & Coast",
        "activities": [
            {
                "id": "a_park",
                "time": "10:00 AM",
                "title": "Seafront Park",
                "category": "nature",
                "place_id": "g_park",
                "preferred_duration_minutes": 90,
                "place_enrichment": {"found": True, "source_id": "g_park", "opening_hours": park_hours, "lat": 17.73, "lon": 83.34},
            },
            {
                "id": "m_lunch",
                "time": "12:30 PM",
                "title": "Lunch at City Diner",
                "category": "meal",
                "meal_type": "lunch",
                "place_id": "g_l",
                "place_enrichment": {"found": True, "source_id": "g_l", "opening_hours": "Monday: 11:00 AM – 10:00 PM", "lat": 17.735, "lon": 83.341},
            },
            {
                "id": "a_zoo",
                "time": "05:45 PM",
                "title": "Zoological Park",
                "category": "nature",
                "place_id": "g_zoo",
                "preferred_duration_minutes": 90,
                "place_enrichment": {"found": True, "source_id": "g_zoo", "opening_hours": zoo_hours, "lat": 17.768, "lon": 83.344},
            },
        ],
    }]
    _enforce_opening_hours_schedule(days, mon, _make_ctx(), {"g_park", "g_l", "g_zoo"}, "Vizag", 17.71, 83.31, set())
    zoo = next(a for a in days[0]["activities"] if a["place_id"] == "g_zoo")
    dep = _parse_time_to_minutes(zoo["departure_time"])
    assert dep is not None and dep <= 17 * 60
    assert zoo["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 4. Restaurant split hours (12 PM-4 PM, 7 PM-11 PM)
def test_04_split_restaurant_intervals_parsed():
    split_hours = "Monday: 12:00 PM – 4:00 PM, 7:00 PM – 11:00 PM"
    mon = date(2026, 6, 15)
    parsed = parse_open_intervals_for_date(split_hours, mon)
    assert len(parsed["intervals"]) == 2
    assert parsed["intervals"][0] == (12.0, 16.0)
    assert parsed["intervals"][1] == (19.0, 23.0)
    assert evaluate_visit_window(split_hours, mon, "01:00 PM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN
    assert evaluate_visit_window(split_hours, mon, "07:29 PM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN
    assert evaluate_visit_window(split_hours, mon, "04:30 PM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED


# 5. Temple multiple daily sessions
def test_05_temple_four_daily_sessions():
    temple_hours = (
        "Sunday: 7:00 AM – 11:30 AM, 12:30 PM – 2:30 PM, "
        "3:30 PM – 7:00 PM, 8:30 PM – 9:00 PM"
    )
    sun = date(2026, 6, 14)  # Sunday
    parsed = parse_open_intervals_for_date(temple_hours, sun)
    assert parsed["intervals"] == [(7.0, 11.5), (12.5, 14.5), (15.5, 19.0), (20.5, 21.0)]
    assert evaluate_visit_window(temple_hours, sun, "04:00 PM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN
    assert evaluate_visit_window(temple_hours, sun, "11:45 AM", 45)["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED


# 6. Overnight operating hours
def test_06_overnight_operating_hours():
    bar_hours = "Saturday: 10:00 PM – 2:00 AM"
    sat = date(2026, 6, 13)
    sun = date(2026, 6, 14)
    assert evaluate_visit_window(bar_hours, sat, "11:00 PM", 90)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN
    # Spillover from Saturday 10 PM-2 AM onto Sunday 12:30 AM-1:30 AM
    assert evaluate_visit_window(bar_hours, sun, "12:30 AM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 7. Weekly closing days
def test_07_weekly_closing_day_google_and_osm():
    g_hours = "Monday: Closed; Tuesday: 10:00 AM – 6:00 PM"
    osm_hours = "Tu-Su 10:00-18:00"
    mon = date(2026, 6, 15)
    tue = date(2026, 6, 16)
    assert evaluate_visit_window(g_hours, mon, "11:00 AM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED
    assert evaluate_visit_window(osm_hours, mon, "11:00 AM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED
    assert evaluate_visit_window(g_hours, tue, "11:00 AM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN
    assert evaluate_visit_window(osm_hours, tue, "11:00 AM", 60)["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 8. Date-specific closures & Temporarily Closed
def test_08_special_days_and_temporarily_closed():
    place_payload = {
        "currentOpeningHours": {
            "weekdayDescriptions": ["Friday: 9:00 AM – 5:00 PM"],
            "specialDays": [{"date": {"year": 2026, "month": 12, "day": 25}, "exceptional": True}],
        },
        "utcOffsetMinutes": 330,
    }
    meta = _parse_opening_hours_metadata(place_payload)
    assert meta["utc_offset_minutes"] == 330
    assert meta["special_days"] == [{"date": "2026-12-25", "closed": True, "open_intervals": [], "exceptional": True}]

    xmas = date(2026, 12, 25)  # Friday
    win = evaluate_visit_window(meta["opening_hours"], xmas, "10:00 AM", 60, special_days=meta["special_days"])
    assert win["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED
    assert win["status"] == "closed"

    temp_win = evaluate_visit_window("Friday: 9:00 AM – 5:00 PM", xmas, "10:00 AM", 60, business_status="CLOSED_TEMPORARILY")
    assert temp_win["availability_status"] == AVAILABILITY_TEMPORARILY_CLOSED
    assert temp_win["status"] == "closed"


# 9. Unknown / missing opening hours
def test_09_unknown_hours_never_marked_confirmed_open():
    mon = date(2026, 6, 15)
    miss = evaluate_visit_window(None, mon, "10:00 AM", 60)
    assert miss["availability_status"] == AVAILABILITY_HOURS_UNAVAILABLE
    assert miss["status"] == "unknown"

    unparsed = evaluate_visit_window("Varies by season", mon, "10:00 AM", 60)
    assert unparsed["availability_status"] == AVAILABILITY_UNKNOWN
    assert unparsed["status"] == "unknown"


# 10. India timezone conversion (Asia/Kolkata)
def test_10_india_timezone_asia_kolkata():
    assert get_destination_timezone_name("Visakhapatnam", lat=17.6868, lon=83.2185, utc_offset_minutes=330) == "Asia/Kolkata"
    utc_dt = datetime(2026, 6, 15, 19, 30, tzinfo=timezone.utc)  # 01:00 AM IST next day (June 16)
    ist_dt = convert_to_destination_datetime(utc_dt, destination="Visakhapatnam")
    assert ist_dt.date() == date(2026, 6, 16)
    assert ist_dt.hour == 1 and ist_dt.minute == 0


# 11. Travel time causing a missed opening window
def test_11_travel_time_overflow_repaired():
    early_close = "Monday: 9:00 AM – 12:30 PM"
    all_day = "Monday: 9:00 AM – 8:00 PM"
    mon = date(2026, 6, 15)
    # Stop 1 (17.70, 83.20) at 10:00 AM for 90 min -> finishes 11:30 AM, plus long ~25km drive (~42 min) + 10 min buffer = 12:22 PM,
    # causing 60 min visit at Stop 2 (closing 12:30 PM) to overflow unless Stop 2 moves before Stop 1 or is replaced!
    days = [{
        "day_number": 1,
        "title": "Far Stops",
        "activities": [
            {
                "id": "far1",
                "time": "10:00 AM",
                "title": "South Harbor",
                "category": "sights",
                "place_id": "g_s1",
                "preferred_duration_minutes": 90,
                "place_enrichment": {"found": True, "source_id": "g_s1", "opening_hours": all_day, "lat": 17.65, "lon": 83.15},
            },
            {
                "id": "far2",
                "time": "11:45 AM",
                "title": "Hill Heritage Hall",
                "category": "culture",
                "place_id": "g_s2",
                "preferred_duration_minutes": 60,
                "place_enrichment": {"found": True, "source_id": "g_s2", "opening_hours": early_close, "lat": 17.85, "lon": 83.35},
            },
        ],
    }]
    _enforce_opening_hours_schedule(days, mon, _make_ctx(), {"g_s1", "g_s2"}, "Vizag", 17.71, 83.31, set())
    hall = next(a for a in days[0]["activities"] if a["place_id"] == "g_s2")
    dep = _parse_time_to_minutes(hall["departure_time"])
    assert dep is not None and dep <= 12 * 60 + 30
    assert hall["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 12. Activity duration exceeding closing time
def test_12_duration_exceeding_closing_time():
    mon = date(2026, 6, 15)
    win = evaluate_visit_window("Monday: 9:00 AM – 4:30 PM", mon, "04:00 PM", 75)
    assert win["status"] == "exceeds_closing"
    assert win["availability_status"] == AVAILABILITY_CONFIRMED_CLOSED
    assert win["suggested_time"] is not None


# 13. Restaurant lunch vs dinner session scheduling
def test_13_restaurant_lunch_swapped_if_dinner_only():
    dinner_only = "Monday: 6:30 PM – 11:00 PM"
    all_meals = "Monday: 11:30 AM – 10:30 PM"
    mon = date(2026, 6, 15)
    rest_pool = [{
        "place_id": "g_bistro",
        "name": "Bistro All Day",
        "source": "google",
        "category": "meal",
        "opening_hours": all_meals,
        "lat": 17.72,
        "lon": 83.32,
    }]
    days = [{
        "day_number": 1,
        "title": "Food & Sights",
        "activities": [{
            "id": "m1",
            "time": "01:00 PM",
            "title": "Lunch at Night Grill",
            "category": "meal",
            "meal_type": "lunch",
            "place_id": "g_night",
            "preferred_duration_minutes": 60,
            "place_enrichment": {
                "found": True,
                "source_id": "g_night",
                "matched_place_name": "Night Grill",
                "opening_hours": dinner_only,
                "lat": 17.72,
                "lon": 83.32,
            },
        }],
    }]
    _enforce_opening_hours_schedule(days, mon, _make_ctx(restaurants=rest_pool), {"g_night"}, "Vizag", 17.71, 83.31, set())
    lunch = days[0]["activities"][0]
    assert lunch["place_id"] == "g_bistro"
    assert lunch["availability_status"] == AVAILABILITY_CONFIRMED_OPEN


# 14. Valid schedules NOT falsely rejected (House of Spice 7:29 PM & Mayabazar 7:00 PM patterns)
def test_14_house_of_spice_and_mayabazar_dinners_approved_by_scif():
    engine = LiveContextEngine(weather_service=None)
    mon = date(2026, 6, 15)
    hos_hours = "Monday: 12:00 PM – 4:00 PM, 7:00 PM – 11:00 PM"
    maya_hours = "Monday: 12:00 PM – 3:30 PM, 6:30 PM – 11:00 PM"

    days = [{
        "day_number": 1,
        "title": "Evening Dining",
        "activities": [
            {
                "id": "d1",
                "time": "07:29 PM",
                "title": "Dinner at House of Spice",
                "category": "meal",
                "meal_type": "dinner",
                "duration_minutes": 60,
                "place_enrichment": {"source_id": "g_hos", "matched_place_name": "House of Spice", "opening_hours": hos_hours, "source": "google"},
            },
            {
                "id": "d2",
                "time": "07:00 PM",
                "title": "Dinner at Mayabazar Restaurant",
                "category": "meal",
                "meal_type": "dinner",
                "duration_minutes": 60,
                "place_enrichment": {"source_id": "g_maya", "matched_place_name": "Mayabazar Restaurant", "opening_hours": maya_hours, "source": "google"},
            },
        ],
    }]
    live = LiveContext()
    engine.ingest_opening_hours(live=live, enrichment_results=days[0]["activities"], travel_date=mon, activity_time_str="07:00 PM")
    decisions = engine.evaluate_activities(days, live, mon)
    by_place = {d.place: d for d in decisions}
    assert by_place["Dinner at House of Spice"].decision == "approve"
    assert by_place["Dinner at Mayabazar Restaurant"].decision == "approve"


# 15. Multi-day scheduling invariants & TripResponse Pydantic schema validation
def test_15_multiday_invariants_and_trip_response_contract():
    start = date(2026, 6, 15)  # Monday
    days = [
        {
            "day_number": 1,
            "title": "Day 1",
            "activities": [
                {
                    "id": "b1", "time": "08:30 AM", "title": "Breakfast at Sunrise Cafe",
                    "category": "meal", "meal_type": "breakfast", "description": "Breakfast.",
                    "location": "Coast", "estimated_cost": 300.0,
                    "place_id": "g_b1",
                    "place_enrichment": {"found": True, "source_id": "g_b1", "opening_hours": "Monday: 7:00 AM – 10:30 AM", "lat": 17.71, "lon": 83.31},
                },
                {
                    "id": "a1", "time": "09:30 AM", "title": "Submarine Museum",
                    "category": "culture", "description": "Explore Submarine Museum.",
                    "location": "RK Beach", "estimated_cost": 150.0,
                    "place_id": "g_sub1",
                    "place_enrichment": {"found": True, "source_id": "g_sub1", "opening_hours": "Monday: 10:00 AM – 8:00 PM", "lat": 17.717, "lon": 83.330},
                },
                {
                    "id": "a2", "time": "09:45 AM", "title": "Aircraft Museum",
                    "category": "culture", "description": "Explore Aircraft Museum.",
                    "location": "RK Beach", "estimated_cost": 150.0,
                    "place_id": "g_air1",
                    "place_enrichment": {"found": True, "source_id": "g_air1", "opening_hours": "Monday: 2:00 PM – 8:00 PM", "lat": 17.718, "lon": 83.332},
                },
                {
                    "id": "l1", "time": "12:30 PM", "title": "Lunch at Spice Port",
                    "category": "meal", "meal_type": "lunch", "description": "Lunch.",
                    "location": "City Center", "estimated_cost": 600.0,
                    "place_id": "g_spice1",
                    "place_enrichment": {"found": True, "source_id": "g_spice1", "opening_hours": "Monday: 12:00 PM – 4:00 PM, 7:00 PM – 11:00 PM", "lat": 17.72, "lon": 83.32},
                },
                {
                    "id": "d1", "time": "07:29 PM", "title": "Dinner at House of Spice",
                    "category": "meal", "meal_type": "dinner", "description": "Dinner.",
                    "location": "Dwaraka Nagar", "estimated_cost": 900.0,
                    "place_id": "g_hos1",
                    "place_enrichment": {"found": True, "source_id": "g_hos1", "opening_hours": "Monday: 12:00 PM – 4:00 PM, 7:00 PM – 11:00 PM", "lat": 17.726, "lon": 83.315},
                },
            ],
        },
        {
            "day_number": 2,
            "title": "Day 2",
            "activities": [
                {
                    "id": "a3", "time": "05:30 PM", "title": "Hilltop Zoo",
                    "category": "nature", "description": "Visit Hilltop Zoo.",
                    "location": "NH16", "estimated_cost": 100.0,
                    "place_id": "g_zoo2",
                    "place_enrichment": {"found": True, "source_id": "g_zoo2", "opening_hours": "Tuesday: 9:00 AM – 5:00 PM", "lat": 17.768, "lon": 83.344},
                },
                {
                    "id": "a4", "time": "11:30 AM", "title": "Coastal Pier",
                    "category": "sights", "description": "Walk Coastal Pier.",
                    "location": "Pier", "estimated_cost": 0.0,
                    "place_id": "g_pier2",
                    "place_enrichment": {"found": True, "source_id": "g_pier2", "opening_hours": None, "lat": 17.715, "lon": 83.327},
                },
            ],
        },
    ]

    _enforce_opening_hours_schedule(
        days, start, _make_ctx(), {"g_b1", "g_sub1", "g_air1", "g_spice1", "g_hos1", "g_zoo2", "g_pier2"}, "Vizag", 17.71, 83.31, set()
    )

    for day in days:
        prev_dep = None
        for act in day["activities"]:
            arr = _parse_time_to_minutes(act["arrival_time"])
            dep = _parse_time_to_minutes(act["departure_time"])
            t_min = int(act.get("travel_time_minutes") or 0)
            assert arr is not None and dep is not None and dep > arr
            if prev_dep is not None:
                assert arr >= prev_dep + t_min
            prev_dep = dep
            if act["place_id"] == "g_pier2":
                assert act["availability_status"] == AVAILABILITY_HOURS_UNAVAILABLE
            else:
                assert act["availability_status"] == AVAILABILITY_CONFIRMED_OPEN

    # Validate full TripResponse contract serialization
    resp = TripResponse(
        id="t_avail_1",
        destination="Visakhapatnam",
        start_date="2026-06-15",
        end_date="2026-06-16",
        budget=15000.0,
        currency="INR",
        travel_style="cultural",
        days=days,
        estimated_total_cost=2200.0,
        is_saved=False,
    )
    assert resp.days[0].activities[1].arrival_time is not None
    assert resp.days[1].activities[0].availability_status in (AVAILABILITY_CONFIRMED_OPEN, AVAILABILITY_HOURS_UNAVAILABLE)
