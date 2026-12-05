"""
Place Enrichment API for SmartTrip AI.

Powers the rich place cards in the Itinerary and Saved Trips views —
real place metadata matched from Google Places API (New) primary with
Geoapify Places API fallback, never fabricated by the LLM.
Batched into one request per trip view load (up to 40 places) rather than
one HTTP round-trip per card.

Provider: Google Places API (New) primary, Geoapify Places API fallback
Architecture: PlaceEnrichmentService → GooglePlacesProvider / GeoapifyProvider
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.deps import CurrentUser
from app.integrations.google_places_provider import get_google_places_provider
from app.integrations.navigation_service import NavigationService, get_navigation_service
from app.integrations.geoapify_provider import GeoapifyProvider, get_geoapify_provider
from app.schemas.place import BatchEnrichRequest, BatchEnrichResponse, PlaceEnrichmentResult
from app.services.place_enrichment_service import PlaceEnrichmentService, get_place_enrichment_service

router = APIRouter(prefix="/places", tags=["Places"])


def _get_enrichment_service(
    navigation_service: NavigationService = Depends(get_navigation_service),
    geoapify_provider: GeoapifyProvider = Depends(get_geoapify_provider),
) -> PlaceEnrichmentService:
    return get_place_enrichment_service(navigation_service, geoapify_provider)


@router.post(
    "/enrich",
    response_model=BatchEnrichResponse,
    summary="Enrich itinerary places with real data from Google Places / Geoapify",
)
async def enrich_places(
    request: BatchEnrichRequest,
    current_user: CurrentUser,
    enrichment_service: PlaceEnrichmentService = Depends(_get_enrichment_service),
) -> BatchEnrichResponse:
    results: list[PlaceEnrichmentResult] = []
    used_place_ids: set[str] = set()

    for place in request.places:
        data = await enrichment_service.enrich_place(
            place.title,
            place.location_hint,
            request.destination,
            category=place.category,
            meal_type=place.meal_type,
            food_query=place.food_query,
            used_place_ids=used_place_ids,
        )
        if data is None:
            results.append(PlaceEnrichmentResult(found=False))
        else:
            result = PlaceEnrichmentResult(found=True, **data)
            results.append(result)
            # Track used place IDs to prevent duplicate restaurants
            if data.get("source_id"):
                used_place_ids.add(data["source_id"])

    return BatchEnrichResponse(results=results)


@router.get(
    "/photo",
    summary="Secure server-side proxy for Google Places (New) photo media",
)
async def get_place_photo(
    ref: str = Query(..., description="Google Places photo resource name (places/<id>/photos/<id>)"),
    max_width: int = Query(default=800, ge=100, le=1600),
) -> Response:
    """Proxy Google Places photo bytes server-side without exposing API keys to clients."""
    google = get_google_places_provider()
    fetched = await google.fetch_photo_media(ref, max_width=max_width)
    if not fetched:
        raise HTTPException(status_code=404, detail="Place photo unavailable or invalid photo reference.")
    raw, content_type = fetched
    return Response(
        content=raw,
        media_type=content_type,
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/diagnostics",
    summary="Inspect Places API provider status and pipeline diagnostics (no secrets)",
)
async def get_places_diagnostics(
    current_user: CurrentUser,
    enrichment_service: PlaceEnrichmentService = Depends(_get_enrichment_service),
) -> dict:
    """Return safe runtime diagnostics for Google Places primary + Geoapify fallback."""
    google = get_google_places_provider()
    return {
        "configured_primary_provider": enrichment_service._settings.PLACE_PROVIDER,
        "google_api_key_configured": bool((enrichment_service._settings.GOOGLE_PLACES_API_KEY or "").strip()),
        "google_available": google.is_available,
        "google_unavailable_reason": google.get_unavailable_reason(),
        "google_stats": google.stats,
        "geoapify_fallback_enabled": enrichment_service._geoapify_fallback_enabled,
        "photo_proxy_endpoint": f"/api/v1/places/photo?ref={quote('places/EXAMPLE/photos/EXAMPLE', safe='')}",
    }
