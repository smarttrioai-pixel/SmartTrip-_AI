"""
ContextBuilder for SmartTrip AI (SCIF Framework).

Builds the Retrieval → Context → LLM input for itinerary generation.
It does not call external services and does not fabricate place data.

Enhanced (live context):
    build_planning_prompt_with_context() — extends build_planning_prompt()
    by injecting verified live travel conditions (weather, SCIF decisions)
    into the Qwen prompt. Live data comes from LiveContextEngine, not LLM.

    Qwen must NOT be told to infer or guess live conditions — it receives
    verified facts. If a condition is unavailable, it is either omitted or
    explicitly stated as unavailable so Qwen plans conservatively.

Enhanced (SCIF orchestrator):
    build_planning_prompt_full() — accepts CognitivePlanningContext from
    SCIFOrchestrator and injects ALL agent outputs + budget + constraints
    into the Qwen prompt. This is the primary method when SCIFOrchestrator runs.
"""
from __future__ import annotations

from app.cognitive.live_context import CognitiveContext, CognitivePlanningContext
from app.cognitive.memory_engine import MemoryContext
from app.schemas.trip import GenerateItineraryRequest
from app.models.user import UserPreferences

ITINERARY_MAX_TOKENS = 8192   # Prevents JSON truncation in multi-day itineraries

# Strict JSON Schema for Groq Structured Outputs (planning intent)
ITINERARY_INTENT_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "days": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "day_number": {"type": "integer"},
                    "title": {"type": "string"},
                    "activities": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "time": {"type": "string"},
                                "slot_intent": {"type": "string"},
                                "place_query": {"type": "string"},
                                "place_type_hint": {"type": "string"},
                                "category": {
                                    "type": "string",
                                    "enum": [
                                        "sights",
                                        "culture",
                                        "nature",
                                        "shopping",
                                        "adventure",
                                        "meal",
                                        "transport",
                                        "rest",
                                        "attraction",
                                        "museum",
                                        "other",
                                    ],
                                },
                                "meal_type": {"type": ["string", "null"]},
                                "food_query": {"type": ["string", "null"]},
                                "estimated_cost": {"type": "number"},
                                "preferred_duration_minutes": {"type": "integer"},
                                "reason": {"type": "string"},
                            },
                            "required": [
                                "time",
                                "slot_intent",
                                "place_query",
                                "place_type_hint",
                                "category",
                                "meal_type",
                                "food_query",
                                "estimated_cost",
                                "preferred_duration_minutes",
                                "reason",
                            ],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["day_number", "title", "activities"],
                "additionalProperties": False,
            },
        },
        "estimated_total_cost": {"type": "number"},
    },
    "required": ["days", "estimated_total_cost"],
    "additionalProperties": False,
}


