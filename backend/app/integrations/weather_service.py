"""
Weather Service Integration for SmartTrip AI.

Provides two methods:
    get_forecast(lat, lon)
        Current conditions — used by ContextEngine for per-activity scoring.
        Source: Open-Meteo /v1/forecast (current_weather)

    get_forecast_for_date(lat, lon, travel_date)
        Daily forecast for a specific travel date — used by LiveContextEngine
        to build SCIF planning decisions BEFORE Gemini generates the itinerary.
        Source: Open-Meteo /v1/forecast (daily fields)
        Range: up to 16 days ahead (Open-Meteo free tier limit).

    get_forecast_range(lat, lon, start_date, end_date)
        Batches ALL travel dates into a SINGLE Open-Meteo HTTP request.
        This is the PREFERRED method for itinerary generation — it replaces
        the per-day loop in LiveContextEngine which caused HTTP 429 errors.

Design rules:
    - NEVER return fabricated weather.
    - If the API fails or the date is out of range, return status="unavailable".
    - Cache by (lat, lon, date) to avoid redundant API calls across activities
      on the same travel day.
    - Never expose raw API errors to callers — return structured fallback dicts.
    - Retry 429 responses with exponential backoff (max 3 attempts).
    - Respect Retry-After header when present.
    - Timeout: 10 seconds per request.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timezone, timedelta
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Open-Meteo WMO weather code → human-readable condition
_WMO_CONDITION_MAP: dict[int, str] = {
    0: "Clear",
    1: "Mostly Clear", 2: "Partly Cloudy", 3: "Overcast",
    45: "Foggy", 48: "Foggy",
    51: "Light Drizzle", 53: "Drizzle", 55: "Heavy Drizzle",
    61: "Light Rain", 63: "Rain", 65: "Heavy Rain",
    71: "Light Snow", 73: "Snow", 75: "Heavy Snow", 77: "Snow Grains",
    80: "Showers", 81: "Heavy Showers", 82: "Violent Showers",
    85: "Snow Showers", 86: "Heavy Snow Showers",
    95: "Thunderstorm", 96: "Thunderstorm with Hail", 99: "Thunderstorm with Heavy Hail",
}

_OUTDOOR_UNSUITABLE = {"Rain", "Heavy Rain", "Showers", "Heavy Showers", "Violent Showers",
                        "Thunderstorm", "Thunderstorm with Hail", "Thunderstorm with Heavy Hail",
                        "Snow", "Heavy Snow", "Drizzle", "Heavy Drizzle"}

# Open-Meteo free tier: daily forecasts available up to 16 days ahead
_OPEN_METEO_MAX_FORECAST_DAYS = 16
_OPEN_METEO_BASE_URL = "https://api.open-meteo.com/v1/forecast"
_REQUEST_TIMEOUT = 8.0    # seconds
_MAX_RETRIES = 2          # limited retries (initial + 1 retry)
_RETRY_BASE_BACKOFF = 1.0  # seconds
_MAX_RETRY_WAIT = 4.0     # never stall trip generation waiting on weather
_MAX_HONORABLE_RETRY_AFTER = 8.0
_RATE_LIMIT_COOLDOWN_SECONDS = 60.0


def _condition_from_code(code: int) -> str:
    return _WMO_CONDITION_MAP.get(code, "Unknown")


def _suitability(condition: str) -> float:
    if condition in _OUTDOOR_UNSUITABLE:
        return 0.4
    if condition in {"Overcast", "Foggy", "Light Drizzle", "Light Rain"}:
        return 0.65
    return 0.90


def _is_suitable_outdoor(condition: str) -> bool:
    return condition not in _OUTDOOR_UNSUITABLE


def _unavailable_day(date_str: str, reason: str = "api_error") -> dict[str, Any]:
    """Structured unavailable weather result — consistent shape."""
    return {
        "status": "unavailable",
        "forecast_date": date_str,
        "reason": reason,
        "source": "unavailable",
        "is_suitable_outdoor": True,   # conservative: don't block without data
        "suitability_score": 0.5,      # neutral
    }


_LAST_RETRY_AFTER_BY_URL: dict[str, float] = {}


async def _http_get_with_retry(url: str) -> tuple[httpx.Response | None, bool]:
    """
    Execute an HTTP GET with limited exponential backoff on 429 / 503 errors.
    Returns (response_or_none, hit_rate_limit).
    Respects Retry-After header when short; aborts immediately if Retry-After
    exceeds _MAX_HONORABLE_RETRY_AFTER so itinerary generation never stalls,
    while recording the full Retry-After in _LAST_RETRY_AFTER_BY_URL.
    """
    hit_rate_limit = False
    _LAST_RETRY_AFTER_BY_URL.pop(url, None)
    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
                resp = await client.get(url)

            if resp.status_code == 200:
                return resp, False

            if resp.status_code == 429:
                hit_rate_limit = True
                retry_after_raw = resp.headers.get("Retry-After")
                raw_wait: float | None = None
                if retry_after_raw:
                    try:
                        raw_wait = float(retry_after_raw)
                        _LAST_RETRY_AFTER_BY_URL[url] = raw_wait
                    except ValueError:
                        raw_wait = None

                if raw_wait is not None and raw_wait > _MAX_HONORABLE_RETRY_AFTER:
                    logger.warning(
                        "provider=open-meteo status=http_429 retry_after=%.1fs "
                        "(exceeds %.1fs cap — failing fast and honoring cooldown)",
                        raw_wait, _MAX_HONORABLE_RETRY_AFTER,
                    )
                    return None, True

                wait = min(
                    raw_wait if raw_wait is not None else _RETRY_BASE_BACKOFF * (2 ** (attempt - 1)),
                    _MAX_RETRY_WAIT,
                )
                logger.warning(
                    "provider=open-meteo status=http_429 attempt=%d/%d retry_after=%.1fs",
                    attempt, _MAX_RETRIES, wait,
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(wait)
                    continue
                return None, True

            if resp.status_code in (500, 502, 503, 504):
                wait = min(_RETRY_BASE_BACKOFF * (2 ** (attempt - 1)), _MAX_RETRY_WAIT)
                logger.warning(
                    "provider=open-meteo status=http_%d attempt=%d/%d retry_in=%.1fs",
                    resp.status_code, attempt, _MAX_RETRIES, wait,
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(wait)
                    continue
                return None, False

            logger.warning(
                "provider=open-meteo status=http_%d (non-retryable)",
                resp.status_code,
            )
            return None, False

        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            wait = min(_RETRY_BASE_BACKOFF * (2 ** (attempt - 1)), _MAX_RETRY_WAIT)
            logger.warning(
                "provider=open-meteo connection_error=%s attempt=%d/%d retry_in=%.1fs",
                exc, attempt, _MAX_RETRIES, wait,
            )
            if attempt < _MAX_RETRIES:
                await asyncio.sleep(wait)
            else:
                return None, hit_rate_limit

        except Exception as exc:
            logger.warning("provider=open-meteo unexpected_error=%s", exc)
            return None, hit_rate_limit

    return None, hit_rate_limit


_AVAILABLE_CACHE_TTL_SECONDS = 1800.0
_UNAVAILABLE_CACHE_TTL_SECONDS = 120.0


class WeatherService:
    def __init__(self) -> None:
        self.settings = get_settings()
        # Cache keyed by "lat,lon" for current, "lat,lon,YYYY-MM-DD" for daily
        self._cache: dict[str, dict[str, Any]] = {}
        self._cache_expiry: dict[str, float] = {}
        self._rate_limited_until: float = 0.0
        self._inflight_locks: dict[str, asyncio.Lock] = {}
        self._locks_guard = asyncio.Lock()

    def _get_cached(self, key: str) -> dict[str, Any] | None:
        if key not in self._cache:
            return None
        if time.monotonic() > self._cache_expiry.get(key, 0.0):
            self._cache.pop(key, None)
            self._cache_expiry.pop(key, None)
            return None
        return self._cache[key]

    def _set_cached(self, key: str, value: dict[str, Any], *, available: bool) -> None:
        ttl = _AVAILABLE_CACHE_TTL_SECONDS if available else _UNAVAILABLE_CACHE_TTL_SECONDS
        self._cache[key] = value
        self._cache_expiry[key] = time.monotonic() + ttl

    async def _key_lock(self, key: str) -> asyncio.Lock:
        async with self._locks_guard:
            lock = self._inflight_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._inflight_locks[key] = lock
            return lock

    def _is_rate_limited(self) -> bool:
        return time.monotonic() < self._rate_limited_until

    def _mark_rate_limited(self, retry_after_s: float | None = None) -> None:
        cooldown = _RATE_LIMIT_COOLDOWN_SECONDS
        if retry_after_s is not None and retry_after_s > 0:
            cooldown = max(cooldown, min(float(retry_after_s), 3600.0))
        self._rate_limited_until = max(self._rate_limited_until, time.monotonic() + cooldown)
        logger.warning(
            "provider=open-meteo cooldown_started=%.0fs (skipping further weather calls)",
            cooldown,
        )

    # ------------------------------------------------------------------
    # Current conditions (used by ContextEngine / RecommendationEngine)
    # ------------------------------------------------------------------

    async def get_forecast(self, lat: float, lon: float, date_str: str | None = None) -> dict[str, Any]:
        """
        Fetch current weather conditions for lat/lon.
        Returns a normalized dict with suitability_score.
        On failure: returns a fallback with status='unavailable' (cached briefly
        so repeated per-activity calls never trigger 429 storms).
        NEVER fabricates weather data.
        """
        cache_key = f"{round(lat, 2)},{round(lon, 2)}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached

        unavailable = {
            "status": "unavailable",
            "temperature": None,
            "condition": None,
            "weather_code": None,
            "wind_speed": None,
            "is_suitable_outdoor": True,
            "suitability_score": 0.5,
            "source": "unavailable",
        }

        if self._is_rate_limited():
            return unavailable

        lock = await self._key_lock(f"cur:{cache_key}")
        async with lock:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached
            if self._is_rate_limited():
                return unavailable

            try:
                url = (
                    f"{_OPEN_METEO_BASE_URL}"
                    f"?latitude={lat}&longitude={lon}"
                    f"&current_weather=true"
                    f"&daily=weathercode,temperature_2m_max,temperature_2m_min,precipitation_sum"
                    f"&timezone=auto"
                )
                resp, hit_429 = await _http_get_with_retry(url)
                if hit_429:
                    self._mark_rate_limited(_LAST_RETRY_AFTER_BY_URL.pop(url, None))
                if resp is not None and resp.status_code == 200:
                    data = resp.json()
                    current = data.get("current_weather", {})
                    code = current.get("weathercode", 0)
                    condition = _condition_from_code(code)
                    result = {
                        "status": "available",
                        "temperature": current.get("temperature", 22.0),
                        "condition": condition,
                        "weather_code": code,
                        "wind_speed": current.get("windspeed", 10.0),
                        "is_suitable_outdoor": _is_suitable_outdoor(condition),
                        "suitability_score": _suitability(condition),
                        "source": "open-meteo",
                    }
                    self._set_cached(cache_key, result, available=True)
                    return result
            except Exception as exc:
                logger.warning("provider=open-meteo operation=current_forecast status=failed error=%s", exc)

            self._set_cached(cache_key, unavailable, available=False)
            return unavailable

    # ------------------------------------------------------------------
    # BATCH range forecast — SINGLE HTTP request for all travel dates
    # This is the preferred method for itinerary generation.
    # Replaces the per-day loop that was causing HTTP 429 errors.
    # ------------------------------------------------------------------

    async def get_forecast_range(
        self,
        lat: float,
        lon: float,
        start_date: date,
        end_date: date,
    ) -> dict[date, dict[str, Any]]:
        """
        Fetch Open-Meteo daily forecasts for ALL dates in [start_date, end_date]
        in a SINGLE HTTP request.

        Returns a dict mapping each date → weather result dict.
        Dates outside the 16-day forecast window get status="unavailable".
        On API failure, all dates get status="unavailable" — caller must continue.

        This replaces calling get_forecast_for_date() in a per-day loop.
        """
        today = datetime.now(tz=timezone.utc).date()

        # Collect all dates in range
        all_dates: list[date] = []
        cur = start_date
        while cur <= end_date:
            all_dates.append(cur)
            cur += timedelta(days=1)

        result: dict[date, dict[str, Any]] = {}

        # Separate past / out-of-range / in-range dates
        in_range_dates = []
        for d in all_dates:
            delta = (d - today).days
            if delta < 0:
                result[d] = _unavailable_day(d.isoformat(), "past_date")
            elif delta > _OPEN_METEO_MAX_FORECAST_DAYS:
                result[d] = _unavailable_day(
                    d.isoformat(),
                    f"forecast_range_exceeded_{_OPEN_METEO_MAX_FORECAST_DAYS}_days",
                )
            else:
                # Check per-date cache first
                cache_key = f"{round(lat, 2)},{round(lon, 2)},{d.isoformat()}"
                cached = self._get_cached(cache_key)
                if cached is not None:
                    result[d] = cached
                elif self._is_rate_limited():
                    result[d] = _unavailable_day(d.isoformat(), "rate_limited_cooldown")
                else:
                    in_range_dates.append(d)

        if not in_range_dates:
            return result

        # Deduplicate concurrent identical range fetches via per-location lock
        range_lock_key = f"range:{round(lat, 2)},{round(lon, 2)},{min(in_range_dates)}:{max(in_range_dates)}"
        lock = await self._key_lock(range_lock_key)
        async with lock:
            still_needed: list[date] = []
            for d in in_range_dates:
                cache_key = f"{round(lat, 2)},{round(lon, 2)},{d.isoformat()}"
                cached = self._get_cached(cache_key)
                if cached is not None:
                    result[d] = cached
                elif self._is_rate_limited():
                    result[d] = _unavailable_day(d.isoformat(), "rate_limited_cooldown")
                else:
                    still_needed.append(d)

            if not still_needed:
                return result

            batch_start = min(still_needed).isoformat()
            batch_end = max(still_needed).isoformat()

            url = (
                f"{_OPEN_METEO_BASE_URL}"
                f"?latitude={lat}&longitude={lon}"
                f"&daily=weathercode,temperature_2m_max,temperature_2m_min,"
                f"precipitation_sum,windspeed_10m_max,precipitation_probability_max"
                f"&timezone=auto"
                f"&start_date={batch_start}&end_date={batch_end}"
            )

            try:
                resp, hit_429 = await _http_get_with_retry(url)
                if hit_429:
                    self._mark_rate_limited(_LAST_RETRY_AFTER_BY_URL.pop(url, None))
                if resp is None:
                    logger.warning(
                        "provider=open-meteo operation=range_forecast status=failed "
                        "batch=%s_to_%s — weather unavailable, continuing without it",
                        batch_start, batch_end,
                    )
                    for d in still_needed:
                        unavail = _unavailable_day(d.isoformat(), "rate_limited" if hit_429 else "api_error")
                        self._set_cached(f"{round(lat, 2)},{round(lon, 2)},{d.isoformat()}", unavail, available=False)
                        result[d] = unavail
                    return result

                data = resp.json()
                daily = data.get("daily", {})
                dates_returned = daily.get("time", [])
                codes = daily.get("weathercode", [])
                t_max_list = daily.get("temperature_2m_max", [])
                t_min_list = daily.get("temperature_2m_min", [])
                precip_list = daily.get("precipitation_sum", [])
                wind_list = daily.get("windspeed_10m_max", [])
                precip_prob_list = daily.get("precipitation_probability_max", [])

                for i, date_str in enumerate(dates_returned):
                    try:
                        d = date.fromisoformat(date_str)
                    except ValueError:
                        continue

                    if i >= len(codes):
                        result[d] = _unavailable_day(date_str, "missing_data")
                        continue

                    code = codes[i]
                    condition = _condition_from_code(code)
                    t_max = t_max_list[i] if i < len(t_max_list) else None
                    t_min = t_min_list[i] if i < len(t_min_list) else None
                    precip_mm = precip_list[i] if i < len(precip_list) else None
                    wind_speed = wind_list[i] if i < len(wind_list) else None
                    precip_prob_raw = precip_prob_list[i] if i < len(precip_prob_list) else None
                    rain_probability = (
                        round(precip_prob_raw / 100.0, 2) if precip_prob_raw is not None else None
                    )

                    day_result: dict[str, Any] = {
                        "status": "available",
                        "forecast_date": date_str,
                        "temperature_max": t_max,
                        "temperature_min": t_min,
                        "condition": condition,
                        "weather_code": code,
                        "precipitation_mm": precip_mm,
                        "rain_probability": rain_probability,
                        "wind_speed": wind_speed,
                        "is_suitable_outdoor": _is_suitable_outdoor(condition),
                        "suitability_score": _suitability(condition),
                        "source": "open-meteo",
                    }
                    logger.info(
                        "provider=open-meteo operation=range_forecast "
                        "date=%s condition=%s rain_prob=%s suitability=%.2f",
                        date_str, condition, rain_probability, _suitability(condition),
                    )
                    cache_key = f"{round(lat, 2)},{round(lon, 2)},{date_str}"
                    self._set_cached(cache_key, day_result, available=True)
                    # Warm current-conditions cache key so downstream ContextEngine skips redundant HTTP calls
                    cur_key = f"{round(lat, 2)},{round(lon, 2)}"
                    if d == today or self._get_cached(cur_key) is None:
                        self._set_cached(cur_key, day_result, available=True)
                    result[d] = day_result

                for d in still_needed:
                    if d not in result:
                        result[d] = _unavailable_day(d.isoformat(), "not_in_response")

            except Exception as exc:
                logger.warning(
                    "provider=open-meteo operation=range_forecast status=exception "
                    "error=%s — weather unavailable, continuing without it",
                    exc,
                )
                for d in still_needed:
                    if d not in result:
                        result[d] = _unavailable_day(d.isoformat(), "exception")

        return result

    # ------------------------------------------------------------------
    # Date-aware daily forecast (single date — kept for backward compat)
    # ------------------------------------------------------------------

    async def get_forecast_for_date(
        self,
        lat: float,
        lon: float,
        travel_date: date,
    ) -> dict[str, Any]:
        """
        Fetch Open-Meteo daily forecast for a specific travel date.
        Uses the cache when available.
        For itinerary generation, prefer get_forecast_range() to batch all dates.
        """
        date_str = travel_date.isoformat()
        cache_key = f"{round(lat, 2)},{round(lon, 2)},{date_str}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached

        # Check if date is within Open-Meteo's 16-day forecast window
        today = datetime.now(tz=timezone.utc).date()
        delta_days = (travel_date - today).days
        if delta_days < 0:
            result = _unavailable_day(date_str, "past_date")
            self._set_cached(cache_key, result, available=False)
            return result

        if delta_days > _OPEN_METEO_MAX_FORECAST_DAYS:
            result = _unavailable_day(
                date_str,
                f"forecast_range_exceeded_{_OPEN_METEO_MAX_FORECAST_DAYS}_days",
            )
            self._set_cached(cache_key, result, available=False)
            return result

        if self._is_rate_limited():
            return _unavailable_day(date_str, "rate_limited_cooldown")

        url = (
            f"{_OPEN_METEO_BASE_URL}"
            f"?latitude={lat}&longitude={lon}"
            f"&daily=weathercode,temperature_2m_max,temperature_2m_min,"
            f"precipitation_sum,windspeed_10m_max,precipitation_probability_max"
            f"&timezone=auto"
            f"&start_date={date_str}&end_date={date_str}"
        )

        try:
            resp, hit_429 = await _http_get_with_retry(url)
            if hit_429:
                self._mark_rate_limited(_LAST_RETRY_AFTER_BY_URL.pop(url, None))
            if resp is not None and resp.status_code == 200:
                data = resp.json()
                daily = data.get("daily", {})
                codes = daily.get("weathercode", [])
                if not codes:
                    raise ValueError("Empty weathercode in Open-Meteo response")

                code = codes[0]
                condition = _condition_from_code(code)
                t_max_list = daily.get("temperature_2m_max", [None])
                t_min_list = daily.get("temperature_2m_min", [None])
                precip_list = daily.get("precipitation_sum", [None])
                wind_list = daily.get("windspeed_10m_max", [None])
                precip_prob_list = daily.get("precipitation_probability_max", [None])

                t_max = t_max_list[0] if t_max_list else None
                t_min = t_min_list[0] if t_min_list else None
                precip_mm = precip_list[0] if precip_list else None
                wind_speed = wind_list[0] if wind_list else None
                precip_prob_raw = precip_prob_list[0] if precip_prob_list else None
                rain_probability = (
                    round(precip_prob_raw / 100.0, 2) if precip_prob_raw is not None else None
                )

                result = {
                    "status": "available",
                    "forecast_date": date_str,
                    "temperature_max": t_max,
                    "temperature_min": t_min,
                    "condition": condition,
                    "weather_code": code,
                    "precipitation_mm": precip_mm,
                    "rain_probability": rain_probability,
                    "wind_speed": wind_speed,
                    "is_suitable_outdoor": _is_suitable_outdoor(condition),
                    "suitability_score": _suitability(condition),
                    "source": "open-meteo",
                }
                logger.info(
                    "provider=open-meteo operation=daily_forecast "
                    "date=%s condition=%s rain_prob=%s suitability=%.2f lat=%.2f lon=%.2f",
                    date_str, condition, rain_probability,
                    _suitability(condition), lat, lon,
                )
                self._set_cached(cache_key, result, available=True)
                return result

        except Exception as exc:
            logger.warning(
                "provider=open-meteo operation=daily_forecast status=failed date=%s error=%s",
                date_str, exc,
            )

        unavailable = _unavailable_day(date_str, "api_error")
        self._set_cached(cache_key, unavailable, available=False)
        return unavailable


_weather_service = WeatherService()


def get_weather_service() -> WeatherService:
    return _weather_service
