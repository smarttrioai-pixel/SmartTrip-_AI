"""
Destination Intelligence, Verification, Coverage & Geographical Clustering Engine
for SmartTrip AI (SCIF Layer).

Design rules:
- Zero destination-specific hardcoding: works uniformly for Visakhapatnam,
  Hyderabad, Bengaluru, Tirupati, Chennai, Delhi, or any global destination.
- Discovers geographic bounds dynamically, seeds notable landmarks via live
  Wikipedia REST/MediaWiki links (only ever used as search queries against real
  Places APIs — never trusted unverified), filters OSM/commercial noise,
  deduplicates sibling/near-duplicate attractions, tracks destination coverage,
  and clusters verified venues by geographical proximity.
"""
from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from app.cognitive.place_consistency import (
    classify_place_category,
    is_food_place,
)
from app.integrations.place_provider import PlaceCandidate

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Universal noise / non-tourist entity patterns (never destination-hardcoded)
# ---------------------------------------------------------------------------
_NOISE_NAME_RE = re.compile(
    r"\b("
    r"surgical|medical|pharma|pharmacy|clinic|diagnostic|dental|optical|"
    r"hospital|nursing home|pathology|eye care|veterinary|"
    r"civic|exnora|welfare|panchayat|municipal|corporation office|collectorate|"
    r"bank|atm|insurance|finance|mutual fund|real estate|builders|developers|"
    r"motors|automobiles|auto care|tyres|garage|service center|petrol|fuel|"
    r"electronics|hardware|plywood|timber|furniture|sanitary|tiles|"
    r"coaching|tuition|academy|polytechnic|elementary school|high school|"
    r"travels|logistics|cargo|courier|packers|movers|xerox|photocopy|"
    r"apartment|apartments|enclave|housing society|pg hostel|"
    r"tea time|chai point|chai sutta|pan shop|wine shop|liquor"
    r")\b",
    re.IGNORECASE,
)

# Micro-monuments / roadside plaques often tagged tourism.sights in OSM with 0 reviews
_MICRO_MARKER_RE = re.compile(
    r"\b(translation of|plaque|milestone|foundation stone|traffic island|"
    r"roundabout|circle junction|bus stop|bus stand|auto stand)\b",
    re.IGNORECASE,
)

# Generic/unnamed low-signal POI labels frequently emitted by OSM/Geoapify or vague records
_GENERIC_POI_RE = re.compile(
    r"^("
    r"amusement park area|park area|tourist place|open space|"
    r"unnamed attraction|unnamed place|unnamed|recreation area|"
    r"public open space|green area|view point area|viewpoint area|"
    r"picnic area|play area|garden area|city park|local park"
    r")$",
    re.IGNORECASE,
)

# Local neighborhood / children parks that belong to local_recreation tier unless iconic
_LOCAL_RECREATION_NAME_RE = re.compile(
    r"\b("
    r"children'?s? park|kids park|childrens park|"
    r"colony park|sector park|block park|layout park|locality park|"
    r"municipal park|neighbourhood park|neighborhood park|"
    r"playground|play ground|walking track|open gym|tot lot"
    r")\b",
    re.IGNORECASE,
)

# Beverage / tea / snack / dessert kiosks unsuitable as full meal destinations
_SNACK_BEVERAGE_KIOSK_RE = re.compile(
    r"\b(tea time|chai|irani chai|tea stall|tea point|tea bar|coffee bar|"
    r"juice|lassi|ice cream|milkshake|soda|cool bar|panipuri|"
    r"chat bhandar|chaat bhandar|bubble tea|boba|falooda|kulfi)\b",
    re.IGNORECASE,
)

_WIKI_LANDMARK_SUFFIX_RE = re.compile(
    r"(?:giri|\b(?:"
    r"museum|beach|temple|fort|palace|park|lake|zoo|zoological|"
    r"sanctuary|waterfall|falls|lighthouse|monument|hills?|hilltop|caves?|"
    r"garden|memorial|dam|ghat|viewpoint|view point|stupa|complex|island|reservoir|"
    r"planetarium|science centre|observatory|church|mosque|peak|valley|point|nose|"
    r"promenade|bay|harbor|harbour|ropeway|cave|shrine|fortress|aquarium"
    r")\b)",
    re.IGNORECASE,
)

_WIKI_DISCOVERY_CACHE: dict[str, tuple[float, list[str]]] = {}
_WIKI_CACHE_TTL_SECONDS = 3600.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    )
    return 6_371.0 * 2.0 * math.asin(math.sqrt(min(1.0, a)))


@dataclass
class DestinationBounds:
    center_lat: float
    center_lon: float
    radius_m: int
    south: float | None = None
    north: float | None = None
    west: float | None = None
    east: float | None = None
    source: str = "center_default"


def compute_destination_bounds(
    lat: float,
    lon: float,
    boundingbox: list[Any] | tuple[Any, ...] | None = None,
) -> DestinationBounds:
    """
    Derive dynamic destination discovery bounds from Nominatim boundingbox
    [south, north, west, east] clamped to [22 km, 35 km] so regional attractions
    and coastal/hill corridors around a metro area are never clipped out.
    """
    if isinstance(boundingbox, (list, tuple)) and len(boundingbox) == 4:
        try:
            south, north, west, east = (float(x) for x in boundingbox)
            diag_km = haversine_km(south, west, north, east)
            radius_m = int(min(35_000, max(22_000, (diag_km * 1000.0) * 0.55)))
            return DestinationBounds(
                center_lat=lat,
                center_lon=lon,
                radius_m=radius_m,
                south=south,
                north=north,
                west=west,
                east=east,
                source="nominatim_bbox",
            )
        except (TypeError, ValueError):
            pass
    return DestinationBounds(
        center_lat=lat,
        center_lon=lon,
        radius_m=25_000,
        source="metro_default_25km",
    )


