"""
Google Places Provider for SmartTrip AI.

Implements PlaceProvider using the Google Places API (New):
    POST /places:searchNearby  — discover attractions by type
    POST /places:searchText    — text search for restaurants and geocoding
    GET  /places/{name}        — place details by place_id

Design rules:
- API key is NEVER logged, never included in any response.
- Returns [] / None on any failure — never fabricated data.
- In-memory cache per instance lifetime (one itinerary generation).
- 429 / 5xx → exponential backoff, max 2 retries.
- Request only required fields via X-Goog-FieldMask header (cost control).
- Tourist types are explicitly filtered — commercial businesses are excluded
  from attraction searches.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.integrations.place_provider import (
    GeoPoint,
    PlaceCandidate,
    PlaceDetails,
    PlaceProvider,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Google place types considered tourist-relevant for attraction slots.
# Sorted by relevance weight (used by TouristRanker).
# ---------------------------------------------------------------------------
TOURIST_TYPES: dict[str, float] = {
    "tourist_attraction": 1.0,
    "historical_landmark": 1.0,
    "museum": 1.0,
    "hindu_temple": 1.0,
    "mosque": 0.95,
    "church": 0.9,
    "jain_temple": 1.0,
    "buddhist_temple": 0.95,
    "place_of_worship": 0.85,
    "art_gallery": 0.9,
    "national_park": 1.0,
    "park": 0.7,
    "wildlife_refuge": 0.85,
    "nature_preserve": 0.85,
    "zoo": 0.8,
    "aquarium": 0.85,
    "amusement_park": 0.75,
    "cultural_center": 0.9,
    "library": 0.6,
    "stadium": 0.6,
    "performing_arts_theater": 0.8,
    "movie_theater": 0.5,
    "monument": 0.9,
    "sculpture": 0.7,
    "ruins": 0.9,
    "fort": 1.0,
    "palace": 1.0,
    "castle": 1.0,
    "lighthouse": 0.8,
    "beach": 0.85,
    "viewpoint": 0.9,
    "observation_deck": 0.85,
    "botanical_garden": 0.85,
    "garden": 0.7,
    "waterfall": 0.9,
    "lake": 0.75,
    "cave": 0.85,
    "market": 0.65,
    "marketplace": 0.65,
}

# Google types that are purely commercial — penalized for attraction slots
COMMERCIAL_TYPES: set[str] = {
    "shopping_mall", "department_store", "grocery_store", "supermarket",
    "convenience_store", "gas_station", "pharmacy", "hardware_store",
    "clothing_store", "shoe_store", "jewelry_store", "electronics_store",
    "furniture_store", "home_goods_store", "liquor_store", "book_store",
    "florist", "pet_store", "sporting_goods_store",
    "juice_bar", "ice_cream_shop", "bakery",
    "atm", "bank", "insurance_agency", "accounting", "real_estate_agency",
    "storage", "car_dealer", "car_repair", "car_wash",
    "laundry", "gym", "beauty_salon", "hair_salon", "spa",
}

# Types included in attraction search (strictly valid Google Places API New Table A types)
ATTRACTION_INCLUDED_TYPES: list[str] = [
    "tourist_attraction",
    "historical_landmark",
    "museum",
    "hindu_temple",
    "mosque",
    "church",
    "buddhist_temple",
    "art_gallery",
    "national_park",
    "park",
    "botanical_garden",
    "beach",
    "observation_deck",
    "zoo",
    "aquarium",
    "amusement_park",
    "cultural_center",
    "performing_arts_theater",
]

# Types included in restaurant search
RESTAURANT_INCLUDED_TYPES: list[str] = [
    "restaurant",
    "cafe",
    "meal_delivery",
    "meal_takeaway",
    "food_court",
    "bakery",
    "bar",
]

# Field mask for search results (includes photo references, primaryType, and editorialSummary)
_SEARCH_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,"
    "places.location,places.rating,places.userRatingCount,"
    "places.types,places.primaryType,places.editorialSummary,"
    "places.regularOpeningHours,places.currentOpeningHours,"
    "places.businessStatus,places.priceLevel,places.nationalPhoneNumber,"
    "places.googleMapsUri,places.websiteUri,places.photos,places.utcOffsetMinutes"
)

# Field mask for place details
_DETAILS_FIELD_MASK = (
    "id,displayName,formattedAddress,location,rating,userRatingCount,"
    "types,primaryType,editorialSummary,regularOpeningHours,currentOpeningHours,businessStatus,"
    "priceLevel,websiteUri,googleMapsUri,nationalPhoneNumber,photos,utcOffsetMinutes"
)

_PRICE_RANGE_LABELS: dict[int, str] = {
    0: "Free",
    1: "Budget",
    2: "Moderate",
    3: "Expensive",
    4: "Very Expensive",
}

import re as _re
_PHOTO_REF_RE = _re.compile(r"^places/[A-Za-z0-9_.-]+/photos/[A-Za-z0-9_.-]+$")
_PHOTO_CACHE_TTL_SECONDS = 3600.0
_PHOTO_CACHE_MAX_ENTRIES = 120

_RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
_MAX_RETRIES = 2
_BASE_BACKOFF_SECONDS = 1.0
_CACHE_TTL_SECONDS = 600.0  # 10 min bounded in-memory cache (respects Places TOS)


class _GoogleAuthError(Exception):
    """Raised internally when Google Places returns 401/403 so caller disables Google calls."""


async def _post_with_retry(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout: float,
) -> dict[str, Any] | None:
    """POST with exponential backoff. Returns parsed JSON or None.
    401/403 raise _GoogleAuthError immediately — no retry.
    """
    for attempt in range(_MAX_RETRIES + 1):
        try:
            start = time.perf_counter()
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, headers=headers, json=body)
            latency_ms = round((time.perf_counter() - start) * 1000)

            if resp.status_code == 200:
                return resp.json()

            # Auth failures — abort immediately, no retry.
            if resp.status_code in (401, 403):
                logger.error(
                    "provider=google operation=search status=%s "
                    "reason=auth_failure — verify GOOGLE_PLACES_API_KEY in Render env vars "
                    "and confirm 'Places API (New)' is enabled in Google Cloud Console "
                    "(not the legacy Places API). Key restrictions must allow this server IP.",
                    resp.status_code,
                )
                raise _GoogleAuthError(f"HTTP {resp.status_code}")

            if resp.status_code in _RETRY_STATUS_CODES and attempt < _MAX_RETRIES:
                wait = _BASE_BACKOFF_SECONDS * (2 ** attempt)
                logger.warning(
                    "GooglePlaces HTTP %s — retry %d/%d in %.1fs url=%s",
                    resp.status_code, attempt + 1, _MAX_RETRIES, wait, url,
                )
                await asyncio.sleep(wait)
                continue

            err_detail = ""
            if resp.status_code == 400:
                try:
                    err_detail = resp.text[:250]
                except Exception:
                    err_detail = ""
            logger.warning(
                "GooglePlaces non-retryable HTTP %s url=%s latency_ms=%d detail=%r",
                resp.status_code, url, latency_ms, err_detail,
            )
            return None

        except _GoogleAuthError:
            raise
        except httpx.TimeoutException:
            logger.warning("GooglePlaces timeout url=%s attempt=%d", url, attempt)
        except Exception as exc:
            logger.warning("GooglePlaces request failed url=%s attempt=%d: %s", url, attempt, exc)

        if attempt < _MAX_RETRIES:
            await asyncio.sleep(_BASE_BACKOFF_SECONDS * (2 ** attempt))

    return None


def _google_date_obj_to_iso(date_obj: Any) -> str | None:
    if not isinstance(date_obj, dict):
        return None
    try:
        y = int(date_obj["year"])
        m = int(date_obj["month"])
        d = int(date_obj["day"])
        return f"{y:04d}-{m:02d}-{d:02d}"
    except (KeyError, TypeError, ValueError):
        return None


def _google_point_to_float(pt: Any) -> float | None:
    if not isinstance(pt, dict):
        return None
    try:
        h = int(pt.get("hour", 0))
        m = int(pt.get("minute", 0))
        return h + (m / 60.0)
    except (TypeError, ValueError):
        return None


def _parse_opening_hours_metadata(place_data: dict[str, Any]) -> dict[str, Any]:
    """
    Extract normalized opening-hours string, structured periods (Monday=0..Sunday=6),
    date-specific specialDays closures/overrides, and UTC offset from Google Places API (New).
    Prefers currentOpeningHours over regularOpeningHours. Never fabricates hours.
    """
    selected_key: str | None = None
    hours_obj: dict[str, Any] | None = None
    for key in ("currentOpeningHours", "regularOpeningHours"):
        obj = place_data.get(key)
        if isinstance(obj, dict) and obj:
            selected_key = key
            hours_obj = obj
            break

    raw_hours: str | None = None
    structured_periods: list[dict[str, Any]] = []
    special_days_map: dict[str, dict[str, Any]] = {}

    if hours_obj:
        descriptions = hours_obj.get("weekdayDescriptions")
        if descriptions and isinstance(descriptions, list):
            cleaned = [str(d).strip() for d in descriptions[:7] if str(d).strip()]
            if cleaned:
                raw_hours = "; ".join(cleaned)

        # Parse structured periods (Google day: 0=Sun..6=Sat -> Python: (day-1)%7)
        date_intervals: dict[str, list[list[float]]] = {}
        for period in hours_obj.get("periods") or []:
            if not isinstance(period, dict):
                continue
            op = period.get("open") or {}
            cl = period.get("close") or {}
            op_date_iso = _google_date_obj_to_iso(op.get("date"))
            o_hr = _google_point_to_float(op)
            c_hr = _google_point_to_float(cl) if cl else (24.0 if o_hr == 0.0 else None)

            if op_date_iso is not None:
                if o_hr is not None and c_hr is not None:
                    eff_c = c_hr if c_hr > o_hr else c_hr + 24.0
                    date_intervals.setdefault(op_date_iso, []).append([round(o_hr, 4), round(eff_c, 4)])
                continue

            g_day = op.get("day")
            if g_day is None or o_hr is None:
                continue
            try:
                py_weekday = (int(g_day) - 1) % 7
            except (TypeError, ValueError):
                continue
            if not cl:
                # Google omits close only when venue is open 24 hours continuously
                structured_periods.append({
                    "weekday": py_weekday,
                    "open_hour": 0.0,
                    "close_hour": 24.0,
                })
            elif c_hr is not None:
                close_g_day = cl.get("day")
                crosses = (
                    (close_g_day is not None and int(close_g_day) != int(g_day))
                    or c_hr <= o_hr
                )
                eff_c = c_hr + 24.0 if crosses and c_hr <= o_hr else c_hr
                structured_periods.append({
                    "weekday": py_weekday,
                    "open_hour": round(o_hr, 4),
                    "close_hour": round(eff_c, 4),
                })

        # Special exception dates (holiday closures or altered date-specific hours)
        for sd in hours_obj.get("specialDays") or []:
            if not isinstance(sd, dict):
                continue
            sd_iso = _google_date_obj_to_iso(sd.get("date"))
            if not sd_iso:
                continue
            intervals = date_intervals.get(sd_iso, [])
            special_days_map[sd_iso] = {
                "date": sd_iso,
                "closed": len(intervals) == 0,
                "open_intervals": intervals,
                "exceptional": bool(sd.get("exceptional", True)),
            }
        # Also retain any dated currentOpeningHours periods even if not duplicated in specialDays
        cur_obj = place_data.get("currentOpeningHours")
        if isinstance(cur_obj, dict) and date_intervals:
            for d_iso, ivs in date_intervals.items():
                if d_iso not in special_days_map:
                    special_days_map[d_iso] = {
                        "date": d_iso,
                        "closed": len(ivs) == 0,
                        "open_intervals": ivs,
                        "exceptional": True,
                    }

        # If Google omitted weekdayDescriptions but returned periods, synthesize clean string
        if not raw_hours and structured_periods:
            day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            by_wd: dict[int, list[str]] = {i: [] for i in range(7)}
            for p in structured_periods:
                o_m = int(round(p["open_hour"] * 60))
                c_m = int(round((p["close_hour"] % 24.0) * 60))
                if p["open_hour"] == 0.0 and p["close_hour"] == 24.0:
                    by_wd[p["weekday"]].append("Open 24 hours")
                else:
                    oh24, om = divmod(o_m, 60)
                    ch24, cm = divmod(c_m, 60)
                    o_str = f"{oh24 % 12 or 12}:{om:02d} {'AM' if oh24 < 12 else 'PM'}"
                    c_str = f"{ch24 % 12 or 12}:{cm:02d} {'AM' if ch24 < 12 else 'PM'}"
                    by_wd[p["weekday"]].append(f"{o_str} - {c_str}")
            lines = [
                f"{day_names[wd]}: {', '.join(by_wd[wd]) if by_wd[wd] else 'Closed'}"
                for wd in range(7)
            ]
            raw_hours = "; ".join(lines)

    utc_offset = place_data.get("utcOffsetMinutes")
    try:
        utc_offset_int = int(utc_offset) if utc_offset is not None else None
    except (TypeError, ValueError):
        utc_offset_int = None

    open_now_val: bool | None = None
    if isinstance(hours_obj, dict) and isinstance(hours_obj.get("openNow"), bool):
        open_now_val = hours_obj.get("openNow")

    return {
        "opening_hours": raw_hours,
        "opening_hours_source": selected_key or "unavailable",
        "opening_periods": structured_periods,
        "special_days": sorted(special_days_map.values(), key=lambda x: x["date"]),
        "utc_offset_minutes": utc_offset_int,
        "open_now": open_now_val,
    }


def _parse_opening_hours(place_data: dict[str, Any]) -> str | None:
    """
    Extract a simplified opening-hours string from a Google Places result.

    Tries currentOpeningHours first (live data), then regularOpeningHours.
    Returns None if unavailable — never fabricates.
    """
    return _parse_opening_hours_metadata(place_data).get("opening_hours")


def _parse_business_status(place_data: dict[str, Any]) -> str | None:
    """Extract business_status string from Google Places result."""
    return place_data.get("businessStatus")


def _parse_photos(place_data: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Extract the first photo resource name and author attributions."""
    photos = place_data.get("photos")
    if not photos or not isinstance(photos, list):
        return None, []
    first = photos[0] if isinstance(photos[0], dict) else None
    if not first:
        return None, []
    name = str(first.get("name") or "").strip()
    if not name or not _PHOTO_REF_RE.match(name):
        return None, []
    attrs: list[str] = []
    for a in (first.get("authorAttributions") or [])[:3]:
        if isinstance(a, dict) and a.get("displayName"):
            attrs.append(str(a["displayName"]).strip())
    return name, attrs


