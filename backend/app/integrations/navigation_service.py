"""
Navigation & Routing Service for SmartTrip AI.

Provides:
- Location geocoding & autocomplete (Google Places primary when available, Nominatim fallback).
- Road & transit routing via Google Routes API v2 (primary when GOOGLE_ROUTES_API_KEY
  is configured) supporting multi-stop waypoints, two-wheeler/transit/driving/walking/cycling,
  avoid tolls/highways, fastest/shortest preference, alternative routes, toll advisories,
  and traffic awareness.
- OSRM public server fallback for multi-stop road geometries when Google Routes is unavailable,
  honestly reporting unsupported modes (transit / two-wheeler) and preference limitations.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import quote_plus

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

OSRM_PROFILE_MAP = {
    "walking": "foot",
    "cycling": "bike",
    "driving": "car",
    "two_wheeler": "car",
    "transit": "car",
}
OSRM_BASE_URL = "https://router.project-osrm.org/route/v1"
GOOGLE_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
GOOGLE_ROUTE_MODE_MAP = {
    "driving": "DRIVE",
    "two_wheeler": "TWO_WHEELER",
    "walking": "WALK",
    "cycling": "BICYCLE",
    "transit": "TRANSIT",
}
_ROUTE_CACHE_TTL_S = 1800.0
_ROUTE_CACHE_MAX = 250


def _decode_polyline(encoded: str) -> list[list[float]]:
    """Decode Google Maps encoded polyline into [lon, lat] GeoJSON coordinate pairs."""
    if not encoded:
        return []
    coords: list[list[float]] = []
    idx = 0
    lat = 0
    lon = 0
    length = len(encoded)
    while idx < length:
        for is_lon in (False, True):
            shift = 0
            result = 0
            while idx < length:
                b = ord(encoded[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            if is_lon:
                lon += delta
            else:
                lat += delta
        coords.append([round(lon / 1e5, 6), round(lat / 1e5, 6)])
    return coords


def _format_eta(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} mins"
    hrs, rem = divmod(minutes, 60)
    return f"{hrs} hr {rem} min" if rem else f"{hrs} hr"


def _extract_road_name(instruction: str) -> str | None:
    if not instruction:
        return None
    m = re.search(r"\b(?:onto|on|along|via|toward|towards)\s+([A-Za-z0-9\-\./&\s]{2,45})", instruction, re.IGNORECASE)
    if not m:
        return None
    candidate = re.split(r"[,(\n]", m.group(1))[0].strip(" .")
    return candidate or None


def _parse_duration_s(raw: Any) -> float:
    if raw is None:
        return 0.0
    try:
        return float(str(raw).rstrip("s"))
    except ValueError:
        return 0.0


class NavigationService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._geocode_cache: dict[str, dict[str, Any]] = {}
        self._route_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._routes_auth_failed = False

    async def geocode(self, query: str) -> dict[str, Any] | None:
        """
        Geocode a place name via OpenStreetMap Nominatim.
        Returns None on failure or no match - NOT a fallback location.
        """
        cleaned = (query or "").strip()
        if not cleaned:
            return None
        if cleaned in self._geocode_cache:
            return self._geocode_cache[cleaned]

        try:
            url = f"https://nominatim.openstreetmap.org/search?format=json&q={quote_plus(cleaned)}&limit=1"
            headers = {"User-Agent": "SmartTripAI/2.0"}
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200 and resp.json():
                    item = resp.json()[0]
                    result = {
                        "lat": float(item["lat"]),
                        "lon": float(item["lon"]),
                        "display_name": item.get("display_name", cleaned),
                        "boundingbox": item.get("boundingbox"),
                    }
                    self._geocode_cache[cleaned] = result
                    return result
        except Exception as e:
            logger.warning("Geocoding failed for '%s': %s", cleaned, e)

        return None

    async def autocomplete(
        self,
        query: str,
        *,
        lat: float | None = None,
        lon: float | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """
        Autocomplete places for From/To/Stop inputs.
        Uses Google Places API (New) as primary and OpenStreetMap Nominatim as fallback.
        """
        cleaned = (query or "").strip()
        if len(cleaned) < 2:
            return []

        from app.integrations.google_places_provider import get_google_places_provider

        google_places = get_google_places_provider()
        try:
            google_hits = await google_places.autocomplete_places(cleaned, lat=lat, lon=lon, limit=limit)
            if google_hits:
                return google_hits
        except Exception as exc:
            logger.debug("Google Places autocomplete failed for %r: %s", cleaned, exc)

        try:
            url = (
                f"https://nominatim.openstreetmap.org/search"
                f"?format=json&addressdetails=1&q={quote_plus(cleaned)}&limit={max(1, min(limit, 8))}"
            )
            headers = {"User-Agent": "SmartTripAI/2.0"}
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
            if resp.status_code == 200 and isinstance(resp.json(), list):
                items: list[dict[str, Any]] = []
                for item in resp.json():
                    display = str(item.get("display_name") or cleaned)
                    parts = [p.strip() for p in display.split(",") if p.strip()]
                    label = parts[0] if parts else display
                    secondary = ", ".join(parts[1:4]) if len(parts) > 1 else ""
                    items.append({
                        "place_id": f"osm:{item.get('osm_type', 'node')}:{item.get('osm_id', '')}",
                        "label": label,
                        "secondary_text": secondary,
                        "display_name": display,
                        "lat": float(item["lat"]),
                        "lon": float(item["lon"]),
                        "source": "nominatim",
                    })
                return items
        except Exception as exc:
            logger.warning("Nominatim autocomplete failed for %r: %s", cleaned, exc)
        return []

    async def calculate_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        mode: str = "driving",
        *,
        stops: list[dict[str, Any]] | None = None,
        avoid_tolls: bool = False,
        avoid_highways: bool = False,
        routing_preference: str = "fastest",
        include_alternatives: bool = False,
    ) -> dict[str, Any] | None:
        """
        Road/transit routing via Google Routes API (primary when GOOGLE_ROUTES_API_KEY
        is configured) with OSRM multi-stop fallback and bounded TTL cache.
        Returns None on failure — never fabricates routes or unsupported travel times.
        """
        norm_stops: list[dict[str, Any]] = []
        for s in stops or []:
            try:
                slat = float(s["lat"])
                slon = float(s["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (-90.0 <= slat <= 90.0 and -180.0 <= slon <= 180.0):
                return None
            norm_stops.append({"lat": slat, "lon": slon, "label": str(s.get("label") or "")})

        for v_lat, v_lon in ((origin_lat, origin_lon), (dest_lat, dest_lon)):
            if not (-90.0 <= float(v_lat) <= 90.0 and -180.0 <= float(v_lon) <= 180.0):
                return None

        norm_mode = (mode or "driving").lower().strip().replace("-", "_")
        if norm_mode not in GOOGLE_ROUTE_MODE_MAP:
            norm_mode = "driving"
        norm_pref = "shortest" if (routing_preference or "").lower().strip() == "shortest" else "fastest"

        stops_sig = "|".join(f"{round(s['lat'], 4)},{round(s['lon'], 4)}" for s in norm_stops)
        cache_key = (
            f"{round(origin_lat, 4)},{round(origin_lon, 4)}->{stops_sig}->"
            f"{round(dest_lat, 4)},{round(dest_lon, 4)}:{norm_mode}:{norm_pref}:"
            f"{int(avoid_tolls)}{int(avoid_highways)}{int(include_alternatives)}"
        )
        now = time.monotonic()
        cached = self._route_cache.get(cache_key)
        if cached and (now - cached[0]) < _ROUTE_CACHE_TTL_S:
            return cached[1]

        routes_key = (getattr(self.settings, "GOOGLE_ROUTES_API_KEY", None) or "").strip()
        if routes_key and not getattr(self, "_routes_auth_failed", False):
            google_res = await self._calculate_google_route(
                origin_lat,
                origin_lon,
                dest_lat,
                dest_lon,
                norm_mode,
                routes_key,
                stops=norm_stops,
                avoid_tolls=avoid_tolls,
                avoid_highways=avoid_highways,
                routing_preference=norm_pref,
                include_alternatives=include_alternatives,
            )
            if google_res is not None:
                self._cache_route(cache_key, google_res)
                return google_res

        # OSRM fallback
        osrm_res = await self._calculate_osrm_route(
            origin_lat,
            origin_lon,
            dest_lat,
            dest_lon,
            norm_mode,
            stops=norm_stops,
            avoid_tolls=avoid_tolls,
            avoid_highways=avoid_highways,
            routing_preference=norm_pref,
            include_alternatives=include_alternatives,
        )
        if osrm_res is not None:
            self._cache_route(cache_key, osrm_res)
        return osrm_res

    def _cache_route(self, key: str, value: dict[str, Any]) -> None:
        if not hasattr(self, "_route_cache"):
            self._route_cache = {}
        if len(self._route_cache) >= _ROUTE_CACHE_MAX:
            oldest_key = next(iter(self._route_cache))
            self._route_cache.pop(oldest_key, None)
        self._route_cache[key] = (time.monotonic(), value)

    async def _calculate_osrm_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        norm_mode: str,
        *,
        stops: list[dict[str, Any]],
        avoid_tolls: bool,
        avoid_highways: bool,
        routing_preference: str,
        include_alternatives: bool,
    ) -> dict[str, Any] | None:
        profile = OSRM_PROFILE_MAP.get(norm_mode, "car")
        waypoints = [(origin_lon, origin_lat)] + [(s["lon"], s["lat"]) for s in stops] + [(dest_lon, dest_lat)]
        coord_path = ";".join(f"{lon},{lat}" for lon, lat in waypoints)
        alt_param = "true" if (include_alternatives and not stops) else "false"
        url = f"{OSRM_BASE_URL}/{profile}/{coord_path}?overview=full&geometries=geojson&steps=true&alternatives={alt_param}"

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            logger.warning("OSRM routing failed (%s,%s -> %s,%s): %s", origin_lat, origin_lon, dest_lat, dest_lon, e)
            return None

        if data.get("code") != "Ok" or not data.get("routes"):
            logger.warning("OSRM returned no route: %s", data.get("code"))
            return None

        raw_routes = list(data["routes"])
        if routing_preference == "shortest" and len(raw_routes) > 1:
            raw_routes.sort(key=lambda r: float(r.get("distance") or 0.0))

        parsed_routes = [self._parse_osrm_single_route(r, idx) for idx, r in enumerate(raw_routes)]
        primary = parsed_routes[0]

        mode_supported = norm_mode in ("driving", "walking", "cycling")
        mode_note: str | None = None
        if norm_mode == "transit":
            mode_note = "Public transit schedules require Google Routes API; displaying approximate road path instead."
        elif norm_mode == "two_wheeler":
            mode_note = "Two-wheeler specific routing requires Google Routes API; displaying car road estimate via OSRM."

        return {
            "origin": {"lat": origin_lat, "lon": origin_lon},
            "destination": {"lat": dest_lat, "lon": dest_lon},
            "stops": stops,
            "mode": norm_mode,
            "mode_supported": mode_supported,
            "mode_note": mode_note,
            "routing_preference": routing_preference,
            "preferences_applied": {
                "avoid_tolls": False if avoid_tolls else False,
                "avoid_highways": False if avoid_highways else False,
                "note": "Toll and highway avoidance filters require Google Routes API." if (avoid_tolls or avoid_highways) else None,
            },
            "distance_km": primary["distance_km"],
            "duration_minutes": primary["duration_minutes"],
            "eta_formatted": primary["eta_formatted"],
            "coordinates": primary["coordinates"],
            "steps": primary["steps"],
            "road_summary": primary["road_summary"],
            "traffic_status": None,
            "toll_info": None,
            "warnings": primary["warnings"],
            "alternatives": parsed_routes[1:3],
            "route_provider": "osrm",
        }

    def _parse_osrm_single_route(self, route: dict[str, Any], idx: int) -> dict[str, Any]:
        steps: list[dict[str, Any]] = []
        road_names: list[str] = []
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                maneuver = step.get("maneuver", {})
                road_name = str(step.get("name") or "").strip()
                if road_name and road_name not in road_names:
                    road_names.append(road_name)
                m_type = str(maneuver.get("type") or "continue")
                modifier = str(maneuver.get("modifier") or "")
                steps.append({
                    "instruction": self._format_instruction(maneuver, road_name),
                    "distance_km": round(step.get("distance", 0) / 1000, 2),
                    "road_name": road_name or None,
                    "maneuver": f"{m_type}_{modifier}".strip("_") if modifier else m_type,
                })
        dur_mins = max(1, round(float(route.get("duration") or 0) / 60))
        road_summary = ", ".join(road_names[:2]) if road_names else f"Route option {idx + 1}"
        return {
            "id": f"route-{idx}",
            "summary": road_summary,
            "road_summary": road_summary,
            "distance_km": round(float(route.get("distance") or 0) / 1000, 2),
            "duration_minutes": dur_mins,
            "eta_formatted": _format_eta(dur_mins),
            "coordinates": route.get("geometry", {}).get("coordinates", []),
            "steps": steps,
            "toll_info": None,
            "warnings": [],
        }

    async def _calculate_google_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        mode: str,
        api_key: str,
        *,
        stops: list[dict[str, Any]],
        avoid_tolls: bool,
        avoid_highways: bool,
        routing_preference: str,
        include_alternatives: bool,
    ) -> dict[str, Any] | None:
        travel_mode = GOOGLE_ROUTE_MODE_MAP.get(mode, "DRIVE")
        body: dict[str, Any] = {
            "origin": {"location": {"latLng": {"latitude": origin_lat, "longitude": origin_lon}}},
            "destination": {"location": {"latLng": {"latitude": dest_lat, "longitude": dest_lon}}},
            "travelMode": travel_mode,
            "computeAlternativeRoutes": bool((include_alternatives or routing_preference == "shortest") and not stops and travel_mode != "TRANSIT"),
            "languageCode": "en-US",
            "units": "METRIC",
        }
        if stops and travel_mode != "TRANSIT":
            body["intermediates"] = [
                {"location": {"latLng": {"latitude": s["lat"], "longitude": s["lon"]}}}
                for s in stops
            ]
        if travel_mode in ("DRIVE", "TWO_WHEELER"):
            body["routingPreference"] = "TRAFFIC_AWARE"
            if avoid_tolls or avoid_highways:
                body["routeModifiers"] = {
                    "avoidTolls": bool(avoid_tolls),
                    "avoidHighways": bool(avoid_highways),
                }

        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": (
                "routes.duration,routes.staticDuration,routes.distanceMeters,"
                "routes.description,routes.warnings,routes.travelAdvisory.tollInfo,"
                "routes.polyline.encodedPolyline,routes.legs.steps"
            ),
        }
        timeout_s = float(getattr(self.settings, "GOOGLE_ROUTES_TIMEOUT_SECONDS", 8.0))
        try:
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                resp = await client.post(GOOGLE_ROUTES_URL, headers=headers, json=body)
            if resp.status_code in (401, 403):
                self._routes_auth_failed = True
                logger.error("Google Routes API auth failure HTTP %s — falling back to OSRM", resp.status_code)
                return None
            if resp.status_code != 200:
                logger.warning("Google Routes API HTTP %s", resp.status_code)
                return None
            data = resp.json()
            raw_routes = data.get("routes") or []
            if not raw_routes:
                return None

            parsed_routes: list[dict[str, Any]] = []
            for idx, r in enumerate(raw_routes):
                parsed = self._parse_google_single_route(r, idx, travel_mode=travel_mode)
                if parsed is not None:
                    parsed_routes.append(parsed)
            if not parsed_routes:
                return None

            if routing_preference == "shortest" and len(parsed_routes) > 1:
                parsed_routes.sort(key=lambda r: r["distance_km"])

            primary = parsed_routes[0]
            mode_note: str | None = None
            if stops and travel_mode == "TRANSIT":
                mode_note = "Google Transit routing ignores intermediate waypoints; showing direct origin-to-destination transit."

            return {
                "origin": {"lat": origin_lat, "lon": origin_lon},
                "destination": {"lat": dest_lat, "lon": dest_lon},
                "stops": stops,
                "mode": mode,
                "mode_supported": True,
                "mode_note": mode_note,
                "routing_preference": routing_preference,
                "preferences_applied": {
                    "avoid_tolls": bool(avoid_tolls and travel_mode in ("DRIVE", "TWO_WHEELER")),
                    "avoid_highways": bool(avoid_highways and travel_mode in ("DRIVE", "TWO_WHEELER")),
                    "note": None,
                },
                "distance_km": primary["distance_km"],
                "duration_minutes": primary["duration_minutes"],
                "eta_formatted": primary["eta_formatted"],
                "coordinates": primary["coordinates"],
                "steps": primary["steps"],
                "road_summary": primary["road_summary"],
                "traffic_status": primary["traffic_status"],
                "toll_info": primary["toll_info"],
                "warnings": primary["warnings"],
                "alternatives": parsed_routes[1:3],
                "route_provider": "google_routes",
            }
        except Exception as exc:
            logger.warning("Google Routes API error: %s", exc)
            return None

    def _parse_google_single_route(
        self,
        route: dict[str, Any],
        idx: int,
        *,
        travel_mode: str,
    ) -> dict[str, Any] | None:
        dist_m = int(route.get("distanceMeters") or 0)
        dur_s = _parse_duration_s(route.get("duration"))
        static_s = _parse_duration_s(route.get("staticDuration"))
        encoded = (route.get("polyline") or {}).get("encodedPolyline") or ""
        coords = _decode_polyline(encoded)
        if len(coords) < 2:
            return None

        steps: list[dict[str, Any]] = []
        road_candidates: list[str] = []
        for leg in route.get("legs") or []:
            for step in leg.get("steps") or []:
                nav = step.get("navigationInstruction") or {}
                instr = str(nav.get("instructions") or "Continue")
                maneuver = str(nav.get("maneuver") or "").strip() or None
                road_name = _extract_road_name(instr)
                if road_name and road_name not in road_candidates:
                    road_candidates.append(road_name)
                s_dist = int(step.get("distanceMeters") or 0)
                steps.append({
                    "instruction": instr,
                    "distance_km": round(s_dist / 1000.0, 2),
                    "road_name": road_name,
                    "maneuver": maneuver,
                })

        dur_mins = max(1, round(dur_s / 60.0)) if dur_s > 0 else 0
        description = str(route.get("description") or "").strip()
        road_summary = description or (", ".join(road_candidates[:2]) if road_candidates else f"Route {idx + 1}")

        traffic_status: str | None = None
        if travel_mode in ("DRIVE", "TWO_WHEELER") and static_s > 0 and dur_s > 0:
            ratio = dur_s / static_s
            if ratio >= 1.3:
                traffic_status = "Heavy traffic"
            elif ratio >= 1.12:
                traffic_status = "Moderate traffic"
            else:
                traffic_status = "Light traffic"

        toll_info: dict[str, Any] | None = None
        raw_toll = (route.get("travelAdvisory") or {}).get("tollInfo") or {}
        est_prices = raw_toll.get("estimatedPrice") or []
        if est_prices and isinstance(est_prices, list):
            p0 = est_prices[0]
            currency = str(p0.get("currencyCode") or "").strip()
            units = float(p0.get("units") or 0) + float(p0.get("nanos") or 0) / 1e9
            if currency and units > 0:
                toll_info = {
                    "currency": currency,
                    "estimated_amount": round(units, 2),
                    "is_estimate": True,
                }

        return {
            "id": f"route-{idx}",
            "summary": road_summary,
            "road_summary": road_summary,
            "distance_km": round(dist_m / 1000.0, 2),
            "duration_minutes": dur_mins,
            "eta_formatted": _format_eta(dur_mins),
            "coordinates": coords,
            "steps": steps,
            "traffic_status": traffic_status,
            "toll_info": toll_info,
            "warnings": [str(w) for w in (route.get("warnings") or []) if w],
        }

    @staticmethod
    def _format_instruction(maneuver: dict, road_name: str) -> str:
        maneuver_type = maneuver.get("type", "continue")
        modifier = maneuver.get("modifier", "")
        road = f" onto {road_name}" if road_name else ""
        if maneuver_type == "depart":
            return f"Head {modifier or 'out'}{road}"
        if maneuver_type == "arrive":
            return "Arrive at destination"
        if modifier:
            return f"Turn {modifier}{road}"
        return f"Continue{road}"


_navigation_service = NavigationService()


def get_navigation_service() -> NavigationService:
    return _navigation_service
