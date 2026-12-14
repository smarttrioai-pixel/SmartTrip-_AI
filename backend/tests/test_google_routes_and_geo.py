"""
Tests for Google Routes API v2 integration, polyline decoding, caching,
OSRM fallback, non-fabrication on failure, and Tokyo vs Vizag geocoding.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.integrations.navigation_service import NavigationService, _decode_polyline


def test_decode_google_polyline_produces_lon_lat_geojson_order():
    # Official Google polyline example: (38.5, -120.2) -> (40.7, -120.95) -> (43.252, -126.453)
    encoded = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    coords = _decode_polyline(encoded)
    assert len(coords) == 3
    # GeoJSON [lon, lat]
    assert abs(coords[0][0] - (-120.2)) < 1e-4 and abs(coords[0][1] - 38.5) < 1e-4
    assert abs(coords[1][0] - (-120.95)) < 1e-4 and abs(coords[1][1] - 40.7) < 1e-4
    assert abs(coords[2][0] - (-126.453)) < 1e-4 and abs(coords[2][1] - 43.252) < 1e-4


@pytest.mark.asyncio
async def test_google_routes_api_primary_caching_and_modes():
    svc = NavigationService()
    svc.settings = MagicMock(
        GOOGLE_ROUTES_API_KEY="test-routes-key",
        GOOGLE_ROUTES_TIMEOUT_SECONDS=5.0,
    )

    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "routes": [{
            "distanceMeters": 5420,
            "duration": "780s",
            "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC_mqNvxq`@"},
            "legs": [{
                "steps": [{
                    "distanceMeters": 1200,
                    "navigationInstruction": {"instructions": "Head east toward RK Beach"},
                }]
            }],
        }]
    }

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.post = AsyncMock(return_value=resp)

    with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=fake_client):
        res1 = await svc.calculate_route(17.714, 83.324, 17.749, 83.342, mode="driving")
        # Identical query hits TTL cache without second HTTP POST
        res2 = await svc.calculate_route(17.714, 83.324, 17.749, 83.342, mode="driving")

    assert res1 is not None
    assert res1["route_provider"] == "google_routes"
    assert res1["distance_km"] == 5.42
    assert res1["duration_minutes"] == 13
    assert len(res1["coordinates"]) == 3
    assert res1["steps"][0]["instruction"] == "Head east toward RK Beach"
    assert fake_client.post.call_count == 1
    assert res2 == res1

    # Different travel mode triggers separate Google Routes request with WALK
    with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=fake_client):
        await svc.calculate_route(17.714, 83.324, 17.749, 83.342, mode="walking")
    assert fake_client.post.call_count == 2
    sent_body = fake_client.post.call_args.kwargs["json"]
    assert sent_body["travelMode"] == "WALK"


@pytest.mark.asyncio
async def test_google_routes_falls_back_to_osrm_and_never_fabricates():
    svc = NavigationService()
    svc.settings = MagicMock(
        GOOGLE_ROUTES_API_KEY="test-routes-key",
        GOOGLE_ROUTES_TIMEOUT_SECONDS=5.0,
    )

    g_err = MagicMock(status_code=503)
    osrm_ok = MagicMock(status_code=200)
    osrm_ok.raise_for_status = MagicMock()
    osrm_ok.json.return_value = {
        "code": "Ok",
        "routes": [{
            "distance": 4200.0,
            "duration": 600.0,
            "geometry": {"coordinates": [[139.7671, 35.6812], [139.7454, 35.6586]]},
            "legs": [{"steps": []}],
        }],
    }

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.post = AsyncMock(return_value=g_err)
    fake_client.get = AsyncMock(return_value=osrm_ok)

    with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=fake_client):
        res = await svc.calculate_route(35.6812, 139.7671, 35.6586, 139.7454, mode="driving")

    assert res is not None
    assert res["route_provider"] == "osrm"
    assert res["distance_km"] == 4.2
    assert len(res["coordinates"]) == 2

    # When both Google Routes and OSRM fail, returns None — never straight-line fake route
    fake_client_fail = MagicMock()
    fake_client_fail.__aenter__ = AsyncMock(return_value=fake_client_fail)
    fake_client_fail.__aexit__ = AsyncMock(return_value=None)
    fake_client_fail.post = AsyncMock(side_effect=RuntimeError("network down"))
    fake_client_fail.get = AsyncMock(side_effect=RuntimeError("network down"))

    with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=fake_client_fail):
        none_res = await svc.calculate_route(35.70, 139.70, 35.71, 139.71, mode="driving")
    assert none_res is None


@pytest.mark.asyncio
async def test_tokyo_and_vizag_geocoding_coordinates_not_swapped():
    svc = NavigationService()

    async def fake_get(url, headers=None):
        r = MagicMock(status_code=200)
        if "Tokyo" in url:
            r.json.return_value = [{"lat": "35.6762", "lon": "139.6503", "display_name": "Tokyo, Japan"}]
        else:
            r.json.return_value = [{"lat": "17.6868", "lon": "83.2185", "display_name": "Visakhapatnam, India"}]
        return r

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.get = AsyncMock(side_effect=fake_get)

    with patch("app.integrations.navigation_service.httpx.AsyncClient", return_value=fake_client):
        tokyo = await svc.geocode("Tokyo")
        vizag = await svc.geocode("Visakhapatnam")

    assert tokyo is not None and 35.0 <= tokyo["lat"] <= 36.5 and 139.0 <= tokyo["lon"] <= 140.5
    assert vizag is not None and 17.0 <= vizag["lat"] <= 18.5 and 82.5 <= vizag["lon"] <= 84.0
