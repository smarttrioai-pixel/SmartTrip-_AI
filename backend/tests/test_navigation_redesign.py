"""
Tests for Navigation Module Redesign:
- Autocomplete (Google Places primary + Nominatim fallback)
- Multi-stop routing (Google Routes v2 intermediates + OSRM fallback)
- Travel modes (driving, two_wheeler, transit, walking, cycling) & OSRM honesty notes
- Route preferences (avoid_tolls, avoid_highways, shortest/fastest, alternative routes)
- Nearby POIs across all 7 categories (Google Places primary + Geoapify fallback)
- Saved Routes CRUD & user ownership authorization
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.routes.navigation import (
    CoordinateStop,
    MultiStopRouteRequest,
    SaveRouteRequest,
    create_saved_route,
    delete_saved_route,
    get_nearby_attractions,
    list_saved_routes,
    post_route,
)
from app.integrations.navigation_service import NavigationService
from app.integrations.place_provider import PlaceCandidate
from app.models.user import User
from app.repositories.route_repository import SavedRoute


def _fake_user(uid: str = "user-123") -> User:
    return User(id=uid, email="nav@example.com", full_name="Navigator", is_email_verified=True)


class TestNavigationServiceUpgrades:
    @pytest.mark.asyncio
    async def test_autocomplete_prefers_google_places_then_falls_back(self):
        nav = NavigationService()
        google_mock = MagicMock()
        google_mock.autocomplete_places = AsyncMock(
            return_value=[
                {
                    "place_id": "ChIJ1",
                    "label": "Visakhapatnam Airport",
                    "secondary_text": "NAD Junction, Visakhapatnam",
                    "display_name": "Visakhapatnam Airport, NAD Junction",
                    "lat": 17.7212,
                    "lon": 83.2245,
                    "source": "google_places",
                }
            ]
        )
        with patch("app.integrations.google_places_provider.get_google_places_provider", return_value=google_mock):
            hits = await nav.autocomplete("Visakhapatnam", limit=5)

        assert len(hits) == 1
        assert hits[0]["source"] == "google_places"
        assert hits[0]["lat"] == 17.7212

        # Fallback to Nominatim when Google returns empty
        google_mock.autocomplete_places = AsyncMock(return_value=[])
        osm_resp = MagicMock()
        osm_resp.status_code = 200
        osm_resp.json.return_value = [
            {"place_id": 11, "osm_type": "way", "osm_id": 99, "lat": "17.7", "lon": "83.3", "display_name": "RK Beach, Visakhapatnam, India"}
        ]
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=osm_resp)

        with patch("app.integrations.google_places_provider.get_google_places_provider", return_value=google_mock), \
             patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=mock_client):
            fallback_hits = await nav.autocomplete("RK Beach", limit=5)

        assert len(fallback_hits) == 1
        assert fallback_hits[0]["source"] == "nominatim"
        assert fallback_hits[0]["label"] == "RK Beach"

    @pytest.mark.asyncio
    async def test_google_routes_multistop_modifiers_tolls_traffic_and_alternatives(self):
        nav = NavigationService()
        nav.settings = MagicMock(GOOGLE_ROUTES_API_KEY="fake-routes-key", GOOGLE_ROUTES_TIMEOUT_SECONDS=8.0)

        captured_payload = {}

        async def _fake_post(url, headers=None, json=None):
            captured_payload["json"] = json
            resp = MagicMock()
            resp.status_code = 200
            # Encoded polyline with 2+ points: "_p~iF~ps|U_ulLnnqC"
            resp.json.return_value = {
                "routes": [
                    {
                        "distanceMeters": 240000,
                        "duration": "14400s",
                        "staticDuration": "12000s",
                        "description": "NH16 Coastal Highway",
                        "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
                        "travelAdvisory": {
                            "tollInfo": {
                                "estimatedPrice": [{"currencyCode": "INR", "units": "185", "nanos": 0}]
                            }
                        },
                        "legs": [
                            {
                                "steps": [
                                    {
                                        "distanceMeters": 12000,
                                        "navigationInstruction": {
                                            "instructions": "Turn left onto NH16",
                                            "maneuver": "TURN_LEFT",
                                        },
                                    }
                                ]
                            }
                        ],
                    },
                    {
                        "distanceMeters": 225000,
                        "duration": "15600s",
                        "staticDuration": "15000s",
                        "description": "Inland State Route",
                        "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
                        "legs": [{"steps": []}],
                    },
                ]
            }
            return resp

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(side_effect=_fake_post)

        with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=mock_client):
            result = await nav.calculate_route(
                17.0005,
                81.804,
                17.6868,
                83.2185,
                mode="two_wheeler",
                stops=[{"lat": 17.28, "lon": 82.40, "label": "Annavaram"}],
                avoid_tolls=True,
                avoid_highways=False,
                routing_preference="shortest",
                include_alternatives=True,
            )

        assert result is not None
        assert result["route_provider"] == "google_routes"
        assert result["mode"] == "two_wheeler"
        assert result["mode_supported"] is True
        assert captured_payload["json"]["travelMode"] == "TWO_WHEELER"
        assert len(captured_payload["json"]["intermediates"]) == 1
        assert captured_payload["json"]["routeModifiers"] == {"avoidTolls": True, "avoidHighways": False}
        # Shortest sorted 225km route first
        assert result["distance_km"] == 225.0
        assert len(result["alternatives"]) == 1
        alt = result["alternatives"][0]
        assert alt["toll_info"] == {"currency": "INR", "estimated_amount": 185.0, "is_estimate": True}
        assert alt["traffic_status"] == "Moderate traffic"
        assert alt["steps"][0]["road_name"] == "NH16"
        assert alt["steps"][0]["maneuver"] == "TURN_LEFT"

    @pytest.mark.asyncio
    async def test_osrm_fallback_honestly_flags_unsupported_transit_and_preferences(self):
        nav = NavigationService()
        nav.settings = MagicMock(GOOGLE_ROUTES_API_KEY="", GOOGLE_ROUTES_TIMEOUT_SECONDS=8.0)

        osrm_resp = MagicMock()
        osrm_resp.status_code = 200
        osrm_resp.raise_for_status = MagicMock()
        osrm_resp.json.return_value = {
            "code": "Ok",
            "routes": [
                {
                    "distance": 45000,
                    "duration": 3600,
                    "geometry": {"coordinates": [[81.8, 17.0], [82.2, 16.9], [83.2, 17.7]]},
                    "legs": [
                        {
                            "steps": [
                                {"name": "Beach Road", "distance": 1500, "maneuver": {"type": "turn", "modifier": "right"}}
                            ]
                        }
                    ],
                }
            ],
        }
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=osrm_resp)

        with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=mock_client):
            res = await nav.calculate_route(
                17.0,
                81.8,
                17.7,
                83.2,
                mode="transit",
                stops=[{"lat": 16.9, "lon": 82.2, "label": "Kakinada"}],
                avoid_tolls=True,
                include_alternatives=False,
            )

        assert res is not None
        assert res["route_provider"] == "osrm"
        assert res["mode_supported"] is False
        assert "Google Routes API" in (res["mode_note"] or "")
        assert res["preferences_applied"]["avoid_tolls"] is False
        assert "Google Routes API" in (res["preferences_applied"]["note"] or "")
        assert res["toll_info"] is None
        assert res["steps"][0]["road_name"] == "Beach Road"


class TestNavigationRouterEndpoints:
    @pytest.mark.asyncio
    async def test_nearby_uses_google_primary_and_falls_back_to_geoapify_without_fake_fields(self):
        user = _fake_user()
        google_mock = MagicMock()
        google_mock.search_nearby_category_pois = AsyncMock(
            return_value=[
                PlaceCandidate(
                    place_id="ChIJFuel1",
                    name="IndianOil Highway Pump",
                    lat=17.69,
                    lon=83.21,
                    address="NH16, Vizag",
                    rating=4.3,
                    user_ratings_total=112,
                    distance_m=640.0,
                    types=["gas_station"],
                    opening_hours="Open 24 hours",
                    business_status="OPERATIONAL",
                    source="google",
                    extra={"open_now": True},
                )
            ]
        )
        geo_mock = MagicMock()
        geo_mock.search_places = AsyncMock(return_value=[])

        res = await get_nearby_attractions(
            current_user=user,
            lat=17.6868,
            lon=83.2185,
            radius_m=5000,
            category="fuel_stations",
            google_places=google_mock,
            geoapify=geo_mock,
        )
        assert len(res) == 1
        assert res[0]["source"] == "google_places"
        assert res[0]["rating"] == 4.3
        assert res[0]["is_open"] is True
        geo_mock.search_places.assert_not_called()

        # Fallback path when Google returns nothing: must not fabricate rating or is_open
        google_mock.search_nearby_category_pois = AsyncMock(return_value=[])
        geo_mock.search_places = AsyncMock(
            return_value=[
                {"place_id": "geo1", "name": "City Hospital", "lat": 17.70, "lon": 83.22, "address": "Jagadamba"}
            ]
        )
        fb = await get_nearby_attractions(
            current_user=user,
            lat=17.6868,
            lon=83.2185,
            radius_m=5000,
            category="hospitals",
            google_places=google_mock,
            geoapify=geo_mock,
        )
        assert len(fb) == 1
        assert fb[0]["source"] == "geoapify"
        assert fb[0]["rating"] is None
        assert fb[0]["is_open"] is None

    @pytest.mark.asyncio
    async def test_saved_routes_crud_and_ownership_enforcement(self):
        user_a = _fake_user("user-A")
        user_b = _fake_user("user-B")
        repo = MagicMock()

        created = SavedRoute(
            id="sr-1",
            user_id="user-A",
            name="Coastal Drive",
            origin={"lat": 17.0, "lon": 81.8, "label": "Rajahmundry"},
            destination={"lat": 17.7, "lon": 83.2, "label": "Vizag"},
            stops=[{"lat": 17.28, "lon": 82.4, "label": "Annavaram"}],
            mode="driving",
            avoid_tolls=False,
            avoid_highways=False,
            routing_preference="fastest",
            distance_km=195.0,
            duration_minutes=210,
            eta_formatted="3 hr 30 min",
            created_at=datetime.now(timezone.utc),
        )
        repo.create = AsyncMock(return_value=created)
        repo.list_for_user = AsyncMock(return_value=[created])
        repo.get_by_id = AsyncMock(return_value=created)
        repo.delete = AsyncMock(return_value=None)

        saved_resp = await create_saved_route(
            body=SaveRouteRequest(
                name="Coastal Drive",
                origin=CoordinateStop(lat=17.0, lon=81.8, label="Rajahmundry"),
                destination=CoordinateStop(lat=17.7, lon=83.2, label="Vizag"),
                stops=[CoordinateStop(lat=17.28, lon=82.4, label="Annavaram")],
                distance_km=195.0,
                duration_minutes=210,
                eta_formatted="3 hr 30 min",
            ),
            current_user=user_a,
            route_repo=repo,
        )
        assert saved_resp["id"] == "sr-1"
        assert len(saved_resp["stops"]) == 1

        listed = await list_saved_routes(current_user=user_a, route_repo=repo)
        assert len(listed) == 1 and listed[0]["name"] == "Coastal Drive"

        # Another user cannot delete user-A's saved route
        with pytest.raises(HTTPException) as exc_info:
            await delete_saved_route(route_id="sr-1", current_user=user_b, route_repo=repo)
        assert exc_info.value.status_code == 403
        repo.delete.assert_not_called()

        # Owner can delete
        await delete_saved_route(route_id="sr-1", current_user=user_a, route_repo=repo)
        repo.delete.assert_awaited_once_with("sr-1")

    @pytest.mark.asyncio
    async def test_post_route_returns_503_when_providers_fail(self):
        user = _fake_user()
        nav_mock = MagicMock()
        nav_mock.calculate_route = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as exc_info:
            await post_route(
                body=MultiStopRouteRequest(
                    origin=CoordinateStop(lat=17.0, lon=81.8, label="A"),
                    destination=CoordinateStop(lat=17.7, lon=83.2, label="B"),
                ),
                current_user=user,
                nav_service=nav_mock,
            )
        assert exc_info.value.status_code == 503
