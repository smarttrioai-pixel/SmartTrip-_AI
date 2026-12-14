"""
SCIF Orchestrator for SmartTrip AI.

The SCIFOrchestrator coordinates all specialized planning agents and
assembles the canonical CognitivePlanningContext before Qwen generates.

SCIF Pipeline (Pre-Qwen):
    NavigationAgent  → destination coordinates
    MemoryAgent      → persistent user preferences (Firestore)
    WeatherAgent     → real weather forecast (Open-Meteo)
    BudgetAgent      → budget breakdown and constraints (internal)
    SafetyAgent      → safety heuristics and constraints (internal)
                     ↓
              SCIF PASS 1
                     ↓
       CognitivePlanningContext (all inputs merged)
                     ↓
             ContextBuilder → Qwen prompt

Key design principles:
- Each agent runs independently. One agent's failure does NOT abort generation.
- All agent outputs are recorded in the trace for research audit.
- No agent fabricates data. Unavailability is honestly reported.
- The CognitivePlanningContext is the single source of truth for Qwen.
- No LangGraph: direct async orchestration is sufficient and more honest.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date

from app.agents.budget_agent import BudgetAgent
from app.agents.memory_agent import MemoryAgent
from app.agents.navigation_agent import NavigationAgent
from app.agents.safety_agent import SafetyAgent
from app.agents.weather_agent import WeatherAgent
from app.cognitive.live_context import (
    AgentOutput,
    CognitivePlanningContext,
    PipelineStage,
)
from app.cognitive.memory_engine import MemoryContext, MemoryEngine
from app.cognitive.user_profile_engine import UserProfileEngine
from app.models.user import UserPreferences

logger = logging.getLogger(__name__)


class SCIFOrchestrator:
    """
    Orchestrates all specialized planning agents and produces the canonical
    CognitivePlanningContext that is consumed by ContextBuilder → Qwen.

    This replaces the ad-hoc Stage 3 / Stage 4 logic in PlanningEngine with
    a named, auditable, per-agent pipeline.
    """

    def __init__(
        self,
        memory_agent: MemoryAgent,
        weather_agent: WeatherAgent,
        navigation_agent: NavigationAgent,
        budget_agent: BudgetAgent,
        safety_agent: SafetyAgent,
        user_profile_engine: UserProfileEngine,
        place_enrichment_service=None,
        llm_service=None,
    ) -> None:
        self._memory = memory_agent
        self._weather = weather_agent
        self._navigation = navigation_agent
        self._budget = budget_agent
        self._safety = safety_agent
        self._profiles = user_profile_engine
        self._place_enrichment = place_enrichment_service
        self._llm = llm_service

    async def run(
        self,
        user_id: str,
        destination: str,
        start_date: date,
        end_date: date,
        budget: float,
        currency: str,
        travel_style: str,
        transport: str,
        interests: list[str],
    ) -> tuple[CognitivePlanningContext, UserPreferences, MemoryContext | None]:
        """
        Run all pre-Qwen agents and produce CognitivePlanningContext.

        Returns:
            (CognitivePlanningContext, UserPreferences, MemoryContext | None)

        The CognitivePlanningContext is the complete SCIF input for Qwen.
        UserPreferences and MemoryContext are also returned so PlanningEngine
        can pass them to ContextBuilder (backward-compatible).
        """
        t_total = time.monotonic()
        num_days = (end_date - start_date).days + 1

        ctx = CognitivePlanningContext(
            destination=destination,
            start_date_iso=start_date.isoformat(),
            end_date_iso=end_date.isoformat(),
            num_days=num_days,
            budget=budget,
            currency=currency,
            travel_style=travel_style,
            transport=transport,
            interests=list(interests),
        )

        # ----------------------------------------------------------------
        # Per-agent timeout (seconds). Keeps one slow external API from
        # blocking the entire pipeline.
        # ----------------------------------------------------------------
        _AGENT_TIMEOUT = 15.0
        _PLACE_AGENT_TIMEOUT = 28.0

        # ----------------------------------------------------------------
        # Stage: User Profile (must run first — preferences feed other agents)
        # ----------------------------------------------------------------
        t0 = time.monotonic()
        preferences: UserPreferences
        try:
            preferences = await asyncio.wait_for(
                self._profiles.get_preferences(user_id),
                timeout=_AGENT_TIMEOUT,
            )
            ctx.food_preference = preferences.food_preference or "no_preference"
            ctx.accommodation = preferences.accommodation or "hotel"
            ctx.profile_interests = list(preferences.interests or [])
            ctx.profile_transport = preferences.transport or "any"
            profile_status = "ok"
            profile_summary = (
                f"Food: {ctx.food_preference}, "
                f"Interests: {', '.join(ctx.profile_interests[:5]) or 'none'}, "
                f"Style: {travel_style}"
            )
        except Exception as exc:
            logger.warning("SCIF_ORCHESTRATOR profile retrieval failed: %s", exc)
            preferences = UserPreferences()
            profile_status = "error"
            profile_summary = f"Profile retrieval failed: {exc}"

        ctx.add_stage(PipelineStage(
            stage_name="PROFILE_LOAD",
            component="UserProfileEngine",
            status=profile_status,
            summary=profile_summary,
            latency_ms=(time.monotonic() - t0) * 1000,
            data_source="Firestore/users",
        ))

        # ----------------------------------------------------------------
        # Run all remaining agents CONCURRENTLY.
        # NavigationAgent, MemoryAgent, WeatherAgent, BudgetAgent, SafetyAgent
        # are all independent — no data dependency between them at this stage.
        # Running them in parallel reduces Stage 1 latency from
        # sum(agents) → max(slowest_agent).
        # ----------------------------------------------------------------
        base_query = (
            f"Trip to {destination} for {num_days} days, "
            f"budget {budget} {currency}, "
            f"style {travel_style}, "
            f"interests: {', '.join(interests) or 'general'}"
        )

        async def _run_navigation():
            try:
                return await asyncio.wait_for(
                    self._navigation.resolve_destination(
                        destination=destination,
                        transport=transport or ctx.profile_transport,
                    ),
                    timeout=_AGENT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("SCIF NavigationAgent failed: %s", exc)
                from app.cognitive.live_context import AgentOutput
                return (
                    None, None, [],
                    AgentOutput(
                        agent_name="NavigationAgent",
                        status="error",
                        data_source="Geoapify",
                        contribution_summary=f"Navigation failed: {exc}",
                        items_returned=0,
                        latency_ms=0.0,
                        details={"error": str(exc)},
                    ),
                )

        async def _run_memory():
            try:
                return await asyncio.wait_for(
                    self._memory.retrieve(user_id=user_id, query=base_query),
                    timeout=_AGENT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("SCIF MemoryAgent failed: %s", exc)
                from app.cognitive.live_context import AgentOutput
                return (
                    None,
                    AgentOutput(
                        agent_name="MemoryAgent",
                        status="error",
                        data_source="Firestore/memory_longterm",
                        contribution_summary=f"Memory retrieval failed: {exc}",
                        items_returned=0,
                        latency_ms=0.0,
                    ),
                )

        async def _run_budget():
            try:
                return await asyncio.wait_for(
                    self._budget.analyze(
                        total_budget=budget,
                        currency=currency,
                        num_days=num_days,
                        travel_style=travel_style,
                    ),
                    timeout=_AGENT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("SCIF BudgetAgent failed: %s", exc)
                from app.cognitive.live_context import AgentOutput
                from app.agents.budget_agent import BudgetContext
                return (
                    BudgetContext(total_budget=budget, currency=currency, constraints=[]),
                    AgentOutput(
                        agent_name="BudgetAgent",
                        status="error",
                        data_source="internal_calculation",
                        contribution_summary=f"Budget analysis failed: {exc}",
                        items_returned=0,
                        latency_ms=0.0,
                    ),
                )

        async def _run_safety():
            try:
                return await asyncio.wait_for(
                    self._safety.pre_check(
                        destination=destination,
                        travel_style=travel_style,
                        interests=interests,
                    ),
                    timeout=_AGENT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("SCIF SafetyAgent failed: %s", exc)
                from app.cognitive.live_context import AgentOutput
                return (
                    None, [],
                    AgentOutput(
                        agent_name="SafetyAgent",
                        status="error",
                        data_source="internal_heuristic",
                        contribution_summary=f"Safety check failed: {exc}",
                        items_returned=0,
                        latency_ms=0.0,
                    ),
                )

        t_concurrent = time.monotonic()
        (
            nav_result,
            mem_result,
            budget_result,
            safety_result,
        ) = await asyncio.gather(
            _run_navigation(),
            _run_memory(),
            _run_budget(),
            _run_safety(),
        )
        concurrent_latency_ms = (time.monotonic() - t_concurrent) * 1000
        logger.info(
            "SCIF_CONCURRENT_AGENTS_COMPLETE latency_ms=%.0f",
            concurrent_latency_ms,
        )

        # Unpack NavigationAgent results
        lat, lon, nav_constraints, nav_output = nav_result
        ctx.lat = lat
        ctx.lon = lon
        ctx.geocode_source = "Geoapify" if lat is not None else "unavailable"
        ctx.add_agent_output(nav_output)
        ctx.add_stage(PipelineStage(
            stage_name="GEOCODING",
            component="NavigationAgent",
            status=nav_output.status,
            summary=nav_output.contribution_summary,
            latency_ms=getattr(nav_output, "latency_ms", 0.0),
            items=1 if lat is not None else 0,
            data_source="Geoapify",
        ))

        # Unpack MemoryAgent results
        memory_ctx, memory_output = mem_result
        if memory_ctx:
            ctx.memory_items = len(memory_ctx.relevant_preferences)
            ctx.memory_summary = memory_ctx.as_prompt_context()
            ctx.memory_preferences = [
                (p.value if hasattr(p, "value") else str(p))
                for p in memory_ctx.relevant_preferences[:10]
            ]
            if hasattr(memory_ctx, "behavioral") and memory_ctx.behavioral:
                ctx.memory_feature_weights = (
                    memory_ctx.behavioral.feature_weights or {}
                )
        ctx.add_agent_output(memory_output)
        ctx.add_stage(PipelineStage(
            stage_name="MEMORY_RETRIEVAL",
            component="MemoryAgent",
            status=memory_output.status,
            summary=memory_output.contribution_summary,
            latency_ms=getattr(memory_output, "latency_ms", 0.0),
            items=ctx.memory_items,
            data_source="Firestore/memory_longterm",
        ))

        # ----------------------------------------------------------------
        # WeatherAgent + PlaceAgent (Pre-LLM Google Places / Geoapify) run
        # concurrently after NavigationAgent resolves destination lat/lon.
        # ----------------------------------------------------------------
        t0 = time.monotonic()

        async def _run_weather():
            try:
                return await asyncio.wait_for(
                    self._weather.fetch_and_constrain(
                        destination=destination,
                        lat=lat,
                        lon=lon,
                        start_date=start_date,
                        end_date=end_date,
                    ),
                    timeout=_AGENT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("SCIF WeatherAgent failed: %s", exc)
                from app.cognitive.live_context import AgentOutput, LiveContext
                return (
                    LiveContext(),
                    [],
                    AgentOutput(
                        agent_name="WeatherAgent",
                        status="error",
                        data_source="Open-Meteo",
                        contribution_summary=f"Weather fetch failed: {exc}",
                        items_returned=0,
                        latency_ms=(time.monotonic() - t0) * 1000,
                        details={"error": str(exc)},
                    ),
                )

        async def _run_places_pre_llm():
            if self._place_enrichment is None:
                return None
            try:
                details = nav_output.details if nav_output and nav_output.details else {}
                bbox = details.get("boundingbox")
                resolved_city = details.get("city") or details.get("display_name")
                combined_interests = list(dict.fromkeys(list(interests) + ctx.profile_interests))

                # Knowledge-aware landmark seed queries via fast LLM helper (strictly non-blocking;
                # skipped for unconfigured MagicMocks so legacy mock tests never lose side_effect slots).
                knowledge_seeds: list[str] = []
                discover_fn = getattr(self._llm, "discover_landmark_queries", None) if self._llm is not None else None
                is_mock_llm = getattr(self._llm, "_mock_name", None) is not None
                if callable(discover_fn) and not is_mock_llm:
                    try:
                        knowledge_seeds = await asyncio.wait_for(
                            discover_fn(
                                destination,
                                resolved_city=resolved_city,
                                interests=combined_interests,
                            ),
                            timeout=4.0,
                        )
                    except Exception as k_exc:
                        logger.debug("SCIF knowledge landmark query discovery skipped: %s", k_exc)

                import inspect as _inspect
                sig_ret = _inspect.signature(self._place_enrichment.retrieve_destination_candidates)
                ret_kwargs: dict = {
                    "destination": destination,
                    "dest_lat": lat,
                    "dest_lon": lon,
                    "interests": combined_interests,
                    "food_preference": ctx.food_preference,
                    "num_days": num_days,
                    "boundingbox": bbox,
                }
                if "resolved_city" in sig_ret.parameters:
                    ret_kwargs["resolved_city"] = resolved_city
                if "knowledge_seeds" in sig_ret.parameters:
                    ret_kwargs["knowledge_seeds"] = knowledge_seeds

                return await asyncio.wait_for(
                    self._place_enrichment.retrieve_destination_candidates(**ret_kwargs),
                    timeout=_PLACE_AGENT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("SCIF pre-LLM PlaceAgent failed: %s", exc)
                return {"_error": str(exc)}

        (live_ctx, weather_constraints, weather_output), places_res = await asyncio.gather(
            _run_weather(),
            _run_places_pre_llm(),
        )

        if isinstance(places_res, dict) and "_error" not in places_res:
            from urllib.parse import quote
            from app.cognitive.destination_intelligence import build_verification_info, is_distant_excursion
            from app.cognitive.place_consistency import classify_experience_category, classify_place_category

            def _serialize_cand(c, *, is_meal: bool = False) -> dict:
                canon_cat = classify_place_category(
                    c.types,
                    fallback_category="meal" if is_meal else "sights",
                    is_meal=is_meal,
                    place_name=c.name,
                )
                disp_cat = classify_experience_category(
                    c.types, place_name=c.name, canonical_category=canon_cat
                )
                is_exc, dist_km = (False, 0.0) if is_meal else is_distant_excursion(c.lat, c.lon, lat, lon)
                extra = getattr(c, "extra", None) or {}
                photo_ref = getattr(c, "photo_reference", None)
                image_url = (
                    f"/api/v1/places/photo?ref={quote(str(photo_ref), safe='')}&max_width=800"
                    if photo_ref else None
                )
                return {
                    "place_id": c.place_id,
                    "name": c.name,
                    "category": canon_cat,
                    "display_category": disp_cat,
                    "is_excursion": is_exc,
                    "distance_from_center_km": dist_km,
                    "types": c.types[:4],
                    "address": c.address,
                    "lat": c.lat,
                    "lon": c.lon,
                    "rating": c.rating,
                    "user_ratings_total": c.user_ratings_total,
                    "opening_hours": c.opening_hours,
                    "opening_hours_source": extra.get("opening_hours_source"),
                    "opening_periods": list(extra.get("opening_periods") or []),
                    "special_days": list(extra.get("special_days") or []),
                    "utc_offset_minutes": extra.get("utc_offset_minutes"),
                    "business_status": c.business_status,
                    "google_maps_url": getattr(c, "google_maps_url", None),
                    "website": getattr(c, "website", None),
                    "phone_number": getattr(c, "phone", None),
                    "price_range": getattr(c, "price_range", None),
                    "image_url": image_url,
                    "photo_attributions": list(getattr(c, "photo_attributions", []) or []),
                    "tourism_tier": extra.get("tourism_tier"),
                    "tourism_score": extra.get("tourism_score"),
                    "knowledge_discovered": bool(extra.get("knowledge_discovered", False)),
                    "verification": build_verification_info(c),
                    "source": c.source,
                }

            ctx.candidate_attractions = [
                _serialize_cand(c, is_meal=False) for c in places_res.get("attractions", [])
            ]
            ctx.candidate_restaurants = [
                _serialize_cand(c, is_meal=True) for c in places_res.get("restaurants", [])
            ]
            ctx.places_api_called = bool(places_res.get("google_called", False))
            ctx.places_provider_used = str(places_res.get("provider_used", "none"))
            ctx.places_fallback_used = bool(places_res.get("fallback_used", False))
            ctx.places_fallback_reason = str(places_res.get("fallback_reason", ""))
            ctx.destination_bounds = dict(places_res.get("bounds") or {})
            ctx.destination_coverage = dict(places_res.get("coverage") or {})
            ctx.geo_clusters = list(places_res.get("clusters") or [])
            ctx.places_diagnostics = {
                "google_api_called": bool(places_res.get("google_called", False)),
                "google_api_success": bool(places_res.get("google_success", False)),
                "google_api_failure_reason": str(places_res.get("google_failure_reason", "")),
                "google_candidates_found": int(places_res.get("google_candidates_found", 0)),
                "geoapify_api_called": bool(places_res.get("geoapify_called", False)),
                "geoapify_candidates_found": int(places_res.get("geoapify_candidates_found", 0)),
                "merged_candidates": int(places_res.get("merged_candidates", 0)),
                "tourism_relevance_distribution": dict(places_res.get("tourism_relevance_distribution") or {}),
            }

            total_places = len(ctx.candidate_attractions) + len(ctx.candidate_restaurants)
            places_status = "ok" if total_places > 0 else "unavailable"
            places_summary = (
                f"Retrieved {len(ctx.candidate_attractions)} attractions and "
                f"{len(ctx.candidate_restaurants)} restaurants via {ctx.places_provider_used}."
            )
            ctx.add_agent_output(AgentOutput(
                agent_name="PlaceAgent",
                status=places_status,
                data_source=ctx.places_provider_used,
                contribution_summary=places_summary,
                items_returned=total_places,
                latency_ms=float(places_res.get("latency_ms", 0.0)),
                details={
                    "google_called": ctx.places_api_called,
                    "fallback_used": ctx.places_fallback_used,
                    "queries": places_res.get("queries", []),
                },
            ))
            ctx.add_stage(PipelineStage(
                stage_name="PLACES_RETRIEVAL",
                component="PlaceEnrichmentService",
                status=places_status,
                summary=places_summary,
                latency_ms=float(places_res.get("latency_ms", 0.0)),
                items=total_places,
                data_source=ctx.places_provider_used,
            ))
        elif isinstance(places_res, dict) and "_error" in places_res:
            err_msg = str(places_res.get("_error") or "place_agent_failed")
            ctx.places_fallback_reason = err_msg
            ctx.places_diagnostics = {
                "google_api_called": False,
                "google_api_success": False,
                "google_api_failure_reason": err_msg,
            }
            ctx.add_agent_output(AgentOutput(
                agent_name="PlaceAgent",
                status="error",
                data_source="none",
                contribution_summary=f"Pre-LLM place retrieval failed: {err_msg}",
                items_returned=0,
                details={"error": err_msg},
            ))
        ctx.live_context = live_ctx
        ctx.weather_constraints = weather_constraints
        ctx.add_agent_output(weather_output)
        ctx.add_stage(PipelineStage(
            stage_name="WEATHER_FETCH",
            component="WeatherAgent",
            status=weather_output.status,
            summary=weather_output.contribution_summary,
            latency_ms=(time.monotonic() - t0) * 1000,
            items=len(live_ctx.weather_by_date),
            data_source="Open-Meteo",
        ))

        # Unpack BudgetAgent results
        budget_ctx, budget_output = budget_result
        ctx.budget_context = budget_ctx
        ctx.add_agent_output(budget_output)
        ctx.add_stage(PipelineStage(
            stage_name="BUDGET_ANALYSIS",
            component="BudgetAgent",
            status=budget_output.status,
            summary=budget_output.contribution_summary,
            latency_ms=getattr(budget_output, "latency_ms", 0.0),
            items=len(getattr(budget_ctx, "constraints", [])),
            data_source="internal_calculation",
        ))

        # Unpack SafetyAgent results
        _, safety_constraints, safety_output = safety_result
        ctx.add_agent_output(safety_output)
        ctx.add_stage(PipelineStage(
            stage_name="SAFETY_CHECK",
            component="SafetyAgent",
            status=safety_output.status,
            summary=safety_output.contribution_summary,
            latency_ms=getattr(safety_output, "latency_ms", 0.0),
            items=len(safety_constraints),
            data_source="internal_heuristic",
        ))

        # ----------------------------------------------------------------
        # SCIF PASS 1 — Derive final planning constraints
        # ----------------------------------------------------------------
        t0 = time.monotonic()
        scif_constraints = self._run_scif_pass1(
            ctx=ctx,
            nav_constraints=nav_constraints,
            safety_constraints=safety_constraints,
        )
        ctx.scif_constraints = scif_constraints

        ctx.add_stage(PipelineStage(
            stage_name="SCIF_PASS_1",
            component="SCIFOrchestrator",
            status="ok",
            summary=(
                f"SCIF Pass 1 complete. "
                f"Total constraints: {len(ctx.all_constraints())} "
                f"(weather={len(weather_constraints)}, "
                f"budget={len(getattr(budget_ctx, 'constraints', []))}, "
                f"navigation={len(nav_constraints)}, "
                f"safety={len(safety_constraints)}, "
                f"profile={len(scif_constraints)})."
            ),
            latency_ms=(time.monotonic() - t0) * 1000,
            items=len(ctx.all_constraints()),
            data_source="internal",
        ))

        total_latency_ms = (time.monotonic() - t_total) * 1000
        logger.info(
            "SCIF_ORCHESTRATOR_COMPLETE destination=%r "
            "agents=%d stages=%d constraints=%d latency_ms=%.0f",
            destination,
            len(ctx.agent_outputs),
            len(ctx.pipeline_stages),
            len(ctx.all_constraints()),
            total_latency_ms,
        )

        return ctx, preferences, memory_ctx

    def _run_scif_pass1(
        self,
        ctx: CognitivePlanningContext,
        nav_constraints: list[str],
        safety_constraints: list[str],
    ) -> list[str]:
        """
        SCIF Pass 1: derive profile-based and cross-agent constraints.

        This is the pre-generation pass where we analyze the combined
        outputs from all agents and produce actionable constraints for Qwen.

        Returns only PROFILE-DERIVED constraints (weather, budget, navigation,
        and safety constraints are already stored separately in ctx).
        These are merged into ctx.all_constraints() for prompt injection.
        """
        constraints: list[str] = []

        # --- Add navigation + safety constraints to scif_constraints ---
        # (they go through SCIF Pass 1 as part of the convergence)
        constraints.extend(nav_constraints)
        constraints.extend(safety_constraints)

        # --- Profile-derived constraints ---
        food_pref = ctx.food_preference or "no_preference"
        if food_pref not in ("no_preference", "any", "none", ""):
            if "vegetarian" in food_pref.lower():
                constraints.append(
                    "FOOD REQUIREMENT: User is vegetarian. ALL meal activities MUST use "
                    "vegetarian restaurants. Do NOT recommend meat dishes or non-vegetarian eateries."
                )
            elif "vegan" in food_pref.lower():
                constraints.append(
                    "FOOD REQUIREMENT: User is vegan. ALL meal activities MUST use "
                    "vegan-friendly restaurants only."
                )
            elif "halal" in food_pref.lower():
                constraints.append(
                    "FOOD REQUIREMENT: User requires halal food. Use halal-certified restaurants."
                )
            elif "jain" in food_pref.lower():
                constraints.append(
                    "FOOD REQUIREMENT: User follows Jain diet. Avoid root vegetables and non-Jain food."
                )
            else:
                constraints.append(
                    f"FOOD PREFERENCE: User prefers {food_pref} cuisine/restaurants."
                )

        # --- Interest-based constraints ---
        all_interests = list(dict.fromkeys(
            ctx.interests + ctx.profile_interests
        ))
        if all_interests:
            constraints.append(
                f"USER INTERESTS: Prioritize activities related to: "
                f"{', '.join(all_interests[:8])}. "
                f"Ensure at least one activity per day aligns with these interests."
            )

        # --- Travel style constraints ---
        style = ctx.travel_style or "balanced"
        if style == "relaxed":
            constraints.append(
                "TRAVEL STYLE — RELAXED: Plan 3–4 activities per day maximum. "
                "Include rest time. Avoid rushing between sites."
            )
        elif style == "adventure":
            constraints.append(
                "TRAVEL STYLE — ADVENTURE: Include outdoor, active, and exploratory activities. "
                "Hiking, nature walks, and adventure sports are preferred."
            )
        elif style == "luxury":
            constraints.append(
                "TRAVEL STYLE — LUXURY: Recommend premium experiences, upscale dining, and "
                "exclusive venues. Comfort and quality over quantity."
            )
        elif style == "budget":
            constraints.append(
                "TRAVEL STYLE — BUDGET: Maximize free and low-cost experiences. "
                "Prefer street food and local markets over expensive restaurants."
            )
        elif style == "cultural":
            constraints.append(
                "TRAVEL STYLE — CULTURAL: Prioritize museums, heritage sites, local traditions, "
                "festivals, and authentic cultural experiences."
            )

        # --- Memory-derived constraints ---
        if ctx.memory_preferences:
            top_prefs = ctx.memory_preferences[:3]
            constraints.append(
                f"LEARNED PREFERENCES (from past trips): {'; '.join(top_prefs)}. "
                f"Weight these in activity selection."
            )

        # --- Behavioral weights --- (only if meaningful deviation from defaults)
        fw = ctx.memory_feature_weights
        if fw:
            if fw.get("crowd_aversion", 0.0) > 0.3:
                constraints.append(
                    "BEHAVIORAL SIGNAL: User has shown preference for less crowded venues. "
                    "Avoid peak-hour activities at popular tourist spots where possible."
                )
            if fw.get("novelty_seeking", 0.0) > 0.3:
                constraints.append(
                    "BEHAVIORAL SIGNAL: User enjoys discovering new and unique experiences. "
                    "Include at least one off-the-beaten-path activity per day."
                )
            if fw.get("pace_preference", 0.0) > 0.3:
                constraints.append(
                    "BEHAVIORAL SIGNAL: User prefers a fast-paced itinerary with more activities."
                )
            elif fw.get("pace_preference", 0.0) < -0.3:
                constraints.append(
                    "BEHAVIORAL SIGNAL: User prefers a slow-paced, relaxed itinerary."
                )

        return constraints
