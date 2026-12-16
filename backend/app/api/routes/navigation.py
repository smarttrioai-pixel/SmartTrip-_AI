"""
Navigation & Map API Router for SmartTrip AI.
Endpoints for geocoding, autocomplete, multi-stop route calculation,
nearby category POIs (Google Places primary + Geoapify fallback),
and user-owned saved routes in Firestore.
"""
from __future__ import annotations

import logging
import math
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, get_route_repository
from app.integrations.geoapify_provider import GeoapifyProvider, get_geoapify_provider
from app.integrations.google_places_provider import GooglePlacesProvider, get_google_places_provider
from app.integrations.navigation_service import NavigationService, get_navigation_service
from app.repositories.route_repository import RouteRepository

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/navigation", tags=["Navigation"])


class CoordinateStop(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    label: str = Field("", max_length=200)


class MultiStopRouteRequest(BaseModel):
    origin: CoordinateStop
    destination: CoordinateStop
    stops: list[CoordinateStop] = Field(default_factory=list, max_length=10)
    mode: str = Field("driving")
    avoid_tolls: bool = False
    avoid_highways: bool = False
    routing_preference: str = Field("fastest")
    include_alternatives: bool = True


class SaveRouteRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    origin: CoordinateStop
    destination: CoordinateStop
    stops: list[CoordinateStop] = Field(default_factory=list, max_length=10)
    mode: str = Field("driving")
    avoid_tolls: bool = False
    avoid_highways: bool = False
    routing_preference: str = Field("fastest")
    distance_km: float | None = None
    duration_minutes: int | None = None
    eta_formatted: str | None = None


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return round(6_371_000 * 2 * math.asin(math.sqrt(a)))


@router.get("/geocode", summary="Geocode place name to coordinates")
async def geocode_place(
    current_user: CurrentUser,
    q: str = Query(..., description="Place or city name to geocode"),
    nav_service: NavigationService = Depends(get_navigation_service),
) -> dict[str, Any]:
    result = await nav_service.geocode(q)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Could not geocode '{q}'")
    return result


@router.get("/autocomplete", summary="Autocomplete location suggestions for navigation inputs")
async def autocomplete_location(
    current_user: CurrentUser,
    q: str = Query(..., min_length=2, description="Search query"),
    lat: float | None = Query(None, ge=-90.0, le=90.0),
    lon: float | None = Query(None, ge=-180.0, le=180.0),
    limit: int = Query(5, ge=1, le=8),
    nav_service: NavigationService = Depends(get_navigation_service),
) -> list[dict[str, Any]]:
    return await nav_service.autocomplete(q, lat=lat, lon=lon, limit=limit)


@router.get("/route", summary="Calculate route between two points")
async def get_route(
    current_user: CurrentUser,
    origin_lat: float = Query(...),
    origin_lon: float = Query(...),
    dest_lat: float = Query(...),
    dest_lon: float = Query(...),
    mode: str = Query("driving", description="Mode of travel: walking, cycling, driving, two_wheeler, transit"),
    avoid_tolls: bool = Query(False),
    avoid_highways: bool = Query(False),
    routing_preference: str = Query("fastest"),
    include_alternatives: bool = Query(False),
    nav_service: NavigationService = Depends(get_navigation_service),
) -> dict[str, Any]:
    result = await nav_service.calculate_route(
        origin_lat,
        origin_lon,
        dest_lat,
        dest_lon,
        mode=mode,
        avoid_tolls=avoid_tolls,
        avoid_highways=avoid_highways,
        routing_preference=routing_preference,
        include_alternatives=include_alternatives,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Routing service unavailable for this request"
        )
    return result


@router.post("/route", summary="Calculate multi-stop route with preferences and alternatives")
async def post_route(
    body: MultiStopRouteRequest,
    current_user: CurrentUser,
    nav_service: NavigationService = Depends(get_navigation_service),
) -> dict[str, Any]:
    result = await nav_service.calculate_route(
        body.origin.lat,
        body.origin.lon,
        body.destination.lat,
        body.destination.lon,
        mode=body.mode,
        stops=[s.model_dump() for s in body.stops],
        avoid_tolls=body.avoid_tolls,
        avoid_highways=body.avoid_highways,
        routing_preference=body.routing_preference,
        include_alternatives=body.include_alternatives,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Routing service unavailable for this request"
        )
    return result


@router.get("/nearby", summary="Fetch nearby POIs using Google Places (primary) with Geoapify fallback")
async def get_nearby_attractions(
    current_user: CurrentUser,
    lat: float = Query(...),
    lon: float = Query(...),
    radius_m: int = Query(5000),
    category: str = Query("tourist_attractions", description="Category: restaurants, fuel_stations, hotels, tourist_attractions, hospitals, parking, rest_areas"),
    google_places: GooglePlacesProvider = Depends(get_google_places_provider),
    geoapify: GeoapifyProvider = Depends(get_geoapify_provider),
) -> list[dict[str, Any]]:
    try:
        google_candidates = await google_places.search_nearby_category_pois(
            lat=lat,
            lon=lon,
            category=category,
            radius_m=radius_m,
            limit=15,
        )
    except Exception as exc:
        logger.warning("Google Places nearby failed for category=%s: %s", category, exc)
        google_candidates = []

    if google_candidates:
        results: list[dict[str, Any]] = []
        for c in google_candidates:
            extra = c.extra if isinstance(c.extra, dict) else {}
            results.append({
                "place_id": c.place_id,
                "name": c.name,
                "lat": c.lat,
                "lon": c.lon,
                "distance_m": round(c.distance_m) if c.distance_m is not None else _haversine_m(lat, lon, c.lat, c.lon),
                "category": category,
                "address": c.address or "",
                "rating": c.rating,
                "user_ratings_total": c.user_ratings_total,
                "is_open": extra.get("open_now"),
                "opening_hours": c.opening_hours,
                "business_status": c.business_status,
                "source": "google_places",
            })
        return sorted(results, key=lambda x: x.get("distance_m") or 0)

    categories = GeoapifyProvider.categories_for_concept(category)
    geo_items = await geoapify.search_places(
        latitude=lat,
        longitude=lon,
        categories=categories,
        radius_meters=radius_m,
        limit=15,
    )
    fallback_results: list[dict[str, Any]] = []
    for item in geo_items:
        i_lat = item.get("lat")
        i_lon = item.get("lon")
        if i_lat is None or i_lon is None:
            continue
        fallback_results.append({
            "place_id": item.get("place_id") or item.get("id") or f"geo:{i_lat}:{i_lon}",
            "name": item.get("name") or "Nearby Place",
            "lat": float(i_lat),
            "lon": float(i_lon),
            "distance_m": item.get("distance_m") if item.get("distance_m") is not None else _haversine_m(lat, lon, float(i_lat), float(i_lon)),
            "category": category,
            "address": item.get("address") or item.get("formatted") or "",
            "rating": item.get("rating"),
            "user_ratings_total": item.get("user_ratings_total"),
            "is_open": None,
            "opening_hours": item.get("opening_hours"),
            "business_status": None,
            "source": "geoapify",
        })
    return sorted(fallback_results, key=lambda x: x.get("distance_m") or 0)


def _serialize_saved_route(r: Any) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "origin": r.origin,
        "destination": r.destination,
        "stops": r.stops,
        "mode": r.mode,
        "avoid_tolls": r.avoid_tolls,
        "avoid_highways": r.avoid_highways,
        "routing_preference": r.routing_preference,
        "distance_km": r.distance_km,
        "duration_minutes": r.duration_minutes,
        "eta_formatted": r.eta_formatted,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("/saved-routes", summary="List user's saved navigation routes")
async def list_saved_routes(
    current_user: CurrentUser,
    route_repo: RouteRepository = Depends(get_route_repository),
) -> list[dict[str, Any]]:
    routes = await route_repo.list_for_user(current_user.id)
    return [_serialize_saved_route(r) for r in routes]


@router.post("/saved-routes", status_code=status.HTTP_201_CREATED, summary="Save a navigation route")
async def create_saved_route(
    body: SaveRouteRequest,
    current_user: CurrentUser,
    route_repo: RouteRepository = Depends(get_route_repository),
) -> dict[str, Any]:
    route = await route_repo.create({
        "user_id": current_user.id,
        "name": body.name.strip(),
        "origin": body.origin.model_dump(),
        "destination": body.destination.model_dump(),
        "stops": [s.model_dump() for s in body.stops],
        "mode": body.mode,
        "avoid_tolls": body.avoid_tolls,
        "avoid_highways": body.avoid_highways,
        "routing_preference": body.routing_preference,
        "distance_km": body.distance_km,
        "duration_minutes": body.duration_minutes,
        "eta_formatted": body.eta_formatted,
    })
    return _serialize_saved_route(route)


@router.delete("/saved-routes/{route_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a saved route")
async def delete_saved_route(
    route_id: str,
    current_user: CurrentUser,
    route_repo: RouteRepository = Depends(get_route_repository),
) -> Response:
    existing = await route_repo.get_by_id(route_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved route not found")
    if existing.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to delete this route")
    await route_repo.delete(route_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
