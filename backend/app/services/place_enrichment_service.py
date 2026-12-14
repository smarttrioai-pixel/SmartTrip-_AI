"""
Place Enrichment Service for SmartTrip AI.

Architecture (updated):
    LLM (Qwen via Groq)           — outputs PLANNING INTENT (slot_intent, place_query)
         ↓
    PlaceEnrichmentService         — this file
         ├─ PRIMARY: GooglePlacesProvider
         │       ↓
         │   TouristRanker          — tourist relevance scoring
         │       ↓
         │   PlaceConsistencyValidator — description mismatch detection
         │
         └─ FALLBACK: GeoapifyProvider (if Google fails or returns 0 results)
                       and ENABLE_GEOAPIFY_FALLBACK=true

Principles enforced here:
- Qwen NEVER produces final place names. It produces planning INTENT.
- Google Places is the source of truth for real geographic places.
- Tourist relevance ranking ensures a juice shop never beats a temple.
- Generic businesses are rejected from attraction slots.
- Duplicate places are prevented via place_id tracking (not string matching).
- If both providers fail → return None → activity removed from itinerary.
- No fabrication under any circumstances.
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any
from urllib.parse import quote

from app.cognitive.destination_intelligence import (
    DestinationCoverageReport,
    are_near_duplicate_places,
    build_verification_info,
    cluster_attractions_geographically,
    compute_destination_bounds,
    deduplicate_candidates_smart,
    discover_wikipedia_landmarks,
    is_noise_place,
    is_snack_kiosk_for_main_meal,
    verify_place_candidate,
)
from app.cognitive.place_consistency import (
    PlaceConsistencyValidator,
    classify_place_category,
    get_place_consistency_validator,
    is_food_place,
)
from app.cognitive.tourist_ranker import TouristRanker, MIN_TOURIST_RELEVANCE, get_tourist_ranker
from app.core.config import get_settings
from app.integrations.geoapify_provider import GeoapifyProvider, get_geoapify_provider, CATEGORY_MAP
from app.integrations.google_places_provider import GooglePlacesProvider, get_google_places_provider
from app.integrations.navigation_service import NavigationService, get_navigation_service
from app.integrations.place_provider import PlaceCandidate

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Search configuration
# ---------------------------------------------------------------------------
ATTRACTION_RADIUS_M = 25_000  # Covers metro, coastal, hilltop, and heritage corridors
MEAL_RADIUS_M = 6_000

# Minimum attraction results from Google before triggering Geoapify fallback
_MIN_GOOGLE_ATTRACTION_CANDIDATES = 2
_MIN_GOOGLE_RESTAURANT_CANDIDATES = 2


def _deduplicate_candidates(candidates: list[PlaceCandidate]) -> list[PlaceCandidate]:
    """Deduplicate PlaceCandidate items by place_id (or normalized name+coords)."""
    merged: list[PlaceCandidate] = []
    by_key: dict[str, int] = {}
    for c in candidates:
        if not c or not c.name:
            continue
        key = c.place_id or f"{c.name.lower().strip()}:{round(c.lat, 3)}:{round(c.lon, 3)}"
        if key not in by_key:
            by_key[key] = len(merged)
            merged.append(c)
        else:
            existing = merged[by_key[key]]
            # Prefer Google record over Geoapify when duplicate
            if existing.source != "google" and c.source == "google":
                merged[by_key[key]] = c
    return merged


def _diversify_attractions(ranked: list[PlaceCandidate], limit: int) -> list[PlaceCandidate]:
    """
    Select up to `limit` top-ranked attractions while preserving iconic/major
    flagship landmarks FIRST and maintaining multi-category diversity across
    sights, culture/temples/museums, nature/parks, adventure, and shopping.
    """
    if len(ranked) <= limit:
        return ranked

    selected: list[PlaceCandidate] = []
    seen_ids: set[str] = set()
    cat_counts: dict[str, int] = {}
    max_per_cat = max(4, math.ceil(limit * 0.45))

    # Tier-preserving pass: guarantee iconic & knowledge-corroborated flagship landmarks aren't
    # crowded out by low-tier round-robin categories (e.g. minor shopping malls).
    iconic_cap = max(3, int(limit * 0.65))
    for c in ranked:
        if len(selected) >= iconic_cap:
            break
        tier = str((c.extra or {}).get("tourism_tier") or "secondary")
        if tier != "iconic" and not (c.extra or {}).get("knowledge_discovered"):
            continue
        cat = classify_place_category(c.types, place_name=c.name)
        if cat_counts.get(cat, 0) >= max_per_cat:
            continue
        cid = c.place_id or c.name.lower()
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        selected.append(c)

    # Round-robin across remaining buckets for category breadth
    buckets: dict[str, list[PlaceCandidate]] = {}
    for c in ranked:
        cid = c.place_id or c.name.lower()
        if cid in seen_ids:
            continue
        cat = classify_place_category(c.types, place_name=c.name)
        buckets.setdefault(cat, []).append(c)

    bucket_keys = sorted(
        buckets.keys(),
        key=lambda k: buckets[k][0].tourist_relevance,
        reverse=True,
    )
    while len(selected) < limit:
        added_this_round = False
        for k in bucket_keys:
            while buckets[k]:
                cand = buckets[k].pop(0)
                cid = cand.place_id or cand.name.lower()
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)
                selected.append(cand)
                added_this_round = True
                break
            if len(selected) >= limit:
                break
        if not added_this_round:
            break
    selected.sort(key=lambda c: c.tourist_relevance, reverse=True)
    return selected

# ---------------------------------------------------------------------------
# Category → attraction search queries
# Used to build multiple targeted Google queries per slot intent
# ---------------------------------------------------------------------------
_CATEGORY_QUERIES: dict[str, list[str]] = {
    "attraction": [
        "tourist attractions",
        "historical landmarks",
        "famous places",
    ],
    "culture": [
        "museums cultural sites",
        "art galleries",
        "cultural centers",
    ],
    "nature": [
        "parks nature reserves",
        "gardens viewpoints",
        "scenic spots",
    ],
    "museum": [
        "museums",
        "heritage sites exhibitions",
    ],
    "sights": [
        "tourist attractions landmarks",
        "historical monuments",
    ],
    "religious": [
        "temples shrines",
        "mosques churches",
        "religious sites",
    ],
    "shopping": [
        "markets bazaars",
        "local shopping areas",
    ],
}


def _build_attraction_query(slot_intent: str, category: str, destination: str) -> str:
    """Build a targeted Google Places search query for an attraction slot."""
    # Use slot_intent if it contains useful terms
    if slot_intent and len(slot_intent) > 5:
        return f"{slot_intent} in {destination}"

    # Category-based generic query
    base_queries = _CATEGORY_QUERIES.get(category.lower(), ["tourist attractions"])
    return f"{base_queries[0]} in {destination}"


def _candidate_to_enrichment(
    candidate: PlaceCandidate,
    *,
    is_meal: bool,
    verified: bool | None = None,
    verification_tier: str = "google_verified",
    verification_warning: str | None = None,
) -> dict[str, Any]:
    """Convert a PlaceCandidate to the enrichment result dict used by PlanningEngine."""
    # Humanize the primary type
    category_label: str | None = None
    if candidate.types:
        t = candidate.types[0]
        category_label = t.replace("_", " ").title()
    if not category_label:
        category_label = "Restaurant" if is_meal else None

    extra = candidate.extra or {}
    tourism_tier = extra.get("tourism_tier")
    tourism_score = extra.get("tourism_score")
    verification_info = build_verification_info(
        candidate,
        tourism_relevance_verified=(tourism_tier != "low_value_or_generic") if not is_meal else True,
    )
    # Strict provenance rule: Geoapify location matches NEVER get verified=True
    strict_verified = bool(verification_info["identity_verified"])
    if verified is False:
        strict_verified = False

    photo_ref = getattr(candidate, "photo_reference", None)
    image_url = (
        f"/api/v1/places/photo?ref={quote(str(photo_ref), safe='')}&max_width=800"
        if photo_ref
        else None
    )

    return {
        "matched_place_name": candidate.name,
        "place_id": candidate.place_id,
        "image_url": image_url,
        "photo_attributions": list(getattr(candidate, "photo_attributions", []) or []),
        "rating": candidate.rating,
        "rating_scale": 5.0 if candidate.rating is not None else None,
        "user_ratings_total": candidate.user_ratings_total,
        "price_level": candidate.price_level,
        "price_range": getattr(candidate, "price_range", None),
        "category": category_label,
        "place_types": candidate.types,
        "address": candidate.address,
        "lat": candidate.lat,
        "lon": candidate.lon,
        "opening_hours": candidate.opening_hours,
        "opening_hours_note": (
            None if candidate.opening_hours else "Not available from provider."
        ),
        "business_status": candidate.business_status,
        "phone_number": getattr(candidate, "phone", None),
        "website": getattr(candidate, "website", None),
        "google_maps_url": getattr(candidate, "google_maps_url", None),
        "estimated_ticket_price": None,
        "estimated_ticket_price_note": "Not available from provider.",
        "wikipedia_summary": None,
        "tourist_relevance": round(candidate.tourist_relevance, 3),
        "tourism_tier": tourism_tier,
        "tourism_score": tourism_score,
        "source": candidate.source,
        "source_id": candidate.place_id,
        "verified": strict_verified,
        "verification": verification_info,
        "verification_tier": verification_tier,
        "verification_warning": verification_warning,
    }


class PlaceEnrichmentService:
    """
    Provider-agnostic orchestrator for place discovery and validation.

    Primary flow:
        1. Resolve destination coordinates.
        2. Google Places (primary).
        3. TouristRanker — score candidates.
        4. PlaceConsistencyValidator — validate activity/place match.
        5. Return verified place metadata.

    Fallback:
        If Google returns 0 candidates or is unavailable →
        GeoapifyProvider (if ENABLE_GEOAPIFY_FALLBACK=true).

    Returns None when no verified place is found — never fabricates.
    """

    def __init__(
        self,
        navigation_service: NavigationService,
        geoapify_provider: GeoapifyProvider,
        google_places_provider: GooglePlacesProvider,
        tourist_ranker: TouristRanker,
        place_consistency_validator: PlaceConsistencyValidator,
    ) -> None:
        self._navigation = navigation_service
        self._geoapify = geoapify_provider
        self._google = google_places_provider
        self._ranker = tourist_ranker
        self._validator = place_consistency_validator
        self._settings = get_settings()
        self._dest_geo_cache: dict[str, dict[str, Any] | None] = {}
        self._geo_lock = asyncio.Lock()

    @property
    def _google_enabled(self) -> bool:
        return (
            self._settings.PLACE_PROVIDER == "google"
            and self._google.is_available
        )

    @property
    def _geoapify_fallback_enabled(self) -> bool:
        return self._settings.ENABLE_GEOAPIFY_FALLBACK and bool(
            self._settings.GEOAPIFY_API_KEY and self._settings.GEOAPIFY_API_KEY.strip()
        )

    async def _resolve_destination_coords(self, destination: str) -> dict[str, Any] | None:
        """
        Geocode destination with in-memory caching and concurrency-safe locking.
        Tries Google first, then Geoapify, then Nominatim. Returns None if all fail.
        """
        cache_key = destination.strip().lower()
        if cache_key in self._dest_geo_cache:
            return self._dest_geo_cache[cache_key]

        async with self._geo_lock:
            if cache_key in self._dest_geo_cache:
                return self._dest_geo_cache[cache_key]

            resolved: dict[str, Any] | None = None
            if self._google_enabled:
                try:
                    geo = await self._google.geocode(destination)
                    if geo:
                        resolved = {"lat": geo.lat, "lon": geo.lon}
                except Exception as e:
                    logger.warning("Google geocode failed for %r: %s", destination, e)

            if resolved is None and self._settings.GEOAPIFY_API_KEY:
                try:
                    geo = await self._geoapify.geocode(destination)
                    if geo:
                        resolved = {"lat": geo["lat"], "lon": geo["lon"]}
                except Exception as e:
                    logger.warning("Geoapify geocode failed for %r: %s", destination, e)

            if resolved is None:
                try:
                    nav_geo = await self._navigation.geocode(destination)
                    if nav_geo:
                        resolved = {"lat": nav_geo["lat"], "lon": nav_geo["lon"]}
                except Exception as e:
                    logger.warning("Nominatim geocode failed for %r: %s", destination, e)

            self._dest_geo_cache[cache_key] = resolved
            return resolved

    async def enrich_place(
        self,
        title: str,
        location_hint: str,
        destination: str,
        *,
        slot_intent: str | None = None,
        place_query: str | None = None,
        place_type_hint: str | None = None,
        category: str | None = None,
        meal_type: str | None = None,
        food_query: str | None = None,
        used_place_ids: set[str] | None = None,
        user_preferences: list[str] | None = None,
        dest_lat: float | None = None,
        dest_lon: float | None = None,
    ) -> dict[str, Any] | None:
        """
        Resolve a planning intent to a verified real place.
        Accepts optional pre-resolved dest_lat/dest_lon to avoid redundant geocoding.
        """
        is_meal = (
            (category or "").lower() == "meal"
            or bool(meal_type)
            or bool(food_query)
        )

        if dest_lat is None or dest_lon is None:
            geo = await self._resolve_destination_coords(destination)
            if geo is None:
                logger.warning(
                    "place_enrichment destination=%r geocode_failed — cannot enrich %r",
                    destination, title,
                )
                return None
            dest_lat = geo["lat"]
            dest_lon = geo["lon"]

        effective_intent = slot_intent or title or ""
        effective_query = place_query or food_query or effective_intent
        effective_category = category or ("meal" if is_meal else "attraction")

        if is_meal:
            return await self._enrich_meal(
                destination=destination,
                dest_lat=dest_lat,
                dest_lon=dest_lon,
                meal_type=meal_type,
                food_query=food_query or effective_query,
                used_place_ids=used_place_ids,
                user_preferences=user_preferences,
            )
        else:
            return await self._enrich_attraction(
                title=title,
                destination=destination,
                dest_lat=dest_lat,
                dest_lon=dest_lon,
                slot_intent=effective_intent,
                place_query=effective_query,
                category=effective_category,
                used_place_ids=used_place_ids,
                user_preferences=user_preferences,
            )

    def _resolve_google_unavailable_reason(self, *, had_google: bool = False) -> str:
        """Determine explicit diagnostic reason why Geoapify fallback was needed."""
        if self._settings.PLACE_PROVIDER != "google":
            return "google_provider_disabled"
        getter = getattr(self._google, "get_unavailable_reason", None)
        if callable(getter):
            reason = getter()
            if isinstance(reason, str) and reason != "none":
                return reason
        if not self._google.is_available:
            return "google_unavailable_or_key_missing"
        return "google_insufficient_results" if had_google else "google_zero_results"

    async def fetch_slot_candidates(
        self,
        *,
        title: str,
        destination: str,
        dest_lat: float,
        dest_lon: float,
        slot_intent: str | None = None,
        place_query: str | None = None,
        category: str | None = None,
        meal_type: str | None = None,
        food_query: str | None = None,
    ) -> tuple[bool, list[PlaceCandidate]]:
        """Fetch raw PlaceCandidate list for a slot (safe to run concurrently)."""
        cat_low = (category or "").lower().strip()
        is_meal = (
            cat_low in ("meal", "restaurant", "cafe", "breakfast", "lunch", "dinner")
            or bool(meal_type)
            or bool(food_query)
        )
        effective_intent = slot_intent or title or ""
        effective_query = place_query or food_query or effective_intent
        effective_category = category or ("meal" if is_meal else "sights")

        if is_meal:
            candidates = await self._fetch_meal_candidates(
                destination=destination,
                dest_lat=dest_lat,
                dest_lon=dest_lon,
                food_query=food_query or effective_query,
                meal_type=meal_type,
            )
            return True, candidates

        candidates = await self._fetch_attraction_candidates(
            destination=destination,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            slot_intent=effective_intent,
            place_query=effective_query,
            category=effective_category,
        )
        return False, candidates

    def select_best_from_candidates(
        self,
        candidates: list[PlaceCandidate],
        *,
        is_meal: bool,
        title: str,
        destination: str,
        slot_intent: str,
        category: str,
        place_query: str = "",
        meal_type: str | None = None,
        food_query: str | None = None,
        used_place_ids: set[str] | None = None,
        used_candidates: list[PlaceCandidate] | None = None,
        user_preferences: list[str] | None = None,
        anchor_lat: float | None = None,
        anchor_lon: float | None = None,
        is_rainy: bool = False,
        budget_tier: str | None = None,
        disliked_places: set[str] | None = None,
        disliked_categories: set[str] | None = None,
    ) -> dict[str, Any] | None:
        """Rank and select the best unique, strictly verified candidate in memory."""
        if not candidates:
            return None

        used = used_place_ids or set()
        used_cands = list(used_candidates or [])
        had_google = any(c.source == "google" for c in candidates)

        if is_meal:
            food_candidates = [
                c for c in candidates
                if self._validator.is_operational(c.business_status)
                and self._validator.is_valid_attraction(
                    c.types, "meal", business_status=c.business_status, place_name=c.name
                )
                and not is_noise_place(
                    c.name, c.types, source=c.source, rating=c.rating, user_ratings_total=c.user_ratings_total
                )[0]
                and not is_snack_kiosk_for_main_meal(c.name, meal_type, food_query or "")
            ]
            if not food_candidates:
                food_candidates = [
                    c for c in candidates
                    if self._validator.is_operational(c.business_status)
                    and not is_noise_place(
                        c.name, c.types, source=c.source, rating=c.rating, user_ratings_total=c.user_ratings_total
                    )[0]
                    and not is_snack_kiosk_for_main_meal(c.name, meal_type, food_query or "")
                ]
            if not food_candidates:
                return None

            ranked = self._ranker.score_restaurant_candidates(
                food_candidates,
                food_query=food_query or "",
                meal_type=meal_type,
                user_preferences=user_preferences or [],
                radius_m=MEAL_RADIUS_M,
                used_place_ids=used,
            )
            unused = [
                c for c in ranked
                if (not c.place_id or c.place_id not in used)
                and not any(are_near_duplicate_places(c, uc) for uc in used_cands)
            ]
            pool = unused if unused else ranked
            google_meal_pool = [c for c in pool if c.source == "google"]
            best = google_meal_pool[0] if google_meal_pool else pool[0]
            is_ver, v_tier, v_warn = verify_place_candidate(best, is_meal=True)
            result = _candidate_to_enrichment(
                best,
                is_meal=True,
                verified=is_ver,
                verification_tier=v_tier,
                verification_warning=v_warn,
            )
            result["provider_used"] = best.source
            result["canonical_category"] = "meal"
            if best.source == "geoapify":
                result["fallback_reason"] = self._resolve_google_unavailable_reason(had_google=had_google)
            return result

        # Strictly reject restaurants/cafes, commercial noise, micro-markers, and closed places
        valid_candidates = [
            c for c in candidates
            if self._validator.is_valid_attraction(
                c.types, category, business_status=c.business_status, place_name=c.name
            )
            and not is_food_place(c.types, place_name=c.name)
            and not is_noise_place(
                c.name, c.types, source=c.source, rating=c.rating, user_ratings_total=c.user_ratings_total
            )[0]
        ]
        if not valid_candidates:
            return None

        ranked = self._ranker.score_candidates(
            valid_candidates,
            slot_intent=slot_intent,
            place_query=place_query,
            user_preferences=user_preferences or [],
            radius_m=ATTRACTION_RADIUS_M,
            used_place_ids=used,
            anchor_lat=anchor_lat,
            anchor_lon=anchor_lon,
            is_rainy=is_rainy,
            budget_tier=budget_tier,
            disliked_places=disliked_places,
            disliked_categories=disliked_categories,
        )
        passing = [
            c for c in ranked
            if c.tourist_relevance >= MIN_TOURIST_RELEVANCE
            and (not c.place_id or c.place_id not in used)
            and not any(are_near_duplicate_places(c, uc) for uc in used_cands)
        ]
        if not passing:
            return None

        google_passing = [c for c in passing if c.source == "google"]
        best = google_passing[0] if google_passing else passing[0]
        is_ver, v_tier, v_warn = verify_place_candidate(best, is_meal=False)
        result = _candidate_to_enrichment(
            best,
            is_meal=False,
            verified=is_ver,
            verification_tier=v_tier,
            verification_warning=v_warn,
        )
        result["provider_used"] = best.source
        result["canonical_category"] = classify_place_category(
            best.types, fallback_category=category, is_meal=False, place_name=best.name
        )
        if best.source == "geoapify":
            result["fallback_reason"] = self._resolve_google_unavailable_reason(had_google=had_google)
        return result

    async def retrieve_destination_candidates(
        self,
        *,
        destination: str,
        dest_lat: float | None,
        dest_lon: float | None,
        interests: list[str] | None = None,
        food_preference: str | None = None,
        num_days: int = 1,
        boundingbox: list[Any] | tuple[Any, ...] | None = None,
        resolved_city: str | None = None,
        knowledge_seeds: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Destination Intelligence + Multi-Category Retrieval + Strict Verification
        + Coverage Accounting + Geographical Clustering BEFORE LLM itinerary generation.
        """
        import time

        t0 = time.monotonic()
        errors: list[str] = []
        queries: list[str] = []

        if dest_lat is None or dest_lon is None:
            geo = await self._resolve_destination_coords(destination)
            if geo:
                dest_lat = geo["lat"]
                dest_lon = geo["lon"]
                boundingbox = boundingbox or geo.get("boundingbox")

        if dest_lat is None or dest_lon is None:
            return {
                "attractions": [],
                "restaurants": [],
                "google_called": False,
                "provider_used": "none",
                "fallback_used": False,
                "fallback_reason": "destination_geocoding_failed",
                "queries": queries,
                "errors": ["Destination geocoding failed"],
                "latency_ms": round((time.monotonic() - t0) * 1000, 1),
                "bounds": {},
                "coverage": DestinationCoverageReport(destination=destination).to_dict(),
                "clusters": [],
            }

        bounds = compute_destination_bounds(dest_lat, dest_lon, boundingbox)
        coverage = DestinationCoverageReport(destination=destination)

        attraction_query = (
            f"{', '.join((interests or [])[:3])} attractions in {destination}"
            if interests
            else f"top tourist attractions in {destination}"
        )
        food_query = (
            f"{food_preference} restaurants in {destination}"
            if food_preference and food_preference not in ("no_preference", "any", "")
            else f"popular local restaurants in {destination}"
        )
        queries.extend([attraction_query, food_query])

        google_called = self._google_enabled
        google_raw_attractions: list[PlaceCandidate] = []
        geoapify_raw_attractions: list[PlaceCandidate] = []
        wiki_seeds: list[str] = []
        ext_knowledge_seeds: list[str] = [
            str(s).strip() for s in (knowledge_seeds or []) if str(s).strip()
        ]
        fallback_reason = ""

        # Authoritative Wikipedia discovery ONLY when real GooglePlacesProvider is active
        # (non-blocking 3.5s cacheable call; skips on mock providers in unit tests)
        if isinstance(self._google, GooglePlacesProvider) and self._google_enabled:
            try:
                wiki_seeds = await discover_wikipedia_landmarks(destination, resolved_city=resolved_city)
            except Exception:
                wiki_seeds = []

        combined_seeds = list(dict.fromkeys([*ext_knowledge_seeds, *wiki_seeds]))
        coverage.knowledge_seed_queries = list(combined_seeds[:20])
        search_target_dest = (
            resolved_city.split(",")[0].strip()
            if (resolved_city and resolved_city.strip() and destination.lower() not in resolved_city.lower())
            else destination
        )

        async def _pre_attractions() -> list[PlaceCandidate]:
            nonlocal google_raw_attractions, geoapify_raw_attractions, fallback_reason
            if self._google_enabled:
                multi_fn = getattr(self._google, "search_multi_category_attractions", None)
                if isinstance(self._google, GooglePlacesProvider) and callable(multi_fn):
                    raw = await multi_fn(
                        lat=dest_lat,
                        lon=dest_lon,
                        destination=search_target_dest,
                        interests=interests or [],
                        radius_m=bounds.radius_m,
                        seed_queries=combined_seeds,
                    )
                    queries.append(f"multi_category_attractions:{search_target_dest}")
                    google_raw_attractions = list(raw or [])
                else:
                    # Compatible with mocked test providers implementing search_attractions
                    raw = await self._google.search_attractions(
                        lat=dest_lat,
                        lon=dest_lon,
                        query=attraction_query,
                        radius_m=bounds.radius_m,
                        limit=25,
                    )
                    base_raw = list(raw or [])
                    text_fn = getattr(self._google, "search_attractions_by_text", None)
                    if ext_knowledge_seeds and callable(text_fn):
                        seed_batches = await asyncio.gather(
                            *(
                                text_fn(
                                    lat=dest_lat,
                                    lon=dest_lon,
                                    query=f"{seed} {search_target_dest}",
                                    radius_m=bounds.radius_m,
                                    limit=5,
                                )
                                for seed in ext_knowledge_seeds[:8]
                            ),
                            return_exceptions=True,
                        )
                        seen_k = {c.place_id or c.name.lower().strip() for c in base_raw if c and c.name}
                        for seed_lbl, s_res in zip(ext_knowledge_seeds[:8], seed_batches):
                            if isinstance(s_res, Exception) or not isinstance(s_res, list):
                                continue
                            for idx_hit, c in enumerate(s_res):
                                if idx_hit == 0:
                                    c.extra = {**(c.extra or {}), "knowledge_discovered": True, "knowledge_seed_query": seed_lbl}
                                k = c.place_id or c.name.lower().strip()
                                if k not in seen_k:
                                    seen_k.add(k)
                                    base_raw.append(c)
                    google_raw_attractions = base_raw

            coverage.google_results = len(google_raw_attractions)
            coverage.google_candidate_names = [c.name for c in google_raw_attractions if c and c.name]

            google_valid: list[PlaceCandidate] = []
            for c in google_raw_attractions:
                is_ver, _tier, warn = verify_place_candidate(c, is_meal=False)
                valid_slot = self._validator.is_valid_attraction(
                    c.types, "attraction", business_status=c.business_status, place_name=c.name
                )
                if not is_ver or not valid_slot or is_food_place(c.types, place_name=c.name):
                    coverage.attractions_rejected += 1
                    coverage.rejection_reasons.append({"name": c.name, "reason": warn or "invalid_or_food", "stage": "verify_noise_filter", "source": c.source})
                    continue
                google_valid.append(c)

            target_pool = max(4, num_days * 5)
            merged = list(google_valid)

            if len(merged) < target_pool and self._geoapify_fallback_enabled:
                fallback_reason = self._resolve_google_unavailable_reason(
                    had_google=bool(google_valid)
                )
                geo_batches = await asyncio.gather(
                    self._geoapify.search_places(
                        latitude=dest_lat,
                        longitude=dest_lon,
                        categories=GeoapifyProvider.categories_for_concept("attraction"),
                        radius_meters=bounds.radius_m,
                        limit=20,
                    ),
                    self._geoapify.search_places(
                        latitude=dest_lat,
                        longitude=dest_lon,
                        categories=GeoapifyProvider.categories_for_concept("culture"),
                        radius_meters=bounds.radius_m,
                        limit=15,
                    ),
                    self._geoapify.search_places(
                        latitude=dest_lat,
                        longitude=dest_lon,
                        categories=GeoapifyProvider.categories_for_concept("nature"),
                        radius_meters=bounds.radius_m,
                        limit=15,
                    ),
                    return_exceptions=True,
                )
                for geo_res in geo_batches:
                    if isinstance(geo_res, Exception) or not isinstance(geo_res, list):
                        continue
                    for r in geo_res:
                        if not isinstance(r, dict) or not r.get("name"):
                            continue
                        cand = PlaceCandidate(
                            place_id=r.get("place_id") or r.get("source_id") or "",
                            name=r.get("name") or "",
                            lat=r.get("lat", dest_lat),
                            lon=r.get("lon", dest_lon),
                            address=r.get("address"),
                            rating=None,
                            user_ratings_total=None,
                            types=[c.split(".")[-1] for c in r.get("categories", [])],
                            opening_hours=r.get("opening_hours"),
                            distance_m=float(r.get("distance_m", 0)),
                            source="geoapify",
                            website=r.get("website"),
                        )
                        geoapify_raw_attractions.append(cand)
                        is_ver, _tier, warn = verify_place_candidate(cand, is_meal=False)
                        valid_slot = self._validator.is_valid_attraction(
                            cand.types, "attraction", place_name=cand.name
                        )
                        if not is_ver or not valid_slot or is_food_place(cand.types, place_name=cand.name):
                            coverage.attractions_rejected += 1
                            coverage.rejection_reasons.append({"name": cand.name, "reason": warn or "geoapify_noise_or_food", "stage": "verify_noise_filter", "source": "geoapify"})
                            continue
                        merged.append(cand)

            coverage.geoapify_results = len(geoapify_raw_attractions)
            coverage.geoapify_candidate_names = [c.name for c in geoapify_raw_attractions if c and c.name]
            coverage.stage_trace.append({
                "stage": "discovery_raw",
                "received": len(google_raw_attractions) + len(geoapify_raw_attractions),
                "google": len(google_raw_attractions),
                "geoapify": len(geoapify_raw_attractions),
                "knowledge_seeds": len(combined_seeds),
            })
            coverage.stage_trace.append({
                "stage": "verify_noise_filter",
                "received": len(google_raw_attractions) + len(geoapify_raw_attractions),
                "removed": coverage.attractions_rejected,
                "remaining": len(merged),
            })

            deduped, dup_list = deduplicate_candidates_smart(merged)
            coverage.duplicates_removed = len(dup_list)
            coverage.duplicate_details = list(dup_list[:20])
            coverage.stage_trace.append({
                "stage": "deduplication",
                "received": len(merged),
                "removed": len(dup_list),
                "remaining": len(deduped),
            })
            coverage.major_attractions_discovered = len(
                set(combined_seeds) | {c.name for c in (google_raw_attractions + geoapify_raw_attractions)}
            )
            coverage.estimated_major_attractions = max(
                len(combined_seeds),
                min(30, max(12, coverage.major_attractions_discovered)),
            )
            return deduped

        attractions, restaurants = await asyncio.gather(
            _pre_attractions(),
            self._fetch_meal_candidates(
                destination=destination,
                dest_lat=dest_lat,
                dest_lon=dest_lon,
                food_query=food_query,
                limit=max(20, min(30, num_days * 6)),
            ),
        )

        # Rank attractions and preserve category diversity scaled to trip duration
        attr_limit = min(32, max(12, num_days * 8))
        tourism_dist: dict[str, int] = {
            "iconic": 0,
            "major": 0,
            "secondary": 0,
            "local_recreation": 0,
            "low_value_or_generic": 0,
        }
        wiki_titles_lower = {w.lower().strip() for w in combined_seeds if w}
        raw_merged_count = len(attractions)

        if attractions:
            pre_rank_count = len(attractions)
            attractions = self._ranker.score_candidates(
                attractions,
                slot_intent=attraction_query,
                user_preferences=interests or [],
                radius_m=bounds.radius_m,
                anchor_lat=dest_lat,
                anchor_lon=dest_lon,
                wiki_titles_lower=wiki_titles_lower,
            )
            passing_attractions = []
            for c in attractions:
                t_tier = str((c.extra or {}).get("tourism_tier") or "secondary")
                tourism_dist[t_tier] = tourism_dist.get(t_tier, 0) + 1
                if (
                    c.tourist_relevance >= MIN_TOURIST_RELEVANCE
                    and self._validator.is_operational(c.business_status)
                    and not is_food_place(c.types, place_name=c.name)
                ):
                    passing_attractions.append(c)
                else:
                    coverage.attractions_rejected += 1
                    coverage.rejection_reasons.append({
                        "name": c.name,
                        "reason": "low_value_or_generic" if t_tier == "low_value_or_generic" else "below_relevance_threshold",
                        "stage": "tourism_relevance_filter",
                        "source": c.source,
                    })

            coverage.verified_candidate_names = [
                c.name for c in passing_attractions if c.source == "google"
            ]
            coverage.major_attractions_verified = len(coverage.verified_candidate_names)
            coverage.knowledge_verified_names = [
                c.name for c in passing_attractions
                if (c.extra or {}).get("knowledge_discovered")
                or any(wt in c.name.lower() or c.name.lower() in wt for wt in wiki_titles_lower if len(wt) >= 5)
            ]
            coverage.stage_trace.append({
                "stage": "tourism_relevance_ranking",
                "received": pre_rank_count,
                "removed": pre_rank_count - len(passing_attractions),
                "remaining": len(passing_attractions),
            })

            attractions = _diversify_attractions(passing_attractions, attr_limit)
            coverage.remap_candidate_names = [c.name for c in attractions]
            coverage.stage_trace.append({
                "stage": "passed_to_remap",
                "received": len(passing_attractions),
                "removed": max(0, len(passing_attractions) - len(attractions)),
                "remaining": len(attractions),
                "names": list(coverage.remap_candidate_names[:20]),
            })

            # Compute category distribution of verified attractions
            for a in attractions:
                cat = classify_place_category(a.types, place_name=a.name)
                coverage.category_distribution[cat] = coverage.category_distribution.get(cat, 0) + 1

        clusters = cluster_attractions_geographically(
            attractions,
            num_days=num_days,
            center_lat=dest_lat,
            center_lon=dest_lon,
        )

        rest_limit = min(30, max(12, num_days * 5))
        if restaurants:
            restaurants, _ = deduplicate_candidates_smart(restaurants)
            restaurants = self._ranker.score_restaurant_candidates(
                restaurants,
                food_query=food_query,
                user_preferences=interests or [],
                radius_m=MEAL_RADIUS_M,
            )
            restaurants = [
                c for c in restaurants
                if self._validator.is_operational(c.business_status)
                and not is_noise_place(
                    c.name, c.types, source=c.source, rating=c.rating, user_ratings_total=c.user_ratings_total
                )[0]
                and not is_snack_kiosk_for_main_meal(c.name, None, food_query)
            ][:rest_limit]

        sources = {c.source for c in (attractions + restaurants) if getattr(c, "source", None)}
        if "google" in sources and "geoapify" in sources:
            provider_used = "google+geoapify"
        elif "google" in sources:
            provider_used = "google"
        elif "geoapify" in sources:
            provider_used = "geoapify"
        else:
            provider_used = "none"

        fallback_used = "geoapify" in sources
        google_failure_reason = ""
        if fallback_used or not google_raw_attractions:
            google_failure_reason = self._resolve_google_unavailable_reason(
                had_google=bool(google_raw_attractions)
            )
            if fallback_used and not fallback_reason:
                fallback_reason = google_failure_reason

        latency_ms = round((time.monotonic() - t0) * 1000, 1)
        logger.info(
            "PRE_LLM_PLACES_RETRIEVAL destination=%r google_called=%s provider=%s "
            "attractions=%d restaurants=%d clusters=%d dups_removed=%d rejected=%d "
            "fallback=%s fallback_reason=%r latency_ms=%.1f",
            destination, google_called, provider_used,
            len(attractions), len(restaurants), len(clusters),
            coverage.duplicates_removed, coverage.attractions_rejected,
            fallback_used, fallback_reason, latency_ms,
        )
        return {
            "attractions": attractions,
            "restaurants": restaurants,
            "google_called": google_called,
            "google_success": bool(google_raw_attractions or any(c.source == "google" for c in restaurants)),
            "google_failure_reason": google_failure_reason,
            "google_candidates_found": len(google_raw_attractions),
            "geoapify_called": len(geoapify_raw_attractions) > 0 or fallback_used,
            "geoapify_candidates_found": len(geoapify_raw_attractions),
            "merged_candidates": raw_merged_count,
            "tourism_relevance_distribution": tourism_dist,
            "provider_used": provider_used,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
            "queries": queries,
            "errors": errors,
            "latency_ms": latency_ms,
            "bounds": {
                "center_lat": bounds.center_lat,
                "center_lon": bounds.center_lon,
                "radius_m": bounds.radius_m,
                "source": bounds.source,
            },
            "coverage": coverage.to_dict(),
            "clusters": clusters,
        }

    async def _fetch_attraction_candidates(
        self,
        *,
        destination: str,
        dest_lat: float,
        dest_lon: float,
        slot_intent: str,
        category: str,
        place_query: str = "",
    ) -> list[PlaceCandidate]:
        candidates: list[PlaceCandidate] = []
        effective_query = (place_query or "").strip() or _build_attraction_query(
            slot_intent, category, destination
        )
        if destination.lower() not in effective_query.lower():
            effective_query = f"{effective_query} {destination}"

        if self._google_enabled:
            try:
                text_fn = getattr(self._google, "search_attractions_by_text", None)
                if isinstance(self._google, GooglePlacesProvider) and callable(text_fn):
                    text_hits, nearby_hits = await asyncio.gather(
                        text_fn(
                            lat=dest_lat,
                            lon=dest_lon,
                            query=effective_query,
                            radius_m=ATTRACTION_RADIUS_M,
                            limit=15,
                        ),
                        self._google.search_attractions(
                            lat=dest_lat,
                            lon=dest_lon,
                            query=effective_query,
                            radius_m=ATTRACTION_RADIUS_M,
                            limit=25,
                        ),
                    )
                    raw = _deduplicate_candidates(list(text_hits or []) + list(nearby_hits or []))
                else:
                    raw = await self._google.search_attractions(
                        lat=dest_lat,
                        lon=dest_lon,
                        query=effective_query,
                        radius_m=ATTRACTION_RADIUS_M,
                        limit=25,
                    )
                # Retry with simplified destination query if specific slot query yielded nothing
                if not raw and self._google.is_available:
                    alt_query = f"tourist attractions {destination}"
                    if alt_query.lower() != effective_query.lower():
                        raw = await self._google.search_attractions(
                            lat=dest_lat,
                            lon=dest_lon,
                            query=alt_query,
                            radius_m=ATTRACTION_RADIUS_M,
                            limit=25,
                        )
                if raw:
                    candidates = [
                        c for c in raw
                        if not is_food_place(c.types, place_name=c.name)
                        and not is_noise_place(
                            c.name, c.types, source=c.source, rating=c.rating, user_ratings_total=c.user_ratings_total
                        )[0]
                    ]
                    candidates, _ = deduplicate_candidates_smart(candidates)
            except Exception as exc:
                logger.warning("Google attraction search failed for %r: %s", destination, exc)

        if len(candidates) < _MIN_GOOGLE_ATTRACTION_CANDIDATES and self._geoapify_fallback_enabled:
            try:
                concept = category or "attraction"
                geo_categories = GeoapifyProvider.categories_for_concept(concept)
                geo_results = await self._geoapify.search_places(
                    latitude=dest_lat,
                    longitude=dest_lon,
                    categories=geo_categories,
                    radius_meters=ATTRACTION_RADIUS_M,
                    limit=20,
                )
                if geo_results:
                    geo_candidates = [
                        PlaceCandidate(
                            place_id=r.get("place_id") or r.get("source_id") or "",
                            name=r.get("name") or "",
                            lat=r.get("lat", dest_lat),
                            lon=r.get("lon", dest_lon),
                            address=r.get("address"),
                            rating=None,
                            user_ratings_total=None,
                            types=[c.split(".")[-1] for c in r.get("categories", [])],
                            opening_hours=r.get("opening_hours"),
                            distance_m=float(r.get("distance_m", 0)),
                            source="geoapify",
                            website=r.get("website"),
                        )
                        for r in geo_results if r.get("name")
                    ]
                    merged_slot = candidates + [
                        c for c in geo_candidates
                        if not is_food_place(c.types, place_name=c.name)
                        and not is_noise_place(c.name, c.types, source=c.source)[0]
                    ]
                    candidates, _ = deduplicate_candidates_smart(merged_slot)
            except Exception as exc:
                logger.warning("Geoapify fallback failed for %r: %s", destination, exc)

        return candidates

    async def _fetch_meal_candidates(
        self,
        *,
        destination: str,
        dest_lat: float,
        dest_lon: float,
        food_query: str,
        meal_type: str | None = None,
        limit: int = 20,
    ) -> list[PlaceCandidate]:
        candidates: list[PlaceCandidate] = []
        effective_query = food_query or f"restaurant {destination}"
        if destination.lower() not in effective_query.lower():
            effective_query = f"{effective_query} {destination}"

        if self._google_enabled:
            try:
                if isinstance(self._google, GooglePlacesProvider):
                    queries_to_run = [(effective_query, meal_type)]
                    if limit > 20:
                        queries_to_run.append((f"popular local dining tiffins and family restaurants {destination}", None))
                    batches = await asyncio.gather(
                        *(
                            self._google.search_restaurants(
                                lat=dest_lat,
                                lon=dest_lon,
                                food_query=q,
                                meal_type=mt,
                                radius_m=MEAL_RADIUS_M,
                                limit=20,
                            )
                            for q, mt in queries_to_run
                        ),
                        return_exceptions=True,
                    )
                    raw: list[PlaceCandidate] = []
                    for b in batches:
                        if isinstance(b, list):
                            raw.extend(b)
                else:
                    raw = await self._google.search_restaurants(
                        lat=dest_lat,
                        lon=dest_lon,
                        food_query=effective_query,
                        radius_m=MEAL_RADIUS_M,
                        limit=min(limit, 25),
                    )
                if raw:
                    candidates, _ = deduplicate_candidates_smart(raw)
            except Exception as exc:
                logger.warning("Google restaurant search failed for %r: %s", destination, exc)

        if len(candidates) < _MIN_GOOGLE_RESTAURANT_CANDIDATES and self._geoapify_fallback_enabled:
            try:
                geo_categories = CATEGORY_MAP["meal"]
                geo_results = await self._geoapify.search_places(
                    latitude=dest_lat,
                    longitude=dest_lon,
                    categories=geo_categories,
                    radius_meters=MEAL_RADIUS_M,
                    limit=20,
                )
                if geo_results:
                    geo_candidates = [
                        PlaceCandidate(
                            place_id=r.get("place_id") or r.get("source_id") or "",
                            name=r.get("name") or "",
                            lat=r.get("lat", dest_lat),
                            lon=r.get("lon", dest_lon),
                            address=r.get("address"),
                            rating=None,
                            types=["restaurant"],
                            opening_hours=r.get("opening_hours"),
                            distance_m=float(r.get("distance_m", 0)),
                            source="geoapify",
                        )
                        for r in geo_results if r.get("name")
                    ]
                    candidates = candidates + geo_candidates
            except Exception as exc:
                logger.warning("Geoapify meal fallback failed for %r: %s", destination, exc)

        return candidates

    # ------------------------------------------------------------------
    # Attraction enrichment
    # ------------------------------------------------------------------

    async def _enrich_attraction(
        self,
        *,
        title: str,
        destination: str,
        dest_lat: float,
        dest_lon: float,
        slot_intent: str,
        place_query: str,
        category: str,
        used_place_ids: set[str] | None,
        user_preferences: list[str] | None,
    ) -> dict[str, Any] | None:
        """Find a real tourist attraction via shared fetch + strict verification pipeline."""
        _, candidates = await self.fetch_slot_candidates(
            title=title,
            destination=destination,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            slot_intent=slot_intent,
            place_query=place_query,
            category=category,
        )
        return self.select_best_from_candidates(
            candidates,
            is_meal=False,
            title=title,
            destination=destination,
            slot_intent=slot_intent,
            category=category,
            place_query=place_query,
            used_place_ids=used_place_ids,
            user_preferences=user_preferences,
            anchor_lat=dest_lat,
            anchor_lon=dest_lon,
        )

    # ------------------------------------------------------------------
    # Meal enrichment
    # ------------------------------------------------------------------

    async def _enrich_meal(
        self,
        *,
        destination: str,
        dest_lat: float,
        dest_lon: float,
        meal_type: str | None,
        food_query: str,
        used_place_ids: set[str] | None,
        user_preferences: list[str] | None,
    ) -> dict[str, Any] | None:
        """Find a real restaurant via shared fetch + strict verification pipeline."""
        _, candidates = await self.fetch_slot_candidates(
            title=food_query or f"{meal_type or 'dining'} in {destination}",
            destination=destination,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            category="meal",
            meal_type=meal_type,
            food_query=food_query,
        )
        return self.select_best_from_candidates(
            candidates,
            is_meal=True,
            title=food_query or (meal_type or "Meal"),
            destination=destination,
            slot_intent=food_query or (meal_type or "restaurant"),
            category="meal",
            place_query=food_query or "",
            meal_type=meal_type,
            food_query=food_query,
            used_place_ids=used_place_ids,
            user_preferences=user_preferences,
            anchor_lat=dest_lat,
            anchor_lon=dest_lon,
        )


# ---------------------------------------------------------------------------
# Module-level singleton + factory
# ---------------------------------------------------------------------------

_place_enrichment_service: PlaceEnrichmentService | None = None


def get_place_enrichment_service(
    navigation_service: NavigationService,
    geoapify_provider: GeoapifyProvider,
    google_places_provider: GooglePlacesProvider | None = None,
    tourist_ranker: TouristRanker | None = None,
    place_consistency_validator: PlaceConsistencyValidator | None = None,
) -> PlaceEnrichmentService:
    global _place_enrichment_service
    if _place_enrichment_service is None:
        _place_enrichment_service = PlaceEnrichmentService(
            navigation_service=navigation_service,
            geoapify_provider=geoapify_provider,
            google_places_provider=google_places_provider or get_google_places_provider(),
            tourist_ranker=tourist_ranker or get_tourist_ranker(),
            place_consistency_validator=place_consistency_validator or get_place_consistency_validator(),
        )
    return _place_enrichment_service
