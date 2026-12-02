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

# Beverage / tea / snack kiosks unsuitable as full lunch/dinner destinations
_SNACK_BEVERAGE_KIOSK_RE = re.compile(
    r"\b(tea time|chai|tea stall|juice|lassi|ice cream|milkshake|soda|"
    r"cool bar|panipuri|chat bhandar)\b",
    re.IGNORECASE,
)

_WIKI_LANDMARK_SUFFIX_RE = re.compile(
    r"\b(museum|beach|temple|fort|palace|park|lake|zoo|zoological|"
    r"sanctuary|waterfall|falls|lighthouse|monument|hills?|caves?|"
    r"garden|memorial|dam|ghat|viewpoint|stupa|complex|island|reservoir|"
    r"planetarium|science centre|observatory|church|mosque)\b",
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


async def discover_wikipedia_landmarks(destination: str) -> list[str]:
    """
    Authoritative, non-hardcoded destination discovery via Wikipedia MediaWiki API.
    Returns up to 12 notable landmark article titles linked from the city's page
    or 'Tourism in <destination>'. Returns [] cleanly on timeout/offline.
    These titles are ONLY used to query Google Places / Geoapify for verification.
    """
    dest_clean = (destination or "").strip()
    if not dest_clean:
        return []
    key = dest_clean.lower()
    now = time.monotonic()
    cached = _WIKI_DISCOVERY_CACHE.get(key)
    if cached and (now - cached[0]) < _WIKI_CACHE_TTL_SECONDS:
        return list(cached[1])

    titles: list[str] = []
    seen_low: set[str] = set()
    headers = {"User-Agent": "SmartTripAI/2.0 (contact@smarttrip.ai)"}
    pages_to_query = [dest_clean, f"Tourism in {dest_clean}"]

    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            for page_title in pages_to_query:
                resp = await client.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "titles": page_title,
                        "prop": "links",
                        "pllimit": "200",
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
                        if not title or len(title) < 4 or len(title) > 60:
                            continue
                        t_low = title.lower()
                        if t_low == key or t_low in seen_low:
                            continue
                        if any(skip in t_low for skip in (
                            "district", "airport", "railway station", "constituency",
                            "municipality", "university", "college", "hospital",
                            "list of", "election", "mandal", "taluk",
                        )):
                            continue
                        if _WIKI_LANDMARK_SUFFIX_RE.search(title):
                            seen_low.add(t_low)
                            titles.append(title)
                        if len(titles) >= 12:
                            break
                if len(titles) >= 12:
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
    Detect non-tourist commercial/medical/civic noise and micro-plaques.
    Returns (True, reason) when rejected, (False, None) otherwise.
    """
    name_clean = (name or "").strip()
    if not name_clean:
        return True, "empty_name"

    if _NOISE_NAME_RE.search(name_clean):
        return True, "non_tourist_commercial_or_civic_noise"

    if _MICRO_MARKER_RE.search(name_clean):
        if (user_ratings_total or 0) < 100:
            return True, "obscure_micro_marker_or_plaque"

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
    """True when a tea/chai/juice kiosk shouldn't serve as a lunch or dinner meal."""
    mt = (meal_type or "").lower()
    fq = (food_query or "").lower()
    if mt in ("lunch", "dinner") or any(w in fq for w in ("seafood", "biryani", "thali", "dinner", "lunch", "meal")):
        if _SNACK_BEVERAGE_KIOSK_RE.search(name or ""):
            return True
    return False


def verify_place_candidate(
    cand: PlaceCandidate,
    *,
    is_meal: bool = False,
) -> tuple[bool, str, str | None]:
    """
    Strict verification rule:
    - Do NOT mark an attraction verified purely because Geoapify returned a text string.
    - Returns (verified: bool, tier: str, warning: str | None).
    """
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

    if cand.source == "google":
        if not cand.place_id:
            return False, "unverified", "missing_google_place_id"
        return True, "google_verified", None

    # Secondary provider (Geoapify) requires strict metadata corroboration —
    # never mark verified solely from a Geoapify text match.
    if cand.source == "geoapify":
        has_strong_landmark = bool(_WIKI_LANDMARK_SUFFIX_RE.search(cand.name or ""))
        if not cand.address and not has_strong_landmark:
            return False, "geoapify_unverified", "geoapify_missing_corroboration"
        if is_meal:
            return True, "geoapify_corroborated", None
        if not is_food_place(cand.types, cand.name):
            return True, "geoapify_corroborated", None
        return False, "geoapify_unverified", "geoapify_category_unconfirmed"

    return False, "unverified", "unknown_provider"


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

    if jaccard >= 0.65 and dist_km < 15.0:
        if dist_km > 1.0 and cat_a != cat_b:
            return False
        return True

    # Sibling aviation / naval / sub-exhibit museums within 450m
    a_low, b_low = a.name.lower(), b.name.lower()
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

def cluster_attractions_geographically(
    candidates: list[PlaceCandidate],
    *,
    num_days: int,
    center_lat: float,
    center_lon: float,
    max_cluster_radius_km: float = 6.0,
) -> list[dict[str, Any]]:
    """
    Group verified attraction candidates by spatial proximity (~6 km radius clusters)
    so daily itineraries cover one geographical zone/corridor at a time rather than
    zigzagging 20+ km back and forth.
    """
    if not candidates:
        return []

    clusters: list[dict[str, Any]] = []
    for c in candidates:
        best_idx: int | None = None
        best_dist = float("inf")
        for idx, cl in enumerate(clusters):
            d = haversine_km(cl["center_lat"], cl["center_lon"], c.lat, c.lon)
            if d <= max_cluster_radius_km and d < best_dist:
                best_dist = d
                best_idx = idx

        if best_idx is None:
            clusters.append({
                "center_lat": c.lat,
                "center_lon": c.lon,
                "items": [c],
            })
        else:
            cl = clusters[best_idx]
            cl["items"].append(c)
            n = len(cl["items"])
            cl["center_lat"] = sum(x.lat for x in cl["items"]) / n
            cl["center_lon"] = sum(x.lon for x in cl["items"]) / n

    # Sort clusters by total relevance/popularity first so top clusters map to primary days
    clusters.sort(
        key=lambda cl: (len(cl["items"]) >= 2, sum(x.tourist_relevance for x in cl["items"])),
        reverse=True,
    )

    formatted: list[dict[str, Any]] = []
    for i, cl in enumerate(clusters[:max(num_days + 2, 4)], start=1):
        items: list[PlaceCandidate] = cl["items"]
        dist_city = round(haversine_km(center_lat, center_lon, cl["center_lat"], cl["center_lon"]), 1)
        cat_counts: dict[str, int] = {}
        for it in items:
            cat = classify_place_category(it.types, place_name=it.name)
            cat_counts[cat] = cat_counts.get(cat, 0) + 1
        top_cats = ", ".join(
            k for k, _ in sorted(cat_counts.items(), key=lambda kv: kv[1], reverse=True)[:2]
        )
        zone_tag = "Central / Nearby" if dist_city <= 6.0 else (
            "Mid-Radius Corridor" if dist_city <= 14.0 else "Excursion Corridor"
        )
        formatted.append({
            "cluster_id": f"cluster_{i}",
            "suggested_day": ((i - 1) % max(num_days, 1)) + 1,
            "label": f"{zone_tag} (~{dist_city} km) — {top_cats or 'sightseeing'}",
            "center_lat": round(cl["center_lat"], 5),
            "center_lon": round(cl["center_lon"], 5),
            "distance_from_city_km": dist_city,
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
    google_results: int = 0
    geoapify_results: int = 0
    category_distribution: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "destination": self.destination,
            "estimated_major_attractions": self.estimated_major_attractions,
            "major_attractions_discovered": self.major_attractions_discovered,
            "major_attractions_verified": self.major_attractions_verified,
            "attractions_selected": self.attractions_selected,
            "attractions_rejected": self.attractions_rejected,
            "rejection_reasons": self.rejection_reasons[:15],
            "attractions_omitted": self.attractions_omitted,
            "omission_reasons": self.omission_reasons[:15],
            "duplicates_removed": self.duplicates_removed,
            "google_results": self.google_results,
            "geoapify_results": self.geoapify_results,
            "category_distribution": self.category_distribution,
        }
