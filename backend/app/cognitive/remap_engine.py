"""
ReMAP Engine — Reasoning-enhanced Multi-turn Agent with Personalized Adaptation Framework.

Integrates into both SCIF trip planning and multi-turn conversational AI:
  - Travel Tips Processing
  - Simple Question Handling
  - Travel Planning with Retrieved Memories
  - ReAct-style reasoning & context orchestration (combining User Query +
    Retrieved Memories + Cognitive Context + Travel Constraints + Agent Outputs)
  - Personalized Prompt Builder (via ContextBuilder + GroqCloud LLMService)

Design rules:
  - Never duplicates LLM provider logic — delegates text generation to LLMService.
  - Never exposes internal reasoning chains or private system prompts to users.
  - Preserves existing SCIF CognitivePlanningContext and MemoryContext structures.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.cognitive.live_context import CognitivePlanningContext, PipelineStage
from app.cognitive.memory_engine import MemoryContext
from app.models.user import UserPreferences
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import ContextBuilder

logger = logging.getLogger(__name__)


# Intent categories recognized by ReMAP multi-turn classifier
REMAP_INTENTS = frozenset({
    "general_question",
    "travel_tips",
    "travel_recommendation",
    "itinerary_creation",
    "itinerary_modification",
    "activity_replacement",
    "budget_modification",
    "date_modification",
    "preference_update",
})


@dataclass
class ReMAPTurnContext:
    """Unified personalized context built by ReMAP for multi-turn conversation."""
    user_query: str
    intent: str
    retrieved_memories: list[str] = field(default_factory=list)
    profile_summary: str = ""
    saved_trips_summary: str = ""
    active_itinerary_summary: str = ""
    travel_constraints: list[str] = field(default_factory=list)
    agent_signals: dict[str, Any] = field(default_factory=dict)


class ReMAPEngine:
    """
    Reasoning-enhanced Multi-turn Agent with Personalized Adaptation Framework.

    1. For Itinerary Planning (SCIF Stage 2):
       Combines User Query + Retrieved Memories + Cognitive Context +
       Travel Constraints + Agent Outputs into a personalized planning prompt
       and records a REMAP_REASONING pipeline stage in CognitivePlanningContext.

    2. For Conversational AI (ChatService):
       Classifies turn intent (simple question, travel tips, recommendation,
       itinerary creation/modification/replacement/budget/date/preference update),
       assembles profile + memory + saved trips + active itinerary + travel tips
       reasoning guidance, and builds a personalized prompt without exposing
       internal chain-of-thought.
    """

    def __init__(self, context_builder: ContextBuilder | None = None) -> None:
        self._context_builder = context_builder or ContextBuilder()

    # ------------------------------------------------------------------
    # 1. Planning prompt assembly (SCIF + ReMAP)
    # ------------------------------------------------------------------

    def build_personalized_planning_prompt(
        self,
        *,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None = None,
        compression_level: str = "normal",
    ) -> tuple[str, str]:
        """
        Combine User Query + Retrieved Memories + Cognitive Context +
        Travel Constraints + Agent Outputs via ContextBuilder without
        duplicating sections, and record the ReMAP reasoning stage.
        """
        system_prompt, user_prompt = self._context_builder.build_planning_prompt_full(
            planning_context=planning_context,
            request=request,
            num_days=num_days,
            preferences=preferences,
            memory_context=memory_context,
            compression_level=compression_level,
        )

        # Add ONLY unique ReMAP personalization cues not already repeated by ContextBuilder
        adaptation_notes: list[str] = []
        if planning_context.memory_preferences and compression_level == "normal":
            adaptation_notes.append(
                f"Prioritize memories: {', '.join(planning_context.memory_preferences[:3])}."
            )
        if getattr(preferences, "disliked_categories", None):
            adaptation_notes.append(
                f"Strictly avoid: {', '.join(preferences.disliked_categories[:4])}."
            )

        if adaptation_notes:
            user_prompt = (
                f"{user_prompt}\n"
                "ReMAP focus: " + " ".join(adaptation_notes)
            )

        planning_context.add_stage(
            PipelineStage(
                stage_name="REMAP_REASONING",
                component="ReMAPEngine",
                status="ok",
                summary=(
                    f"ReMAP combined query, {planning_context.memory_items} memories, "
                    f"{len(planning_context.agent_outputs)} agent outputs, and "
                    f"{len(planning_context.all_constraints())} constraints (level={compression_level})."
                ),
                items=len(adaptation_notes),
                data_source="ReMAP+SCIF",
            )
        )
        return system_prompt, user_prompt

    def build_budgeted_planning_prompt(
        self,
        *,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None = None,
        model_name: str = "openai/gpt-oss-120b",
        requested_max_tokens: int = 3200,
        json_schema: dict | None = None,
        start_level: str = "normal",
    ):
        """Build token-budgeted SCIF + ReMAP prompt and return diagnostics."""
        sys_p, usr_p, max_out, use_schema, diag = self._context_builder.build_planning_prompt_budgeted(
            planning_context=planning_context,
            request=request,
            num_days=num_days,
            preferences=preferences,
            memory_context=memory_context,
            model_name=model_name,
            requested_max_tokens=requested_max_tokens,
            json_schema=json_schema,
            start_level=start_level,
        )
        adaptation_notes: list[str] = []
        if planning_context.memory_preferences and diag.compression_level == "normal":
            adaptation_notes.append(
                f"Prioritize memories: {', '.join(planning_context.memory_preferences[:3])}."
            )
        if getattr(preferences, "disliked_categories", None):
            adaptation_notes.append(
                f"Strictly avoid: {', '.join(preferences.disliked_categories[:4])}."
            )
        if adaptation_notes:
            usr_p = f"{usr_p}\nReMAP focus: " + " ".join(adaptation_notes)
            diag.user_prompt_tokens = len(usr_p) // 4 + 1

        planning_context.add_stage(
            PipelineStage(
                stage_name="REMAP_REASONING",
                component="ReMAPEngine",
                status="ok",
                summary=(
                    f"ReMAP+SCIF prompt ready ({diag.compression_level}): "
                    f"est_in={diag.total_estimated_input_tokens}, max_out={max_out}, "
                    f"model={diag.model_name}."
                ),
                items=len(adaptation_notes),
                data_source="ReMAP+SCIF",
            )
        )
        return sys_p, usr_p, max_out, use_schema, diag

    # ------------------------------------------------------------------
    # Staged Planning Orchestration Helpers (Stage A & Stage B)
    # ------------------------------------------------------------------

    def build_stage_a_structure_prompt(
        self,
        *,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        candidate_aliases: dict[str, Any],
        model_name: str = "openai/gpt-oss-120b",
        compression_level: str = "normal",
        concise_retry: bool = False,
        override_max_tokens: int | None = None,
    ):
        sys_p, usr_p, max_out, use_schema, diag = self._context_builder.build_trip_structure_prompt(
            planning_context=planning_context,
            request=request,
            num_days=num_days,
            preferences=preferences,
            candidate_aliases=candidate_aliases,
            model_name=model_name,
            compression_level=compression_level,
            concise_retry=concise_retry,
            override_max_tokens=override_max_tokens,
        )
        planning_context.add_stage(
            PipelineStage(
                stage_name="REMAP_REASONING",
                component="ReMAPEngine",
                status="ok",
                summary=(
                    f"ReMAP staged Stage A structure prompt ({diag.compression_level}): "
                    f"est_in={diag.total_estimated_input_tokens}, max_out={max_out}, "
                    f"model={diag.model_name}."
                ),
                items=len(getattr(planning_context, "geo_clusters", None) or []),
                data_source="ReMAP+SCIF",
            )
        )
        return sys_p, usr_p, max_out, use_schema, diag

    @staticmethod
    def validate_and_complete_trip_structure(
        raw_structure: dict[str, Any] | None,
        *,
        num_days: int,
        planning_context: CognitivePlanningContext,
        candidate_aliases: dict[str, Any],
        preferences: UserPreferences,
    ) -> list[dict[str, Any]]:
        """
        Deterministically validate, deduplicate, and cluster-balance Stage A day
        allocations. Ensures every day 1..num_days has disjoint verified attraction
        candidates (3-5/day when available) without inventing places.
        """
        by_alias: dict[str, dict[str, Any]] = candidate_aliases.get("by_alias") or {}
        by_pid: dict[str, dict[str, Any]] = candidate_aliases.get("by_place_id") or {}
        all_attrs: list[tuple[str, dict[str, Any]]] = list(candidate_aliases.get("attractions") or [])
        disliked = {c.lower().strip() for c in (getattr(preferences, "disliked_categories", None) or []) if c}

        raw_days = (raw_structure or {}).get("days") if isinstance(raw_structure, dict) else None
        day_map: dict[int, dict[str, Any]] = {}
        used_aliases: set[str] = set()

        def _resolve_alias(token: Any) -> str | None:
            key = str(token or "").strip()
            if key in by_alias and not by_alias[key].get("_is_meal"):
                return key
            if key in by_pid and not by_pid[key].get("_is_meal"):
                return str(by_pid[key]["_alias"])
            # Case-insensitive name match
            low = key.lower()
            if low:
                for al, cand in all_attrs:
                    if str(cand.get("name") or "").lower() == low:
                        return al
            return None

        if isinstance(raw_days, list):
            for idx, item in enumerate(raw_days, 1):
                if not isinstance(item, dict):
                    continue
                d_num = int(item.get("day_number") or idx)
                if not 1 <= d_num <= num_days or d_num in day_map:
                    continue
                cleaned_ids: list[str] = []
                for tok in (item.get("attraction_ids") or []):
                    resolved = _resolve_alias(tok)
                    if resolved and resolved not in used_aliases:
                        cand = by_alias[resolved]
                        if str(cand.get("category") or "").lower() in disliked:
                            continue
                        used_aliases.add(resolved)
                        cleaned_ids.append(resolved)
                day_map[d_num] = {
                    "day_number": d_num,
                    "theme": str(item.get("theme") or f"Day {d_num} Highlights"),
                    "cluster_id": str(item.get("cluster_id") or f"cluster_{d_num}"),
                    "attraction_ids": cleaned_ids[:5],
                    "meal_focus": list(item.get("meal_focus") or ["breakfast", "lunch", "dinner"])[:3],
                }

        # Deterministic cluster & preference fill for any missing days or under-allocated days
        # Separate urban city attractions vs distant excursions (>30 km) so excursions get
        # dedicated light/full-day treatment instead of being mixed into city afternoons.
        clusters = getattr(planning_context, "geo_clusters", None) or []
        alias_for_pid = candidate_aliases.get("alias_for_pid") or {}
        remaining_city: list[str] = []
        remaining_excursion: list[str] = []
        for al, cand in all_attrs:
            if al in used_aliases or str(cand.get("category") or "").lower() in disliked:
                continue
            if cand.get("is_excursion"):
                remaining_excursion.append(al)
            else:
                remaining_city.append(al)
        if not remaining_city and not remaining_excursion:
            for al, cand in all_attrs:
                if al not in used_aliases:
                    (remaining_excursion if cand.get("is_excursion") else remaining_city).append(al)

        for d_num in range(1, num_days + 1):
            slot = day_map.get(d_num)
            if slot is None:
                cl_id = f"cluster_{d_num}"
                theme = f"Day {d_num} Exploration"
                if d_num - 1 < len(clusters) and isinstance(clusters[d_num - 1], dict):
                    cl_id = str(clusters[d_num - 1].get("cluster_id") or cl_id)
                    theme = str(clusters[d_num - 1].get("label") or theme).split("—")[0].strip()
                slot = {
                    "day_number": d_num,
                    "theme": theme,
                    "cluster_id": cl_id,
                    "attraction_ids": [],
                    "meal_focus": ["breakfast", "lunch", "dinner"],
                }
                day_map[d_num] = slot

            is_excursion_day = any(bool(by_alias.get(al, {}).get("is_excursion")) for al in slot["attraction_ids"])
            if not is_excursion_day:
                is_excursion_day = any(
                    isinstance(cl, dict)
                    and cl.get("is_excursion")
                    and (cl.get("suggested_day") == d_num or cl.get("cluster_id") == slot["cluster_id"])
                    for cl in clusters
                )
            target_stops = 2 if is_excursion_day else 4

            # Seed from matching cluster first
            for cl in clusters:
                if len(slot["attraction_ids"]) >= target_stops:
                    break
                if isinstance(cl, dict) and (cl.get("suggested_day") == d_num or cl.get("cluster_id") == slot["cluster_id"]):
                    for pid in (cl.get("place_ids") or []):
                        al = alias_for_pid.get(pid)
                        if al and al not in used_aliases:
                            used_aliases.add(al)
                            slot["attraction_ids"].append(al)
                            if al in remaining_city:
                                remaining_city.remove(al)
                            if al in remaining_excursion:
                                remaining_excursion.remove(al)
                        if len(slot["attraction_ids"]) >= target_stops:
                            break

            while len(slot["attraction_ids"]) < (1 if is_excursion_day else 3):
                pool_src = remaining_excursion if (is_excursion_day and remaining_excursion) else (
                    remaining_city if remaining_city else remaining_excursion
                )
                if not pool_src:
                    break
                nxt = pool_src.pop(0)
                used_aliases.add(nxt)
                slot["attraction_ids"].append(nxt)

        return [day_map[d] for d in range(1, num_days + 1)]

    def build_stage_b_daily_prompt(
        self,
        *,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        day_number: int,
        day_date,
        day_structure: dict[str, Any],
        preferences: UserPreferences,
        candidate_aliases: dict[str, Any],
        exclude_candidate_ids: set[str] | None = None,
        model_name: str = "openai/gpt-oss-120b",
        compression_level: str = "normal",
        concise_retry: bool = False,
        override_max_tokens: int | None = None,
        part_scope: str = "",
    ):
        return self._context_builder.build_daily_planning_prompt(
            planning_context=planning_context,
            request=request,
            day_number=day_number,
            day_date=day_date,
            day_structure=day_structure,
            preferences=preferences,
            candidate_aliases=candidate_aliases,
            exclude_candidate_ids=exclude_candidate_ids,
            model_name=model_name,
            compression_level=compression_level,
            concise_retry=concise_retry,
            override_max_tokens=override_max_tokens,
            part_scope=part_scope,
        )

    # ------------------------------------------------------------------
    # 2. Multi-turn Chat intent detection & personalized prompt builder
    # ------------------------------------------------------------------

    @staticmethod
    def classify_turn_intent(message: str, *, has_active_trip: bool = False) -> str:
        """
        Lightweight deterministic intent router for multi-turn conversation:
          - travel_tips
          - activity_replacement
          - budget_modification
          - date_modification
          - preference_update
          - itinerary_modification
          - itinerary_creation
          - travel_recommendation
          - general_question
        """
        text = (message or "").lower().strip()

        if any(kw in text for kw in ("replace ", "swap ", "substitute ", "instead of ", "don't like ", "dislike ", "change the ")):
            return "activity_replacement" if has_active_trip or "activity" in text or "museum" in text else "itinerary_modification"

        if any(kw in text for kw in ("budget", "cheaper", "less expensive", "more luxury", "cost")):
            if has_active_trip and any(v in text for v in ("make", "reduce", "increase", "change", "lower", "raise", "adjust")):
                return "budget_modification"

        if any(kw in text for kw in ("move ", "reschedule", "shift ", "date", "extend trip", "shorten trip", "day 1", "day 2", "day 3")):
            if has_active_trip and any(v in text for v in ("move", "shift", "change", "reschedule", "remove", "delete", "add")):
                return "date_modification" if "date" in text or "extend" in text or "shorten" in text else "itinerary_modification"

        if any(kw in text for kw in ("i prefer", "i'm vegetarian", "i am vegetarian", "i'm vegan", "halal", "my preference", "remember that i")):
            return "preference_update"

        if any(kw in text for kw in ("remove ", "delete ", "drop ", "reorder", "modify ", "update my itinerary", "change my plan")):
            return "itinerary_modification"

        if any(kw in text for kw in ("plan a ", "create an itinerary", "generate a trip", "day trip to", "itinerary for")):
            return "itinerary_creation"

        if any(kw in text for kw in ("tip", "tips", "packing", "pack ", "visa", "safety", "etiquette", "currency", "best time", "weather")):
            return "travel_tips"

        if any(kw in text for kw in ("recommend", "suggest", "best places", "where should", "what to eat", "things to do")):
            return "travel_recommendation"

        return "general_question"

    def build_chat_turn_prompt(
        self,
        *,
        user_message: str,
        intent: str,
        preferences: UserPreferences | None = None,
        memory_context: MemoryContext | None = None,
        saved_trips: list[Any] | None = None,
        active_trip_context: str = "",
    ) -> tuple[str, ReMAPTurnContext]:
        """
        Assemble a grounded, personalized prompt combining:
          User Query + Retrieved Memories + User Profile + Saved Trips +
          Current Itinerary + Intent-specific ReAct guidance.
        """
        memories: list[str] = []
        if memory_context is not None:
            for pref in getattr(memory_context, "relevant_preferences", [])[:8]:
                memories.append(getattr(pref, "source_text", str(pref)))

        profile_parts: list[str] = []
        if preferences is not None:
            if preferences.food_preference and preferences.food_preference != "no_preference":
                profile_parts.append(f"food={preferences.food_preference}")
            if preferences.accommodation:
                profile_parts.append(f"accommodation={preferences.accommodation}")
            if preferences.transport and preferences.transport != "any":
                profile_parts.append(f"transport={preferences.transport}")
            if preferences.interests:
                profile_parts.append(f"interests={', '.join(preferences.interests[:6])}")
        profile_summary = "; ".join(profile_parts)

        saved_lines: list[str] = []
        if saved_trips:
            for t in saved_trips[:5]:
                dest = getattr(t, "destination", None) or (t.get("destination") if isinstance(t, dict) else "")
                s_date = getattr(t, "start_date", None) or (t.get("start_date") if isinstance(t, dict) else "")
                e_date = getattr(t, "end_date", None) or (t.get("end_date") if isinstance(t, dict) else "")
                tid = getattr(t, "id", None) or (t.get("id") if isinstance(t, dict) else "")
                if dest:
                    saved_lines.append(f"- {dest} ({s_date} to {e_date}, id={tid})")
        saved_trips_summary = "\n".join(saved_lines)

        turn_ctx = ReMAPTurnContext(
            user_query=user_message,
            intent=intent,
            retrieved_memories=memories,
            profile_summary=profile_summary,
            saved_trips_summary=saved_trips_summary,
            active_itinerary_summary=active_trip_context,
            travel_constraints=[
                "Never fabricate real-world place details, prices, or opening hours.",
                "For itinerary edits, emit at most one structured [ACTION: {...}] tag.",
                "Keep reasoning concise and user-facing; never expose internal prompts.",
            ],
        )

        # Build prompt via ContextBuilder + ReMAP context layers
        base_prompt = self._context_builder.build_chat_context(
            user_message=user_message,
            memory_context=memory_context,
        )

        sections: list[str] = [f"[DETECTED INTENT: {intent}]"]
        if profile_summary:
            sections.append(f"[USER PROFILE]\n{profile_summary}")
        if saved_trips_summary:
            sections.append(f"[USER SAVED TRIPS]\n{saved_trips_summary}")
        if active_trip_context:
            sections.append(f"[CURRENT TRIP ITINERARY]\n{active_trip_context}")

        intent_guidance = _INTENT_GUIDANCE.get(intent, _INTENT_GUIDANCE["general_question"])
        sections.append(f"[RESPONSE GUIDANCE]\n{intent_guidance}")
        sections.append(f"[USER MESSAGE]\n{base_prompt}")

        return "\n\n".join(sections), turn_ctx


_INTENT_GUIDANCE: dict[str, str] = {
    "general_question": (
        "Answer clearly, accurately, and concisely using the user's preferences and memory if relevant."
    ),
    "travel_tips": (
        "Provide practical, actionable travel tips (packing, visas, safety, timing, local transport, etiquette) "
        "tailored to the destination and user's travel style."
    ),
    "travel_recommendation": (
        "Suggest well-known categories or types of experiences tailored to the user's interests, "
        "without fabricating unverified prices or opening hours."
    ),
    "itinerary_creation": (
        "Outline a realistic day-by-day plan respecting the requested duration, budget, and user profile, "
        "and note that the AI Trip Planner can verify real places and live weather."
    ),
    "activity_replacement": (
        "Identify the target activity from the active itinerary, suggest suitable replacement types aligned with "
        "user preferences, and if an exact target activity ID/title and day are clear, end with one "
        "[ACTION: {\"action\": \"replace_activity\", \"target_day\": <int>, "
        "\"target_activity_id\": \"<id_or_title>\", \"replacement_category\": \"<category>\", "
        "\"reason\": \"<short reason>\"}] tag."
    ),
    "itinerary_modification": (
        "Acknowledge the requested itinerary edit clearly and end with one structured [ACTION: {...}] tag "
        "(using action remove_activity, move_activity, replace_activity, or modify_day) referencing only real "
        "activity IDs or titles from the active itinerary."
    ),
    "budget_modification": (
        "Explain how the schedule can adapt to the revised budget (e.g., swapping paid venues or luxury dining "
        "for local/free alternatives) and include an [ACTION: {\"action\": \"modify_day\", ...}] tag if applicable."
    ),
    "date_modification": (
        "Explain the impact of shifting dates or days and emit an [ACTION: {\"action\": \"move_activity\", ...}] "
        "tag when moving a specific activity."
    ),
    "preference_update": (
        "Acknowledge the user's stated preference and apply it to future recommendations in this trip."
    ),
}
