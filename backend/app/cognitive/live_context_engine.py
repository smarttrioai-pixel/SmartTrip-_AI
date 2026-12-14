"""
Live Context Engine for SmartTrip AI SCIF Layer.

Responsibilities:
    1. Build LiveContext by collecting real-world data:
           Weather      → WeatherService (Open-Meteo daily forecast)
           Opening hrs  → parsed from Geoapify enrichment results
           Date/time    → IST (Asia/Kolkata), timezone-aware

    2. Evaluate activities and emit CognitiveDecision objects:
           "reject"     → place closed on scheduled day, or unverified
           "reschedule" → outdoor activity during rain/storm window
           "warn"       → marginal conditions
           "approve"    → passes all checks

    3. Derive human-readable planning constraints for the Qwen prompt.

Design rules:
    - This engine DECIDES. Qwen GENERATES.
    - External provider data (Open-Meteo, Geoapify) is always authoritative
      over LLM assumptions.
    - If a data source is unavailable, no decision is made based on it.
      Do not reject/reschedule based on missing data.
    - All decisions are logged with structured fields for auditability.

Priority of decisions when multiple apply to one activity:
    reject > reschedule > warn > approve

Opening hours source: Geoapify place data (field "opening_hours" in
PlaceEnrichmentResult). Parsed using lightweight OSM hours parser
(handles Mo-Su day ranges and HH:MM-HH:MM time ranges).
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.cognitive.live_context import (
    CognitiveContext,
    CognitiveDecision,
    LiveContext,
    OpeningHoursSnapshot,
    WeatherSnapshot,
)
from app.integrations.weather_service import WeatherService

logger = logging.getLogger(__name__)

# IST timezone (Asia/Kolkata)
INDIA_TIMEZONE_NAME = "Asia/Kolkata"
try:
    INDIA_TZ = ZoneInfo(INDIA_TIMEZONE_NAME)
except Exception:  # pragma: no cover - fallback on minimal tzdata systems
    INDIA_TZ = timezone(timedelta(hours=5, minutes=30))
_IST = INDIA_TZ

# Explicit availability confidence statuses (never equate verified identity with open status)
AVAILABILITY_CONFIRMED_OPEN = "Confirmed Open"
AVAILABILITY_CONFIRMED_CLOSED = "Confirmed Closed"
AVAILABILITY_UNKNOWN = "Availability Unknown"
AVAILABILITY_HOURS_UNAVAILABLE = "Hours Unavailable"
AVAILABILITY_TEMPORARILY_CLOSED = "Temporarily Closed"

_INDIAN_DEST_HINTS = (
    "india", "visakhapatnam", "vizag", "hyderabad", "tirupati", "bengaluru",
    "bangalore", "chennai", "mumbai", "delhi", "new delhi", "kolkata", "pune",
    "jaipur", "goa", "kochi", "varanasi", "agra", "udaipur", "mysuru", "mysore",
    "vijayawada", "madurai", "coimbatore", "bhubaneswar", "araku", "amritsar",
)


def get_destination_timezone_name(
    destination: str | None = None,
    *,
    lat: float | None = None,
    lon: float | None = None,
    utc_offset_minutes: int | None = None,
) -> str:
    """Resolve destination IANA timezone, defaulting Indian locations to Asia/Kolkata."""
    if utc_offset_minutes == 330:
        return INDIA_TIMEZONE_NAME
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        if 6.0 <= float(lat) <= 38.0 and 68.0 <= float(lon) <= 98.0:
            return INDIA_TIMEZONE_NAME
    if destination:
        low = destination.lower()
        if any(h in low for h in _INDIAN_DEST_HINTS):
            return INDIA_TIMEZONE_NAME
    return "UTC"


def convert_to_destination_datetime(
    dt: datetime,
    *,
    destination: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    utc_offset_minutes: int | None = None,
    timezone_name: str | None = None,
) -> datetime:
    """Convert an aware or UTC naive datetime into the destination local timezone."""
    tz_name = timezone_name or get_destination_timezone_name(
        destination, lat=lat, lon=lon, utc_offset_minutes=utc_offset_minutes
    )
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    try:
        return aware.astimezone(ZoneInfo(tz_name))
    except Exception:
        if utc_offset_minutes is not None:
            return aware.astimezone(timezone(timedelta(minutes=int(utc_offset_minutes))))
        return aware.astimezone(_IST if tz_name == INDIA_TIMEZONE_NAME else timezone.utc)

# Categories considered "outdoor" — weather affects these
_OUTDOOR_CATEGORIES = frozenset({
    "attraction", "nature", "culture", "sights", "museum",
    "beach", "park", "outdoor", "sports", "adventure",
})

# Rain probability threshold above which outdoor activities are rescheduled
_RAIN_RESCHEDULE_THRESHOLD = 0.70

# Rain probability threshold above which we emit a warn (below reschedule)
_RAIN_WARN_THRESHOLD = 0.45

# Morning safe slot to reschedule to when afternoon/evening rain is forecast
_MORNING_SAFE_SLOT = "07:00 AM"

# OSM weekday abbreviations → index (0=Mo, 6=Su) matching date.weekday()
_WEEKDAY_MAP = {"Mo": 0, "Tu": 1, "We": 2, "Th": 3, "Fr": 4, "Sa": 5, "Su": 6}
_WEEKDAY_ABBR = {v: k for k, v in _WEEKDAY_MAP.items()}


# -----------------------------------------------------------------------
# Opening-hours OSM format parser
# -----------------------------------------------------------------------

_GOOGLE_WEEKDAYS = [
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
]


def _parse_google_weekday_hours(raw: str, check_date: date, check_hour: float) -> str | None:
    """
    Parse Google Places weekdayDescriptions strings like:
        "Monday: 9:00 AM – 5:00 PM; Tuesday: Closed"
        "Wednesday: Open 24 hours"
    Returns "open", "closed", or None if not in Google format.
    """
    day_name = _GOOGLE_WEEKDAYS[check_date.weekday()]
    if day_name not in raw.lower():
        return None

    normalized = raw.replace("\u202f", " ").replace("\u2009", " ").replace("\u2013", "-").replace("\u2014", "-")
    for segment in normalized.split(";"):
        seg_low = segment.strip().lower()
        if not seg_low.startswith(day_name):
            continue
        after_colon = segment.split(":", 1)[1].strip() if ":" in segment else ""
        low = after_colon.lower()
        if not low:
            return None
        if "closed" in low:
            return "closed"
        if "open 24 hours" in low or "24 hours" in low:
            return "open"
        # Parse time pairs like "9:00 AM - 5:00 PM" (supports multiple intervals separated by comma)
        matched_any = False
        for part in after_colon.split(","):
            m = re.search(
                r"(\d{1,2}(?::\d{2})?\s*(?:AM|PM)?)\s*[-–to]+\s*(\d{1,2}(?::\d{2})?\s*(?:AM|PM)?)",
                part.strip(),
                re.IGNORECASE,
            )
            if not m:
                continue
            matched_any = True
            open_h = _parse_hhmm(m.group(1))
            close_h = _parse_hhmm(m.group(2))
            if open_h is not None and close_h is not None:
                if close_h <= open_h:  # spans past midnight
                    if check_hour >= open_h or check_hour < close_h:
                        return "open"
                elif open_h <= check_hour < close_h:
                    return "open"
        if matched_any:
            return "closed"
    return None


def _parse_osm_hours(raw: str, check_date: date, check_time_str: str) -> str:
    """
    Parse OSM-format OR Google Places weekdayDescriptions opening_hours strings
    and determine if the place is open on check_date at check_time_str.

    Returns: "open" | "closed" | "unknown"
    """
    if not raw or not raw.strip():
        return "unknown"

    raw = raw.strip()
    if raw == "24/7":
        return "open"

    weekday = check_date.weekday()  # 0=Mon, 6=Sun
    check_hour = _parse_hhmm(check_time_str)
    if check_hour is None:
        return "unknown"

    google_res = _parse_google_weekday_hours(raw, check_date, check_hour)
    if google_res is not None:
        return google_res

    # Split on semicolons for multiple OSM rule segments
    segments = [s.strip() for s in raw.split(";")]
    for segment in segments:
        try:
            result = _evaluate_segment(segment, weekday, check_hour)
            if result is not None:
                return "open" if result else "closed"
        except Exception:
            continue

    return "unknown"


def _evaluate_segment(segment: str, weekday: int, check_hour: float) -> bool | None:
    """
    Evaluate one OSM hours segment like "Mo-Fr 09:00-18:00".
    Returns True (open), False (closed), or None (segment doesn't match this day).
    """
    seg = segment.strip()

    # Handle explicit "<days> closed" segments (e.g. "Mo closed", "Mo 09:00-17:00 closed")
    # Strip time portion if present and check if day matches
    if "closed" in seg.lower():
        # Remove any time range and 'closed' keyword, keep day spec
        day_part = re.sub(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}", "", seg)
        day_part = re.sub(r"closed", "", day_part, flags=re.IGNORECASE).strip()
        if not day_part or _day_matches(day_part, weekday):
            return False
        return None

    # Match pattern: [day_spec] HH:MM-HH:MM
    m = re.match(
        r"^((?:[A-Z][a-z][-,A-Za-z]*)\s+)?(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*$",
        seg,
    )
    if not m:
        return None

    day_spec = (m.group(1) or "").strip()
    open_time = _parse_hhmm(m.group(2))
    close_time = _parse_hhmm(m.group(3))

    if open_time is None or close_time is None:
        return None

    # If no day spec, applies to all days
    if day_spec and not _day_matches(day_spec, weekday):
        return None

    return open_time <= check_hour < close_time


def _day_matches(day_spec: str, weekday: int) -> bool:
    """Check if weekday matches the OSM day spec (e.g. "Mo-Fr", "Tu-Su", "Mo,We,Fr")."""
    if not day_spec:
        return True
    day_spec = day_spec.strip()
    # Comma-separated list: "Mo,We,Fr"
    if "," in day_spec:
        parts = [p.strip() for p in day_spec.split(",")]
        return any(_single_day_matches(p, weekday) for p in parts)
    # Range: "Mo-Fr" or "Tu-Su"
    if "-" in day_spec:
        parts = day_spec.split("-")
        if len(parts) == 2:
            start = _WEEKDAY_MAP.get(parts[0].strip()[:2])
            end = _WEEKDAY_MAP.get(parts[1].strip()[:2])
            if start is not None and end is not None:
                if start <= end:
                    return start <= weekday <= end
                else:  # wrap-around e.g. "Fr-Mo"
                    return weekday >= start or weekday <= end
    return _single_day_matches(day_spec, weekday)


def _single_day_matches(day: str, weekday: int) -> bool:
    d = day.strip()[:2]
    idx = _WEEKDAY_MAP.get(d)
    return idx == weekday if idx is not None else False


_FULL_WEEKDAY_MAP: dict[str, int] = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


_TIME_PAIR_RE = re.compile(
    r"(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*(?:-|–|—|\bto\b)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)",
    re.IGNORECASE,
)


def _extract_time_intervals(rhs: str) -> list[tuple[float, float]]:
    """
    Extract ALL (open_hour, close_hour) intervals from a daily hours string.
    Handles split sessions, 4-session temple timings, 24h strings, inherited AM/PM
    (e.g. '2:00 - 5:00 PM'), and midnight-crossing intervals (close <= open -> close + 24).
    """
    if not rhs or not rhs.strip():
        return []
    low = rhs.lower().strip()
    if "open 24 hours" in low or "24 hours" in low or "24/7" in low:
        return [(0.0, 24.0)]

    intervals: list[tuple[float, float]] = []
    # Split on commas or '/' between intervals, also finditer catches space/comma separated pairs
    for m in _TIME_PAIR_RE.finditer(rhs):
        raw_s = m.group(1).strip()
        raw_e = m.group(2).strip()
        o_hr = _parse_hhmm(raw_s)
        c_hr = _parse_hhmm(raw_e)
        if o_hr is None or c_hr is None:
            continue
        s_has_meridiem = bool(re.search(r"(am|pm)", raw_s, re.IGNORECASE))
        e_has_pm = bool(re.search(r"pm", raw_e, re.IGNORECASE))
        # Handle Google shortened range e.g. "2:00 - 5:00 PM" -> 14:00 - 17:00
        if not s_has_meridiem and e_has_pm and o_hr < 12.0:
            if (o_hr + 12.0) < c_hr and o_hr < 12.0:
                # Avoid turning "9:00 - 5:00 PM" into 9 PM - 5 PM (9+12=21 > 17),
                # while converting "2:00 - 5:00 PM" -> 14:00 - 17:00
                o_hr += 12.0
        eff_c = c_hr if c_hr > o_hr else (c_hr + 24.0)
        intervals.append((round(o_hr, 4), round(eff_c, 4)))

    # Sort & merge overlapping intervals
    if not intervals:
        return []
    intervals.sort(key=lambda x: x[0])
    merged: list[tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        ps, pe = merged[-1]
        if s <= pe + 1e-4:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _format_interval_list_12h(intervals: list[tuple[float, float]]) -> str:
    parts: list[str] = []
    for o_hr, c_hr in intervals:
        if o_hr <= 0.01 and c_hr >= 23.99:
            parts.append("Open 24 hours")
        else:
            parts.append(f"{_format_hour_12h(o_hr)}-{_format_hour_12h(c_hr)}")
    return ", ".join(parts)


def parse_open_intervals_for_date(
    raw_hours: str | None,
    travel_date: date,
    *,
    special_days: list[dict[str, Any]] | None = None,
    opening_periods: list[dict[str, Any]] | None = None,
    business_status: str | None = None,
    check_prev_day_overnight: bool = True,
) -> dict[str, Any]:
    """
    Parse ALL open intervals for `travel_date` across:
      - business_status (CLOSED_PERMANENTLY / CLOSED_TEMPORARILY)
      - date-specific special_days overrides / inline YYYY-MM-DD holiday closures
      - Google weekdayDescriptions (including multiple daily sessions & overnight)
      - OSM hours strings ('Mo-Su 09:00-12:00,14:00-21:00', 'Mo closed', 'Tu-Su ...')
      - Google structured opening_periods fallback
    Never fabricates hours when unavailable.
    """
    bstat = str(business_status or "").upper().strip()
    if bstat == "CLOSED_PERMANENTLY":
        return {
            "intervals": [],
            "closed_all_day": True,
            "availability_status": AVAILABILITY_CONFIRMED_CLOSED,
            "reason": "Venue permanently closed per provider business status",
            "formatted_windows": "Closed permanently",
        }
    if bstat == "CLOSED_TEMPORARILY":
        return {
            "intervals": [],
            "closed_all_day": True,
            "availability_status": AVAILABILITY_TEMPORARILY_CLOSED,
            "reason": "Venue temporarily closed per provider business status",
            "formatted_windows": "Temporarily closed",
        }

    # 1. Explicit structured specialDays override for travel_date
    date_iso = travel_date.isoformat()
    if special_days:
        for sd in special_days:
            if not isinstance(sd, dict) or str(sd.get("date") or "") != date_iso:
                continue
            if sd.get("closed"):
                return {
                    "intervals": [],
                    "closed_all_day": True,
                    "availability_status": AVAILABILITY_CONFIRMED_CLOSED,
                    "reason": f"Date-specific holiday/special closure on {date_iso}",
                    "formatted_windows": f"Closed ({date_iso})",
                }
            ivs_raw = sd.get("open_intervals") or []
            parsed_sd = [
                (float(x[0]), float(x[1]))
                for x in ivs_raw
                if isinstance(x, (list, tuple)) and len(x) == 2
            ]
            if parsed_sd:
                parsed_sd.sort(key=lambda x: x[0])
                return {
                    "intervals": parsed_sd,
                    "closed_all_day": False,
                    "availability_status": AVAILABILITY_CONFIRMED_OPEN,
                    "reason": f"Special hours on {date_iso}",
                    "formatted_windows": _format_interval_list_12h(parsed_sd),
                }

    intervals: list[tuple[float, float]] = []
    closed_flag: bool | None = None
    reason = "Opening hours unavailable"

    if raw_hours and raw_hours.strip():
        norm = raw_hours.replace("–", "-").replace("—", "-").replace("\u202f", " ").replace("\u2009", " ").replace("\u00a0", " ")
        weekday = travel_date.weekday()
        segments = [s.strip() for s in re.split(r"[;\n|]+", norm) if s.strip()]
        saw_day_scoped_rule = False
        day_matched = False

        # Inline date override e.g. "2026-12-25: Closed" or "2026-12-25: 10:00 AM - 2:00 PM"
        for seg in segments:
            dm = re.match(r"^(?:closed\s+on\s+)?(\d{4}-\d{2}-\d{2})\s*(?::|\s)\s*(.+)$", seg.strip(), re.IGNORECASE)
            if dm and dm.group(1) == date_iso:
                rhs_d = dm.group(2).strip().lower()
                if "closed" in rhs_d:
                    return {
                        "intervals": [],
                        "closed_all_day": True,
                        "availability_status": AVAILABILITY_CONFIRMED_CLOSED,
                        "reason": f"Date-specific closure on {date_iso}",
                        "formatted_windows": f"Closed ({date_iso})",
                    }
                d_ivs = _extract_time_intervals(dm.group(2).strip())
                if d_ivs:
                    return {
                        "intervals": d_ivs,
                        "closed_all_day": False,
                        "availability_status": AVAILABILITY_CONFIRMED_OPEN,
                        "reason": f"Date-specific hours on {date_iso}",
                        "formatted_windows": _format_interval_list_12h(d_ivs),
                    }

        for seg in segments:
            low = seg.lower()
            if re.match(r"^\d{4}-\d{2}-\d{2}\b", low):
                continue

            if low in ("24/7", "open 24 hours", "24 hours"):
                intervals = [(0.0, 24.0)]
                closed_flag = False
                day_matched = True
                break

            # Google weekday format: "Monday: 12:00 PM - 4:00 PM, 7:00 PM - 11:00 PM" or "Tuesday: Closed"
            gm = re.match(r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s*:\s*(.+)$", seg, re.IGNORECASE)
            if gm:
                saw_day_scoped_rule = True
                d_idx = _FULL_WEEKDAY_MAP.get(gm.group(1).lower())
                if d_idx != weekday:
                    continue
                day_matched = True
                rhs = gm.group(2).strip()
                rhs_low = rhs.lower()
                if "closed" in rhs_low:
                    closed_flag = True
                    intervals = []
                    reason = f"Venue closed on {travel_date.strftime('%A')}"
                    break
                ext = _extract_time_intervals(rhs)
                if ext:
                    intervals.extend(ext)
                    closed_flag = False
                continue

            # OSM format: "Mo closed" or "Mo-Fr 09:00-16:30, 18:00-21:00"
            if "closed" in low:
                day_part = re.sub(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}", "", seg)
                day_part = re.sub(r"closed", "", day_part, flags=re.IGNORECASE).strip()
                if day_part:
                    saw_day_scoped_rule = True
                if not day_part or _day_matches(day_part, weekday):
                    closed_flag = True
                    intervals = []
                    day_matched = True
                    reason = f"Venue closed on {travel_date.strftime('%A')}"
                    break
                continue

            om = re.match(
                r"^((?:[A-Z][a-z](?:\s*[-,]\s*[A-Z][a-z])*)\s+)?(.+)$",
                seg,
            )
            if om:
                day_spec = (om.group(1) or "").strip()
                rhs_osm = om.group(2).strip()
                ext = _extract_time_intervals(rhs_osm)
                if ext:
                    if day_spec:
                        saw_day_scoped_rule = True
                        if not _day_matches(day_spec, weekday):
                            continue
                    day_matched = True
                    intervals.extend(ext)
                    closed_flag = False

        if closed_flag is None and not intervals and saw_day_scoped_rule and not day_matched:
            closed_flag = True
            reason = f"Venue closed on {travel_date.strftime('%A')}"

    # Fallback to Google structured periods if weekdayDescriptions was missing/unparsed
    if not intervals and closed_flag is None and opening_periods:
        wd = travel_date.weekday()
        wd_periods = [
            (float(p["open_hour"]), float(p["close_hour"]))
            for p in opening_periods
            if isinstance(p, dict) and p.get("weekday") == wd
        ]
        if wd_periods:
            intervals = wd_periods
            closed_flag = False
        elif any(isinstance(p, dict) and "weekday" in p for p in opening_periods):
            closed_flag = True
            reason = f"Venue closed on {travel_date.strftime('%A')}"

    # Merge any overnight spillover from previous weekday (e.g. yesterday 22:00-02:00 -> today 00:00-02:00)
    if check_prev_day_overnight and (raw_hours or opening_periods):
        prev_info = parse_open_intervals_for_date(
            raw_hours,
            travel_date - timedelta(days=1),
            special_days=special_days,
            opening_periods=opening_periods,
            business_status=business_status,
            check_prev_day_overnight=False,
        )
        for p_o, p_c in prev_info.get("intervals") or []:
            if p_c > 24.0:
                spill_end = min(24.0, round(p_c - 24.0, 4))
                if spill_end > 0.05:
                    intervals.insert(0, (0.0, spill_end))
                    if closed_flag is True:
                        closed_flag = False

    if intervals:
        intervals.sort(key=lambda x: x[0])
        merged: list[tuple[float, float]] = [intervals[0]]
        for s, e in intervals[1:]:
            ps, pe = merged[-1]
            if s <= pe + 1e-4:
                merged[-1] = (ps, max(pe, e))
            else:
                merged.append((s, e))
        return {
            "intervals": merged,
            "closed_all_day": False,
            "availability_status": AVAILABILITY_CONFIRMED_OPEN,
            "reason": f"Open windows parsed for {travel_date.strftime('%A')}",
            "formatted_windows": _format_interval_list_12h(merged),
        }

    if closed_flag is True:
        return {
            "intervals": [],
            "closed_all_day": True,
            "availability_status": AVAILABILITY_CONFIRMED_CLOSED,
            "reason": reason,
            "formatted_windows": f"Closed on {travel_date.strftime('%A')}",
        }

    if not raw_hours or not str(raw_hours).strip():
        return {
            "intervals": [],
            "closed_all_day": None,
            "availability_status": AVAILABILITY_HOURS_UNAVAILABLE,
            "reason": "Opening hours unavailable from provider",
            "formatted_windows": "Hours unavailable",
        }

    return {
        "intervals": [],
        "closed_all_day": None,
        "availability_status": AVAILABILITY_UNKNOWN,
        "reason": "Could not parse opening hours format",
        "formatted_windows": "Availability unknown",
    }


def parse_hours_window_for_date(
    raw_hours: str | None,
    travel_date: date,
) -> tuple[float | None, float | None, bool | None]:
    """
    Backward-compatible helper returning the primary (open_hour, close_hour, explicit_closed_flag)
    on `travel_date`. Multi-session callers should use `parse_open_intervals_for_date()`.
    """
    parsed = parse_open_intervals_for_date(raw_hours, travel_date)
    if parsed["closed_all_day"] is True:
        return None, None, True
    ivs = parsed["intervals"]
    if ivs:
        o_hr, c_hr = ivs[0]
        return o_hr, (c_hr - 24.0 if c_hr > 24.0 else c_hr), False
    return None, None, None


def _pick_best_slot_across_intervals(
    intervals: list[tuple[float, float]],
    dur_hr: float,
    *,
    preferred_window: tuple[float, float] | None = None,
    earliest_after: float | None = None,
) -> float | None:
    """Return the earliest valid start_hr fitting `dur_hr` inside any open interval."""
    candidates: list[float] = []
    for o_hr, c_hr in intervals:
        if c_hr - o_hr + 1e-4 < dur_hr:
            continue
        start = o_hr
        if preferred_window is not None:
            pw_s, pw_e = preferred_window
            if c_hr >= pw_s + dur_hr - 1e-4 and o_hr <= pw_e - dur_hr + 1e-4:
                start = max(o_hr, pw_s)
        if earliest_after is not None:
            start = max(start, earliest_after)
        if start + dur_hr <= c_hr + 1e-4:
            candidates.append(start)
    if not candidates:
        return None
    if preferred_window is not None:
        pw_s, pw_e = preferred_window
        in_pref = [s for s in candidates if pw_s - 1e-4 <= s <= pw_e + 1e-4]
        if in_pref:
            return min(in_pref)
    return min(candidates)


def evaluate_visit_window(
    raw_hours: str | None,
    travel_date: date,
    start_time_str: str,
    visit_duration_minutes: int = 75,
    *,
    business_status: str | None = None,
    special_days: list[dict[str, Any]] | None = None,
    opening_periods: list[dict[str, Any]] | None = None,
    preferred_window: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """
    Validate BOTH arrival time AND departure time (arrival + duration <= close)
    across ALL open intervals for `travel_date`.
    Handles split restaurant hours (12-4 PM, 7-11 PM), multi-session temples,
    overnight intervals, specialDays holiday closures, and businessStatus.
    """
    parsed = parse_open_intervals_for_date(
        raw_hours,
        travel_date,
        special_days=special_days,
        opening_periods=opening_periods,
        business_status=business_status,
    )
    intervals: list[tuple[float, float]] = parsed["intervals"]
    if parsed["closed_all_day"] is True:
        return {
            "status": "closed",
            "availability_status": parsed["availability_status"],
            "reason": parsed["reason"],
            "open_hour": None,
            "close_hour": None,
            "open_intervals": [],
            "available_windows_str": parsed["formatted_windows"],
            "suggested_time": None,
            "arrival_hour": None,
            "departure_hour": None,
        }
    if not intervals:
        return {
            "status": "unknown",
            "availability_status": parsed["availability_status"],
            "reason": parsed["reason"],
            "open_hour": None,
            "close_hour": None,
            "open_intervals": [],
            "available_windows_str": parsed["formatted_windows"],
            "suggested_time": None,
            "arrival_hour": None,
            "departure_hour": None,
        }

    start_hr = _parse_hhmm(start_time_str)
    if start_hr is None:
        o0, c0 = intervals[0]
        return {
            "status": "unknown",
            "availability_status": AVAILABILITY_UNKNOWN,
            "reason": "Unparseable scheduled start time",
            "open_hour": o0,
            "close_hour": c0 if c0 <= 24.0 else c0 - 24.0,
            "open_intervals": intervals,
            "available_windows_str": parsed["formatted_windows"],
            "suggested_time": None,
            "arrival_hour": None,
            "departure_hour": None,
        }

    dur_hr = max(0.25, float(visit_duration_minutes) / 60.0)
    end_hr = start_hr + dur_hr

    # Check every open interval (exact fit: arrival >= open AND departure <= close)
    for o_hr, c_hr in intervals:
        eff_start = start_hr
        eff_end = end_hr
        if eff_start < 6.0 and o_hr >= 12.0 and c_hr > 24.0:
            eff_start += 24.0
            eff_end += 24.0
        if eff_start >= o_hr - 1e-4 and eff_end <= c_hr + 1e-4 and eff_end > eff_start:
            disp_c = c_hr if c_hr <= 24.0 else c_hr - 24.0
            return {
                "status": "open",
                "availability_status": AVAILABILITY_CONFIRMED_OPEN,
                "reason": (
                    f"Confirmed open ({parsed['formatted_windows']}); "
                    f"scheduled {_format_hour_12h(start_hr)}-{_format_hour_12h(end_hr)}"
                ),
                "open_hour": o_hr,
                "close_hour": disp_c,
                "open_intervals": intervals,
                "available_windows_str": parsed["formatted_windows"],
                "suggested_time": None,
                "arrival_hour": round(start_hr, 4),
                "departure_hour": round(end_hr, 4),
            }

    # Check if arrival fell inside an interval, but visit overflowed its closing time
    for o_hr, c_hr in intervals:
        if start_hr >= o_hr - 1e-4 and start_hr < c_hr - 1e-4:
            disp_c = c_hr if c_hr <= 24.0 else c_hr - 24.0
            sug_hr = _pick_best_slot_across_intervals(
                intervals, dur_hr, preferred_window=preferred_window
            )
            return {
                "status": "exceeds_closing",
                "availability_status": AVAILABILITY_CONFIRMED_CLOSED,
                "reason": (
                    f"Scheduled {start_time_str} ({int(visit_duration_minutes)} min) extends past "
                    f"closing time ({_format_hour_12h(disp_c)})"
                ),
                "open_hour": o_hr,
                "close_hour": disp_c,
                "open_intervals": intervals,
                "available_windows_str": parsed["formatted_windows"],
                "suggested_time": _format_hour_12h(sug_hr) if sug_hr is not None else None,
                "arrival_hour": round(start_hr, 4),
                "departure_hour": round(end_hr, 4),
            }

    # Otherwise arrival falls outside all open intervals on this date
    sug_hr = _pick_best_slot_across_intervals(
        intervals, dur_hr, preferred_window=preferred_window
    )
    o0, c0 = intervals[0]
    disp_c0 = c0 if c0 <= 24.0 else c0 - 24.0
    return {
        "status": "closed",
        "availability_status": AVAILABILITY_CONFIRMED_CLOSED,
        "reason": f"Scheduled arrival {start_time_str} is outside open windows ({parsed['formatted_windows']})",
        "open_hour": o0,
        "close_hour": disp_c0,
        "open_intervals": intervals,
        "available_windows_str": parsed["formatted_windows"],
        "suggested_time": _format_hour_12h(sug_hr) if sug_hr is not None else None,
        "arrival_hour": round(start_hr, 4),
        "departure_hour": round(end_hr, 4),
    }


def _format_hour_12h(hour_val: float) -> str:
    total_mins = int(round((hour_val % 24.0) * 60.0))
    h24, m = divmod(total_mins, 60)
    suffix = "AM" if h24 < 12 else "PM"
    h12 = h24 % 12 or 12
    return f"{h12:02d}:{m:02d} {suffix}"


def _parse_hhmm(time_str: str) -> float | None:
    """Parse "HH:MM" or "H:MM AM/PM" to float hours (e.g. 14.5 = 14:30)."""
    if not time_str:
        return None
    time_str = time_str.strip()
    # Handle AM/PM
    upper = time_str.upper()
    is_pm = "PM" in upper
    is_am = "AM" in upper
    time_str = re.sub(r"[AaPpMm\s]", "", time_str)
    parts = time_str.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        if is_pm and hour != 12:
            hour += 12
        if is_am and hour == 12:
            hour = 0
        return hour + minute / 60.0
    except (ValueError, IndexError):
        return None


# -----------------------------------------------------------------------
# LiveContextEngine
# -----------------------------------------------------------------------

class LiveContextEngine:
    """
    Builds LiveContext from real providers and evaluates activities
    to emit CognitiveDecision objects.

    External data sources:
        WeatherService      → Open-Meteo daily forecast
        Geoapify            → opening_hours (passed in via enrichment results)

    This class makes decisions. Qwen generates the itinerary text.
    """

    def __init__(self, weather_service: WeatherService) -> None:
        self._weather = weather_service

    # ------------------------------------------------------------------
    # Build LiveContext (before Qwen)
    # ------------------------------------------------------------------

    async def build_live_context(
        self,
        destination: str,
        lat: float,
        lon: float,
        start_date: date,
        end_date: date,
    ) -> LiveContext:
        """
        Fetch real-world data for all travel dates.
        Called BEFORE Gemini generates the itinerary so weather constraints
        can be injected into the prompt.

        Uses WeatherService.get_forecast_range() to fetch ALL travel dates
        in a SINGLE HTTP request — avoids per-day loops that caused HTTP 429.
        Weather failure is non-fatal: returns an unavailable LiveContext so
        trip generation continues without weather data.
        """
        live = LiveContext(
            travel_start_date=start_date,
            travel_end_date=end_date,
            current_datetime=datetime.now(tz=_IST),
            unavailable_sources=["traffic", "events"],
        )

        try:
            # Batch fetch all travel dates in ONE HTTP request
            weather_by_date = await self._weather.get_forecast_range(
                lat, lon, start_date, end_date
            )
        except Exception as exc:
            # Should not happen (get_forecast_range handles errors internally),
            # but guard defensively so trip generation is never blocked.
            logger.warning(
                "SCIF_CONTEXT build_live_context weather fetch failed for %r: %s "
                "— continuing without weather data",
                destination, exc,
            )
            live.unavailable_sources.append("weather")
            return live

        weather_available = False
        for travel_date, snapshot_raw in weather_by_date.items():
            snap = WeatherSnapshot(
                date=travel_date,
                status=snapshot_raw.get("status", "unavailable"),
                condition=snapshot_raw.get("condition"),
                temperature_max=snapshot_raw.get("temperature_max"),
                temperature_min=snapshot_raw.get("temperature_min"),
                rain_probability=snapshot_raw.get("rain_probability"),
                precipitation_mm=snapshot_raw.get("precipitation_mm"),
                wind_speed=snapshot_raw.get("wind_speed"),
                is_suitable_outdoor=snapshot_raw.get("is_suitable_outdoor", True),
                suitability_score=snapshot_raw.get("suitability_score", 0.5),
                source=snapshot_raw.get("source", "unavailable"),
                reason=snapshot_raw.get("reason"),
            )
            live.weather_by_date[travel_date] = snap
            if snap.status == "available":
                weather_available = True

        if weather_available:
            live.available_sources.append("weather")
        else:
            live.unavailable_sources.append("weather")

        logger.info(
            "SCIF_CONTEXT_BUILT destination=%s lat=%.4f lon=%.4f "
            "travel_dates=%s_to_%s weather_status=%s available_sources=%s",
            destination, lat, lon,
            start_date.isoformat(), end_date.isoformat(),
            "available" if weather_available else "unavailable",
            live.available_sources,
        )
        return live

    # ------------------------------------------------------------------
    # Populate opening hours from Geoapify enrichment results (post-enrichment)
    # ------------------------------------------------------------------

    def ingest_opening_hours(
        self,
        live: LiveContext,
        enrichment_results: list[dict],
        travel_date: date,
        activity_time_str: str,
    ) -> None:
        """
        Parse opening_hours from Geoapify place enrichment results and
        populate live.opening_hours. Called after PlaceEnrichmentService
        returns results for each activity.

        enrichment_results: list of enriched activity dicts with
            place_enrichment.opening_hours (from Geoapify)
        """
        for result in enrichment_results:
            enrichment = result.get("place_enrichment") or {}
            place_id = enrichment.get("source_id") or result.get("place_id") or ""
            place_name = enrichment.get("matched_place_name") or result.get("title", "")
            raw_hours = enrichment.get("opening_hours") or result.get("opening_hours")
            business_status = enrichment.get("business_status") or result.get("business_status")
            special_days = enrichment.get("special_days") or result.get("special_days")
            opening_periods = enrichment.get("opening_periods") or result.get("opening_periods")

            if not place_id:
                continue

            weekday_idx = travel_date.weekday()
            weekday_abbr = _WEEKDAY_ABBR.get(weekday_idx, "Mo")
            act_time = str(result.get("arrival_time") or result.get("time") or activity_time_str)
            cat = str(result.get("category") or "").lower()
            dur_min = int(
                result.get("preferred_duration_minutes")
                or result.get("duration_minutes")
                or (45 if cat == "meal" else 75)
            )

            win = evaluate_visit_window(
                raw_hours,
                travel_date,
                act_time,
                visit_duration_minutes=dur_min,
                business_status=business_status,
                special_days=special_days,
                opening_periods=opening_periods,
            )
            w_status = win.get("status")
            avail_status = str(win.get("availability_status") or AVAILABILITY_HOURS_UNAVAILABLE)

            if raw_hours or special_days or opening_periods or str(business_status or "").upper() in ("CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY"):
                if w_status in ("closed", "exceeds_closing"):
                    status = "closed"
                    is_open = False
                elif w_status == "open":
                    status = "open"
                    is_open = True
                else:
                    status = "unknown"
                    is_open = None
                source = str(enrichment.get("source") or enrichment.get("provider_used") or "google")
                live.available_sources = list(
                    set(live.available_sources) | {"opening_hours"}
                )
            else:
                status = "unknown"
                is_open = None
                source = "unavailable"
                avail_status = (
                    AVAILABILITY_TEMPORARILY_CLOSED
                    if str(business_status or "").upper() == "CLOSED_TEMPORARILY"
                    else AVAILABILITY_HOURS_UNAVAILABLE
                )

            snap = OpeningHoursSnapshot(
                place_id=place_id,
                place_name=place_name,
                raw_hours=raw_hours,
                status=status,
                is_open=is_open,
                checked_date=travel_date,
                checked_weekday=weekday_abbr,
                source=source,
                availability_status=avail_status,
                open_intervals=list(win.get("open_intervals") or []),
            )
            live.opening_hours[place_id] = snap

    # ------------------------------------------------------------------
    # Evaluate activities → CognitiveDecision[]
    # ------------------------------------------------------------------

    def evaluate_activities(
        self,
        days: list[dict],
        live: LiveContext,
        start_date: date,
    ) -> list[CognitiveDecision]:
        """
        Walk every activity in every day and emit explicit CognitiveDecisions.

        Called TWICE in the pipeline:
            Pass 1 (pre-Qwen): weather decisions only → injected into prompt
            Pass 2 (post-Geoapify): opening-hours decisions → applied to plan

        The higher-priority decision (reject > reschedule > warn > approve)
        wins when multiple decisions apply to the same activity.
        """
        decisions: list[CognitiveDecision] = []

        for day_idx, day in enumerate(days):
            activity_date = start_date + timedelta(days=day_idx)
            weather = live.weather_by_date.get(activity_date)

            for activity in day.get("activities", []):
                title = str(activity.get("title") or "")
                category = str(activity.get("category") or "").lower()
                time_str = str(activity.get("time") or "")
                place_id = (
                    (activity.get("place_enrichment") or {}).get("source_id") or ""
                )

                decision: CognitiveDecision | None = None

                # --------------------------------------------------------
                # Check 1: Opening hours (reject only if confirmed closed)
                # --------------------------------------------------------
                enr_act = activity.get("place_enrichment") or {}
                raw_h_act = enr_act.get("opening_hours") or activity.get("opening_hours")
                bstat_act = enr_act.get("business_status") or activity.get("business_status")
                sdays_act = enr_act.get("special_days") or activity.get("special_days")
                periods_act = enr_act.get("opening_periods") or activity.get("opening_periods")

                if (place_id and place_id in live.opening_hours) or raw_h_act or sdays_act or periods_act or bstat_act:
                    oh = live.opening_hours.get(place_id)
                    dur_min = int(
                        activity.get("preferred_duration_minutes")
                        or activity.get("duration_minutes")
                        or (45 if category == "meal" else 75)
                    )
                    effective_raw = (oh.raw_hours if oh else None) or raw_h_act
                    win_check = evaluate_visit_window(
                        effective_raw,
                        activity_date,
                        str(activity.get("arrival_time") or time_str),
                        visit_duration_minutes=dur_min,
                        business_status=bstat_act,
                        special_days=sdays_act,
                        opening_periods=periods_act,
                    )
                    if (
                        win_check["status"] in ("closed", "exceeds_closing")
                        or (oh is not None and oh.status == "closed" and win_check["status"] == "unknown")
                    ):
                        is_partial_overflow = win_check.get("status") == "exceeds_closing"
                        decision = CognitiveDecision(
                            place=title,
                            decision="reschedule" if (is_partial_overflow or win_check.get("suggested_time")) and win_check.get("suggested_time") else "reject",
                            suggested_time=win_check.get("suggested_time"),
                            reason=win_check.get("reason") or (
                                f"Confirmed closed on {activity_date.strftime('%A')} "
                                f"({oh.checked_weekday if oh else activity_date.strftime('%a')}) per verified opening hours"
                            ),
                            evidence={
                                "opening_status": win_check.get("status") or "closed",
                                "availability_status": win_check.get("availability_status") or AVAILABILITY_CONFIRMED_CLOSED,
                                "raw_hours": effective_raw,
                                "checked_date": activity_date.isoformat(),
                                "source": (oh.source if oh else None) or enr_act.get("source") or "google",
                            },
                            confidence=1.0,
                        )
                        logger.info(
                            "SCIF_DECISION place=%r decision=%s "
                            "reason=%s date=%s source=%s",
                            title,
                            decision.decision,
                            decision.reason,
                            activity_date.isoformat(),
                            decision.evidence.get("source"),
                        )

                # --------------------------------------------------------
                # Check 2: Weather (outdoor categories only)
                # --------------------------------------------------------
                if decision is None and weather and weather.status == "available":
                    is_outdoor = category in _OUTDOOR_CATEGORIES or any(
                        kw in title.lower() for kw in
                        ["beach", "park", "garden", "outdoor", "trek", "trail",
                         "lake", "river", "coast", "hilltop", "fort", "lighthouse"]
                    )

                    if is_outdoor:
                        rain_prob = weather.rain_probability or 0.0
                        condition = weather.condition or ""

                        if "Thunderstorm" in condition:
                            decision = CognitiveDecision(
                                place=title,
                                decision="reject",
                                reason="Thunderstorm forecast — outdoor activity unsafe",
                                evidence={
                                    "condition": condition,
                                    "rain_probability": rain_prob,
                                    "date": activity_date.isoformat(),
                                    "source": "open-meteo",
                                },
                                confidence=0.95,
                            )
                            logger.info(
                                "SCIF_DECISION place=%r decision=reject "
                                "reason=thunderstorm date=%s condition=%s rain_prob=%.2f",
                                title, activity_date.isoformat(), condition, rain_prob,
                            )

                        elif rain_prob >= _RAIN_RESCHEDULE_THRESHOLD:
                            # If activity is already in safe morning window, approve
                            activity_hour = _parse_hhmm(time_str) or 12.0
                            if activity_hour < 9.0:
                                decision = CognitiveDecision(
                                    place=title,
                                    decision="approve",
                                    reason="Scheduled in early morning — rain expected later",
                                    evidence={
                                        "rain_probability": rain_prob,
                                        "condition": condition,
                                        "source": "open-meteo",
                                    },
                                    confidence=0.85,
                                )
                            else:
                                decision = CognitiveDecision(
                                    place=title,
                                    decision="reschedule",
                                    reason=(
                                        f"High rain probability ({int(rain_prob * 100)}%) "
                                        f"forecast — move outdoor visit to morning"
                                    ),
                                    evidence={
                                        "rain_probability": rain_prob,
                                        "condition": condition,
                                        "date": activity_date.isoformat(),
                                        "source": "open-meteo",
                                    },
                                    confidence=0.90,
                                    suggested_time=_MORNING_SAFE_SLOT,
                                )
                                logger.info(
                                    "SCIF_DECISION place=%r decision=reschedule "
                                    "reason=heavy_rain date=%s rain_prob=%.2f "
                                    "suggested_time=%s",
                                    title, activity_date.isoformat(),
                                    rain_prob, _MORNING_SAFE_SLOT,
                                )

                        elif rain_prob >= _RAIN_WARN_THRESHOLD or not weather.is_suitable_outdoor:
                            decision = CognitiveDecision(
                                place=title,
                                decision="warn",
                                reason=(
                                    f"Moderate rain risk ({int(rain_prob * 100)}%) "
                                    f"— plan for possible light rain"
                                ),
                                evidence={
                                    "rain_probability": rain_prob,
                                    "condition": condition,
                                    "source": "open-meteo",
                                },
                                confidence=0.75,
                            )

                # Default: approve (no issues found)
                if decision is None:
                    decision = CognitiveDecision(
                        place=title,
                        decision="approve",
                        reason="No weather or hours issues detected",
                        evidence={"source": "scif"},
                        confidence=0.80,
                    )

                decisions.append(decision)

        return decisions

    # ------------------------------------------------------------------
    # Derive human-readable planning constraints for the Qwen prompt
    # ------------------------------------------------------------------

    def derive_constraints(
        self,
        live: LiveContext,
        start_date: date,
        end_date: date,
    ) -> list[str]:
        """
        Translate live context into human-readable planning constraints
        that will be injected into the Qwen itinerary prompt.

        These represent FACTS from external providers.
        Qwen must not override them.
        """
        constraints: list[str] = []
        current = start_date
        day_num = 1
        while current <= end_date:
            snap = live.weather_by_date.get(current)
            if snap and snap.status == "available":
                rain_prob = snap.rain_probability or 0.0
                cond = snap.condition or "Unknown"
                temp_info = ""
                if snap.temperature_max and snap.temperature_min:
                    temp_info = f" ({snap.temperature_min:.0f}–{snap.temperature_max:.0f}°C)"

                if "Thunderstorm" in cond:
                    constraints.append(
                        f"Day {day_num} ({current.strftime('%b %d')}): Thunderstorm forecast{temp_info}. "
                        f"AVOID all outdoor activities. Schedule indoor alternatives only."
                    )
                elif rain_prob >= _RAIN_RESCHEDULE_THRESHOLD:
                    constraints.append(
                        f"Day {day_num} ({current.strftime('%b %d')}): Heavy rain forecast "
                        f"({int(rain_prob*100)}% probability), {cond}{temp_info}. "
                        f"Schedule outdoor activities before 09:00 AM only. Use indoor alternatives in afternoon."
                    )
                elif rain_prob >= _RAIN_WARN_THRESHOLD:
                    constraints.append(
                        f"Day {day_num} ({current.strftime('%b %d')}): Moderate rain risk "
                        f"({int(rain_prob*100)}%){temp_info}. Prefer morning for outdoor activities."
                    )
                elif not snap.is_suitable_outdoor:
                    constraints.append(
                        f"Day {day_num} ({current.strftime('%b %d')}): {cond}{temp_info}. "
                        f"Consider indoor alternatives for outdoor activities."
                    )
            current += timedelta(days=1)
            day_num += 1

        if not constraints and "weather" not in live.available_sources:
            constraints.append(
                "Weather data unavailable for this date range — plan for typical conditions."
            )

        return constraints

    # ------------------------------------------------------------------
    # Build CognitiveContext (final assembly after all stages)
    # ------------------------------------------------------------------

    def build_cognitive_context(
        self,
        request_dict: dict,
        memory_items: int,
        memory_summary: str,
        live: LiveContext,
        constraints: list[str],
        decisions: list[CognitiveDecision],
    ) -> CognitiveContext:
        return CognitiveContext(
            current_request=request_dict,
            memory_items=memory_items,
            memory_summary=memory_summary,
            live_context=live,
            constraints=constraints,
            decisions=decisions,
        )


_live_context_engine: LiveContextEngine | None = None


def get_live_context_engine() -> LiveContextEngine:
    global _live_context_engine
    if _live_context_engine is None:
        from app.integrations.weather_service import get_weather_service
        _live_context_engine = LiveContextEngine(get_weather_service())
    return _live_context_engine