def _normalize_candidate(place: dict[str, Any], *, source_lat: float, source_lon: float) -> PlaceCandidate | None:
    """Convert a raw Google Places result to a normalized PlaceCandidate."""
    name = (place.get("displayName") or {}).get("text") or ""
    if not name:
        return None

    place_id = place.get("id") or ""
    if not place_id:
        return None

    loc = place.get("location") or {}
    lat = float(loc.get("latitude", source_lat))
    lon = float(loc.get("longitude", source_lon))

    # Rough distance (metres) from source
    import math
    dlat = math.radians(lat - source_lat)
    dlon = math.radians(lon - source_lon)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(source_lat)) * math.cos(math.radians(lat)) * math.sin(dlon / 2) ** 2
    distance_m = 6_371_000 * 2 * math.asin(math.sqrt(a))

    types = place.get("types") or []
    rating_raw = place.get("rating")
    rating = float(rating_raw) if rating_raw is not None else None

    user_count_raw = place.get("userRatingCount")
    user_count = int(user_count_raw) if user_count_raw is not None else None

    price_raw = place.get("priceLevel")
    price_level = None
    if price_raw is not None:
        # Google returns enum strings like "PRICE_LEVEL_MODERATE"
        price_map = {
            "PRICE_LEVEL_FREE": 0,
            "PRICE_LEVEL_INEXPENSIVE": 1,
            "PRICE_LEVEL_MODERATE": 2,
            "PRICE_LEVEL_EXPENSIVE": 3,
            "PRICE_LEVEL_VERY_EXPENSIVE": 4,
        }
        price_level = price_map.get(str(price_raw))

    photo_ref, photo_attrs = _parse_photos(place)
    hours_meta = _parse_opening_hours_metadata(place)
    primary_type = str(place.get("primaryType") or "").strip() or None
    merged_types = list(dict.fromkeys(([primary_type] if primary_type else []) + list(types)))
    summary_txt = ((place.get("editorialSummary") or {}).get("text") or "").strip() or None
    return PlaceCandidate(
        place_id=place_id,
        name=name,
        lat=lat,
        lon=lon,
        address=place.get("formattedAddress"),
        rating=rating,
        user_ratings_total=user_count,
        price_level=price_level,
        types=merged_types,
        opening_hours=hours_meta.get("opening_hours"),
        business_status=_parse_business_status(place),
        distance_m=distance_m,
        source="google",
        website=place.get("websiteUri"),
        google_maps_url=place.get("googleMapsUri"),
        phone=place.get("nationalPhoneNumber"),
        price_range=_PRICE_RANGE_LABELS.get(price_level) if price_level is not None else None,
        photo_reference=photo_ref,
        photo_attributions=photo_attrs,
        summary=summary_txt,
        extra={
            "opening_hours_source": hours_meta.get("opening_hours_source"),
            "opening_periods": hours_meta.get("opening_periods") or [],
            "special_days": hours_meta.get("special_days") or [],
            "utc_offset_minutes": hours_meta.get("utc_offset_minutes"),
            "open_now": hours_meta.get("open_now"),
            "primary_type": primary_type,
            "summary": summary_txt,
        },
    )