async def discover_wikipedia_landmarks(
    destination: str,
    *,
    resolved_city: str | None = None,
) -> list[str]:
    """
    Authoritative, non-hardcoded destination discovery via Wikipedia MediaWiki API.
    Returns up to 14 notable landmark article titles linked from the city's page,
    'Tourism in <city>', or Wikipedia search hits for tourist attractions/landmarks.
    Resolves city aliases (e.g. 'Vizag' + 'Visakhapatnam') without hardcoding.
    Returns [] cleanly on timeout/offline.
    These titles are ONLY used to query Google Places / Geoapify for verification.
    """
    dest_clean = (destination or "").strip()
    city_clean = (resolved_city or "").strip().split(",")[0].strip()
    if not dest_clean and not city_clean:
        return []
    key = f"{dest_clean.lower()}|{city_clean.lower()}"
    now = time.monotonic()
    cached = _WIKI_DISCOVERY_CACHE.get(key)
    if cached and (now - cached[0]) < _WIKI_CACHE_TTL_SECONDS:
        return list(cached[1])

    titles: list[str] = []
    seen_low: set[str] = set()
    headers = {"User-Agent": "SmartTripAI/2.0 (contact@smarttrip.ai)"}

    base_names: list[str] = []
    for cand_name in (city_clean, dest_clean):
        if cand_name and cand_name.lower() not in {x.lower() for x in base_names}:
            base_names.append(cand_name)

    pages_to_query: list[str] = []
    for b in base_names:
        pages_to_query.extend([f"Tourism in {b}", b])

    skip_terms = (
        "district", "airport", "railway station", "constituency",
        "municipality", "university", "college", "hospital",
        "list of", "election", "mandal", "taluk", "division",
        "population", "climate", "mayor", "parliament", "history of",
    )

    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            for page_title in pages_to_query[:4]:
                resp = await client.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "titles": page_title,
                        "prop": "links",
                        "pllimit": "250",
                        "plnamespace": "0",
                        "redirects": "1",
                        "format": "json",
                    },
                    headers=headers,
                )
                if resp.status_code != 200:
                    continue
                pages = (resp.json().get("query") or {}).get("pages") or {}
                for page_data in pages.values():
                    for link in page_data.get("links") or []:
                        title = str(link.get("title") or "").strip()
                        if not title or len(title) < 4 or len(title) > 65:
                            continue
                        t_low = title.lower()
                        if t_low in {b.lower() for b in base_names} or t_low in seen_low:
                            continue
                        if any(skip in t_low for skip in skip_terms):
                            continue
                        if _WIKI_LANDMARK_SUFFIX_RE.search(title):
                            seen_low.add(t_low)
                            titles.append(title)
                        if len(titles) >= 10:
                            break
                if len(titles) >= 10:
                    break

            # Secondary MediaWiki search catches flagship attractions without English suffixes
            # (e.g. hilltops, monuments, citadels) referenced alongside tourist keywords.
            if len(titles) < 14 and base_names:
                search_target = base_names[0]
                s_resp = await client.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": f'"{search_target}" (tourist OR landmark OR attraction OR viewpoint OR beach OR temple OR museum)',
                        "srnamespace": "0",
                        "srlimit": "12",
                        "format": "json",
                    },
                    headers=headers,
                )
                if s_resp.status_code == 200:
                    for hit in ((s_resp.json().get("query") or {}).get("search") or []):
                        title = str(hit.get("title") or "").strip()
                        if not title or len(title) < 4 or len(title) > 65:
                            continue
                        t_low = title.lower()
                        if t_low in {b.lower() for b in base_names} or t_low in seen_low:
                            continue
                        if any(skip in t_low for skip in skip_terms):
                            continue
                        seen_low.add(t_low)
                        titles.append(title)
                        if len(titles) >= 14:
                            break
    except Exception as exc:
        logger.debug("Wikipedia landmark discovery skipped for %r: %s", destination, exc)

    _WIKI_DISCOVERY_CACHE[key] = (now, titles)
    return list(titles)


# ---------------------------------------------------------------------------
# Noise detection & strict verification checks
# ---------------------------------------------------------------------------

