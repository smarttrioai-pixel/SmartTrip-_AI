"""
Navigation & Routing Service for SmartTrip AI.

Geocoding via OpenStreetMap Nominatim (was already a real API call).
Routing now calls OSRM's public demo routing server for a real
road-following route, distance, ETA, and turn-by-turn steps. Previously,
calculate_route() never called any routing API at all despite its
docstring naming OpenRouteService/OSRM/OpenStreetMap - it fabricated
straight-line haversine distance and 3 generic templated instruction
strings regardless of the actual path. geocode()'s failure path also
returned a hardcoded Paris-coordinate fallback rather than a real "not
found" signal - silently mislabeling any unrecognized place as Paris.

Note on OSRM's public demo server: rate-limited, intended for light/demo
use rather than production traffic at scale - documented here as a known
constraint. Upgrade path is a self-hosted OSRM instance or a commercial
provider.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

OSRM_PROFILE_MAP = {"walking": "foot", "cycling": "bike", "driving": "car"}
OSRM_BASE_URL = "https://router.project-osrm.org/route/v1"
GOOGLE_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
GOOGLE_ROUTE_MODE_MAP = {
    "driving": "DRIVE",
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
        Silently defaulting an unrecognized place to a real city's
        coordinates would put it on the map/in weather scoring as if it
        were a valid result, which is worse than honestly reporting
        "not found."
        """
        if query in self._geocode_cache:
            return self._geocode_cache[query]

        try:
            url = f"https://nominatim.openstreetmap.org/search?format=json&q={query}&limit=1"
            headers = {"User-Agent": "SmartTripAI/2.0"}
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200 and resp.json():
                    item = resp.json()[0]
                    result = {
                        "lat": float(item["lat"]),
                        "lon": float(item["lon"]),
                        "display_name": item.get("display_name", query),
                        "boundingbox": item.get("boundingbox"),
                    }
                    self._geocode_cache[query] = result
                    return result
        except Exception as e:
            logger.warning("Geocoding failed for '%s': %s", query, e)

        return None

    async def calculate_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        mode: str = "driving",
    ) -> dict[str, Any] | None:
        """
        Real road routing via Google Routes API (primary when GOOGLE_ROUTES_API_KEY
        is configured) with OSRM fallback and bounded TTL cache.
        Returns None on failure — never fabricates a straight-line path as a route.
        """
        for v_lat, v_lon in ((origin_lat, origin_lon), (dest_lat, dest_lon)):
            if not (-90.0 <= float(v_lat) <= 90.0 and -180.0 <= float(v_lon) <= 180.0):
                return None

        norm_mode = (mode or "driving").lower().strip()
        cache_key = (
            f"{round(origin_lat, 4)},{round(origin_lon, 4)}->"
            f"{round(dest_lat, 4)},{round(dest_lon, 4)}:{norm_mode}"
        )
        now = time.monotonic()
        cached = self._route_cache.get(cache_key)
        if cached and (now - cached[0]) < _ROUTE_CACHE_TTL_S:
            return cached[1]

        # 1. Primary: Google Routes API (v2:computeRoutes)
        routes_key = (getattr(self.settings, "GOOGLE_ROUTES_API_KEY", None) or "").strip()
        if routes_key and not getattr(self, "_routes_auth_failed", False):
            google_res = await self._calculate_google_route(
                origin_lat, origin_lon, dest_lat, dest_lon, norm_mode, routes_key
            )
            if google_res is not None:
                self._cache_route(cache_key, google_res)
                return google_res

        # 2. Fallback: OSRM public server (supports driving/walking/cycling; transit maps to car estimate if needed)
        profile = OSRM_PROFILE_MAP.get(norm_mode, "car")
        url = (
            f"{OSRM_BASE_URL}/{profile}/{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
            f"?overview=full&geometries=geojson&steps=true"
        )

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            logger.warning(
                "OSRM routing failed (%s,%s -> %s,%s): %s", origin_lat, origin_lon, dest_lat, dest_lon, e
            )
            return None

        if data.get("code") != "Ok" or not data.get("routes"):
            logger.warning("OSRM returned no route: %s", data.get("code"))
            return None

        route = data["routes"][0]
        steps: list[dict[str, Any]] = []
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                maneuver = step.get("maneuver", {})
                steps.append(
                    {
                        "instruction": self._format_instruction(maneuver, step.get("name", "")),
                        "distance_km": round(step.get("distance", 0) / 1000, 2),
                    }
                )

        res = {
            "origin": {"lat": origin_lat, "lon": origin_lon},
            "destination": {"lat": dest_lat, "lon": dest_lon},
            "mode": norm_mode,
            "distance_km": round(route["distance"] / 1000, 2),
            "duration_minutes": round(route["duration"] / 60),
            "eta_formatted": f"{round(route['duration'] / 60)} mins",
            "coordinates": route.get("geometry", {}).get("coordinates", []),
            "steps": steps,
            "route_provider": "osrm",
        }
        self._cache_route(cache_key, res)
        return res

    def _cache_route(self, key: str, value: dict[str, Any]) -> None:
        if not hasattr(self, "_route_cache"):
            self._route_cache = {}
        if len(self._route_cache) >= _ROUTE_CACHE_MAX:
            oldest_key = next(iter(self._route_cache))
            self._route_cache.pop(oldest_key, None)
        self._route_cache[key] = (time.monotonic(), value)

    async def _calculate_google_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        mode: str,
        api_key: str,
    ) -> dict[str, Any] | None:
        travel_mode = GOOGLE_ROUTE_MODE_MAP.get(mode, "DRIVE")
        body = {
            "origin": {"location": {"latLng": {"latitude": origin_lat, "longitude": origin_lon}}},
            "destination": {"location": {"latLng": {"latitude": dest_lat, "longitude": dest_lon}}},
            "travelMode": travel_mode,
            "computeAlternativeRoutes": False,
            "languageCode": "en-US",
            "units": "METRIC",
        }
        if travel_mode == "DRIVE":
            body["routingPreference"] = "TRAFFIC_AWARE"

        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": (
                "routes.duration,routes.distanceMeters,"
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
            routes = data.get("routes") or []
            if not routes:
                return None
            r0 = routes[0]
            dist_m = int(r0.get("distanceMeters") or 0)
            dur_str = str(r0.get("duration") or "0s").rstrip("s")
            try:
                dur_s = float(dur_str)
            except ValueError:
                dur_s = 0.0
            encoded = (r0.get("polyline") or {}).get("encodedPolyline") or ""
            coords = _decode_polyline(encoded)
            if len(coords) < 2:
                return None

            steps: list[dict[str, Any]] = []
            for leg in r0.get("legs") or []:
                for step in leg.get("steps") or []:
                    nav = step.get("navigationInstruction") or {}
                    instr = str(nav.get("instructions") or "Continue")
                    s_dist = int(step.get("distanceMeters") or 0)
                    steps.append({"instruction": instr, "distance_km": round(s_dist / 1000.0, 2)})

            dur_mins = max(1, round(dur_s / 60.0)) if dur_s > 0 else 0
            return {
                "origin": {"lat": origin_lat, "lon": origin_lon},
                "destination": {"lat": dest_lat, "lon": dest_lon},
                "mode": mode,
                "distance_km": round(dist_m / 1000.0, 2),
                "duration_minutes": dur_mins,
                "eta_formatted": f"{dur_mins} mins",
                "coordinates": coords,
                "steps": steps,
                "route_provider": "google_routes",
            }
        except Exception as exc:
            logger.warning("Google Routes API error: %s", exc)
            return None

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
