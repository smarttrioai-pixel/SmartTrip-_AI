"""
Place / Activity Consistency Validator for SmartTrip AI.

Prevents mismatches between the actual Google place category and the
Qwen-generated activity description.

Example problem this solves:
    Place:       Pizza Hut Phoenix Mall (types: ["restaurant", "fast_food"])
    Description: "traditional craft workshops and local artisan stalls"
    → MISMATCH — reject or regenerate description

Rules:
    restaurant + historical/cultural description  → MISMATCH
    shopping_mall + wildlife/nature description   → MISMATCH
    temple + restaurant/food description          → MISMATCH
    museum + transport description               → MISMATCH
    juice_bar + heritage description             → MISMATCH

Resolution:
    When a mismatch is detected, the description is replaced with a
    factual fallback generated from verified place metadata.
    The original Qwen description is archived in the activity dict.
    No fabrication occurs.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
_FOOD_TYPES: frozenset[str] = frozenset({
    "restaurant", "fast_food_restaurant", "cafe", "food_court", "bakery",
    "meal_delivery", "meal_takeaway", "juice_bar", "ice_cream_shop",
    "bar", "pub", "catering", "food",
})

_NON_ATTRACTION_COMMERCIAL_TYPES: frozenset[str] = frozenset({
    "grocery_store", "supermarket", "convenience_store", "gas_station",
    "atm", "bank", "pharmacy", "hair_salon", "beauty_salon", "spa", "gym",
    "hardware_store", "car_dealer", "car_repair", "car_wash", "laundry",
    "real_estate_agency", "insurance_agency", "accounting", "storage",
    "lodging", "hotel",
})

_SHOPPING_TYPES: frozenset[str] = frozenset({
    "shopping_mall", "department_store", "market", "marketplace",
    "bazaar", "shopping", "craft_market", "flea_market",
})

_CULTURE_TYPES: frozenset[str] = frozenset({
    "museum", "art_gallery", "cultural_center", "performing_arts_theater",
    "hindu_temple", "mosque", "church", "jain_temple", "buddhist_temple",
    "place_of_worship", "historical_landmark", "monument", "fort",
    "palace", "castle", "ruins", "heritage", "archaeological_site",
    "memorial", "temple", "shrine",
})

_NATURE_TYPES: frozenset[str] = frozenset({
    "national_park", "park", "botanical_garden", "garden",
    "wildlife_refuge", "nature_preserve", "waterfall", "lake",
    "forest", "natural", "nature", "hill_station",
})

_SIGHTS_TYPES: frozenset[str] = frozenset({
    "beach", "viewpoint", "observation_deck", "lighthouse",
    "tourist_attraction", "sights", "attraction", "scenic_spot",
    "scenic_point", "pier", "waterfront",
})

_ADVENTURE_TYPES: frozenset[str] = frozenset({
    "amusement_park", "water_park", "zoo", "aquarium",
    "hiking_area", "adventure", "sports_complex", "stadium",
    "campground", "marina",
})

_FOOD_NAME_TOKENS: frozenset[str] = frozenset({
    "restaurant", "dhaba", "tiffins", "tiffin", "bhojanalaya",
    "biryani", "kitchen", "bistro", "bakery", "cafe", "canteen",
    "mess", "eatery", "pizzeria", "fast food", "ice cream",
    "rasoi", "paratha", "chole", "sweets", "sweet house",
})

_ATTRACTION_OVERRIDE_NAME_TOKENS: frozenset[str] = frozenset({
    "temple", "fort", "palace", "museum", "gallery", "beach",
    "park", "garden", "lake", "falls", "waterfall", "viewpoint",
    "point", "memorial", "monument", "stupa", "caves", "cave",
    "sanctuary", "zoo", "aquarium", "lighthouse", "island",
})


def is_food_place(place_types: list[str] | None, place_name: str = "") -> bool:
    """Return True if Google/Geoapify types or business name indicate an eatery."""
    types_lower = {t.lower() for t in (place_types or []) if t}
    if types_lower & _FOOD_TYPES:
        # Only override if explicitly tagged as an unmistakable landmark/temple/park/museum
        has_strong_sight = bool(
            types_lower & (_CULTURE_TYPES | _NATURE_TYPES | {"beach", "viewpoint", "observation_deck", "zoo", "aquarium", "amusement_park"})
        )
        if not has_strong_sight:
            return True

    name_lower = (place_name or "").lower()
    if name_lower:
        has_food_word = any(tok in name_lower for tok in _FOOD_NAME_TOKENS)
        has_sight_word = any(tok in name_lower for tok in _ATTRACTION_OVERRIDE_NAME_TOKENS)
        if has_food_word and not has_sight_word:
            return True
    return False


def classify_place_category(
    place_types: list[str] | None,
    fallback_category: str = "sights",
    *,
    is_meal: bool = False,
    place_name: str = "",
) -> str:
    """
    Map Google/Geoapify place types + slot/name context onto strict canonical categories:
    meal | sights | culture | nature | shopping | adventure | transport | rest.
    """
    if is_meal or is_food_place(place_types, place_name=place_name):
        return "meal"

    types_lower = [t.lower() for t in (place_types or []) if t]
    types_set = set(types_lower)
    name_low = (place_name or "").lower()

    # Check specific landmark semantics in name FIRST so memorials/monuments/museums/temples
    # inside parks or coastal zones (e.g. "Victory at Sea War Memorial") are not misclassified as "nature".
    if any(tok in name_low for tok in (
        "war memorial", "memorial", "monument", "cenotaph", "statue",
        "museum", "gallery", "planetarium", "submarine museum", "aircraft museum",
        "fort", "palace", "citadel", "ruins", "archaeological", "stupa", "buddhist",
        "temple", "shrine", "church", "cathedral", "mosque", "masjid", "gurudwara", "monastery",
    )):
        return "culture"

    if any(tok in name_low for tok in ("bazaar", "market", "emporium", "handicraft", "shopping mall")):
        return "shopping"

    # Check more specific types first before generic "tourist_attraction" or "park"
    if types_set & _CULTURE_TYPES:
        return "culture"
    if types_set & {"beach", "viewpoint", "observation_deck", "lighthouse"}:
        return "sights"
    if any(tok in name_low for tok in ("beach", "viewpoint", "scenic point", "lighthouse", "promenade")):
        return "sights"
    if any(tok in name_low for tok in ("wildlife", "sanctuary", "national park", "zoo", "caves", "cave", "waterfall", "botanical")):
        return "nature"
    if types_set & _NATURE_TYPES:
        return "nature"
    if types_set & _ADVENTURE_TYPES:
        return "adventure"
    if types_set & _SHOPPING_TYPES:
        return "shopping"
    if types_set & _SIGHTS_TYPES:
        return "sights"

    fb = (fallback_category or "sights").lower().strip()
    if fb in ("museum", "temple", "heritage", "historic"):
        return "culture"
    if fb in ("park", "wildlife"):
        return "nature"
    if fb in ("attraction", "sightseeing", "landmark", "viewpoint", "beach"):
        return "sights"
    if fb in ("market", "mall", "bazaar"):
        return "shopping"
    if fb in ("meal", "sights", "culture", "nature", "shopping", "adventure", "transport", "rest"):
        return fb
    return "sights"


def classify_experience_category(
    place_types: list[str] | None,
    *,
    place_name: str = "",
    canonical_category: str = "sights",
) -> str:
    """
    Classify a place into human-friendly traveler experience categories:
      - Food & Dining
      - Religious & Spiritual
      - Museums
      - Heritage & History
      - Beaches & Coastal
      - Viewpoints & Photography
      - Nature & Wildlife
      - Adventure
      - Shopping
    """
    canon = (canonical_category or "sights").lower().strip()
    if canon == "meal" or is_food_place(place_types, place_name=place_name):
        return "Food & Dining"

    types_set = {t.lower() for t in (place_types or []) if t}
    name_low = (place_name or "").lower()

    if (
        types_set & {"hindu_temple", "mosque", "church", "jain_temple", "buddhist_temple", "place_of_worship", "temple", "shrine"}
        or any(tok in name_low for tok in ("temple", "shrine", "church", "cathedral", "mosque", "masjid", "gurudwara", "monastery"))
    ):
        return "Religious & Spiritual"

    if (
        types_set & {"museum", "art_gallery"}
        or any(tok in name_low for tok in ("museum", "gallery", "planetarium", "submarine", "aircraft"))
    ):
        return "Museums"

    if (
        types_set & {"historical_landmark", "monument", "fort", "palace", "castle", "ruins", "heritage", "archaeological_site", "memorial", "cultural_center"}
        or any(tok in name_low for tok in ("memorial", "monument", "fort", "palace", "heritage", "stupa", "buddhist", "ruins", "archaeological"))
    ):
        return "Heritage & History"

    if "beach" in types_set or any(tok in name_low for tok in ("beach", "bay", "coastal", "seafront", "marine drive", "harbour")):
        return "Beaches & Coastal"

    if (
        types_set & {"viewpoint", "observation_deck", "lighthouse", "scenic_spot"}
        or any(tok in name_low for tok in ("viewpoint", "point", "nose", "lighthouse", "hilltop", "sunset", "cliff", "peak"))
    ):
        return "Viewpoints & Photography"

    if (
        types_set & _SHOPPING_TYPES
        or canon == "shopping"
        or any(tok in name_low for tok in ("bazaar", "market", "mall", "emporium"))
    ):
        return "Shopping"

    if (
        types_set & {"amusement_park", "water_park", "hiking_area", "adventure", "sports_complex", "marina", "campground"}
        or canon == "adventure"
        or any(tok in name_low for tok in ("ropeway", "trek", "boating", "kayak", "adventure"))
    ):
        return "Adventure"

    if (
        types_set & (_NATURE_TYPES | {"zoo", "aquarium"})
        or canon == "nature"
        or any(tok in name_low for tok in ("park", "garden", "wildlife", "sanctuary", "zoo", "lake", "waterfall", "caves", "cave", "forest", "hills"))
    ):
        return "Nature & Wildlife"

    return "Heritage & History" if canon == "culture" else "Viewpoints & Photography"


# Type → expected topic keywords mapping
# If a description contains keywords from the WRONG category for this type,
# it is flagged as a mismatch.
# ---------------------------------------------------------------------------

_RESTAURANT_MISMATCH_KEYWORDS = {
    "temple", "shrine", "heritage", "historical", "ancient", "monument",
    "colonial", "fort", "palace", "museum", "cultural", "craft", "artisan",
    "archaeological", "ruins", "landmark", "art gallery", "exhibit",
    "wildlife", "nature", "forest", "beach", "waterfall",
}

_TEMPLE_MISMATCH_KEYWORDS = {
    "restaurant", "food", "cuisine", "meal", "lunch", "dinner", "breakfast",
    "eat", "dining", "pizza", "burger", "bar", "pub", "cafe",
    "shopping", "mall", "store", "market",
    "beach", "swimming", "water sports",
}

_MUSEUM_MISMATCH_KEYWORDS = {
    "restaurant", "food", "cuisine", "meal", "eat", "dining",
    "airport", "terminal", "flight", "railway",
    "shopping", "mall", "store",
}

_SHOPPING_MISMATCH_KEYWORDS = {
    "temple", "shrine", "heritage", "historical", "ancient", "archaeological",
    "wildlife", "nature", "forest", "ocean", "waterfall",
    "restaurant", "food", "cuisine",
}

_PARK_MISMATCH_KEYWORDS = {
    "restaurant", "food", "eat", "dining",
    "temple", "museum", "art",
    "shopping", "mall",
    "airport", "terminal",
}

# Google types → their mismatch keyword sets
_TYPE_MISMATCH_RULES: dict[str, set[str]] = {
    "restaurant": _RESTAURANT_MISMATCH_KEYWORDS,
    "fast_food_restaurant": _RESTAURANT_MISMATCH_KEYWORDS,
    "cafe": _RESTAURANT_MISMATCH_KEYWORDS,
    "food_court": _RESTAURANT_MISMATCH_KEYWORDS,
    "hindu_temple": _TEMPLE_MISMATCH_KEYWORDS,
    "mosque": _TEMPLE_MISMATCH_KEYWORDS,
    "church": _TEMPLE_MISMATCH_KEYWORDS,
    "jain_temple": _TEMPLE_MISMATCH_KEYWORDS,
    "buddhist_temple": _TEMPLE_MISMATCH_KEYWORDS,
    "place_of_worship": _TEMPLE_MISMATCH_KEYWORDS,
    "museum": _MUSEUM_MISMATCH_KEYWORDS,
    "art_gallery": _MUSEUM_MISMATCH_KEYWORDS,
    "shopping_mall": _SHOPPING_MISMATCH_KEYWORDS,
    "department_store": _SHOPPING_MISMATCH_KEYWORDS,
    "park": _PARK_MISMATCH_KEYWORDS,
    "national_park": _PARK_MISMATCH_KEYWORDS,
}

# Category labels for description fallback generation
_TYPE_LABEL: dict[str, str] = {
    "tourist_attraction": "Tourist Attraction",
    "historical_landmark": "Historical Landmark",
    "museum": "Museum",
    "hindu_temple": "Temple",
    "mosque": "Mosque",
    "church": "Church",
    "jain_temple": "Temple",
    "buddhist_temple": "Temple",
    "place_of_worship": "Place of Worship",
    "art_gallery": "Art Gallery",
    "national_park": "National Park",
    "park": "Park",
    "zoo": "Zoo",
    "aquarium": "Aquarium",
    "amusement_park": "Amusement Park",
    "cultural_center": "Cultural Centre",
    "restaurant": "Restaurant",
    "cafe": "Café",
    "fast_food_restaurant": "Restaurant",
    "shopping_mall": "Shopping Mall",
    "fort": "Historic Fort",
    "palace": "Palace",
    "ruins": "Historic Ruins",
    "beach": "Beach",
    "viewpoint": "Viewpoint",
}


def _detect_mismatch(
    types: list[str],
    description: str,
) -> tuple[bool, str]:
    """
    Check if the description is inconsistent with the place types.

    Returns:
        (is_mismatch, primary_type)
    """
    if not description or not types:
        return False, types[0] if types else ""

    desc_lower = description.lower()
    primary_type = types[0] if types else ""

    for t in types:
        mismatch_keywords = _TYPE_MISMATCH_RULES.get(t)
        if not mismatch_keywords:
            continue
        for keyword in mismatch_keywords:
            if keyword in desc_lower:
                return True, t

    return False, primary_type


_EXPERIENCE_CUE_MAP: dict[str, str] = {
    "Heritage & History": "Explore historic architecture, commemorative landmarks, and preserved local heritage stories.",
    "Religious & Spiritual": "Experience traditional spiritual architecture, calm temple/shrine surroundings, and local cultural devotion.",
    "Beaches & Coastal": "Enjoy scenic coastal views, shoreline walks, and refreshing sea breezes.",
    "Museums": "Browse curated galleries, preserved artefacts, and informative exhibits showcasing regional heritage.",
    "Nature & Wildlife": "Take in natural landscapes, shaded trails, and local flora or wildlife habitats.",
    "Adventure": "Enjoy active outdoor exploration, scenic rides, and memorable experiential highlights.",
    "Viewpoints & Photography": "Take in panoramic vistas and capture scenic photography around the destination.",
    "Shopping": "Browse local markets, regional crafts, souvenirs, and lively retail stalls.",
    "Food & Dining": "Enjoy local dining flavours in a verified restaurant setting.",
}


def is_generic_description(description: str | None) -> bool:
    """Detect thin boilerplate placeholders that should be upgraded with grounded metadata."""
    text = (description or "").strip().lower()
    if not text or len(text) < 28:
        return True
    if text.startswith("explore ") and "attraction in " in text and len(text) < 95:
        return True
    if text.startswith("visit ") and text.endswith(".") and len(text.split()) <= 10:
        return True
    if text.startswith("part of your itinerary"):
        return True
    return False


def build_grounded_activity_description(
    *,
    place_name: str,
    types: list[str] | None,
    destination: str,
    canonical_category: str = "sights",
    display_category: str | None = None,
    rating: float | None = None,
    reviews_count: int | None = None,
    address: str | None = None,
    opening_hours: str | None = None,
    duration_minutes: int | None = None,
) -> str:
    """
    Build a concise, informative, non-fabricated attraction description using ONLY
    verified metadata and category-level experience guidance. Never invents facts.
    """
    exp_cat = display_category or classify_experience_category(
        types, place_name=place_name, canonical_category=canonical_category
    )
    cue = _EXPERIENCE_CUE_MAP.get(exp_cat, _EXPERIENCE_CUE_MAP["Heritage & History"])
    dur = int(duration_minutes or (90 if canonical_category != "nature" else 105))

    parts = [f"{place_name} is a notable {exp_cat.lower()} stop in {destination}. {cue}"]
    meta_bits: list[str] = [f"Suggested visit: ~{dur} mins"]
    if isinstance(rating, (int, float)):
        r_str = f"Google rating {rating:.1f}/5"
        if isinstance(reviews_count, int) and reviews_count > 0:
            r_str += f" ({reviews_count:,} reviews)"
        meta_bits.append(r_str)
    if opening_hours:
        meta_bits.append(f"Hours: {str(opening_hours).splitlines()[0][:60]}")
    if address:
        meta_bits.append(f"Area: {address}")
    parts.append(" | ".join(meta_bits) + ".")
    return " ".join(parts)


def _generate_factual_description(
    place_name: str,
    types: list[str],
    destination: str,
    rating: float | None,
    address: str | None,
) -> str:
    """Generate a grounded, non-fabricated description from verified place data."""
    canon_cat = classify_place_category(types, place_name=place_name)
    return build_grounded_activity_description(
        place_name=place_name,
        types=types,
        destination=destination,
        canonical_category=canon_cat,
        rating=rating,
        address=address,
    )


class PlaceConsistencyValidator:
    """
    Validates that a Qwen-generated activity description is consistent with
    the actual Google place type.

    When a mismatch is detected:
        1. Archive the original Qwen description.
        2. Replace with a factual description from verified place data.
        3. Log the PLACE_CONSISTENCY_MISMATCH event for debugging.

    This component never fabricates place information.
    """

    def validate_and_fix(
        self,
        activity: dict[str, Any],
        place_name: str,
        place_types: list[str],
        destination: str,
        rating: float | None = None,
        address: str | None = None,
    ) -> dict[str, Any]:
        """
        Validate the activity description against the place types.

        Args:
            activity:    The activity dict (modified in-place and returned).
            place_name:  Verified place name from Google.
            place_types: Google place types list.
            destination: Destination city (used in fallback description).
            rating:      Google rating (or None).
            address:     Verified address (or None).

        Returns:
            The activity dict (possibly with corrected description).
        """
        description = str(activity.get("description") or "")

        is_mismatch, primary_type = _detect_mismatch(place_types, description)

        if is_mismatch:
            new_description = _generate_factual_description(
                place_name=place_name,
                types=place_types,
                destination=destination,
                rating=rating,
                address=address,
            )

            logger.info(
                "PLACE_CONSISTENCY_MISMATCH place=%r primary_type=%s "
                "original_description=%r replacement_generated=true",
                place_name,
                primary_type,
                description[:80],
            )

            activity["description_original"] = description  # preserve for debugging
            activity["description"] = new_description
            activity["description_corrected"] = True
        else:
            activity["description_corrected"] = False

        return activity

    def validate_and_fix_meal(
        self,
        activity: dict[str, Any],
        *,
        place_name: str,
        place_types: list[str],
        destination: str,
        meal_type: str = "",
        rating: float | None = None,
        address: str | None = None,
        price_range: str | None = None,
        source: str = "google",
    ) -> dict[str, Any]:
        """
        Ensure meal descriptions are strictly grounded in verified metadata.
        Replaces fabricated cuisine claims (e.g. 'authentic coastal seafood' or
        'wood-fired pizza') when neither the venue name nor place types substantiate them.
        """
        desc = str(activity.get("description") or "").strip()
        desc_low = desc.lower()
        name_low = (place_name or "").lower()
        types_low = {t.lower() for t in (place_types or []) if t}

        _SPECIALTY_CLAIMS = (
            "seafood", "coastal", "biryani", "kebab", "tandoori", "wood-fired",
            "italian", "sushi", "mughlai", "thai", "chinese", "vegan",
            "fine dining", "rooftop", "michelin", "gourmet",
        )
        unsubstantiated = any(
            kw in desc_low and kw not in name_low and not any(kw in t for t in types_low)
            for kw in _SPECIALTY_CLAIMS
        )

        if not desc or unsubstantiated:
            role_label = "Restaurant"
            if "cafe" in types_low or "coffee_shop" in types_low or "cafe" in name_low:
                role_label = "Cafe"
            elif any(w in name_low for w in ("tiffin", "tiffins", "idli", "dosa", "mess")):
                role_label = "Tiffin & Breakfast Spot"
            elif meal_type:
                role_label = f"{meal_type.title()} Dining Venue"

            parts = [f"{meal_type.title() if meal_type else 'Dine'} at {place_name}, a verified {role_label.lower()} in {destination}."
                     if source == "google"
                     else f"{meal_type.title() if meal_type else 'Dine'} at {place_name} ({role_label}) in {destination}."]
            if rating is not None:
                parts.append(f"Rated {rating:.1f}/5.")
            if price_range:
                parts.append(f"Typical price level: {price_range}.")
            if address:
                parts.append(f"Located at {address}.")
            if desc and unsubstantiated:
                activity["description_original"] = desc
                activity["description_corrected"] = True
            activity["description"] = " ".join(parts)

        return activity

    def is_operational(self, business_status: str | None) -> bool:
        """Return False if place is explicitly marked closed permanently/temporarily."""
        if not business_status:
            return True
        return business_status not in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY")

    def is_valid_attraction(
        self,
        place_types: list[str],
        slot_category: str,
        business_status: str | None = None,
        place_name: str = "",
    ) -> bool:
        """
        Check if this place is appropriate for the slot category and operational.

        Strict rules:
        - Closed businesses are always rejected.
        - Restaurants/cafes/eateries CANNOT appear in any sightseeing/culture/
          nature/shopping/adventure slot, even if tagged 'point_of_interest' or 'sights'.
        - Non-meal slots allow shopping malls/markets only when slot_category is shopping.
        """
        if not self.is_operational(business_status):
            return False

        slot_lower = (slot_category or "attraction").lower().strip()

        # Meal slots: only food-related types allowed
        if slot_lower == "meal":
            if not place_types:
                return True
            types_lower = {t.lower() for t in place_types}
            return bool(types_lower & _FOOD_TYPES) or is_food_place(place_types, place_name=place_name)

        # Reject restaurants/food businesses from ALL non-meal attraction slots
        if is_food_place(place_types, place_name=place_name):
            return False

        if not place_types:
            return True  # name wasn't a food business and no types provided

        types_lower = {t.lower() for t in place_types}

        # Reject purely commercial non-tourist venues (banks, gas stations, gyms, etc.)
        if all(t in _NON_ATTRACTION_COMMERCIAL_TYPES for t in types_lower):
            return False
        if (types_lower & _NON_ATTRACTION_COMMERCIAL_TYPES) and not (
            types_lower & (_CULTURE_TYPES | _NATURE_TYPES | _SIGHTS_TYPES | _ADVENTURE_TYPES | _SHOPPING_TYPES)
        ):
            return False

        # Shopping venues belong in shopping or generic attraction slots, not strict temple/nature/museum slots
        if slot_lower == "shopping":
            return bool(types_lower & (_SHOPPING_TYPES | _CULTURE_TYPES | _SIGHTS_TYPES))
        if (types_lower & _SHOPPING_TYPES) and slot_lower not in ("attraction", "other") and not (
            types_lower & (_CULTURE_TYPES | _NATURE_TYPES | _SIGHTS_TYPES | _ADVENTURE_TYPES)
        ):
            return False

        return True


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_place_consistency_validator: PlaceConsistencyValidator | None = None


def get_place_consistency_validator() -> PlaceConsistencyValidator:
    global _place_consistency_validator
    if _place_consistency_validator is None:
        _place_consistency_validator = PlaceConsistencyValidator()
    return _place_consistency_validator