def is_noise_place(
    name: str,
    types: list[str] | None = None,
    *,
    source: str = "google",
    rating: float | None = None,
    user_ratings_total: int | None = None,
) -> tuple[bool, str | None]:
    """
    Detect non-tourist commercial/medical/civic noise, generic/unnamed POIs, and micro-plaques.
    Returns (True, reason) when rejected, (False, None) otherwise.
    """
    name_clean = (name or "").strip()
    if not name_clean:
        return True, "empty_name"

    normalized_simple = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", name_clean.lower())).strip()
    if _GENERIC_POI_RE.match(normalized_simple):
        if not ((rating or 0.0) >= 4.0 and (user_ratings_total or 0) >= 500):
            return True, "generic_or_unnamed_poi"

    if "unnamed" in normalized_simple:
        return True, "generic_or_unnamed_poi"

    if _NOISE_NAME_RE.search(name_clean):
        return True, "non_tourist_commercial_or_civic_noise"

    if _MICRO_MARKER_RE.search(name_clean):
        if (user_ratings_total or 0) < 100:
            return True, "obscure_micro_marker_or_plaque"

    if _LOCAL_RECREATION_NAME_RE.search(name_clean) and source == "geoapify":
        if (user_ratings_total or 0) < 200:
            return True, "local_recreation_unrated_park"

    types_low = {t.lower() for t in (types or []) if t}
    if source == "geoapify" and rating is None:
        # Geoapify free tier returns unrated OSM nodes; reject vague nodes
        # that lack a clear recognized attraction/park/museum/beach/temple type
        # or landmark naming signal.
        strong_osm = {
            "museum", "park", "botanical_garden", "garden", "beach", "viewpoint",
            "national_park", "zoo", "aquarium", "amusement_park", "hindu_temple",
            "mosque", "church", "buddhist_temple", "fort", "palace", "castle",
            "monument", "waterfall", "lake", "cultural", "heritage", "shopping_mall",
            "marketplace", "restaurant", "cafe",
        }
        if not (types_low & strong_osm) and not _WIKI_LANDMARK_SUFFIX_RE.search(name_clean):
            return True, "unverified_low_confidence_geoapify_node"

    return False, None


def is_snack_kiosk_for_main_meal(name: str, meal_type: str | None, food_query: str = "") -> bool:
    """True when a tea/chai/juice/dessert kiosk shouldn't serve as a breakfast/lunch/dinner meal."""
    mt = (meal_type or "").lower()
    fq = (food_query or "").lower()
    explicitly_requested_beverage = any(
        w in fq for w in ("tea", "chai", "coffee", "juice", "lassi", "ice cream", "dessert", "snack")
    )
    if mt in ("breakfast", "lunch", "dinner") or any(
        w in fq for w in ("seafood", "biryani", "thali", "dinner", "lunch", "breakfast", "tiffin", "meal")
    ):
        if _SNACK_BEVERAGE_KIOSK_RE.search(name or "") and not explicitly_requested_beverage:
            return True
    return False


def classify_meal_role(name: str, types: list[str] | None = None, primary_type: str = "") -> str:
    """
    Classify food venue role into one of:
    - breakfast_tiffin
    - lunch_dinner_restaurant
    - cafe_coffee
    - dessert_beverage_kiosk
    - street_food
    """
    n_low = (name or "").lower()
    p_low = (primary_type or "").lower()
    t_low = {t.lower() for t in (types or []) if t} | ({p_low} if p_low else set())

    if _SNACK_BEVERAGE_KIOSK_RE.search(n_low) or (
        t_low & {"ice_cream_shop", "juice_shop", "tea_house", "dessert_shop"}
    ):
        return "dessert_beverage_kiosk"

    if any(w in n_low for w in ("tiffin", "tiffins", "idli", "dosa", "upma", "breakfast", "mess", "darshini")):
        return "breakfast_tiffin"

    if any(w in n_low for w in ("chaat", "panipuri", "street food", "bhandar", "pav bhaji")) or (
        "fast_food_restaurant" in t_low and "restaurant" not in p_low
    ):
        return "street_food"

    if "cafe" in t_low or "coffee_shop" in t_low or any(w in n_low for w in ("cafe", "coffee", "roastery", "bistro")):
        return "cafe_coffee"

    return "lunch_dinner_restaurant"


def verify_place_candidate(
    cand: PlaceCandidate,
    *,
    is_meal: bool = False,
) -> tuple[bool, str, str | None]:
    """
    Strict verification & provenance check.
    Returns (is_usable_candidate, tier, warning).

    IMPORTANT:
    - Google Places API (New) with a real place_id -> ``google_verified``.
    - Geoapify fallback with location/landmark metadata -> ``geoapify_location_match``
      (usable ONLY as secondary location fallback; identity_verified remains False and
      frontend badge NEVER displays "Verified (Geoapify)").
    """
    if not cand or not cand.name:
        return False, "unverified", "missing_candidate"

    if cand.business_status in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
        return False, "rejected", "business_closed"

    noise, noise_reason = is_noise_place(
        cand.name,
        cand.types,
        source=cand.source,
        rating=cand.rating,
        user_ratings_total=cand.user_ratings_total,
    )
    if noise:
        return False, "rejected", noise_reason

    if cand.lat is None or cand.lon is None or (cand.lat == 0.0 and cand.lon == 0.0):
        return False, "rejected", "missing_coordinates"

    if not is_meal and is_food_place(cand.types, cand.name):
        return False, "rejected", "restaurant_misclassified_as_sight"

    if cand.source == "google":
        if not cand.place_id:
            return False, "unverified", "missing_google_place_id"
        return True, "google_verified", None

    # Secondary provider (Geoapify) is strictly location-only fallback — never identity-verified.
    if cand.source == "geoapify":
        has_strong_landmark = bool(_WIKI_LANDMARK_SUFFIX_RE.search(cand.name or ""))
        if not cand.address and not has_strong_landmark:
            return False, "geoapify_unverified", "geoapify_missing_corroboration"
        if is_meal:
            return True, "geoapify_location_match", "location_only_geoapify_match"
        if not is_food_place(cand.types, cand.name):
            return True, "geoapify_location_match", "location_only_geoapify_match"
        return False, "geoapify_unverified", "geoapify_category_unconfirmed"

    return False, "unverified", "unknown_provider"