class ContextBuilder:
    def build_planning_prompt(
        self,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None = None,
        risk_note: str = "",
    ) -> tuple[str, str]:
        return (
            self._planning_system_prompt(),
            self._build_user_prompt(
                request, num_days, preferences, memory_context, risk_note
            ),
        )

    def build_planning_prompt_with_context(
        self,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None = None,
        cognitive_context: CognitiveContext | None = None,
        risk_note: str = "",
    ) -> tuple[str, str]:
        """
        Extended planning prompt that injects verified live context
        (weather, SCIF decisions) into the Qwen user prompt.

        Live conditions section is injected ONLY when real data exists.
        Never injects fabricated or assumed conditions.
        """
        system_prompt = self._planning_system_prompt()
        user_prompt = self._build_user_prompt(
            request, num_days, preferences, memory_context, risk_note
        )
        if cognitive_context is not None:
            live_section = self._build_live_context_section(cognitive_context)
            if live_section:
                user_prompt = user_prompt + "\n\n" + live_section
        return system_prompt, user_prompt

    def build_planning_prompt_full(
        self,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None = None,
    ) -> tuple[str, str]:
        """
        Full SCIF prompt builder accepting CognitivePlanningContext from
        SCIFOrchestrator. Injects ALL agent outputs and constraints.

        This is the primary method when SCIFOrchestrator runs. It produces
        a richer prompt than build_planning_prompt_with_context() because
        it includes budget analysis, profile-derived SCIF constraints, and
        per-agent contribution summaries.

        Never exposes API keys, user IDs, or raw embedding vectors.
        """
        system_prompt = self._planning_system_prompt()
        user_prompt = self._build_user_prompt(
            request, num_days, preferences, memory_context
        )

        # Build the SCIF context section from CognitivePlanningContext
        scif_section = self._build_full_scif_section(planning_context)
        if scif_section:
            user_prompt = user_prompt + "\n\n" + scif_section

        return system_prompt, user_prompt

    def build_chat_context(
        self,
        user_message: str,
        memory_context: MemoryContext | None = None,
    ) -> str:
        if memory_context is None:
            return user_message
        mem_text = memory_context.as_prompt_context()
        return f"{mem_text}\n\nUser Question: {user_message}" if mem_text else user_message

    @staticmethod
    def _planning_system_prompt() -> str:
        return (
            "You are the itinerary planning component of SmartTrip AI. "
            "Your ONLY job is to output a PLANNING INTENT — a structured day-by-day "
            "schedule of what to do, when, and why. "
            "You do NOT know actual place names, addresses, ratings, or opening hours. "
            "The Places API will find real places after you generate the intent.\n\n"
            "CRITICAL RULES:\n"
            "1. Output what KIND of place you want (slot_intent) and an exact search "
            "   query (place_query). When VERIFIED CANDIDATE PLACES are provided in the "
            "   context below, anchor each place_query/food_query on distinct real verified "
            "   places from that list and respect their opening hours/categories.\n"
            "2. ATTRACTION DENSITY: For every FULL DAY, schedule 6-8 total activities "
            "   consisting of 3-5 GENUINE sightseeing/experience attractions (sights, culture, "
            "   nature, shopping, adventure) PLUS 1 breakfast, 1 lunch, and 1 dinner (meal). "
            "   For half-day requests, scale proportionally. NEVER count meals as attractions, "
            "   NEVER split one attraction into multiple slots, and NEVER repeat the same "
            "   place across days.\n"
            "3. STRICT CATEGORY MAPPING: Breakfast/Lunch/Dinner/Restaurant -> category 'meal'; "
            "   Beach/Viewpoint/Landmark -> 'sights'; Historical monument/Temple/Museum -> 'culture'; "
            "   Park/Garden/Waterfall -> 'nature'; Market/Mall -> 'shopping'; "
            "   Zoo/Aquarium/Trek/Adventure -> 'adventure'. NEVER classify a restaurant as 'sights'.\n"
            "4. Do NOT invent addresses, coordinates, ratings, reviews, opening hours, or images.\n"
            "5. Transport is a hard constraint. Only include an airport/flight "
            "   transfer when transport is 'flight'. Never assume arrivals by air.\n"
            "6. LIVE CONDITIONS & SCIF CONSTRAINTS: Treat weather, opening hours, and SCIF "
            "   constraints below as hard rules. Group nearby places together cleanly.\n\n"
            "Daily scheduling flow: Breakfast (~08:30-09:00 AM) -> 2 morning attractions -> "
            "Lunch (~01:00 PM) -> 1-2 afternoon attractions -> late-afternoon viewpoint/beach/market "
            "(~04:30-05:30 PM) -> Dinner (~07:30-08:00 PM).\n\n"
            "Use strictly ascending chronological times within each day with realistic travel gaps.\n\n"
            "Required JSON schema:\n"
            '{"days":[{"day_number":1,"title":"string","activities":['
            '{"time":"09:00 AM",'
            '"slot_intent":"what kind of place/activity (e.g. visit Kailasagiri hilltop park)",'
            '"place_query":"specific search query for real places (e.g. Kailasagiri Visakhapatnam)",'
            '"place_type_hint":"primary Google place type hint (e.g. park | museum | hindu_temple | beach)",'
            '"category":"sights|culture|nature|shopping|adventure|meal|transport|rest",'
            '"meal_type":"breakfast|lunch|dinner|null",'
            '"food_query":"local food/cuisine search query for restaurants (e.g. Andhra tiffin breakfast)|null",'
            '"estimated_cost":0.0,'
            '"preferred_duration_minutes":90,'
            '"reason":"1 sentence why this fits the user"}]}],'
            '"estimated_total_cost":0.0}'
        )

    @staticmethod
    def _build_user_prompt(
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None,
        risk_note: str = "",
    ) -> str:
        lines = [
            f"Destination: {request.destination}",
            f"Duration: {num_days} days ({request.start_date} to {request.end_date})",
            f"Number of travelers: {getattr(request, 'num_travelers', 1) or 1}",
            f"Budget: {request.budget} {request.currency}",
            f"Travel style: {request.travel_style}",
            f"Transport: {request.transport or 'any'}",
            f"Interests: {', '.join(request.interests) if request.interests else 'general sightseeing'}",
        ]
        if getattr(request, "starting_location", None):
            lines.append(f"Starting location: {request.starting_location}")
        effective_accommodation = getattr(request, "accommodation_preference", None) or preferences.accommodation
        if effective_accommodation:
            lines.append(f"Accommodation preference: {effective_accommodation}")
        effective_food = getattr(request, "food_preference", None) or preferences.food_preference
        if effective_food and effective_food != "no_preference":
            lines.append(f"Food preference: {effective_food}")
        if preferences.interests:
            lines.append(f"User preference interests: {', '.join(preferences.interests)}")
        if preferences.transport and preferences.transport != "any" and request.transport == "any":
            lines.append(f"Stored user transport preference: {preferences.transport}")
        if memory_context is not None:
            mem_text = memory_context.as_prompt_context()
            if mem_text:
                lines.append(f"User memory context: {mem_text}")
        if risk_note:
            lines.append(f"Risk note: {risk_note}")

        lines.append(
            "\nPlanning constraints: create exactly the requested number of days; "
            "include 3-5 distinct sightseeing/cultural/nature/experience attractions AND "
            "breakfast, lunch, and dinner on each full day (6-8 activities/day, scaled for half-days); "
            "cluster nearby attractions together each day to avoid long cross-city backtracking; "
            "never repeat an attraction across days; prioritize local cuisine with useful food_query; "
            "do not invent an airport transfer unless air travel is explicitly confirmed; "
            "and keep each day's activities in ascending chronological order."
        )
        return "\n".join(lines)

    @staticmethod
    def _build_full_scif_section(ctx: CognitivePlanningContext) -> str:
        """
        Build the complete SCIF context section for Qwen from CognitivePlanningContext.

        Includes:
        - Verified weather per travel date
        - Budget analysis and constraints
        - SCIF Pass 1 constraints (profile, memory, navigation, safety)
        - Memory summary

        Never exposes: API keys, user IDs, raw embeddings, raw coordinates.
        """
        lines: list[str] = []

        # --- 1. Weather ---
        live = ctx.live_context
        weather_lines: list[str] = []
        for d, snap in sorted(live.weather_by_date.items()):
            if snap.status == "available":
                temp_str = ""
                if snap.temperature_max is not None and snap.temperature_min is not None:
                    temp_str = f", {snap.temperature_min:.0f}\u2013{snap.temperature_max:.0f}\u00b0C"
                rain_str = ""
                if snap.rain_probability is not None:
                    rain_str = f", rain probability {int(snap.rain_probability * 100)}%"
                weather_lines.append(
                    f"  {d.strftime('%b %d (%A)')}: {snap.condition}{temp_str}{rain_str}"
                    f" [source: open-meteo]"
                )

        if weather_lines:
            lines.append("=== VERIFIED LIVE WEATHER (do not override) ===")
            lines.extend(weather_lines)

        # --- 2. Budget section ---
        if ctx.budget_context:
            bc = ctx.budget_context
            lines.append("")
            lines.append("=== BUDGET ANALYSIS (from BudgetAgent) ===")
            lines.append(
                f"  Total budget: {bc.currency} {bc.total_budget:.0f} "
                f"for {bc.num_days} days \u2192 {bc.currency} {bc.daily_budget:.0f}/day"
            )
            lines.append(
                f"  Budget tier: {bc.tier.replace('_', ' ').upper()} | "
                f"Meals: {bc.currency} {bc.meal_budget_per_day:.0f}/day | "
                f"Activities: {bc.currency} {bc.activity_budget_per_day:.0f}/day"
            )

        # --- 3. All SCIF constraints ---
        all_constraints = ctx.all_constraints()
        if all_constraints:
            lines.append("")
            lines.append("=== SCIF PLANNING CONSTRAINTS (hard rules \u2014 do not violate) ===")
            for c in all_constraints:
                lines.append(f"  CONSTRAINT: {c}")

        # --- 4. Geographical Clusters & Verified Candidate Places ---
        geo_clusters = getattr(ctx, "geo_clusters", None) or []
        if geo_clusters:
            lines.append("")
            lines.append("=== GEOGRAPHICAL CLUSTERS (assign one corridor/area per day to minimize travel) ===")
            for cl in geo_clusters[:6]:
                if not isinstance(cl, dict):
                    continue
                places_preview = ", ".join(cl.get("places", [])[:6])
                if places_preview:
                    lines.append(
                        f"  Day {cl.get('suggested_day', 1)} suggestion [{cl.get('label', 'Zone')}]: {places_preview}"
                    )

        cand_attractions = getattr(ctx, "candidate_attractions", None) or []
        cand_restaurants = getattr(ctx, "candidate_restaurants", None) or []
        if cand_attractions or cand_restaurants:
            places_provider = getattr(ctx, "places_provider_used", "google") or "google"
            lines.append("")
            lines.append(
                f"=== VERIFIED CANDIDATE PLACES (from {places_provider} \u2014 "
                "prefer these real places for place_query / food_query) ==="
            )
            attr_show_limit = min(30, max(12, getattr(ctx, "num_days", 1) * 7))
            for p in cand_attractions[:attr_show_limit]:
                if not isinstance(p, dict):
                    continue
                name = p.get("name") or ""
                if not name:
                    continue
                meta_parts = []
                if p.get("category"):
                    meta_parts.append(str(p["category"]))
                if p.get("rating") is not None:
                    rev = f" ({p['user_ratings_total']} reviews)" if p.get("user_ratings_total") else ""
                    meta_parts.append(f"rating {p['rating']}{rev}")
                if p.get("opening_hours"):
                    meta_parts.append(f"hours: {p['opening_hours']}")
                if p.get("address"):
                    meta_parts.append(str(p["address"]))
                if p.get("place_id"):
                    meta_parts.append(f"id:{p['place_id']}")
                meta_str = f" [{'; '.join(meta_parts)}]" if meta_parts else ""
                lines.append(f"  ATTRACTION: {name}{meta_str}")

            rest_show_limit = min(12, max(8, getattr(ctx, "num_days", 1) * 4))
            for r in cand_restaurants[:rest_show_limit]:
                if not isinstance(r, dict):
                    continue
                name = r.get("name") or ""
                if not name:
                    continue
                meta_parts = []
                if r.get("category"):
                    meta_parts.append(str(r["category"]))
                if r.get("rating") is not None:
                    rev = f" ({r['user_ratings_total']} reviews)" if r.get("user_ratings_total") else ""
                    meta_parts.append(f"rating {r['rating']}{rev}")
                if r.get("opening_hours"):
                    meta_parts.append(f"hours: {r['opening_hours']}")
                if r.get("address"):
                    meta_parts.append(str(r["address"]))
                meta_str = f" [{'; '.join(meta_parts)}]" if meta_parts else ""
                lines.append(f"  RESTAURANT: {name}{meta_str}")

        # --- 5. Memory summary (safe, not raw embeddings) ---
        if ctx.memory_summary:
            lines.append("")
            lines.append("=== USER MEMORY (from Firestore \u2014 past trip preferences) ===")
            lines.append(f"  {ctx.memory_summary[:400]}")

        if not lines:
            return ""

        lines.append("=== END SCIF CONTEXT ===")
        return "\n".join(lines)

    @staticmethod
    def _build_live_context_section(cognitive_context: CognitiveContext) -> str:
        """
        Build the live conditions section injected into the Qwen prompt.

        Rules:
        - Only inject when real data is available.
        - Never claim weather is "Sunny" or "Clear" unless Open-Meteo confirmed it.
        - If unavailable, say explicitly: "Weather data unavailable."
        - SCIF reschedule decisions appear as hard constraints.
        - Source is always cited (open-meteo, geoapify).
        """
        lines: list[str] = []
        live = cognitive_context.live_context

        # Weather per day
        weather_lines: list[str] = []
        for d, snap in sorted(live.weather_by_date.items()):
            if snap.status == "available":
                temp_str = ""
                if snap.temperature_max is not None and snap.temperature_min is not None:
                    temp_str = f", {snap.temperature_min:.0f}\u2013{snap.temperature_max:.0f}\u00b0C"
                rain_str = ""
                if snap.rain_probability is not None:
                    rain_str = f", rain probability {int(snap.rain_probability * 100)}%"
                weather_lines.append(
                    f"  {d.strftime('%b %d (%A)')}: {snap.condition}{temp_str}{rain_str}"
                    f" [source: open-meteo]"
                )

        if weather_lines:
            lines.append("=== VERIFIED LIVE WEATHER (do not override) ===")
            lines.extend(weather_lines)

        # Planning constraints derived from weather
        if cognitive_context.constraints:
            lines.append("")
            lines.append("=== SCIF PLANNING CONSTRAINTS (hard rules from live data) ===")
            for c in cognitive_context.constraints:
                lines.append(f"  CONSTRAINT: {c}")

        # SCIF reschedule decisions (inform Qwen of pre-decisions)
        reschedule_decisions = [
            d for d in cognitive_context.decisions
            if d.decision == "reschedule"
        ]
        if reschedule_decisions:
            lines.append("")
            lines.append("=== SCIF SCHEDULING DECISIONS ===")
            for dec in reschedule_decisions:
                line = f"  {dec.place}: {dec.reason}"
                if dec.suggested_time:
                    line += f" \u2192 Suggested time: {dec.suggested_time}"
                lines.append(line)

        if not lines:
            return ""

        lines.append("=== END LIVE CONDITIONS ===")
        return "\n".join(lines)
