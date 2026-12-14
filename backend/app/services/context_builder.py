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

import re
from datetime import timedelta
from typing import Any

from app.cognitive.live_context import CognitiveContext, CognitivePlanningContext
from app.cognitive.memory_engine import MemoryContext
from app.core.token_budget import (
    TokenDiagnostics,
    compute_safe_max_output_tokens,
    estimate_messages_tokens,
    estimate_tokens,
    get_budget_for_model,
    get_budget_for_operation,
)
from app.models.user import UserPreferences
from app.schemas.trip import GenerateItineraryRequest

ITINERARY_MAX_TOKENS = 3200   # Safe completion budget within Groq 8,000 TPM on_demand ceiling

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

# Stage A: Compact trip structure & cluster allocation schema (no lengthy descriptions)
TRIP_STRUCTURE_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "days": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "day_number": {"type": "integer"},
                    "theme": {"type": "string"},
                    "cluster_id": {"type": "string"},
                    "attraction_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "meal_focus": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["day_number", "theme", "cluster_id", "attraction_ids", "meal_focus"],
                "additionalProperties": False,
            },
        },
        "estimated_total_cost": {"type": "number"},
    },
    "required": ["days", "estimated_total_cost"],
    "additionalProperties": False,
}

# Stage B: Compact single-day itinerary JSON schema (backend enriches full metadata)
DAILY_ITINERARY_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "day_number": {"type": "integer"},
        "title": {"type": "string"},
        "activities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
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
                        ],
                    },
                    "meal_type": {"type": ["string", "null"]},
                    "start_time": {"type": "string"},
                    "end_time": {"type": "string"},
                    "description": {"type": "string"},
                    "candidate_id": {"type": "string"},
                },
                "required": [
                    "name",
                    "category",
                    "meal_type",
                    "start_time",
                    "end_time",
                    "description",
                    "candidate_id",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["day_number", "title", "activities"],
    "additionalProperties": False,
}