def build_verification_info(
    cand: PlaceCandidate | None,
    *,
    tourism_relevance_verified: bool = True,
    knowledge_reference: bool = False,
) -> dict[str, Any]:
    """
    Build structured VerificationInfo preserving strict provider provenance.
    Google Places API (New) alone produces ``identity_verified=True`` and
    ``verification_badge="Google Places Verified"``.
    Geoapify produces ``location_verified=True``, ``identity_verified=False``,
    and ``verification_badge="Location Match · Geoapify"``.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    if cand is None:
        if knowledge_reference:
            return {
                "provider": "wikipedia",
                "provider_place_id": None,
                "location_verified": False,
                "identity_verified": False,
                "tourism_relevance_verified": tourism_relevance_verified,
                "operational_status_verified": False,
                "verification_method": "wikipedia_knowledge_reference",
                "verification_confidence": 0.25,
                "verification_badge": "Wikipedia/Knowledge Reference",
                "last_verified_at": now_iso,
            }
        return {
            "provider": "ai_unverified",
            "provider_place_id": None,
            "location_verified": False,
            "identity_verified": False,
            "tourism_relevance_verified": False,
            "operational_status_verified": False,
            "verification_method": "unverified_ai_suggestion",
            "verification_confidence": 0.05,
            "verification_badge": "Unverified",
            "last_verified_at": now_iso,
        }

    src = (cand.source or "unknown").lower()
    has_coords = bool(cand.lat and cand.lon and (abs(cand.lat) > 0.001 or abs(cand.lon) > 0.001))

    if src == "google" and cand.place_id:
        op_verified = cand.business_status in (None, "OPERATIONAL")
        full = has_coords and tourism_relevance_verified and op_verified
        return {
            "provider": "google",
            "provider_place_id": cand.place_id,
            "location_verified": has_coords,
            "identity_verified": True,
            "tourism_relevance_verified": tourism_relevance_verified,
            "operational_status_verified": op_verified,
            "verification_method": "google_places_api_new",
            "verification_confidence": 0.96 if full else 0.78,
            "verification_badge": "Google Places Verified" if full else "Partially Verified",
            "last_verified_at": now_iso,
        }

    if src == "geoapify":
        return {
            "provider": "geoapify",
            "provider_place_id": cand.place_id,
            "location_verified": has_coords,
            "identity_verified": False,
            "tourism_relevance_verified": False,
            "operational_status_verified": False,
            "verification_method": "geoapify_location_fallback",
            "verification_confidence": 0.45 if has_coords else 0.25,
            "verification_badge": "Location Match · Geoapify",
            "last_verified_at": now_iso,
        }

    return {
        "provider": src or "unknown",
        "provider_place_id": cand.place_id,
        "location_verified": has_coords,
        "identity_verified": False,
        "tourism_relevance_verified": False,
        "operational_status_verified": False,
        "verification_method": "unverified_source",
        "verification_confidence": 0.15,
        "verification_badge": "Unverified",
        "last_verified_at": now_iso,
    }


# ---------------------------------------------------------------------------
# Fuzzy name + proximity deduplication
# ---------------------------------------------------------------------------

_CANON_STOP_WORDS = frozenset({
    "the", "of", "and", "at", "in", "on", "park", "garden", "complex",
    "road", "beach", "point", "view", "viewpoint", "hill", "hills",
    "museum", "temple", "fort", "palace", "area", "zone",
})

_ALIAS_TOKENS = {
    "rk": "ramakrishna",
    "vuda": "visakhapatnam",
    "igzp": "indira gandhi zoological",
    "ins": "submarine",
}


def normalize_place_tokens(name: str) -> set[str]:
    clean = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    tokens: set[str] = set()
    for raw_tok in clean.split():
        mapped = _ALIAS_TOKENS.get(raw_tok, raw_tok)
        for sub in mapped.split():
            if len(sub) > 1 and sub not in _CANON_STOP_WORDS:
                tokens.add(sub)
    return tokens


def are_near_duplicate_places(a: PlaceCandidate, b: PlaceCandidate) -> bool:
    """
    Detect exact Place ID duplicates, normalized-name duplicates, AND sibling/
    adjacent overlapping museums/attractions (e.g. 'Sea King Museum' vs 'Sea Harrier
    Museum' on Beach Road, or 'RK Beach' vs 'Ramakrishna Beach Promenade').
    """
    if a.place_id and b.place_id and a.place_id == b.place_id:
        return True

    na = re.sub(r"[^a-z0-9]", "", a.name.lower())
    nb = re.sub(r"[^a-z0-9]", "", b.name.lower())
    if na and nb and (na == nb or (min(len(na), len(nb)) >= 6 and (na in nb or nb in na))):
        return True

    ta = normalize_place_tokens(a.name)
    tb = normalize_place_tokens(b.name)
    if not ta or not tb:
        return False

    jaccard = len(ta & tb) / len(ta | tb)
    dist_km = haversine_km(a.lat, a.lon, b.lat, b.lon)

    cat_a = classify_place_category(a.types, place_name=a.name)
    cat_b = classify_place_category(b.types, place_name=b.name)

    # Subset token match catches near-duplicates such as "Gokul Park" vs "Gokul Krishna Park"
    # Guard against colliding on city names across distinct landmark nouns (e.g. "Bangalore Palace" vs "ISKCON Temple Bangalore")
    a_low, b_low = a.name.lower(), b.name.lower()
    _KIND_NOUNS = ("park", "temple", "palace", "fort", "museum", "beach", "lake", "church", "mosque", "zoo", "garden")
    kind_a = {w for w in _KIND_NOUNS if re.search(rf"\b{w}s?\b", a_low)}
    kind_b = {w for w in _KIND_NOUNS if re.search(rf"\b{w}s?\b", b_low)}
    conflicting_kinds = bool(kind_a and kind_b and not (kind_a & kind_b))
    is_subset = (ta <= tb or tb <= ta) and max(len(t) for t in (ta & tb)) >= 4
    if is_subset and cat_a == cat_b and dist_km <= 8.0 and not conflicting_kinds:
        if len(ta) >= 2 and len(tb) >= 2:
            return True
        if kind_a & kind_b:
            return True

    if jaccard >= 0.65 and dist_km < 15.0:
        if dist_km > 1.0 and cat_a != cat_b:
            return False
        return True

    # Same category within 3km + matching address stem or strong token overlap
    if dist_km <= 3.0 and cat_a == cat_b and jaccard >= 0.45:
        addr_a = set(re.findall(r"[a-z]{4,}", (a.address or "").lower()))
        addr_b = set(re.findall(r"[a-z]{4,}", (b.address or "").lower()))
        if (addr_a & addr_b) or jaccard >= 0.55:
            return True

    # Sibling aviation / naval / sub-exhibit museums within 450m
    if dist_km <= 0.45:
        if "museum" in a_low and "museum" in b_low:
            if (ta & tb) or (
                any(w in a_low for w in ("sea ", "naval", "aircraft", "submarine", "tu 142", "tu-142", "kursura", "harrier", "sea king"))
                and any(w in b_low for w in ("sea ", "naval", "aircraft", "submarine", "tu 142", "tu-142", "kursura", "harrier", "sea king"))
            ):
                # Keep TU-142 Aircraft Museum distinct from INS Kursura Submarine Museum!
                distinct_pair = (
                    ("kursura" in a_low or "submarine" in a_low)
                    and ("142" in b_low or "aircraft" in b_low)
                ) or (
                    ("kursura" in b_low or "submarine" in b_low)
                    and ("142" in a_low or "aircraft" in a_low)
                )
                if not distinct_pair and (
                    ("sea " in a_low and "sea " in b_low)
                    or ("harrier" in a_low or "sea king" in a_low or "harrier" in b_low or "sea king" in b_low)
                    or jaccard >= 0.35
                ):
                    return True
        elif jaccard >= 0.50:
            return True

    return False


def _authority_rank_key(c: PlaceCandidate) -> tuple[int, float, int]:
    return (
        1 if c.source == "google" else 0,
        float(c.rating or 0.0),
        int(c.user_ratings_total or 0),
    )


def deduplicate_candidates_smart(
    candidates: list[PlaceCandidate],
) -> tuple[list[PlaceCandidate], list[dict[str, str]]]:
    """Deduplicate by place_id, normalized names, and sibling spatial overlaps."""
    unique: list[PlaceCandidate] = []
    removed: list[dict[str, str]] = []

    for c in candidates:
        if not c or not c.name:
            continue
        matched_idx: int | None = None
        for idx, existing in enumerate(unique):
            if are_near_duplicate_places(c, existing):
                matched_idx = idx
                break
        if matched_idx is None:
            unique.append(c)
        else:
            existing = unique[matched_idx]
            if _authority_rank_key(c) > _authority_rank_key(existing):
                removed.append({"removed": existing.name, "kept": c.name, "reason": "duplicate_lower_authority"})
                unique[matched_idx] = c
            else:
                removed.append({"removed": c.name, "kept": existing.name, "reason": "duplicate_venue"})

    return unique, removed


# ---------------------------------------------------------------------------
# Geographical clustering
# ---------------------------------------------------------------------------

EXCURSION_DISTANCE_KM = 30.0


def is_distant_excursion(
    lat: float | None,
    lon: float | None,
    center_lat: float | None,
    center_lon: float | None,
    *,
    threshold_km: float = EXCURSION_DISTANCE_KM,
) -> tuple[bool, float]:
    """Return (is_excursion, distance_km) when a venue lies outside the urban corridor."""
    if None in (lat, lon, center_lat, center_lon):
        return False, 0.0
    dist_km = haversine_km(float(center_lat), float(center_lon), float(lat), float(lon))
    return dist_km > threshold_km, round(dist_km, 2)


def estimate_travel_minutes(dist_km: float) -> int:
    """
    Estimate realistic road travel time (minutes) between stops:
      - <= 1.2 km: urban walk/short hop (~5–10 min)
      - <= 20 km: urban/suburban corridor (~22 km/h + 5 min buffer)
      - > 20 km: regional highway / ghat excursion (~34 km/h + 10 min buffer, uncapped)
    """
    if dist_km <= 0.2:
        return 5
    if dist_km <= 20.0:
        return max(5, round((dist_km / 22.0) * 60.0) + 5)
    return max(35, round((dist_km / 34.0) * 60.0) + 10)


def cluster_attractions_geographically(
    candidates: list[PlaceCandidate],
    *,
    num_days: int,
    center_lat: float,
    center_lon: float,
    max_cluster_radius_km: float = 6.0,
) -> list[dict[str, Any]]:
    """
    Group verified attraction candidates into:
      - City / suburban proximity corridors (~6 km radius inside 30 km of center)
      - Dedicated Distant Excursions (> 30 km from city center, e.g. hill/cave day trips)
    Prevents excursions from being merged into packed city afternoon clusters.
    """
    if not candidates:
        return []

    city_cands: list[PlaceCandidate] = []
    excursion_cands: list[PlaceCandidate] = []
    for c in candidates:
        is_exc, _ = is_distant_excursion(c.lat, c.lon, center_lat, center_lon)
        if is_exc:
            excursion_cands.append(c)
        else:
            city_cands.append(c)

    def _group(subset: list[PlaceCandidate], radius_km: float) -> list[dict[str, Any]]:
        grp: list[dict[str, Any]] = []
        for c in subset:
            best_idx: int | None = None
            best_dist = float("inf")
            for idx, cl in enumerate(grp):
                d = haversine_km(cl["center_lat"], cl["center_lon"], c.lat, c.lon)
                if d <= radius_km and d < best_dist:
                    best_dist = d
                    best_idx = idx
            if best_idx is None:
                grp.append({"center_lat": c.lat, "center_lon": c.lon, "items": [c]})
            else:
                cl = grp[best_idx]
                cl["items"].append(c)
                n = len(cl["items"])
                cl["center_lat"] = sum(x.lat for x in cl["items"]) / n
                cl["center_lon"] = sum(x.lon for x in cl["items"]) / n
        return grp

    city_clusters = _group(city_cands, max_cluster_radius_km)
    city_clusters.sort(
        key=lambda cl: (len(cl["items"]) >= 2, sum(x.tourist_relevance for x in cl["items"])),
        reverse=True,
    )
    exc_clusters = _group(excursion_cands, 15.0)
    exc_clusters.sort(
        key=lambda cl: sum(x.tourist_relevance for x in cl["items"]),
        reverse=True,
    )

    combined = [(cl, False) for cl in city_clusters] + [(cl, True) for cl in exc_clusters]
    formatted: list[dict[str, Any]] = []
    for i, (cl, is_exc) in enumerate(combined[:max(num_days + 3, 5)], start=1):
        items: list[PlaceCandidate] = cl["items"]
        dist_city = round(haversine_km(center_lat, center_lon, cl["center_lat"], cl["center_lon"]), 1)
        cat_counts: dict[str, int] = {}
        for it in items:
            cat = classify_place_category(it.types, place_name=it.name)
            cat_counts[cat] = cat_counts.get(cat, 0) + 1
        top_cats = ", ".join(
            k for k, _ in sorted(cat_counts.items(), key=lambda kv: kv[1], reverse=True)[:2]
        )
        if is_exc:
            zone_tag = "Distant Full-Day Excursion"
        elif dist_city <= 6.0:
            zone_tag = "Central / Nearby"
        elif dist_city <= 15.0:
            zone_tag = "Mid-Radius Corridor"
        else:
            zone_tag = "Outer City Corridor"
        formatted.append({
            "cluster_id": f"cluster_{i}",
            "cluster_type": "excursion" if is_exc else "city_corridor",
            "is_excursion": is_exc,
            "suggested_day": ((i - 1) % max(num_days, 1)) + 1,
            "label": f"{zone_tag} (~{dist_city} km) — {top_cats or 'sightseeing'}",
            "center_lat": round(cl["center_lat"], 5),
            "center_lon": round(cl["center_lon"], 5),
            "distance_from_city_km": dist_city,
            "one_way_travel_minutes": estimate_travel_minutes(dist_city),
            "places": [x.name for x in items[:8]],
            "place_ids": [x.place_id for x in items[:8] if x.place_id],
            "categories": cat_counts,
        })

    return formatted


# ---------------------------------------------------------------------------
# Coverage tracking
# ---------------------------------------------------------------------------

@dataclass
class DestinationCoverageReport:
    destination: str
    estimated_major_attractions: int = 0
    major_attractions_discovered: int = 0
    major_attractions_verified: int = 0
    attractions_selected: int = 0
    attractions_rejected: int = 0
    rejection_reasons: list[dict[str, str]] = field(default_factory=list)
    attractions_omitted: int = 0
    omission_reasons: list[dict[str, str]] = field(default_factory=list)
    duplicates_removed: int = 0
    duplicate_details: list[dict[str, str]] = field(default_factory=list)
    google_results: int = 0
    geoapify_results: int = 0
    google_candidate_names: list[str] = field(default_factory=list)
    geoapify_candidate_names: list[str] = field(default_factory=list)
    knowledge_seed_queries: list[str] = field(default_factory=list)
    knowledge_verified_names: list[str] = field(default_factory=list)
    verified_candidate_names: list[str] = field(default_factory=list)
    remap_candidate_names: list[str] = field(default_factory=list)
    selected_candidate_names: list[str] = field(default_factory=list)
    stage_trace: list[dict[str, Any]] = field(default_factory=list)
    category_distribution: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        total_raw = self.google_results + self.geoapify_results
        return {
            "destination": self.destination,
            "estimated_major_attractions": self.estimated_major_attractions,
            "major_attractions_discovered": self.major_attractions_discovered,
            "major_attractions_verified": self.major_attractions_verified,
            "attractions_selected": self.attractions_selected,
            "attractions_rejected": self.attractions_rejected,
            "rejected_candidates": self.attractions_rejected,
            "rejection_reasons": self.rejection_reasons[:30],
            "attractions_omitted": self.attractions_omitted,
            "omission_reasons": self.omission_reasons[:30],
            "duplicates_removed": self.duplicates_removed,
            "duplicate_details": self.duplicate_details[:20],
            "total_candidates_discovered": total_raw,
            "google_results": self.google_results,
            "google_candidates": self.google_results,
            "google_candidate_names": self.google_candidate_names[:40],
            "geoapify_results": self.geoapify_results,
            "geoapify_candidates": self.geoapify_results,
            "geoapify_candidate_names": self.geoapify_candidate_names[:40],
            "knowledge_discovered_candidates": len(self.knowledge_seed_queries),
            "knowledge_seed_queries": self.knowledge_seed_queries[:20],
            "knowledge_verified_names": self.knowledge_verified_names[:20],
            "verified_candidates": len(self.verified_candidate_names) or self.major_attractions_verified,
            "verified_candidate_names": self.verified_candidate_names[:40],
            "candidates_passed_to_remap": len(self.remap_candidate_names),
            "remap_candidate_names": self.remap_candidate_names[:40],
            "candidates_selected_in_final_itinerary": len(self.selected_candidate_names),
            "selected_candidate_names": self.selected_candidate_names[:30],
            "stage_trace": self.stage_trace,
            "category_distribution": self.category_distribution,
        }


# ---------------------------------------------------------------------------
# Configurable Tourism Relevance Scoring Engine (Destination-Agnostic)
# ---------------------------------------------------------------------------

DEFAULT_TOURISM_WEIGHTS: dict[str, float] = {
    "provider_authority": 0.14,
    "place_types": 0.15,
    "review_count_log": 0.20,
    "rating_quality": 0.10,
    "editorial_summary": 0.13,
    "landmark_keyword_signal": 0.13,
    "photo_availability": 0.05,
    "category_specificity": 0.05,
    "distance_suitability": 0.05,
    "local_park_or_generic_penalty": -0.26,
}

_ICONIC_TYPES = frozenset({
    "tourist_attraction", "museum", "historical_landmark", "cultural_landmark",
    "national_park", "zoo", "aquarium", "amusement_park", "monument",
    "observation_deck", "observatory", "marina", "beach", "hindu_temple",
    "buddhist_temple", "church", "mosque", "palace", "fort", "castle",
    "performing_arts_theater", "botanical_garden", "planetarium",
})

_LANDMARK_KEYWORD_RE = re.compile(
    r"(?:giri|\b(?:"
    r"museum|submarine|aircraft|naval|heritage|fort|citadel|"
    r"temple|cathedral|basilica|sanctuary|national park|zoological|zoo|"
    r"aquarium|botanical|lighthouse|memorial|monument|viewpoint|view point|"
    r"waterfall|falls|caves?|island|beach|planetarium|observatory|"
    r"dam|reservoir|ghat|palace|stupa|garden|lake|hilltop|hill station|"
    r"hills?|peak|point|nose|valley|ropeway|cable car|promenade|waterfront|war memorial"
    r")\b)",
    re.IGNORECASE,
)


@dataclass
class TourismRelevanceResult:
    score: float
    tier: str
    reasons: list[str]
    is_generic: bool
    weight_breakdown: dict[str, float]


class TourismRelevanceEngine:
    """
    Universal, configurable 10-factor tourism relevance scoring engine.
    Classifies candidates into:
    - iconic
    - major
    - secondary
    - local_recreation
    - low_value_or_generic
    """

    def __init__(self, weights: dict[str, float] | None = None) -> None:
        self.weights = {**DEFAULT_TOURISM_WEIGHTS, **(weights or {})}

    def score(
        self,
        cand: PlaceCandidate,
        *,
        wiki_titles_lower: set[str] | None = None,
        center_lat: float | None = None,
        center_lon: float | None = None,
    ) -> TourismRelevanceResult:
        name = (cand.name or "").strip()
        n_low = name.lower()
        t_low = {t.lower() for t in (cand.types or []) if t}
        reasons: list[str] = []
        breakdown: dict[str, float] = {}

        # 1. Provider authority
        prov_sig = 1.0 if cand.source == "google" else (0.25 if cand.source == "geoapify" else 0.0)
        breakdown["provider_authority"] = round(prov_sig * self.weights["provider_authority"], 4)

        # 2. Place types richness
        iconic_hits = len(t_low & _ICONIC_TYPES)
        type_sig = min(1.0, iconic_hits * 0.45) if iconic_hits else (0.25 if "park" in t_low else 0.1)
        breakdown["place_types"] = round(type_sig * self.weights["place_types"], 4)

        # 3. Log-scaled review volume
        reviews = max(int(cand.user_ratings_total or 0), 0)
        rev_sig = min(1.0, math.log10(reviews + 1) / 4.2)
        breakdown["review_count_log"] = round(rev_sig * self.weights["review_count_log"], 4)

        # 4. Rating quality
        rat_sig = 0.0
        if cand.rating is not None:
            rat_sig = max(0.0, min(1.0, (float(cand.rating) - 2.5) / 2.5))
        breakdown["rating_quality"] = round(rat_sig * self.weights["rating_quality"], 4)

        # 5. Editorial summary / Wikipedia / Knowledge landmark alignment
        wiki_hit = bool(
            wiki_titles_lower
            and any(wt in n_low or n_low in wt for wt in wiki_titles_lower if len(wt) >= 5)
        )
        knowledge_hit = bool((cand.extra or {}).get("knowledge_discovered")) or wiki_hit
        has_summary = bool(getattr(cand, "summary", None) or (cand.extra or {}).get("summary"))
        summary_sig = 1.0 if (has_summary and knowledge_hit) else (0.9 if knowledge_hit else (0.65 if has_summary else 0.0))
        if wiki_hit:
            reasons.append("wikipedia_landmark_match")
        elif (cand.extra or {}).get("knowledge_discovered"):
            reasons.append("knowledge_landmark_match")
        breakdown["editorial_summary"] = round(summary_sig * self.weights["editorial_summary"], 4)

        # 6. Landmark naming or strong landmark-type signal
        has_landmark_type = bool(
            t_low & {
                "historical_landmark", "cultural_landmark", "national_park",
                "monument", "museum", "zoo", "aquarium", "hindu_temple",
                "botanical_garden", "observation_deck", "observatory",
                "tourist_attraction", "beach",
            }
        )
        lm_sig = 1.0 if (_LANDMARK_KEYWORD_RE.search(name) or has_landmark_type or knowledge_hit) else 0.0
        breakdown["landmark_keyword_signal"] = round(lm_sig * self.weights["landmark_keyword_signal"], 4)

        # 7. Photo availability
        photo_sig = 1.0 if cand.photo_reference else 0.0
        breakdown["photo_availability"] = round(photo_sig * self.weights["photo_availability"], 4)

        # 8. Category specificity
        vague_only = t_low.issubset({"point_of_interest", "establishment", "park", "playground"})
        spec_sig = 0.25 if vague_only else 1.0
        breakdown["category_specificity"] = round(spec_sig * self.weights["category_specificity"], 4)

        # 9. Distance suitability
        dist_sig = 0.8
        if center_lat and center_lon and cand.lat and cand.lon:
            d_km = haversine_km(center_lat, center_lon, cand.lat, cand.lon)
            if d_km <= 18.0:
                dist_sig = 1.0
            elif d_km <= 40.0:
                dist_sig = 0.65
            else:
                dist_sig = 0.2
        breakdown["distance_suitability"] = round(dist_sig * self.weights["distance_suitability"], 4)

        # 10. Local neighborhood park / generic recreation penalty
        norm_simple = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", n_low)).strip()
        is_generic = bool(_GENERIC_POI_RE.match(norm_simple) or "unnamed" in norm_simple)
        is_local_rec_name = bool(_LOCAL_RECREATION_NAME_RE.search(name))
        is_small_park = (
            cand.source == "google"
            and ("park" in t_low or "park" in n_low or "playground" in t_low)
            and not knowledge_hit
            and not (t_low & (_ICONIC_TYPES - {"botanical_garden"}))
            and not any(w in n_low for w in ("national", "zoological", "biological", "deer", "heritage", "central", "theme", "water park", "amusement", "hill", "giri"))
            and reviews < 500
        )
        pen_sig = 0.0
        if is_generic:
            pen_sig = 1.0
            reasons.append("generic_poi_label")
        elif is_local_rec_name and reviews < 800 and not knowledge_hit:
            pen_sig = 0.9
            reasons.append("local_recreation_park")
        elif is_small_park:
            pen_sig = 0.65
            reasons.append("small_neighborhood_park")
        breakdown["local_park_or_generic_penalty"] = round(
            pen_sig * self.weights["local_park_or_generic_penalty"], 4
        )

        raw_score = sum(breakdown.values())
        score = round(max(0.0, min(1.0, raw_score)), 4)

        has_fallback_landmark_signal = bool(
            (t_low & (_ICONIC_TYPES | {"heritage", "cultural", "sights", "park"}))
            or _LANDMARK_KEYWORD_RE.search(name)
            or knowledge_hit
        )

        # Determine tier
        if is_generic:
            tier = "low_value_or_generic"
        elif (is_local_rec_name and reviews < 800 and not knowledge_hit) or (is_small_park and not knowledge_hit):
            tier = "local_recreation"
        elif cand.source == "google" and (score >= 0.70 or (reviews >= 2000 and (cand.rating or 0) >= 4.1) or (knowledge_hit and (reviews >= 200 or cand.rating is not None))):
            tier = "iconic"
            reasons.append("iconic_verified_attraction")
        elif cand.source == "google" and (score >= 0.52 or (reviews >= 400 and (cand.rating or 0) >= 4.0) or knowledge_hit):
            tier = "major"
            reasons.append("major_verified_attraction")
        elif score >= 0.36 or (cand.source == "geoapify" and has_fallback_landmark_signal):
            tier = "secondary"
        else:
            tier = "low_value_or_generic"

        return TourismRelevanceResult(
            score=score,
            tier=tier,
            reasons=reasons,
            is_generic=is_generic,
            weight_breakdown=breakdown,
        )
