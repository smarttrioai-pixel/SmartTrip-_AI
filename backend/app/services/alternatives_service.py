import logging
import asyncio
from typing import Any

from app.cognitive.destination_intelligence import (
    is_noise_place,
    is_snack_kiosk_for_main_meal,
)
from app.cognitive.place_consistency import is_food_place
from app.schemas.trip import ActivityAlternative
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.memory_engine import MemoryEngine
from app.core.token_budget import get_budget_for_operation
from app.services.llm_service import LLMService
from app.services.place_enrichment_service import PlaceEnrichmentService

logger = logging.getLogger(__name__)

class AlternativeRecommendationService:
    def __init__(
        self,
        place_enrichment_service: PlaceEnrichmentService,
        recommendation_engine: RecommendationEngine,
        memory_engine: MemoryEngine,
        llm_service: LLMService,
        scpm_repository=None,
    ) -> None:
        self._place_enrichment = place_enrichment_service
        self._recommendation = recommendation_engine
        self._memory = memory_engine
        self._llm = llm_service
        self._scpm = scpm_repository

    async def get_alternatives(
        self,
        activity: dict,
        trip: dict,
        user_id: str,
        limit: int = 3,
        *,
        dislike_reason: str | None = None,
        surrounding_activities: list[dict] | None = None,
    ) -> list[ActivityAlternative]:
        try:
            # 1. Extract lat/lon from activity, surrounding activities, or trip destination
            lat = None
            lon = None
            if "place_enrichment" in activity and activity["place_enrichment"]:
                lat = activity["place_enrichment"].get("lat")
                lon = activity["place_enrichment"].get("lon")

            if (lat is None or lon is None) and surrounding_activities:
                for neighbor in surrounding_activities:
                    n_enrich = neighbor.get("place_enrichment") or {}
                    if n_enrich.get("lat") is not None and n_enrich.get("lon") is not None:
                        lat = n_enrich["lat"]
                        lon = n_enrich["lon"]
                        break

            destination = trip.get("destination", "")
            if lat is None or lon is None:
                geo = await self._place_enrichment._resolve_destination_coords(destination)
                if geo:
                    lat = geo["lat"]
                    lon = geo["lon"]
            
            if lat is None or lon is None:
                logger.warning("Could not resolve coordinates for alternatives.")
                return []

            # 2. Determine place type from activity category
            category = (activity.get("category") or "").lower()
            if category == "transport":
                return []

            # 3. Search nearby places
            candidates = []
            
            title = activity.get("title", "")
            enrichment = activity.get("place_enrichment") or {}
            current_place_id = enrichment.get("place_id") or activity.get("place_id")

            if category in ["meal", "restaurant", "cafe"]:
                is_meal = True
                if self._place_enrichment._google_enabled:
                    try:
                        cands = await self._place_enrichment._google.search_restaurants(
                            lat=lat, lon=lon, food_query=f"restaurant in {destination}", radius_m=15000, limit=20
                        )
                        candidates.extend(cands)
                    except Exception as e:
                        logger.warning(f"Google meal search failed: {e}")
                
                if not candidates and self._place_enrichment._geoapify_fallback_enabled:
                    try:
                        from app.integrations.geoapify_provider import CATEGORY_MAP
                        cands = await self._place_enrichment._geoapify.search_places(
                            latitude=lat, longitude=lon, categories=CATEGORY_MAP.get("meal", ["catering.restaurant"]), radius_meters=15000, limit=20
                        )
                        candidates.extend([c for c in cands if c.get("place_id")])
                    except Exception as e:
                        logger.warning(f"Geoapify meal search failed: {e}")
            else:
                is_meal = False
                query_cat = "tourist attractions"
                if category in ["attraction", "culture", "museum", "sights"]:
                    query_cat = category
                elif category == "nature":
                    query_cat = "park"
                
                if self._place_enrichment._google_enabled:
                    try:
                        cands = await self._place_enrichment._google.search_attractions(
                            lat=lat, lon=lon, query=f"{query_cat} in {destination}", radius_m=15000, limit=20
                        )
                        candidates.extend(cands)
                    except Exception as e:
                        logger.warning(f"Google attraction search failed: {e}")
                
                if not candidates and self._place_enrichment._geoapify_fallback_enabled:
                    try:
                        from app.integrations.geoapify_provider import GeoapifyProvider
                        cands = await self._place_enrichment._geoapify.search_places(
                            latitude=lat, longitude=lon, categories=GeoapifyProvider.categories_for_concept(category), radius_meters=15000, limit=20
                        )
                        candidates.extend([c for c in cands if c.get("place_id")])
                    except Exception as e:
                        logger.warning(f"Geoapify attraction search failed: {e}")

            # Normalize and filter candidates
            normalized = []
            for c in candidates:
                # Handle both PlaceCandidate (Google) and dict (Geoapify)
                if isinstance(c, dict):
                    place_id = c.get("place_id")
                    name = c.get("name") or ""
                    dist = c.get("distance_m") or 0
                    status = c.get("business_status")
                    address = c.get("address") or ""
                    c_lat = c.get("lat") if c.get("lat") is not None else lat
                    c_lon = c.get("lon") if c.get("lon") is not None else lon
                    rating = c.get("rating")
                    price_level = c.get("price_level")
                    c_types = c.get("types") or [cat.split(".")[-1] for cat in c.get("categories", [])]
                    c_source = c.get("source") or "geoapify"
                    c_reviews = c.get("user_ratings_total")
                else:
                    place_id = getattr(c, "place_id", None)
                    name = getattr(c, "name", None) or ""
                    dist = getattr(c, "distance_m", None) or 0
                    status = getattr(c, "business_status", None)
                    address = getattr(c, "address", None) or ""
                    c_lat = getattr(c, "lat", None) if getattr(c, "lat", None) is not None else lat
                    c_lon = getattr(c, "lon", None) if getattr(c, "lon", None) is not None else lon
                    rating = getattr(c, "rating", None)
                    price_level = getattr(c, "price_level", None)
                    c_types = list(getattr(c, "types", None) or [])
                    c_source = getattr(c, "source", "google")
                    c_reviews = getattr(c, "user_ratings_total", None)

                if not place_id or not name:
                    continue

                # 4. Filter: exclude current activity, closed places, noise, food-in-sights, too far
                if place_id == current_place_id or name.lower() == title.lower():
                    continue
                if status == "CLOSED_PERMANENTLY" or status == "CLOSED_TEMPORARILY":
                    continue
                if dist and dist > 25000:
                    continue
                noise, _ = is_noise_place(
                    name, c_types, source=c_source, rating=rating, user_ratings_total=c_reviews
                )
                if noise:
                    continue
                if not is_meal and is_food_place(c_types, place_name=name):
                    continue
                if is_meal and is_snack_kiosk_for_main_meal(name, activity.get("meal_type")):
                    continue

                act_dict = {
                    "place_id": place_id,
                    "title": name,
                    "description": "",
                    "category": category,
                    "location": address,
                    "lat": c_lat,
                    "lon": c_lon,
                    "distance_meters": int(dist) if dist else None,
                    "rating": rating,
                    "estimated_cost": price_level * 15.0 if price_level else 0.0,
                    "opening_status": status,
                }
                # To score, the RecommendationEngine expects some fields
                act_dict["place_enrichment"] = act_dict.copy()
                normalized.append(act_dict)

            # Deduplicate
            seen = set()
            unique_cands = []
            for n in normalized:
                if n["place_id"] not in seen:
                    seen.add(n["place_id"])
                    unique_cands.append(n)

            # 5. Get user behavioral weights
            try:
                mem_context = await self._memory.get_context(user_id, "")
                weights = mem_context.feature_weights
            except Exception:
                weights = {}

            scpm_meta = None
            if self._scpm is not None:
                try:
                    scpm_meta = await self._scpm.get_model_metadata(user_id)
                except Exception:
                    scpm_meta = None

            # 6. Score using RecommendationEngine (with SCPM when active)
            daily_budget = float(trip.get("budget", 100)) / max(1, len(trip.get("days", [])))
            from app.models.user import UserPreferences
            prefs = UserPreferences(interests=[])

            scored = await self._recommendation.score_and_rank(
                activities=unique_cands,
                preferences=prefs,
                daily_budget_hint=daily_budget,
                destination_lat=lat,
                destination_lon=lon,
                feature_weights=weights,
                scpm_metadata=scpm_meta,
            )

            # 7. Take top `limit` candidates
            top_scored = scored[:limit]

            # 8. Call Groq GPT-OSS 120B in parallel to produce grounded alternative reasons
            async def _build_alternative(sc) -> ActivityAlternative:
                act = sc.activity
                sys_prompt = "You are a travel assistant explaining why a real alternative place is a strong fit."
                reason_clause = f" The user disliked it because: '{dislike_reason}'." if dislike_reason else ""
                user_prompt = (
                    f"The user originally planned to visit '{title}' in {destination} but wants an alternative."
                    f"{reason_clause} We recommend '{act['title']}' ({category}). "
                    "In 1-2 short sentences, explain why this is a good fit."
                )
                try:
                    desc_budget = get_budget_for_operation("openai/gpt-oss-120b", "activity_description")
                    reason = await asyncio.wait_for(
                        self._llm.generate(
                            sys_prompt,
                            user_prompt,
                            max_tokens=desc_budget.max_output_tokens,
                            task="itinerary",
                        ),
                        timeout=15.0,
                    )
                except Exception:
                    reason = f"A great alternative {category} to consider in the area."

                return ActivityAlternative(
                    place_id=act["place_id"],
                    title=act["title"],
                    description=f"Alternative to {title}",
                    category=act["category"],
                    location=act["location"],
                    lat=act["lat"],
                    lon=act["lon"],
                    distance_meters=act["distance_meters"],
                    estimated_cost=act["estimated_cost"],
                    rating=act["rating"],
                    opening_status=act["opening_status"],
                    reason=reason.strip().replace('"', ''),
                    preference_match=round(sc.composite_score, 2),
                )

            results = list(await asyncio.gather(*(_build_alternative(sc) for sc in top_scored)))
            return results
        except Exception as e:
            logger.error(f"Error getting alternatives: {e}")
            return []

    async def record_replacement_feedback(
        self,
        *,
        user_id: str,
        trip_id: str,
        rejected_activity: dict | None = None,
        chosen_title: str = "",
    ) -> None:
        """Record activity replacement signal in MemoryEngine for adaptive personalization."""
        if not self._memory:
            return
        try:
            deltas = {"novelty_seeking": 0.2}
            if rejected_activity and (rejected_activity.get("estimated_cost") or 0) > 50:
                deltas["budget_sensitivity"] = -0.2
            await self._memory.record_event(user_id, trip_id, "reject", deltas)
            logger.info(
                "ALTERNATIVE_FEEDBACK_RECORDED user=%s trip=%s chosen=%r",
                user_id, trip_id, chosen_title,
            )
        except Exception as exc:
            logger.warning("Failed to record replacement feedback: %s", exc)