class GooglePlacesProvider(PlaceProvider):
    """
    Implements PlaceProvider using the Google Places API (New).

    Endpoints:
        POST /places:searchNearby  — nearby attractions by type
        POST /places:searchText    — text search for restaurants, geocoding
        GET  /places/{id}          — place details

    API key is read from settings.GOOGLE_PLACES_API_KEY.
    If unset, all methods return [] or None gracefully.
    """

    _auth_failed: bool = False

    def __init__(self) -> None:
        self._settings = get_settings()
        self._search_cache: dict[str, list[PlaceCandidate]] = {}
        self._detail_cache: dict[str, PlaceDetails | None] = {}
        self._geocode_cache: dict[str, GeoPoint | None] = {}
        self._cache_expiry: dict[str, float] = {}
        self._inflight_locks: dict[str, asyncio.Lock] = {}
        self._locks_guard = asyncio.Lock()
        # Set to True after first 401/403 — stops all further Google API calls
        self._auth_failed: bool = False
        self._rate_limited_until: float = 0.0
        self._stats: dict[str, Any] = {
            "calls_made": 0,
            "cache_hits": 0,
            "results_returned": 0,
            "errors": 0,
            "total_latency_ms": 0,
            "queries": [],
            "last_failure_reason": "",
        }

    def _ensure_runtime_attrs(self) -> None:
        """Safety net for tests instantiating via __new__()."""
        if not hasattr(self, "_cache_expiry"):
            self._cache_expiry = {}
        if not hasattr(self, "_inflight_locks"):
            self._inflight_locks = {}
        if not hasattr(self, "_locks_guard"):
            self._locks_guard = asyncio.Lock()
        if not hasattr(self, "_rate_limited_until"):
            self._rate_limited_until = 0.0
        if not hasattr(self, "_stats"):
            self._stats = {
                "calls_made": 0,
                "cache_hits": 0,
                "results_returned": 0,
                "errors": 0,
                "total_latency_ms": 0,
                "queries": [],
                "last_failure_reason": "",
            }
        elif "last_failure_reason" not in self._stats:
            self._stats["last_failure_reason"] = ""

    def get_usage_stats(self) -> dict[str, Any]:
        self._ensure_runtime_attrs()
        return {
            **self._stats,
            "queries": list(self._stats["queries"][-20:]),
            "auth_failed": self._auth_failed,
        }

    def reset_usage_stats(self) -> None:
        self._stats = {
            "calls_made": 0,
            "cache_hits": 0,
            "results_returned": 0,
            "errors": 0,
            "total_latency_ms": 0,
            "queries": [],
        }

    async def _get_lock(self, key: str) -> asyncio.Lock:
        self._ensure_runtime_attrs()
        async with self._locks_guard:
            lock = self._inflight_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._inflight_locks[key] = lock
            return lock

    def _get_search_cached(self, key: str) -> list[PlaceCandidate] | None:
        self._ensure_runtime_attrs()
        if key not in self._search_cache:
            return None
        expiry = self._cache_expiry.get(key)
        if expiry is not None and time.monotonic() > expiry:
            self._search_cache.pop(key, None)
            self._cache_expiry.pop(key, None)
            return None
        self._stats["cache_hits"] += 1
        return self._search_cache[key]

    def _set_search_cached(self, key: str, value: list[PlaceCandidate]) -> None:
        self._ensure_runtime_attrs()
        self._search_cache[key] = value
        self._cache_expiry[key] = time.monotonic() + _CACHE_TTL_SECONDS

    @property
    def _api_key(self) -> str | None:
        raw = self._settings.GOOGLE_PLACES_API_KEY
        if not raw:
            return None
        stripped = raw.strip()
        return stripped or None

    @property
    def is_available(self) -> bool:
        """True when a key is configured and has not failed with 401/403."""
        return bool(self._api_key) and not self._auth_failed

    @property
    def _base_url(self) -> str:
        return self._settings.GOOGLE_PLACES_BASE_URL.rstrip("/")

    @property
    def _timeout(self) -> float:
        return float(self._settings.GOOGLE_PLACES_TIMEOUT_SECONDS)

    def _check_key(self, operation: str) -> bool:
        self._ensure_runtime_attrs()
        if self._auth_failed:
            logger.debug(
                "provider=google operation=%s skipped (auth_failed flag set)",
                operation,
            )
            return False
        if not self._api_key:
            logger.warning(
                "provider=google operation=%s status=skipped "
                "reason=GOOGLE_PLACES_API_KEY_not_configured",
                operation,
            )
            return False
        return True

    def _headers(self, field_mask: str) -> dict[str, str]:
        """Build request headers. API key is in header — never logged."""
        return {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self._api_key or "",
            "X-Goog-FieldMask": field_mask,
        }

    # ------------------------------------------------------------------
    # Attraction Search
    # ------------------------------------------------------------------

    def get_unavailable_reason(self) -> str:
        """Return diagnostic reason if Google Places cannot serve requests."""
        self._ensure_runtime_attrs()
        if self._auth_failed:
            return "google_auth_failed"
        if not self._api_key:
            return "google_api_key_missing"
        if time.monotonic() < self._rate_limited_until:
            return "google_rate_limited"
        if self._stats.get("errors", 0) > 0:
            return "google_request_error"
        return "none"

    async def search_attractions(
        self,
        *,
        lat: float,
        lon: float,
        query: str,
        radius_m: int = 5000,
        limit: int = 20,
        included_types: list[str] | None = None,
    ) -> list[PlaceCandidate]:
        """
        Search for tourist attractions near (lat, lon).

        Uses searchNearby with ATTRACTION_INCLUDED_TYPES (or custom included_types)
        and falls back to searchText when searchNearby returns 0 results.
        """
        if not self._check_key("search_attractions"):
            return []

        target_types = included_types or ATTRACTION_INCLUDED_TYPES
        type_tag = f":{','.join(sorted(target_types[:4]))}" if included_types else ""
        nearby_key = f"nearby:{round(lat, 3)},{round(lon, 3)},{radius_m}{type_tag}"
        cached_nearby = self._get_search_cached(nearby_key)
        if cached_nearby is not None and (cached_nearby or not query):
            return cached_nearby

        lock = await self._get_lock(nearby_key)
        async with lock:
            cached_nearby = self._get_search_cached(nearby_key)
            if cached_nearby is not None and cached_nearby:
                return cached_nearby

            results = await self._nearby_search(
                lat=lat, lon=lon,
                included_types=target_types,
                radius_m=radius_m,
                limit=limit,
                operation_label="search_attractions_nearby",
            )
            if results:
                self._set_search_cached(nearby_key, results)
                return results

        # Fallback: text search when nearby returns nothing
        if query:
            return await self.search_attractions_by_text(
                lat=lat,
                lon=lon,
                query=query,
                radius_m=radius_m,
                limit=limit,
            )

        return []

    async def search_attractions_by_text(
        self,
        *,
        lat: float,
        lon: float,
        query: str,
        radius_m: int = 15000,
        limit: int = 20,
    ) -> list[PlaceCandidate]:
        """
        Search attractions using Places API (New) searchText for specific place names
        or categories (beaches, viewpoints, monuments, markets, local experiences).
        """
        if not query or not self._check_key("search_attractions_by_text"):
            return []

        text_key = f"attr_text:{round(lat, 3)},{round(lon, 3)},{radius_m},{query.strip().lower()[:60]}"
        cached_text = self._get_search_cached(text_key)
        if cached_text is not None:
            return cached_text

        lock = await self._get_lock(text_key)
        async with lock:
            cached_text = self._get_search_cached(text_key)
            if cached_text is not None:
                return cached_text
            results = await self._text_search(
                query=query,
                lat=lat,
                lon=lon,
                radius_m=radius_m,
                limit=limit,
                operation_label="search_attractions_text",
            )
            self._set_search_cached(text_key, results)
            return results

    async def search_multi_category_attractions(
        self,
        *,
        lat: float,
        lon: float,
        destination: str,
        interests: list[str] | None = None,
        radius_m: int = 25000,
        seed_queries: list[str] | None = None,
    ) -> list[PlaceCandidate]:
        """
        Retrieve a diverse set of real attractions across all major tourist
        categories concurrently (strict Table A includedTypes + targeted text
        searches + optional Destination Intelligence seed queries) and deduplicate
        by place_id.
        """
        if not self._check_key("search_multi_category_attractions"):
            return []

        landmarks_culture_types = [
            "tourist_attraction", "historical_landmark", "museum",
            "cultural_center", "art_gallery",
        ]
        heritage_temple_types = [
            "hindu_temple", "mosque", "church", "buddhist_temple",
            "performing_arts_theater",
        ]
        nature_park_types = [
            "national_park", "park", "botanical_garden",
            "zoo", "aquarium", "amusement_park",
        ]
        coastal_viewpoint_types = [
            "beach", "observation_deck",
        ]
        shopping_market_types = [
            "market", "shopping_mall",
        ]

        eff_radius = max(radius_m, 25000)
        wide_radius = min(40000, max(radius_m, 35000))

        # Run complementary nearby + targeted searchText queries across all tourism categories
        # (unlike search_attractions() which skips text search when nearby returns anything).
        query_specs: list[tuple[str, Any, bool]] = [
            ("nearby:landmarks_culture", self.search_attractions(
                lat=lat, lon=lon,
                query=f"tourist attractions landmarks museums in {destination}",
                radius_m=eff_radius, limit=20,
                included_types=landmarks_culture_types,
            ), False),
            ("nearby:religious_heritage", self.search_attractions(
                lat=lat, lon=lon,
                query=f"temples cultural heritage sites in {destination}",
                radius_m=wide_radius, limit=15,
                included_types=heritage_temple_types,
            ), False),
            ("nearby:nature_wildlife", self.search_attractions(
                lat=lat, lon=lon,
                query=f"parks gardens nature wildlife adventure in {destination}",
                radius_m=wide_radius, limit=15,
                included_types=nature_park_types,
            ), False),
            ("nearby:coastal_viewpoints", self.search_attractions(
                lat=lat, lon=lon,
                query=f"beaches viewpoints scenic spots in {destination}",
                radius_m=wide_radius, limit=15,
                included_types=coastal_viewpoint_types,
            ), False),
            ("nearby:markets_culture", self.search_attractions(
                lat=lat, lon=lon,
                query=f"local markets shopping areas in {destination}",
                radius_m=min(eff_radius, 20000), limit=10,
                included_types=shopping_market_types,
            ), False),
            ("text:major_landmarks", self.search_attractions_by_text(
                lat=lat, lon=lon,
                query=f"famous tourist attractions major landmarks monuments forts museums in {destination}",
                radius_m=wide_radius, limit=20,
            ), False),
            ("text:beaches_viewpoints_hills", self.search_attractions_by_text(
                lat=lat, lon=lon,
                query=f"best viewpoints hills hilltop parks ropeway beaches scenic spots in {destination}",
                radius_m=wide_radius, limit=20,
            ), False),
            ("text:temples_cultural_heritage", self.search_attractions_by_text(
                lat=lat, lon=lon,
                query=f"famous temples heritage complexes historical cultural attractions in {destination}",
                radius_m=wide_radius, limit=20,
            ), False),
            ("text:nature_adventure_experiences", self.search_attractions_by_text(
                lat=lat, lon=lon,
                query=f"wildlife zoo waterfalls caves trekking local experiences in {destination}",
                radius_m=wide_radius, limit=20,
            ), False),
        ]
        if interests:
            query_specs.append((
                "text:user_interests",
                self.search_attractions_by_text(
                    lat=lat, lon=lon,
                    query=f"{', '.join(interests[:3])} top attractions experiences in {destination}",
                    radius_m=wide_radius, limit=15,
                ),
                False,
            ))
        for seed in (seed_queries or [])[:10]:
            seed_clean = str(seed).strip()
            if not seed_clean:
                continue
            q_txt = seed_clean if destination.lower() in seed_clean.lower() else f"{seed_clean} {destination}"
            query_specs.append((
                f"seed:{seed_clean}",
                self.search_attractions_by_text(
                    lat=lat, lon=lon,
                    query=q_txt,
                    radius_m=wide_radius, limit=5,
                ),
                True,
            ))

        batches = await asyncio.gather(*(spec[1] for spec in query_specs), return_exceptions=True)
        merged: list[PlaceCandidate] = []
        by_key: dict[str, int] = {}
        for (label, _, is_knowledge_seed), batch in zip(query_specs, batches):
            if isinstance(batch, Exception) or not isinstance(batch, list):
                continue
            for idx_hit, c in enumerate(batch):
                # For explicit knowledge-seed queries, top hit(s) receive knowledge provenance tag
                if is_knowledge_seed and idx_hit == 0:
                    c.extra = {**(c.extra or {}), "knowledge_discovered": True, "knowledge_seed_query": label}
                key = c.place_id or f"{c.name.lower().strip()}:{round(c.lat, 3)}:{round(c.lon, 3)}"
                if key not in by_key:
                    by_key[key] = len(merged)
                    merged.append(c)
                elif is_knowledge_seed and idx_hit == 0:
                    # Annotate existing candidate as corroborated by knowledge discovery
                    existing = merged[by_key[key]]
                    existing.extra = {
                        **(existing.extra or {}),
                        "knowledge_discovered": True,
                        "knowledge_seed_query": label,
                    }
        return merged

    async def _nearby_search(
        self,
        *,
        lat: float,
        lon: float,
        included_types: list[str],
        radius_m: int,
        limit: int,
        operation_label: str,
    ) -> list[PlaceCandidate]:
        self._ensure_runtime_attrs()
        url = f"{self._base_url}/places:searchNearby"
        body: dict[str, Any] = {
            "includedTypes": included_types,
            "maxResultCount": min(limit, 20),
            "locationRestriction": {
                "circle": {
                    "center": {"latitude": lat, "longitude": lon},
                    "radius": float(min(radius_m, 50000)),
                }
            },
            "rankPreference": "POPULARITY",
        }
        start = time.perf_counter()
        self._stats["calls_made"] += 1
        self._stats["queries"].append(operation_label)
        try:
            data = await _post_with_retry(
                url, self._headers(_SEARCH_FIELD_MASK), body, self._timeout
            )
        except _GoogleAuthError:
            self._auth_failed = True
            self._stats["errors"] += 1
            self._stats["last_failure_reason"] = "google_auth_failed_http_401_403"
            return []
        latency_ms = round((time.perf_counter() - start) * 1000)
        self._stats["total_latency_ms"] += latency_ms

        if data is None:
            self._stats["errors"] += 1
            if not self._stats.get("last_failure_reason"):
                self._stats["last_failure_reason"] = "google_http_or_timeout_error"
            logger.warning(
                "provider=google operation=%s lat=%.4f lon=%.4f results=0 latency_ms=%d",
                operation_label, lat, lon, latency_ms,
            )
            return []

        candidates = []
        for place in data.get("places", []):
            c = _normalize_candidate(place, source_lat=lat, source_lon=lon)
            if c:
                candidates.append(c)

        self._stats["results_returned"] += len(candidates)
        logger.info(
            "provider=google operation=%s lat=%.4f lon=%.4f "
            "results=%d latency_ms=%d",
            operation_label, lat, lon, len(candidates), latency_ms,
        )
        return candidates

    # ------------------------------------------------------------------
    # Restaurant / Food Search
    # ------------------------------------------------------------------

    async def search_restaurants(
        self,
        *,
        lat: float,
        lon: float,
        food_query: str,
        meal_type: str | None = None,
        radius_m: int = 5000,
        limit: int = 20,
    ) -> list[PlaceCandidate]:
        """
        Search for restaurants using text search (with TTL cache + singleflight dedup).
        """
        if not self._check_key("search_restaurants"):
            return []

        cache_key = f"rest:{round(lat, 3)},{round(lon, 3)},{food_query.strip().lower()[:60]}"
        cached = self._get_search_cached(cache_key)
        if cached is not None:
            return cached

        lock = await self._get_lock(cache_key)
        async with lock:
            cached = self._get_search_cached(cache_key)
            if cached is not None:
                return cached

            results = await self._text_search(
                query=food_query,
                lat=lat, lon=lon,
                radius_m=radius_m,
                limit=limit,
                included_types=RESTAURANT_INCLUDED_TYPES,
                operation_label="search_restaurants",
            )

            # Broader fallback if food_query is too specific (only if auth didn't fail)
            if not results and not self._auth_failed:
                results = await self._text_search(
                    query="restaurant",
                    lat=lat, lon=lon,
                    radius_m=radius_m,
                    limit=limit,
                    included_types=RESTAURANT_INCLUDED_TYPES,
                    operation_label="search_restaurants_broad_fallback",
                )

            self._set_search_cached(cache_key, results)
            return results

    async def _text_search(
        self,
        *,
        query: str,
        lat: float,
        lon: float,
        radius_m: int,
        limit: int,
        included_types: list[str] | None = None,
        operation_label: str = "text_search",
    ) -> list[PlaceCandidate]:
        url = f"{self._base_url}/places:searchText"
        body: dict[str, Any] = {
            "textQuery": query,
            "maxResultCount": min(limit, 20),
        }
        if lat != 0.0 or lon != 0.0:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": lat, "longitude": lon},
                    "radius": float(min(radius_m, 50000)),
                }
            }
        if included_types:
            body["includedType"] = included_types[0]  # searchText supports single type

        start = time.perf_counter()
        self._ensure_runtime_attrs()
        self._stats["calls_made"] += 1
        self._stats["queries"].append(f"{operation_label}:{query[:40]}")
        try:
            data = await _post_with_retry(
                url, self._headers(_SEARCH_FIELD_MASK), body, self._timeout
            )
        except _GoogleAuthError:
            self._auth_failed = True
            self._stats["errors"] += 1
            self._stats["last_failure_reason"] = "google_auth_failed_http_401_403"
            return []
        latency_ms = round((time.perf_counter() - start) * 1000)
        self._stats["total_latency_ms"] += latency_ms

        if data is None:
            self._stats["errors"] += 1
            if not self._stats.get("last_failure_reason"):
                self._stats["last_failure_reason"] = "google_http_or_timeout_error"
            logger.warning(
                "provider=google operation=%s query=%r results=0 latency_ms=%d",
                operation_label, query[:60], latency_ms,
            )
            return []

        candidates = []
        for place in data.get("places", []):
            c = _normalize_candidate(place, source_lat=lat, source_lon=lon)
            if c:
                candidates.append(c)

        self._stats["results_returned"] += len(candidates)
        logger.info(
            "provider=google operation=%s query=%r results=%d latency_ms=%d",
            operation_label, query[:60], len(candidates), latency_ms,
        )
        return candidates

    # ------------------------------------------------------------------
    # Place Details
    # ------------------------------------------------------------------

    async def get_place_details(self, place_id: str) -> PlaceDetails | None:
        """Fetch detailed place information by Google place_id."""
        if not place_id:
            return None
        if place_id in self._detail_cache:
            return self._detail_cache[place_id]
        if not self._check_key("get_place_details"):
            return None

        url = f"{self._base_url}/places/{place_id}"
        headers = self._headers(_DETAILS_FIELD_MASK)

        try:
            start = time.perf_counter()
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(url, headers=headers)
            latency_ms = round((time.perf_counter() - start) * 1000)

            if resp.status_code in (401, 403):
                self._auth_failed = True
                logger.error(
                    "provider=google operation=get_place_details place_id=%s status=%s "
                    "reason=auth_failure — check GOOGLE_PLACES_API_KEY and Places API (New)",
                    place_id, resp.status_code,
                )
                self._detail_cache[place_id] = None
                return None

            if resp.status_code != 200:
                logger.warning(
                    "provider=google operation=get_place_details place_id=%s status=%s latency_ms=%d",
                    place_id, resp.status_code, latency_ms,
                )
                self._detail_cache[place_id] = None
                return None

            data = resp.json()
            name = (data.get("displayName") or {}).get("text") or ""
            if not name:
                self._detail_cache[place_id] = None
                return None

            loc = data.get("location") or {}
            types = data.get("types") or []

            price_raw = data.get("priceLevel")
            price_map = {
                "PRICE_LEVEL_FREE": 0, "PRICE_LEVEL_INEXPENSIVE": 1,
                "PRICE_LEVEL_MODERATE": 2, "PRICE_LEVEL_EXPENSIVE": 3,
                "PRICE_LEVEL_VERY_EXPENSIVE": 4,
            }
            price_level = price_map.get(str(price_raw)) if price_raw else None

            photo_ref, photo_attrs = _parse_photos(data)
            hours_meta = _parse_opening_hours_metadata(data)
            result = PlaceDetails(
                place_id=place_id,
                name=name,
                lat=float(loc.get("latitude")) if loc.get("latitude") else None,
                lon=float(loc.get("longitude")) if loc.get("longitude") else None,
                address=data.get("formattedAddress"),
                rating=float(data["rating"]) if data.get("rating") else None,
                user_ratings_total=int(data["userRatingCount"]) if data.get("userRatingCount") else None,
                price_level=price_level,
                types=types,
                opening_hours=hours_meta.get("opening_hours"),
                business_status=_parse_business_status(data),
                website=data.get("websiteUri"),
                google_maps_url=data.get("googleMapsUri"),
                phone=data.get("nationalPhoneNumber"),
                price_range=_PRICE_RANGE_LABELS.get(price_level) if price_level is not None else None,
                photo_reference=photo_ref,
                photo_attributions=photo_attrs,
                source="google",
                extra={
                    "opening_hours_source": hours_meta.get("opening_hours_source"),
                    "opening_periods": hours_meta.get("opening_periods") or [],
                    "special_days": hours_meta.get("special_days") or [],
                    "utc_offset_minutes": hours_meta.get("utc_offset_minutes"),
                },
            )
            logger.info(
                "provider=google operation=get_place_details place_id=%s name=%r latency_ms=%d",
                place_id, name, latency_ms,
            )
            self._detail_cache[place_id] = result
            return result

        except Exception as exc:
            logger.warning(
                "provider=google operation=get_place_details place_id=%s error=%s",
                place_id, exc,
            )
            self._detail_cache[place_id] = None
            return None

    # ------------------------------------------------------------------
    # Geocoding
    # ------------------------------------------------------------------

    async def geocode(self, query: str) -> GeoPoint | None:
        """
        Forward-geocode using Google Places searchText.
        Returns GeoPoint or None — never returns fabricated coordinates.
        """
        if not hasattr(self, "_geocode_cache"):
            self._geocode_cache = {}
        cache_key = query.strip().lower()
        if cache_key in self._geocode_cache:
            return self._geocode_cache[cache_key]
        if not self._check_key("geocode"):
            return None

        results = await self._text_search(
            query=query, lat=0.0, lon=0.0,
            radius_m=50000,
            limit=1,
            operation_label="geocode",
        )
        if not results:
            self._geocode_cache[cache_key] = None
            return None

        r = results[0]
        point = GeoPoint(
            lat=r.lat,
            lon=r.lon,
            display_name=r.address or r.name,
        )
        self._geocode_cache[cache_key] = point
        return point

    async def autocomplete_places(
        self,
        query: str,
        *,
        lat: float | None = None,
        lon: float | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """
        Real place autocomplete suggestions via Google Places Text Search (New),
        returning verified coordinates and display labels in one request.
        """
        cleaned = (query or "").strip()
        if len(cleaned) < 2:
            return []
        if not self._check_key("autocomplete_places"):
            return []

        cache_key = f"ac:{cleaned.lower()[:80]}:{round(lat, 2) if lat is not None else 'x'}:{round(lon, 2) if lon is not None else 'y'}:{limit}"
        cached = self._get_search_cached(cache_key)
        if cached is not None:
            return [
                {
                    "place_id": c.place_id,
                    "label": c.name,
                    "secondary_text": c.address or "",
                    "display_name": f"{c.name}, {c.address}" if c.address and c.name.lower() not in c.address.lower() else (c.address or c.name),
                    "lat": c.lat,
                    "lon": c.lon,
                    "source": "google_places",
                }
                for c in cached
            ]

        candidates = await self._text_search(
            query=cleaned,
            lat=float(lat or 0.0),
            lon=float(lon or 0.0),
            radius_m=50000,
            limit=max(1, min(limit, 8)),
            operation_label="navigation_autocomplete",
        )
        if candidates:
            self._set_search_cached(cache_key, candidates)
        return [
            {
                "place_id": c.place_id,
                "label": c.name,
                "secondary_text": c.address or "",
                "display_name": f"{c.name}, {c.address}" if c.address and c.name.lower() not in c.address.lower() else (c.address or c.name),
                "lat": c.lat,
                "lon": c.lon,
                "source": "google_places",
            }
            for c in candidates
        ]

    async def search_nearby_category_pois(
        self,
        *,
        lat: float,
        lon: float,
        category: str,
        radius_m: int = 5000,
        limit: int = 15,
    ) -> list[PlaceCandidate]:
        """
        Search real POIs near coordinates for navigation stop categories using Google Places (New):
        restaurants, fuel_stations, hotels, tourist_attractions, hospitals, parking, rest_areas.
        """
        if not self._check_key("search_nearby_category_pois"):
            return []

        norm_cat = (category or "tourist_attractions").strip().lower()
        cat_types_map: dict[str, list[str]] = {
            "restaurant": ["restaurant", "cafe"],
            "restaurants": ["restaurant", "cafe"],
            "fuel": ["gas_station"],
            "fuel_station": ["gas_station"],
            "fuel_stations": ["gas_station"],
            "gas_station": ["gas_station"],
            "hotel": ["lodging"],
            "hotels": ["lodging"],
            "lodging": ["lodging"],
            "attraction": ["tourist_attraction", "historical_landmark", "museum"],
            "tourist_attraction": ["tourist_attraction", "historical_landmark", "museum"],
            "tourist_attractions": ["tourist_attraction", "historical_landmark", "museum", "park"],
            "hospital": ["hospital"],
            "hospitals": ["hospital"],
            "parking": ["parking"],
            "rest_area": ["rest_stop", "cafe"],
            "rest_areas": ["rest_stop", "cafe"],
            "rest_stop": ["rest_stop"],
        }
        included_types = cat_types_map.get(norm_cat, ["tourist_attraction"])
        cache_key = f"nav_poi:{norm_cat}:{round(lat, 3)},{round(lon, 3)}:{radius_m}:{limit}"
        cached = self._get_search_cached(cache_key)
        if cached is not None:
            return cached

        candidates = await self._nearby_search(
            lat=lat,
            lon=lon,
            included_types=included_types,
            radius_m=max(500, min(int(radius_m), 50000)),
            limit=max(1, min(int(limit), 20)),
            operation_label=f"nav_nearby_{norm_cat}",
        )
        if not candidates and not self._auth_failed and norm_cat in ("rest_area", "rest_areas", "rest_stop"):
            candidates = await self._text_search(
                query="highway rest area",
                lat=lat,
                lon=lon,
                radius_m=max(2000, min(int(radius_m), 50000)),
                limit=min(limit, 10),
                operation_label="nav_nearby_rest_area_text",
            )
        if candidates:
            self._set_search_cached(cache_key, candidates)
        return candidates

    async def fetch_photo_media(
        self,
        photo_ref: str,
        *,
        max_width: int = 800,
    ) -> tuple[bytes, str] | None:
        """
        Securely fetch image bytes for a Google Places photo resource name
        (e.g. 'places/ChIJ.../photos/...') using server-side X-Goog-Api-Key
        with bounded TTL caching. Never exposes the API key.
        """
        if not photo_ref or not _PHOTO_REF_RE.match(photo_ref):
            return None
        if not self._check_key("fetch_photo_media"):
            return None

        self._ensure_runtime_attrs()
        if not hasattr(self, "_photo_cache"):
            self._photo_cache: dict[str, tuple[float, bytes, str]] = {}

        width = max(200, min(int(max_width), 1200))
        cache_key = f"{photo_ref}:{width}"
        now = time.monotonic()
        cached = self._photo_cache.get(cache_key)
        if cached and (now - cached[0]) < _PHOTO_CACHE_TTL_SECONDS:
            return cached[1], cached[2]

        url = f"{self._base_url}/{photo_ref}/media"
        params = {"maxWidthPx": str(width)}
        headers = {"X-Goog-Api-Key": self._api_key or ""}

        try:
            async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=True) as client:
                resp = await client.get(url, params=params, headers=headers)
            if resp.status_code in (401, 403):
                self._auth_failed = True
                logger.warning("provider=google operation=fetch_photo_media status=%s", resp.status_code)
                return None
            if resp.status_code != 200 or not resp.content:
                return None
            ctype = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip() or "image/jpeg"
            if len(self._photo_cache) >= _PHOTO_CACHE_MAX_ENTRIES:
                oldest_key = min(self._photo_cache.keys(), key=lambda k: self._photo_cache[k][0])
                self._photo_cache.pop(oldest_key, None)
            self._photo_cache[cache_key] = (now, resp.content, ctype)
            return resp.content, ctype
        except Exception as exc:
            logger.warning("provider=google operation=fetch_photo_media error=%s", exc)
            return None


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_google_places_provider: GooglePlacesProvider | None = None


def get_google_places_provider() -> GooglePlacesProvider:
    """Return a cached GooglePlacesProvider instance."""
    global _google_places_provider
    if _google_places_provider is None:
        _google_places_provider = GooglePlacesProvider()
    return _google_places_provider
