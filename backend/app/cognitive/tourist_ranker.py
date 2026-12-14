"""
Tourist Relevance Ranker for SmartTrip AI.

Scores PlaceCandidate objects for attraction slots using a composite formula
that rewards genuine tourist destinations and penalizes generic businesses.

Design goals:
    - A temple/museum/landmark ALWAYS outranks a juice shop for an attraction slot.
    - Generic commercial businesses receive a hard penalty.
    - User memory preferences (history, nature, temples, etc.) influence ranking.
    - Rating and review count add signal when available (not fabricated).
    - Duplicates are penalized via place_id tracking.

This is a SCIF cognitive scoring component.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import logging
import math
from typing import Any

from app.cognitive.destination_intelligence import (
    TourismRelevanceEngine,
    classify_meal_role,
    is_noise_place,
    is_snack_kiosk_for_main_meal,
)
from app.cognitive.place_consistency import is_food_place, classify_place_category
from app.integrations.google_places_provider import TOURIST_TYPES, COMMERCIAL_TYPES
from app.integrations.place_provider import PlaceCandidate

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Minimum scores
# ---------------------------------------------------------------------------

# Attraction candidates below this tourist relevance score are rejected.
# This prevents generic businesses from appearing in attraction slots.
MIN_TOURIST_RELEVANCE = 0.35

# Penalties
DUPLICATE_PENALTY = 0.40
COMMERCIAL_PENALTY = 0.50

# User preference keyword → Google type mapping
# Used to boost candidates matching user memory preferences
_PREFERENCE_TYPE_MAP: dict[str, list[str]] = {
    "history": ["historical_landmark", "museum", "ruins", "fort", "palace", "castle", "monument"],
    "historical": ["historical_landmark", "museum", "ruins", "fort", "palace", "castle"],
    "temple": ["hindu_temple", "jain_temple", "buddhist_temple", "mosque", "church", "place_of_worship"],
    "religious": ["hindu_temple", "jain_temple", "buddhist_temple", "mosque", "church", "place_of_worship"],
    "nature": ["national_park", "park", "wildlife_refuge", "nature_preserve", "garden", "botanical_garden", "waterfall", "lake"],
    "heritage": ["historical_landmark", "museum", "ruins", "fort", "palace"],
    "art": ["art_gallery", "museum", "cultural_center", "performing_arts_theater"],
    "culture": [
        "cultural_center", "museum", "art_gallery", "historical_landmark",
        "hindu_temple", "buddhist_temple", "mosque", "church",
    ],
    "wildlife": ["zoo", "aquarium", "wildlife_refuge", "national_park"],
    "adventure": ["amusement_park", "national_park", "park"],
    "architecture": ["historical_landmark", "palace", "fort", "church", "mosque"],
    "shopping": ["shopping_mall"],
    "relaxed": ["park", "garden", "botanical_garden", "beach", "viewpoint", "observation_deck", "lake", "tourist_attraction"],
    "budget": ["tourist_attraction", "beach", "park", "viewpoint", "hindu_temple", "museum", "historical_landmark"],
    "budget-friendly": ["tourist_attraction", "beach", "park", "viewpoint", "hindu_temple", "museum", "historical_landmark"],
    "beach": ["beach"],
    "viewpoint": ["viewpoint", "observation_deck"],
    "photography": ["viewpoint", "observation_deck", "historical_landmark", "tourist_attraction"],
}


def _tourist_type_score(types: list[str]) -> float:
    """
    Score based on Google place types.
    Returns the maximum TOURIST_TYPES weight found in the types list.
    Returns 0.0 if no tourist type is found.
    """
    if not types:
        return 0.0
    best = 0.0
    for t in types:
        score = TOURIST_TYPES.get(t, 0.0)
        if score > best:
            best = score
    return best


def _is_commercial(types: list[str]) -> bool:
    """True if the place is primarily a commercial business (no tourist value)."""
    for t in types:
        if t in COMMERCIAL_TYPES:
            # Allow if it ALSO has a tourist type
            if any(tt in TOURIST_TYPES for tt in types):
                return False
            return True
    return False


def _rating_score(
    rating: float | None,
    user_ratings_total: int | None,
    *,
    source: str = "google",
) -> float:
    """
    Combined importance + rating + popularity quality score.
    Never picks solely on raw rating (balances review volume vs score).
    Unrated Geoapify OSM nodes score lower (0.28) than verified Google ratings.
    """
    if rating is None:
        return 0.28 if source == "geoapify" else 0.45
    rating_norm = rating / 5.0

    # Popularity boost from review count (iconic 10k-50k+ review landmarks score highest)
    if user_ratings_total and user_ratings_total > 0:
        pop_norm = min(1.0, math.log10(user_ratings_total + 1) / 4.2)
    else:
        pop_norm = 0.25

    return 0.55 * rating_norm + 0.45 * pop_norm


def _preference_match(types: list[str], preferences: list[str]) -> float:
    """
    How well this place matches user memory preferences.
    Returns 0.0–1.0.
    """
    if not preferences or not types:
        return 0.5  # neutral

    types_set = set(types)
    match_count = 0
    total = len(preferences)

    for pref in preferences:
        pref_lower = pref.lower().strip()
        # Direct type match
        if pref_lower in types_set:
            match_count += 1
            continue
        # Keyword → type mapping
        mapped_types = _PREFERENCE_TYPE_MAP.get(pref_lower, [])
        if any(mt in types_set for mt in mapped_types):
            match_count += 1

    return match_count / total if total > 0 else 0.5


def _distance_score(distance_m: float, radius_m: int) -> float:
    """Linear distance score: 1.0 at centre, 0.0 at radius boundary."""
    if radius_m <= 0:
        return 0.5
    return max(0.0, 1.0 - (distance_m / radius_m))


_INDOOR_WEATHER_TYPES: frozenset[str] = frozenset({
    "museum", "art_gallery", "cultural_center", "performing_arts_theater",
    "aquarium", "hindu_temple", "mosque", "church", "shopping_mall", "movie_theater",
})

_OUTDOOR_WEATHER_TYPES: frozenset[str] = frozenset({
    "beach", "national_park", "park", "botanical_garden", "garden",
    "viewpoint", "observation_deck", "waterfall", "lake", "wildlife_refuge",
    "amusement_park", "zoo",
})


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    )
    return 6_371_000.0 * 2.0 * math.asin(math.sqrt(min(1.0, a)))


def _query_name_match(name: str, query: str) -> float:
    """Compare candidate name against requested place_query / slot_intent."""
    if not name or not query:
        return 0.0
    n_low = name.lower().strip()
    q_low = query.lower().strip()
    if n_low == q_low or n_low in q_low or q_low in n_low:
        return 1.0
    stop = {"in", "at", "the", "a", "an", "visit", "explore", "tour", "area", "nearby", "attraction", "attractions"}
    q_tokens = {w for w in q_low.replace(",", " ").split() if len(w) > 2 and w not in stop}
    n_tokens = {w for w in n_low.replace(",", " ").split() if len(w) > 2 and w not in stop}
    if not q_tokens or not n_tokens:
        return 0.0
    overlap = len(q_tokens & n_tokens) / max(len(q_tokens), 1)
    seq = SequenceMatcher(None, n_low, q_low).ratio()
    return max(overlap, seq if seq > 0.55 else 0.0)


def _intent_match(types: list[str], slot_intent: str, place_query: str = "", candidate_name: str = "") -> float:
    """
    How well place types and name match the planning intent / place query.
    e.g. slot_intent="temple visit" -> hindu_temple -> 1.0
         place_query="Kailasagiri Visakhapatnam" -> Kailasagiri -> 1.0
    """
    type_score = 0.0
    intent_lower = (slot_intent or "").lower()
    for keyword, mapped_types in _PREFERENCE_TYPE_MAP.items():
        if keyword in intent_lower:
            if any(mt in types for mt in mapped_types):
                type_score = 1.0
                break
    if type_score == 0.0:
        for t in types:
            if any(word in t.lower() for word in intent_lower.split()):
                type_score = 0.7
                break
    name_score = _query_name_match(candidate_name, place_query or slot_intent)
    return max(type_score, name_score)


class TouristRanker:
    """
    SCIF scoring component for ranking place candidates in attraction slots.

    Scores are deterministic and based only on verified data from the provider.
    No scores are fabricated when data is unavailable — missing data uses
    documented neutral values.
    """

    def __init__(self, tourism_weights: dict[str, float] | None = None) -> None:
        self.relevance_engine = TourismRelevanceEngine(tourism_weights)

    def score_candidates(
        self,
        candidates: list[PlaceCandidate],
        *,
        slot_intent: str = "",
        place_query: str = "",
        user_preferences: list[str] | None = None,
        radius_m: int = 5000,
        used_place_ids: set[str] | None = None,
        anchor_lat: float | None = None,
        anchor_lon: float | None = None,
        is_rainy: bool = False,
        budget_tier: str | None = None,
        disliked_places: set[str] | None = None,
        disliked_categories: set[str] | None = None,
        wiki_titles_lower: set[str] | None = None,
    ) -> list[PlaceCandidate]:
        """
        Score and rank candidates for an attraction slot.

        Considers tourist relevance, rating/reviews, SCIF preferences,
        intent/name match, geographical distance from day anchor, operational
        status, weather suitability, budget tier, and disliked history.
        """
        prefs = user_preferences or []
        used = used_place_ids or set()
        disliked_names = {d.lower().strip() for d in (disliked_places or set()) if d}
        disliked_cats = {d.lower().strip() for d in (disliked_categories or set()) if d}
        q_all_low = f"{slot_intent} {place_query}".lower()
        is_shopping_slot = any(
            w in q_all_low for w in ("shopping", "market", "bazaar", "bazar", "mall")
        )

        scored = []
        is_comm_flag = False
        for c in candidates:
            # Closed venues, restaurants, or non-tourist noise never qualify for attractions
            if c.business_status in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
                c.tourist_relevance = 0.0
                scored.append(c)
                continue
            if is_food_place(c.types, place_name=c.name):
                c.tourist_relevance = 0.0
                scored.append(c)
                continue
            noise, _ = is_noise_place(
                c.name,
                c.types,
                source=c.source,
                rating=c.rating,
                user_ratings_total=c.user_ratings_total,
            )
            if noise:
                c.tourist_relevance = 0.0
                c.extra["tourism_tier"] = "low_value_or_generic"
                c.extra["tourism_score"] = 0.0
                scored.append(c)
                continue

            tr = self.relevance_engine.score(
                c,
                wiki_titles_lower=wiki_titles_lower,
                center_lat=anchor_lat,
                center_lon=anchor_lon,
            )
            c.extra["tourism_tier"] = tr.tier
            c.extra["tourism_score"] = tr.score
            c.extra["tourism_reasons"] = tr.reasons
            if tr.is_generic:
                c.tourist_relevance = 0.0
                scored.append(c)
                continue

            tourist_type = _tourist_type_score(c.types)
            # Recognize Geoapify types only when clearly tourist/park/museum/beach
            if tourist_type == 0.0 and any(t.lower() in ("heritage", "cultural", "sights") for t in c.types):
                tourist_type = 0.55 if c.source == "geoapify" else 0.70
            if is_shopping_slot and any(t.lower() in ("shopping_mall", "market", "marketplace") for t in c.types):
                tourist_type = max(tourist_type, 0.75)

            rating = _rating_score(c.rating, c.user_ratings_total, source=c.source)
            pref = _preference_match(c.types, prefs)
            name_match_score = _query_name_match(c.name, place_query or slot_intent)
            intent = max(
                _intent_match(c.types, slot_intent, place_query=place_query, candidate_name=c.name),
                name_match_score,
            )

            effective_dist_m = c.distance_m
            dist_scale_m = max(radius_m, 25000)
            if anchor_lat is not None and anchor_lon is not None and c.lat and c.lon:
                effective_dist_m = _haversine_m(anchor_lat, anchor_lon, c.lat, c.lon)
                dist_scale_m = min(max(radius_m, 12000), 20000)
            dist = _distance_score(effective_dist_m, dist_scale_m)

            score = (
                0.28 * tr.score
                + 0.23 * tourist_type
                + 0.18 * rating
                + 0.14 * pref
                + 0.12 * intent
                + 0.05 * dist
            )
            if name_match_score >= 0.65:
                score += 0.22

            if (c.extra or {}).get("knowledge_discovered") or (
                wiki_titles_lower
                and any(wt in c.name.lower() or c.name.lower() in wt for wt in wiki_titles_lower if len(wt) >= 5)
            ):
                score += 0.14

            if tr.tier == "iconic":
                score += 0.24
            elif tr.tier == "major":
                score += 0.12
            elif tr.tier == "local_recreation":
                score -= 0.30
            elif tr.tier == "low_value_or_generic" and (tr.is_generic or c.source == "google"):
                score -= 0.38

            # Google primary authority bonus when non-commercial and rated
            is_comm_flag = not is_shopping_slot and _is_commercial(c.types)
            if c.source == "google" and not is_comm_flag and c.rating is not None:
                score += 0.10

            # Weather suitability adjustment
            types_set = {t.lower() for t in c.types}
            if is_rainy:
                if types_set & _INDOOR_WEATHER_TYPES:
                    score += 0.10
                elif types_set & _OUTDOOR_WEATHER_TYPES:
                    score -= 0.14

            # Budget tier compatibility
            if budget_tier == "budget" and c.price_level is not None and c.price_level >= 3:
                score -= 0.08
            elif budget_tier == "luxury" and c.rating is not None and c.rating >= 4.4:
                score += 0.05

            if is_comm_flag:
                score -= COMMERCIAL_PENALTY
                logger.debug(
                    "tourist_ranker commercial_penalty place=%r types=%s score_before=%.2f",
                    c.name, c.types[:3], score + COMMERCIAL_PENALTY,
                )

            canonical_cat = classify_place_category(c.types, place_name=c.name)
            if c.place_id in used:
                score -= DUPLICATE_PENALTY
            if c.name.lower().strip() in disliked_names or canonical_cat in disliked_cats:
                score -= 0.50

            c.tourist_relevance = max(0.0, score)
            scored.append(c)

        scored.sort(key=lambda x: x.tourist_relevance, reverse=True)

        logger.info(
            "tourist_ranker slot_intent=%r candidates=%d "
            "top=%r top_score=%.2f top_types=%s",
            slot_intent,
            len(candidates),
            scored[0].name if scored else "none",
            scored[0].tourist_relevance if scored else 0.0,
            scored[0].types[:3] if scored else [],
        )
        return scored

    def score_restaurant_candidates(
        self,
        candidates: list[PlaceCandidate],
        *,
        food_query: str = "",
        meal_type: str | None = None,
        user_preferences: list[str] | None = None,
        radius_m: int = 5000,
        used_place_ids: set[str] | None = None,
    ) -> list[PlaceCandidate]:
        """
        Score and rank restaurant candidates.

        Formula:
            score = 0.35 * rating_score
                  + 0.25 * cuisine_match
                  + 0.25 * meal_type_match
                  + 0.15 * distance_score
                  - DUPLICATE_PENALTY  (if already used)
        """
        from difflib import SequenceMatcher
        used = used_place_ids or set()

        def cuisine_match(name: str) -> float:
            if not food_query or not name:
                return 0.0
            return SequenceMatcher(None, name.lower(), food_query.lower()).ratio()

        def meal_match(types: list[str]) -> float:
            if not meal_type:
                return 0.5
            mt = meal_type.lower()
            if mt == "breakfast":
                return 1.0 if any(t in types for t in ["cafe", "bakery"]) else 0.4
            if mt == "lunch":
                return 1.0 if "restaurant" in types else 0.6
            if mt == "dinner":
                return 1.0 if "restaurant" in types else 0.5
            return 0.5

        scored = []
        for c in candidates:
            noise, _ = is_noise_place(
                c.name, c.types, source=c.source, rating=c.rating, user_ratings_total=c.user_ratings_total
            )
            if noise or c.business_status in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
                c.tourist_relevance = 0.0
                scored.append(c)
                continue

            rating = _rating_score(c.rating, c.user_ratings_total, source=c.source)
            cu = cuisine_match(c.name)
            mm = meal_match(c.types)
            dist = _distance_score(c.distance_m, radius_m)

            score = (
                0.35 * rating
                + 0.25 * cu
                + 0.25 * mm
                + 0.15 * dist
            )
            meal_role = classify_meal_role(c.name, c.types, str(c.extra.get("primary_type") or ""))
            c.extra["meal_role"] = meal_role
            mt_low = (meal_type or "").lower()
            if mt_low == "breakfast":
                if meal_role == "breakfast_tiffin":
                    score += 0.16
                elif meal_role == "cafe_coffee":
                    score += 0.08
                elif meal_role == "dessert_beverage_kiosk":
                    score -= 0.65
            elif mt_low in ("lunch", "dinner"):
                if meal_role == "lunch_dinner_restaurant":
                    score += 0.12
                elif meal_role == "cafe_coffee":
                    score -= 0.18
                elif meal_role in ("dessert_beverage_kiosk", "street_food"):
                    score -= 0.65
            if c.source == "google" and c.rating is not None:
                score += 0.08
            if is_snack_kiosk_for_main_meal(c.name, meal_type, food_query):
                score -= 0.65
            # Slight diversity nudge against hotel lobby restaurants dominating all 5 days
            t_low = {t.lower() for t in (c.types or [])}
            n_low = (c.name or "").lower()
            is_hotel_dining = bool(
                (t_low & {"lodging", "hotel", "resort_hotel"})
                or any(h in n_low for h in ("welcomcafe", "novotel", "radisson", "marriott", "taj ", "park hotel", "hotel restaurant"))
            )
            if is_hotel_dining:
                score -= 0.14
            if c.place_id in used:
                score -= DUPLICATE_PENALTY

            c.tourist_relevance = max(0.0, score)
            scored.append(c)

        scored.sort(key=lambda x: x.tourist_relevance, reverse=True)
        return scored


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_tourist_ranker: TouristRanker | None = None


def get_tourist_ranker() -> TouristRanker:
    global _tourist_ranker
    if _tourist_ranker is None:
        _tourist_ranker = TouristRanker()
    return _tourist_ranker