def build_candidate_alias_map(ctx: CognitivePlanningContext) -> dict[str, Any]:
    """
    Create short deterministic aliases ('A1', 'A2'... / 'R1', 'R2'...) mapped back
    to the verified candidate dicts so staged prompts stay compact while preserving
    100% of backend provenance, coordinates, photos, and metadata.
    """
    attractions = [
        dict(a) for a in (getattr(ctx, "candidate_attractions", None) or [])
        if isinstance(a, dict) and a.get("name")
    ]
    restaurants = [
        dict(r) for r in (getattr(ctx, "candidate_restaurants", None) or [])
        if isinstance(r, dict) and r.get("name")
    ]

    by_alias: dict[str, dict[str, Any]] = {}
    by_place_id: dict[str, dict[str, Any]] = {}
    alias_for_pid: dict[str, str] = {}
    attr_aliases: list[tuple[str, dict[str, Any]]] = []
    rest_aliases: list[tuple[str, dict[str, Any]]] = []

    for idx, cand in enumerate(attractions, 1):
        alias = f"A{idx}"
        cand_copy = dict(cand)
        cand_copy["_alias"] = alias
        cand_copy["_is_meal"] = False
        by_alias[alias] = cand_copy
        attr_aliases.append((alias, cand_copy))
        pid = str(cand.get("place_id") or "")
        if pid:
            by_place_id[pid] = cand_copy
            alias_for_pid[pid] = alias

    for idx, cand in enumerate(restaurants, 1):
        alias = f"R{idx}"
        cand_copy = dict(cand)
        cand_copy["_alias"] = alias
        cand_copy["_is_meal"] = True
        by_alias[alias] = cand_copy
        rest_aliases.append((alias, cand_copy))
        pid = str(cand.get("place_id") or "")
        if pid:
            by_place_id[pid] = cand_copy
            alias_for_pid[pid] = alias

    return {
        "by_alias": by_alias,
        "by_place_id": by_place_id,
        "alias_for_pid": alias_for_pid,
        "attractions": attr_aliases,
        "restaurants": rest_aliases,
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
        *,
        compression_level: str = "normal",
    ) -> tuple[str, str]:
        """
        Full SCIF prompt builder accepting CognitivePlanningContext from
        SCIFOrchestrator with intelligent context compression to respect Groq
        model TPM budgets while preserving destination discovery, SCIF
        personalization, and ReMAP reasoning.

        Never exposes API keys, user IDs, or raw embedding vectors.
        """
        system_prompt = self._planning_system_prompt(compact=(compression_level != "normal"))
        user_prompt = self._build_user_prompt(
            request,
            num_days,
            preferences,
            memory_context,
            include_memory=False,
            include_static_rules=False,
        )

        scif_section, _ = self._build_full_scif_section(
            planning_context,
            compression_level=compression_level,
            preferences=preferences,
        )
        if scif_section:
            user_prompt = user_prompt + "\n\n" + scif_section

        return system_prompt, user_prompt

    def build_planning_prompt_budgeted(
        self,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None = None,
        *,
        model_name: str = "openai/gpt-oss-120b",
        requested_max_tokens: int = ITINERARY_MAX_TOKENS,
        json_schema: dict | None = None,
        start_level: str = "normal",
    ) -> tuple[str, str, int, bool, TokenDiagnostics]:
        """
        Build planning prompt cleanly inside the target model's TPM budget.
        Automatically steps down compression (`normal` -> `compact` -> `minimal`)
        and adjusts `max_output_tokens` + strict schema usage if needed.

        Returns:
            (system_prompt, user_prompt, max_output_tokens, use_strict_schema, TokenDiagnostics)
        """
        budget = get_budget_for_model(model_name, override_max_output=requested_max_tokens)
        levels = ["normal", "compact", "minimal"]
        if start_level in levels:
            levels = levels[levels.index(start_level):]

        chosen_sys = ""
        chosen_usr = ""
        chosen_level = levels[-1]
        chosen_schema = json_schema if budget.supports_json_schema else None
        chosen_sec_tokens = {"candidates": 0, "memory": 0, "weather": 0}
        chosen_out = budget.max_output_tokens
        chosen_in = 0

        for lvl in levels:
            sys_p = self._planning_system_prompt(compact=(lvl != "normal"))
            base_u = self._build_user_prompt(
                request,
                num_days,
                preferences,
                memory_context,
                include_memory=False,
                include_static_rules=False,
            )
            scif_p, sec_tokens = self._build_full_scif_section(
                planning_context,
                compression_level=lvl,
                preferences=preferences,
            )
            usr_p = f"{base_u}\n\n{scif_p}" if scif_p else base_u
            # On minimal level, drop strict json_schema overhead (~220 tokens) to use json_object cleanly
            lvl_schema = (
                json_schema
                if (budget.supports_json_schema and lvl != "minimal")
                else None
            )
            est_in = estimate_messages_tokens(sys_p, usr_p, json_schema=lvl_schema)
            safe_out = compute_safe_max_output_tokens(budget, est_in, requested_max_tokens)

            chosen_sys = sys_p
            chosen_usr = usr_p
            chosen_level = lvl
            chosen_schema = lvl_schema
            chosen_sec_tokens = sec_tokens
            chosen_out = safe_out
            chosen_in = est_in

            if est_in <= budget.max_input_tokens and (est_in + safe_out) <= budget.safe_total_budget:
                break

        diag = TokenDiagnostics(
            model_name=budget.model_name,
            system_prompt_tokens=estimate_tokens(chosen_sys),
            user_prompt_tokens=estimate_tokens(chosen_usr),
            candidate_context_tokens=chosen_sec_tokens["candidates"],
            memory_context_tokens=chosen_sec_tokens["memory"],
            weather_context_tokens=chosen_sec_tokens["weather"],
            total_estimated_input_tokens=chosen_in,
            max_output_tokens=chosen_out,
            compression_level=chosen_level,
            tpm_limit=budget.tpm_limit,
            safe_total_budget=budget.safe_total_budget,
        )
        return chosen_sys, chosen_usr, chosen_out, chosen_schema is not None, diag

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
    def _planning_system_prompt(*, compact: bool = False) -> str:
        if compact:
            return (
                "You are SmartTrip AI's itinerary intent planner. Output ONLY valid JSON matching "
                "keys {days:[{day_number,title,activities:[{time,slot_intent,place_query,place_type_hint,"
                "category,meal_type,food_query,estimated_cost,preferred_duration_minutes,reason}]}],"
                "estimated_total_cost}.\n"
                "Rules: (1) Anchor place_query/food_query on distinct places from VERIFIED CANDIDATE PLACES "
                "when provided; never repeat a place across days. "
                "(2) Full day: 6-8 items = 3-5 genuine attractions (sights/culture/nature/shopping/adventure) "
                "+ 1 breakfast + 1 lunch + 1 dinner (category='meal'); scale half-days. "
                "(3) Never map restaurants to sights, never fabricate addresses/coords/ratings/hours, "
                "and add airport transfers only if transport='flight'. Keep times chronological and cluster nearby stops."
            )
        return (
            "You are the itinerary planning component of SmartTrip AI. "
            "Output a PLANNING INTENT JSON — Places API verifies exact details afterward.\n\n"
            "RULES:\n"
            "1. Anchor place_query/food_query on distinct real places from VERIFIED CANDIDATE PLACES "
            "when provided; never invent addresses, coordinates, ratings, or opening hours.\n"
            "2. Full day density: 6-8 items = 3-5 attractions (sights|culture|nature|shopping|adventure) "
            "+ 1 breakfast + 1 lunch + 1 dinner (category='meal'). Scale half-days. Never repeat places across days.\n"
            "3. Category mapping: meals/cafes->'meal'; beach/viewpoint/landmark->'sights'; "
            "monument/temple/museum->'culture'; park/garden/waterfall->'nature'; market/mall->'shopping'; zoo/trek->'adventure'.\n"
            "4. Transport is a hard constraint: add airport/flight transfer ONLY when transport='flight'.\n"
            "5. Treat weather, opening hours, and SCIF constraints as hard rules; group nearby places in chronological order "
            "(~08:30 breakfast, 2 morning stops, ~01:00 lunch, 1-2 afternoon stops, ~04:30 viewpoint/market, ~07:30 dinner).\n\n"
            "JSON shape: {\"days\":[{\"day_number\":1,\"title\":\"string\",\"activities\":[{"
            "\"time\":\"09:00 AM\",\"slot_intent\":\"short intent\",\"place_query\":\"place + city\","
            "\"place_type_hint\":\"google_type\",\"category\":\"sights|culture|nature|shopping|adventure|meal|transport|rest\","
            "\"meal_type\":\"breakfast|lunch|dinner|null\",\"food_query\":\"cuisine query|null\","
            "\"estimated_cost\":0.0,\"preferred_duration_minutes\":90,\"reason\":\"1 short sentence\"}]}],"
            "\"estimated_total_cost\":0.0}"
        )

    @staticmethod
    def _build_user_prompt(
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        memory_context: MemoryContext | None,
        risk_note: str = "",
        *,
        include_memory: bool = True,
        include_static_rules: bool = True,
    ) -> str:
        lines = [
            f"Destination: {request.destination}",
            f"Duration: {num_days} days ({request.start_date} to {request.end_date})",
            f"Travelers: {getattr(request, 'num_travelers', 1) or 1} | Budget: {request.budget} {request.currency} | Style: {request.travel_style} | Transport: {request.transport or 'any'}",
            f"Interests: {', '.join(request.interests) if request.interests else 'general sightseeing'}",
        ]
        if getattr(request, "starting_location", None):
            lines.append(f"From: {request.starting_location}")
        effective_accommodation = getattr(request, "accommodation_preference", None) or preferences.accommodation
        effective_food = getattr(request, "food_preference", None) or preferences.food_preference
        pref_bits: list[str] = []
        if effective_accommodation:
            pref_bits.append(f"stay={effective_accommodation}")
        if effective_food and effective_food != "no_preference":
            pref_bits.append(f"food={effective_food}")
        if preferences.interests:
            pref_bits.append(f"profile_interests={', '.join(preferences.interests[:5])}")
        if preferences.transport and preferences.transport != "any" and request.transport == "any":
            pref_bits.append(f"preferred_transport={preferences.transport}")
        if pref_bits:
            lines.append("Preferences: " + "; ".join(pref_bits))

        if include_memory and memory_context is not None:
            mem_text = memory_context.as_prompt_context(compact=True)
            if mem_text:
                lines.append(f"Memory: {mem_text}")
        if risk_note:
            lines.append(f"Risk note: {risk_note}")
        if include_static_rules:
            lines.append(
                "Plan exactly the requested days with 3-5 non-repeated attractions and meals/day in chronological cluster order."
            )
        return "\n".join(lines)

    @staticmethod
    def _select_balanced_candidates(
        attractions: list[dict[str, Any]],
        restaurants: list[dict[str, Any]],
        *,
        num_days: int,
        compression_level: str,
        geo_clusters: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """
        Rank & select a balanced, high-signal candidate pool for the LLM prompt:
        preserves iconic/major verified landmarks, category diversity, and cluster coverage
        while leaving surplus candidates & rejected POIs in backend memory.
        """
        tier_rank = {"iconic": 0, "major": 1, "secondary": 2, "local_recreation": 3, "low_value_or_generic": 4}
        if compression_level == "minimal":
            attr_limit = min(9, max(5, num_days * 2 + 1))
            rest_limit = min(4, max(3, num_days + 1))
        elif compression_level == "compact":
            attr_limit = min(13, max(7, num_days * 3 + 1))
            rest_limit = min(6, max(4, num_days * 2))
        else:
            attr_limit = min(18, max(8, num_days * 4 + 2))
            rest_limit = min(9, max(5, num_days * 2 + 1))

        cluster_names_priority: set[str] = set()
        for cl in geo_clusters[:max(num_days, 4)]:
            if isinstance(cl, dict):
                for nm in (cl.get("places") or [])[:3]:
                    cluster_names_priority.add(str(nm).lower().strip())

        def _attr_key(p: dict[str, Any]) -> tuple[int, int, int, float]:
            src_prio = 0 if p.get("source") == "google" else 1
            t_prio = tier_rank.get(str(p.get("tourism_tier") or "secondary"), 2)
            in_cl = 0 if str(p.get("name") or "").lower().strip() in cluster_names_priority else 1
            sc = float(p.get("tourism_score") or (p.get("rating") or 0.0) / 5.0)
            return (src_prio, t_prio, in_cl, -sc)

        sorted_attrs = sorted(
            [a for a in attractions if isinstance(a, dict) and a.get("name")],
            key=_attr_key,
        )
        # Round-robin pick across categories first to protect diversity without losing icons
        selected_attrs: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        by_cat: dict[str, list[dict[str, Any]]] = {}
        for a in sorted_attrs:
            cat = str(a.get("category") or "sights").lower()
            by_cat.setdefault(cat, []).append(a)
        while len(selected_attrs) < attr_limit and any(by_cat.values()):
            for cat in list(by_cat.keys()):
                bucket = by_cat[cat]
                while bucket:
                    cand = bucket.pop(0)
                    nm_key = str(cand.get("name") or "").lower().strip()
                    if nm_key and nm_key not in seen_names:
                        seen_names.add(nm_key)
                        selected_attrs.append(cand)
                        break
                if len(selected_attrs) >= attr_limit:
                    break

        sorted_rests = sorted(
            [r for r in restaurants if isinstance(r, dict) and r.get("name")],
            key=lambda r: (
                0 if r.get("source") == "google" else 1,
                -float(r.get("rating") or 0.0),
            ),
        )[:rest_limit]

        return selected_attrs, sorted_rests

    @staticmethod
    def _compact_hours_hint(
        raw_hours: Any,
        *,
        target_date: Any = None,
        special_days: Any = None,
        opening_periods: Any = None,
        business_status: Any = None,
    ) -> str:
        if target_date is not None:
            try:
                from app.cognitive.live_context_engine import parse_open_intervals_for_date

                parsed = parse_open_intervals_for_date(
                    str(raw_hours) if raw_hours else None,
                    target_date,
                    special_days=special_days if isinstance(special_days, list) else None,
                    opening_periods=opening_periods if isinstance(opening_periods, list) else None,
                    business_status=str(business_status) if business_status else None,
                )
                if parsed.get("closed_all_day") is True:
                    return f"CLOSED:{parsed.get('availability_status') or 'Closed'}"
                if parsed.get("intervals"):
                    return str(parsed.get("formatted_windows") or "")
                return "hours:unavailable"
            except Exception:
                pass
        s = str(raw_hours or "").strip()
        if not s:
            return ""
        if "24 hours" in s.lower():
            return "24h"
        if len(s) <= 24:
            return s
        # Extract ALL time intervals from the first weekday line when no date was given
        first_line = s.split(";", 1)[0]
        matches = re.findall(
            r"\d{1,2}(?::\d{2})?\s*(?:AM|PM)?\s*[-–]\s*\d{1,2}(?::\d{2})?\s*(?:AM|PM)?",
            first_line,
            re.I,
        )
        return ", ".join(matches) if matches else ""

    @classmethod
    def _build_full_scif_section(
        cls,
        ctx: CognitivePlanningContext,
        *,
        compression_level: str = "normal",
        preferences: UserPreferences | None = None,
    ) -> tuple[str, dict[str, int]]:
        """
        Build a compressed, non-duplicated SCIF context section.
        Returns (section_text, {"candidates": tok, "memory": tok, "weather": tok}).
        """
        lines: list[str] = []
        sec_tokens = {"candidates": 0, "memory": 0, "weather": 0}

        # --- 1. Weather (only when available; omit when unavailable) ---
        live = ctx.live_context
        weather_lines: list[str] = []
        for d, snap in sorted(live.weather_by_date.items()):
            if snap.status == "available":
                temp_str = (
                    f" {snap.temperature_min:.0f}-{snap.temperature_max:.0f}C"
                    if snap.temperature_max is not None and snap.temperature_min is not None
                    else ""
                )
                rain_str = (
                    f" rain:{int(snap.rain_probability * 100)}%"
                    if snap.rain_probability is not None
                    else ""
                )
                weather_lines.append(f"  {d.strftime('%b %d')}: {snap.condition}{temp_str}{rain_str}")

        if weather_lines:
            w_block = ["=== WEATHER (open-meteo) ===", *weather_lines[:max(ctx.num_days, 5)]]
            sec_tokens["weather"] = estimate_tokens("\n".join(w_block))
            lines.extend(w_block)

        # --- 2. Budget & Essential Constraints (deduplicated) ---
        if ctx.budget_context:
            bc = ctx.budget_context
            lines.append(
                f"=== BUDGET ({bc.tier}) === {bc.currency} {bc.total_budget:.0f} total | "
                f"{bc.daily_budget:.0f}/day (meals ~{bc.meal_budget_per_day:.0f}, activities ~{bc.activity_budget_per_day:.0f})"
            )

        max_constraints = 3 if compression_level == "minimal" else (5 if compression_level == "compact" else 8)
        all_constraints = ctx.all_constraints()
        if all_constraints:
            seen_c: set[str] = set()
            comp_constraints: list[str] = []
            # Prioritize negative / safety / transport / dietary hard rules first
            prioritized = sorted(
                all_constraints,
                key=lambda c: 0 if any(k in c.lower() for k in ("avoid", "never", "must", "vegetarian", "vegan", "halal", "jain", "transport", "rain", "budget")) else 1,
            )
            for c in prioritized:
                c_clean = str(c).strip()
                if not c_clean:
                    continue
                c_short = c_clean[:140] if compression_level != "normal" else c_clean[:190]
                if c_short.lower() not in seen_c:
                    seen_c.add(c_short.lower())
                    comp_constraints.append(f"- {c_short}")
                if len(comp_constraints) >= max_constraints:
                    break
            if comp_constraints:
                lines.append("=== CONSTRAINTS ===")
                lines.extend(comp_constraints)

        # --- 3. Geographical Clusters ---
        geo_clusters = getattr(ctx, "geo_clusters", None) or []
        cluster_cap = 2 if compression_level == "minimal" else (3 if compression_level == "compact" else 5)
        if geo_clusters:
            cl_lines: list[str] = ["=== GEO CLUSTERS (1 area/day) ==="]
            for cl in geo_clusters[:cluster_cap]:
                if not isinstance(cl, dict):
                    continue
                places_preview = ", ".join(cl.get("places", [])[: (4 if compression_level == "minimal" else 5)])
                if places_preview:
                    cl_lines.append(f"  D{cl.get('suggested_day', 1)}: {places_preview}")
            if len(cl_lines) > 1:
                lines.extend(cl_lines)

        # --- 4. Verified Candidate Places (compressed representation) ---
        cand_attractions = getattr(ctx, "candidate_attractions", None) or []
        cand_restaurants = getattr(ctx, "candidate_restaurants", None) or []
        sel_attrs, sel_rests = cls._select_balanced_candidates(
            cand_attractions,
            cand_restaurants,
            num_days=getattr(ctx, "num_days", 1),
            compression_level=compression_level,
            geo_clusters=geo_clusters,
        )
        if sel_attrs or sel_rests:
            places_provider = getattr(ctx, "places_provider_used", "google") or "google"
            cand_lines: list[str] = [
                f"=== VERIFIED CANDIDATE PLACES ({places_provider}) ==="
            ]
            for p in sel_attrs:
                name = str(p.get("name") or "").strip()
                cat = str(p.get("category") or "sights")
                prov = str(p.get("source") or "google")
                ver = "verified" if (p.get("verification") or {}).get("identity_verified", prov == "google") else "loc_match"
                tier = str(p.get("tourism_tier") or "major")
                coords = (
                    f"{float(p['lat']):.3f},{float(p['lon']):.3f}"
                    if p.get("lat") is not None and p.get("lon") is not None
                    else ""
                )
                tags = [cat, tier, prov, ver]
                if coords:
                    tags.append(coords)
                if p.get("rating") is not None and compression_level == "normal":
                    tags.append(f"{float(p['rating']):.1f}*")
                if p.get("place_id") and compression_level == "normal":
                    tags.append(f"id:{p['place_id']}")
                hrs = cls._compact_hours_hint(p.get("opening_hours")) if compression_level == "normal" else ""
                desc = f" | {hrs}" if hrs else ""
                cand_lines.append(f"A: {name} [{'|'.join(tags)}]{desc}")

            for r in sel_rests:
                name = str(r.get("name") or "").strip()
                prov = str(r.get("source") or "google")
                ver = "verified" if (r.get("verification") or {}).get("identity_verified", prov == "google") else "loc_match"
                coords = (
                    f"{float(r['lat']):.3f},{float(r['lon']):.3f}"
                    if r.get("lat") is not None and r.get("lon") is not None
                    else ""
                )
                r_tags = ["meal", prov, ver]
                if coords:
                    r_tags.append(coords)
                if r.get("rating") is not None and compression_level == "normal":
                    r_tags.append(f"{float(r['rating']):.1f}*")
                cand_lines.append(f"R: {name} [{'|'.join(r_tags)}]")

            sec_tokens["candidates"] = estimate_tokens("\n".join(cand_lines))
            lines.extend(cand_lines)

        # --- 5. Memory & Negative Preferences Summary (compressed, no conversation history) ---
        mem_bits: list[str] = []
        disliked_cats = list(getattr(preferences, "disliked_categories", None) or []) if preferences else []
        if disliked_cats:
            mem_bits.append(f"Avoid: {', '.join(disliked_cats[:5])}")
        if ctx.memory_summary:
            mem_char_cap = 120 if compression_level == "minimal" else (180 if compression_level == "compact" else 280)
            cleaned_mem = re.sub(r"\s+", " ", ctx.memory_summary).strip()
            mem_bits.append(cleaned_mem[:mem_char_cap])
        if mem_bits:
            m_block = "=== USER MEMORY ===\n" + " | ".join(mem_bits)
            sec_tokens["memory"] = estimate_tokens(m_block)
            lines.append(m_block)

        if not lines:
            return "", sec_tokens

        return "\n".join(lines), sec_tokens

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

    # ------------------------------------------------------------------
    # Staged Generation Prompts (Stage A: Structure, Stage B: Per-Day)
    # ------------------------------------------------------------------

    def build_trip_structure_prompt(
        self,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        num_days: int,
        preferences: UserPreferences,
        candidate_aliases: dict[str, Any],
        *,
        model_name: str = "openai/gpt-oss-120b",
        compression_level: str = "normal",
        concise_retry: bool = False,
        override_max_tokens: int | None = None,
    ) -> tuple[str, str, int, bool, TokenDiagnostics]:
        """Stage A prompt: allocate disjoint VERIFIED CANDIDATE PLACES across days."""
        budget = get_budget_for_operation(model_name, "trip_structure")
        if concise_retry:
            sys_p = (
                "Return compact JSON ONLY: "
                "{days:[{day_number,theme,cluster_id,attraction_ids,meal_focus}],estimated_total_cost}. "
                "3-4 unique attraction IDs per day from VERIFIED CANDIDATE PLACES. No extra prose."
            )
        else:
            sys_p = (
                "You are SmartTrip AI's Stage-A Trip Architect. Output ONLY valid JSON matching "
                "{days:[{day_number,theme,cluster_id,attraction_ids,meal_focus}],estimated_total_cost}.\n"
                "Rules: Allocate 3-5 unique attraction candidate IDs from VERIFIED CANDIDATE PLACES "
                "per city day grouped by GEO CLUSTERS. Dedicate a separate day for any [EXCURSION] "
                "destination (1-2 excursion stops only); NEVER mix distant excursions into packed city days. "
                "Never repeat attraction_ids across days. No descriptions or invented places."
            )

        attrs: list[tuple[str, dict[str, Any]]] = [
            (al, p) for al, p in (candidate_aliases.get("attractions") or [])
            if str(p.get("business_status") or "").upper() not in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY")
        ]
        cap = 16 if (compression_level == "minimal" or concise_retry) else (22 if compression_level == "compact" else 28)
        # Preserve diversity & iconic first (already ranked), flagging closed trip days
        pool_lines: list[str] = ["=== VERIFIED CANDIDATE PLACES (IDs for attraction_ids) ==="]
        try:
            from app.cognitive.live_context_engine import parse_open_intervals_for_date
        except Exception:
            parse_open_intervals_for_date = None  # type: ignore[assignment]
        for alias, p in attrs[:cap]:
            tier = str(p.get("tourism_tier") or "major")
            cat = str(p.get("category") or "sights")
            prov = str(p.get("source") or "google")
            exc_tag = f"|EXCURSION~{p.get('distance_from_center_km', 35)}km" if p.get("is_excursion") else ""
            closed_note = ""
            if parse_open_intervals_for_date is not None and (p.get("opening_hours") or p.get("special_days")):
                closed_days: list[str] = []
                for d_i in range(max(1, min(num_days, 10))):
                    dt = request.start_date + timedelta(days=d_i)
                    parsed_d = parse_open_intervals_for_date(
                        p.get("opening_hours"),
                        dt,
                        special_days=p.get("special_days"),
                        opening_periods=p.get("opening_periods"),
                        business_status=p.get("business_status"),
                    )
                    if parsed_d.get("closed_all_day") is True:
                        closed_days.append(f"Day{d_i + 1}")
                if closed_days:
                    closed_note = f"|closed:{','.join(closed_days)}"
            pool_lines.append(f"{alias}: {p['name']} [{cat}|{tier}|{prov}{exc_tag}{closed_note}]")

        clusters = getattr(planning_context, "geo_clusters", None) or []
        cl_lines: list[str] = []
        alias_for_pid = candidate_aliases.get("alias_for_pid") or {}
        if clusters:
            cl_lines.append("=== GEO CLUSTERS ===")
            for cl in clusters[:6]:
                if not isinstance(cl, dict):
                    continue
                pids = [alias_for_pid.get(pid, pid) for pid in (cl.get("place_ids") or [])[:5]]
                names = cl.get("places") or []
                preview = ", ".join(pids or names[:5])
                if preview:
                    cl_lines.append(f"{cl.get('cluster_id', 'cluster')}: {preview}")

        scif_bits: list[str] = []
        if planning_context.budget_context:
            bc = planning_context.budget_context
            scif_bits.append(f"Budget: {bc.currency} {bc.total_budget:.0f} ({bc.tier}, {bc.daily_budget:.0f}/day)")
        if request.interests:
            scif_bits.append(f"Interests: {', '.join(request.interests[:6])}")
        if getattr(preferences, "disliked_categories", None):
            scif_bits.append(f"Avoid: {', '.join(preferences.disliked_categories[:4])}")
        if planning_context.memory_summary and compression_level != "minimal":
            scif_bits.append(f"Memory: {re.sub(r'\\s+', ' ', planning_context.memory_summary)[:160]}")

        sections = [
            f"Destination: {request.destination} | Days: {num_days} ({request.start_date} to {request.end_date}) | Style: {request.travel_style} | Transport: {request.transport or 'any'}",
            *scif_bits,
            *cl_lines,
            *pool_lines,
        ]
        usr_p = "\n".join(s for s in sections if s)
        use_schema = budget.supports_json_schema and compression_level != "minimal" and not concise_retry
        schema_arg = TRIP_STRUCTURE_JSON_SCHEMA if use_schema else None
        est_in = estimate_messages_tokens(sys_p, usr_p, json_schema=schema_arg)
        desired_out = max(budget.max_output_tokens, int(override_max_tokens or 0))
        if override_max_tokens and override_max_tokens > budget.max_output_tokens:
            avail = max(budget.min_output_tokens, budget.safe_total_budget - est_in - 100)
            max_out = max(256, min(desired_out, budget.model_max_output_tokens, avail))
        else:
            max_out = compute_safe_max_output_tokens(budget, est_in, desired_out)
        cand_tok = estimate_tokens("\n".join(pool_lines))
        scif_tok = estimate_tokens("\n".join(scif_bits))

        diag = TokenDiagnostics(
            model_name=budget.model_name,
            operation="trip_structure",
            stage_name="STAGE_A_TRIP_STRUCTURE",
            system_prompt_tokens=estimate_tokens(sys_p),
            user_prompt_tokens=estimate_tokens(usr_p),
            candidate_context_tokens=cand_tok,
            scif_context_tokens=scif_tok,
            remap_context_tokens=estimate_tokens("\n".join(cl_lines)),
            memory_context_tokens=estimate_tokens(planning_context.memory_summary[:160]) if planning_context.memory_summary else 0,
            weather_context_tokens=0,
            total_estimated_input_tokens=est_in,
            expected_output_tokens=min(max_out, max(320, num_days * 110)),
            max_output_tokens=max_out,
            total_request_tokens=est_in + max_out,
            compression_level="concise_retry" if concise_retry else compression_level,
            tpm_limit=budget.tpm_limit,
            safe_total_budget=budget.safe_total_budget,
        )
        return sys_p, usr_p, max_out, use_schema, diag

    def build_daily_planning_prompt(
        self,
        planning_context: CognitivePlanningContext,
        request: GenerateItineraryRequest,
        day_number: int,
        day_date,
        day_structure: dict[str, Any],
        preferences: UserPreferences,
        candidate_aliases: dict[str, Any],
        *,
        exclude_candidate_ids: set[str] | None = None,
        model_name: str = "openai/gpt-oss-120b",
        compression_level: str = "normal",
        concise_retry: bool = False,
        override_max_tokens: int | None = None,
        part_scope: str = "",
    ) -> tuple[str, str, int, bool, TokenDiagnostics]:
        """
        Stage B prompt: generates ONE compact validated day using ONLY that day's
        allocated attractions + backup attractions + meals from VERIFIED CANDIDATE PLACES.
        """
        budget = get_budget_for_operation(model_name, "daily_itinerary")
        max_acts = 4 if part_scope else (6 if concise_retry else 8)
        scope_rule = ""
        if part_scope == "morning":
            scope_rule = "Generate MORNING + LUNCH only (08:00-14:00, max 4 items: breakfast, 2 attractions, lunch). "
        elif part_scope == "afternoon":
            scope_rule = "Generate AFTERNOON + DINNER only (14:00-21:30, max 4 items: 2 attractions, dinner). "
        sys_p = (
            "You are SmartTrip AI's Daily Planner. Output ONLY valid JSON matching "
            "{day_number,title,activities:[{name,category,meal_type,start_time,end_time,description,candidate_id}]}.\n"
            f"Rules: {scope_rule}Plan Day {day_number} ({day_date.strftime('%A')} {day_date.isoformat()}) ONLY "
            f"(up to {max_acts} items total: 3-5 attractions from "
            "VERIFIED CANDIDATE PLACES + 3 DIFFERENT restaurants for breakfast, lunch, dinner category='meal'). "
            "Pick DISTINCT restaurants (never repeat any restaurant within this day or from prior days). "
            "AVAILABILITY CONSTRAINT: Only schedule attractions and restaurants INSIDE their open windows listed for "
            f"{day_date.strftime('%A')}; arrive >= open_time and depart <= close_time (allow 60-90 min per attraction, "
            "never start before opening time or finish past closing time). "
            "Use exact candidate_id from list below; set start_time/end_time in 24h HH:MM chronological order; "
            "write concise factual 1-2 sentence descriptions highlighting what visitors experience (never invent history); "
            f"transport='{request.transport or 'any'}' (no airport transfer unless 'flight')."
        )

        by_alias: dict[str, dict[str, Any]] = candidate_aliases.get("by_alias") or {}
        by_pid: dict[str, dict[str, Any]] = candidate_aliases.get("by_place_id") or {}
        all_attrs: list[tuple[str, dict[str, Any]]] = list(candidate_aliases.get("attractions") or [])
        all_rests: list[tuple[str, dict[str, Any]]] = list(candidate_aliases.get("restaurants") or [])
        excluded = exclude_candidate_ids or set()

        from app.cognitive.live_context_engine import parse_open_intervals_for_date

        def _is_confirmed_closed_on_day(cand: dict[str, Any]) -> bool:
            parsed = parse_open_intervals_for_date(
                cand.get("opening_hours"),
                day_date,
                special_days=cand.get("special_days"),
                opening_periods=cand.get("opening_periods"),
                business_status=cand.get("business_status"),
            )
            return parsed.get("closed_all_day") is True

        assigned_aliases: list[str] = []
        for raw_id in (day_structure.get("attraction_ids") or []):
            resolved_al = None
            if raw_id in by_alias:
                resolved_al = raw_id
            elif raw_id in by_pid:
                resolved_al = str(by_pid[raw_id]["_alias"])
            if resolved_al and not _is_confirmed_closed_on_day(by_alias[resolved_al]):
                assigned_aliases.append(resolved_al)

        # Include assigned open attractions + unused open non-excursion backups
        day_attr_pairs: list[tuple[str, dict[str, Any]]] = [
            (al, by_alias[al]) for al in assigned_aliases if al in by_alias
        ]
        day_has_excursion = any(bool(cand.get("is_excursion")) for _, cand in day_attr_pairs)
        backups_needed = 0 if (concise_retry or day_has_excursion) else max(2, 4 - len(day_attr_pairs))
        for al, cand in all_attrs:
            if backups_needed <= 0:
                break
            pid = str(cand.get("place_id") or "")
            if (
                al not in assigned_aliases
                and al not in excluded
                and pid not in excluded
                and not cand.get("is_excursion")
                and not _is_confirmed_closed_on_day(cand)
            ):
                day_attr_pairs.append((al, cand))
                backups_needed -= 1

        # Compute day centroid for proximity-aware restaurant rotation
        pts = [
            (float(p["lat"]), float(p["lon"]))
            for _, p in day_attr_pairs
            if isinstance(p.get("lat"), (int, float)) and isinstance(p.get("lon"), (int, float))
        ]
        c_lat = sum(x[0] for x in pts) / len(pts) if pts else planning_context.lat
        c_lon = sum(x[1] for x in pts) / len(pts) if pts else planning_context.lon

        rest_cap = 4 if concise_retry or compression_level == "minimal" else 8
        unused_rests = [
            (al, r) for al, r in all_rests
            if al not in excluded
            and str(r.get("place_id") or "") not in excluded
            and not _is_confirmed_closed_on_day(r)
        ]
        if len(unused_rests) < 3:
            unused_rests = [
                (al, r) for al, r in all_rests
                if al not in excluded and str(r.get("place_id") or "") not in excluded
            ]
        # Prefer restaurants nearest this day's attractions, breaking ties by rotated pool order
        if c_lat is not None and c_lon is not None and len(unused_rests) > rest_cap:
            def _rest_sort_key(pair: tuple[str, dict[str, Any]]) -> tuple[float, int]:
                r = pair[1]
                r_lat, r_lon = r.get("lat"), r.get("lon")
                if isinstance(r_lat, (int, float)) and isinstance(r_lon, (int, float)):
                    d = ((float(r_lat) - float(c_lat)) ** 2 + (float(r_lon) - float(c_lon)) ** 2) ** 0.5
                    return (round(d * 111.0, 1), 0)
                return (999.0, 1)
            unused_rests = sorted(unused_rests, key=_rest_sort_key)

        day_rest_pairs = unused_rests[:rest_cap]
        if len(day_rest_pairs) < 3 and all_rests:
            # Rotated slice across open pool first when unused pool is exhausted
            open_rests = [(al, r) for al, r in all_rests if not _is_confirmed_closed_on_day(r)] or all_rests
            offset = ((day_number - 1) * 3) % len(open_rests)
            rotated = open_rests[offset:] + open_rests[:offset]
            seen_al = {al for al, _ in day_rest_pairs}
            for al, r in rotated:
                if al not in seen_al:
                    day_rest_pairs.append((al, r))
                    seen_al.add(al)
                if len(day_rest_pairs) >= rest_cap:
                    break

        cand_lines: list[str] = [f"=== VERIFIED CANDIDATE PLACES ({day_date.strftime('%A')} {day_date.isoformat()}) ==="]
        for al, p in day_attr_pairs:
            cat = str(p.get("display_category") or p.get("category") or "sights")
            prov = str(p.get("source") or "google")
            ver = "verified" if (p.get("verification") or {}).get("identity_verified", prov == "google") else "loc_match"
            tier = str(p.get("tourism_tier") or "major")
            hrs = self._compact_hours_hint(
                p.get("opening_hours"),
                target_date=day_date,
                special_days=p.get("special_days"),
                opening_periods=p.get("opening_periods"),
                business_status=p.get("business_status"),
            )
            hrs_bit = f" | {hrs}" if hrs else ""
            exc_bit = f" | EXCURSION~{p.get('distance_from_center_km')}km" if p.get("is_excursion") else ""
            cand_lines.append(f"{al}: {p['name']} [{cat}|{tier}|{ver}{exc_bit}]{hrs_bit}")
        for al, r in day_rest_pairs:
            prov = str(r.get("source") or "google")
            ver = "verified" if (r.get("verification") or {}).get("identity_verified", prov == "google") else "loc_match"
            price_bit = f"|{r['price_range']}" if r.get("price_range") else ""
            hrs = self._compact_hours_hint(
                r.get("opening_hours"),
                target_date=day_date,
                special_days=r.get("special_days"),
                opening_periods=r.get("opening_periods"),
                business_status=r.get("business_status"),
            )
            hrs_bit = f" | {hrs}" if hrs else ""
            cand_lines.append(f"{al}: {r['name']} [meal|{ver}{price_bit}]{hrs_bit}")

        # Day-specific weather ONLY if available (omit completely if unavailable)
        w_line = ""
        live = planning_context.live_context
        snap = live.weather_by_date.get(day_date) if live else None
        if snap is not None and snap.status == "available":
            t_s = f" {snap.temperature_min:.0f}-{snap.temperature_max:.0f}C" if snap.temperature_max is not None and snap.temperature_min is not None else ""
            r_s = f" rain:{int(snap.rain_probability * 100)}%" if snap.rain_probability is not None else ""
            w_line = f"Weather ({day_date.strftime('%b %d')}): {snap.condition}{t_s}{r_s}"

        scif_lines: list[str] = []
        if planning_context.budget_context:
            bc = planning_context.budget_context
            scif_lines.append(f"Daily budget: ~{bc.currency} {bc.daily_budget:.0f} ({bc.tier})")
        eff_food = getattr(request, "food_preference", None) or preferences.food_preference
        if eff_food and eff_food != "no_preference":
            scif_lines.append(f"Food: {eff_food}")
        if getattr(preferences, "disliked_categories", None):
            scif_lines.append(f"Avoid: {', '.join(preferences.disliked_categories[:4])}")
        if planning_context.memory_summary and compression_level != "minimal" and not concise_retry:
            scif_lines.append(f"Prefs: {re.sub(r'\\s+', ' ', planning_context.memory_summary)[:140]}")

        theme = str(day_structure.get("theme") or f"Exploring {request.destination}")
        user_parts = [
            f"Destination: {request.destination} | Day {day_number} ({day_date.isoformat()}) | Theme: {theme} | Interests: {', '.join(request.interests[:5]) or 'sightseeing'}",
            *([w_line] if w_line else []),
            *scif_lines,
            *cand_lines,
        ]
        if concise_retry:
            user_parts.append("IMPORTANT: Keep output ultra-concise (5-6 items max, <=10 word descriptions).")

        usr_p = "\n".join(user_parts)
        use_schema = budget.supports_json_schema and compression_level != "minimal" and not concise_retry
        schema_arg = DAILY_ITINERARY_JSON_SCHEMA if use_schema else None
        est_in = estimate_messages_tokens(sys_p, usr_p, json_schema=schema_arg)
        desired_out = max(budget.max_output_tokens, int(override_max_tokens or 0))
        if override_max_tokens and override_max_tokens > budget.max_output_tokens:
            avail = max(budget.min_output_tokens, budget.safe_total_budget - est_in - 100)
            max_out = max(256, min(desired_out, budget.model_max_output_tokens, avail))
        else:
            max_out = compute_safe_max_output_tokens(budget, est_in, desired_out)

        diag = TokenDiagnostics(
            model_name=budget.model_name,
            operation="daily_itinerary",
            stage_name=f"STAGE_B_DAY_{day_number}" + (f"_{part_scope.upper()}" if part_scope else ""),
            system_prompt_tokens=estimate_tokens(sys_p),
            user_prompt_tokens=estimate_tokens(usr_p),
            candidate_context_tokens=estimate_tokens("\n".join(cand_lines)),
            scif_context_tokens=estimate_tokens("\n".join(scif_lines)),
            remap_context_tokens=estimate_tokens(theme),
            memory_context_tokens=estimate_tokens(planning_context.memory_summary[:140]) if planning_context.memory_summary else 0,
            weather_context_tokens=estimate_tokens(w_line),
            total_estimated_input_tokens=est_in,
            expected_output_tokens=min(max_out, 550 if (concise_retry or part_scope) else 850),
            max_output_tokens=max_out,
            total_request_tokens=est_in + max_out,
            compression_level="minimal" if concise_retry else compression_level,
            tpm_limit=budget.tpm_limit,
            safe_total_budget=budget.safe_total_budget,
        )
        return sys_p, usr_p, max_out, use_schema, diag
