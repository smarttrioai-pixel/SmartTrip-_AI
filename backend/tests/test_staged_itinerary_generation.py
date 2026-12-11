"""
Comprehensive regression tests for Staged Itinerary Generation (Stages A -> B -> C -> D),
model-specific token budgets, Groq output truncation (`finish_reason='length'`),
HTTP 413 TPM compression, fallback routing, per-day checkpoints, Firestore persistence
safety, Weather 429 optionality, SCIF/ReMAP/Google Places provenance preservation,
and live-API test support (cleanly skipped when API keys are absent).
"""
from __future__ import annotations

import json
import os
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.integrations.weather_service import WeatherService
from app.cognitive.destination_intelligence import (
    build_verification_info,
    cluster_attractions_geographically,
)
from app.cognitive.live_context import BudgetContext, CognitivePlanningContext, LiveContext
from app.cognitive.place_consistency import PlaceConsistencyValidator
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.remap_engine import ReMAPEngine
from app.cognitive.tourist_ranker import TouristRanker
from app.services.providers.base import BaseLLMProvider
from app.services.providers.groq_provider import _is_json_complete
from app.core.token_budget import can_fallback_fit_budget, get_budget_for_model, get_budget_for_operation
from app.integrations.place_provider import PlaceCandidate
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import (
    ContextBuilder,
    DAILY_ITINERARY_JSON_SCHEMA,
    TRIP_STRUCTURE_JSON_SCHEMA,
)
from app.services.llm_service import LLMService
from app.services.place_enrichment_service import PlaceEnrichmentService
from app.services.trip_service import TripPlannerService


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------

def _cand(
    pid: str,
    name: str,
    cat: str,
    lat: float,
    lon: float,
    *,
    source: str = "google",
    rating: float = 4.6,
    reviews: int = 2800,
) -> dict:
    types_map = {
        "sights": ["tourist_attraction", "point_of_interest"],
        "culture": ["museum", "tourist_attraction"],
        "nature": ["beach", "park", "natural_feature"],
        "meal": ["restaurant", "food"],
    }
    pc = PlaceCandidate(
        place_id=pid,
        name=name,
        lat=lat,
        lon=lon,
        address=f"{name} Road",
        rating=rating,
        user_ratings_total=reviews,
        types=types_map.get(cat, ["tourist_attraction"]),
        opening_hours="09:00-18:00",
        business_status="OPERATIONAL",
        source=source,
        website=f"https://example.com/{pid}",
        google_maps_url=f"https://maps.google.com/?cid={pid}",
        phone="+91-891-5550100",
        price_range="$$",
        photo_reference=f"places/{pid}/photos/p1" if source == "google" else None,
        photo_attributions=["Traveler Photo"] if source == "google" else [],
    )
    ver = build_verification_info(pc, tourism_relevance_verified=True)
    return {
        "place_id": pid,
        "name": name,
        "category": cat,
        "types": pc.types,
        "address": pc.address,
        "lat": lat,
        "lon": lon,
        "rating": rating,
        "user_ratings_total": reviews,
        "opening_hours": pc.opening_hours,
        "business_status": "OPERATIONAL",
        "website": pc.website,
        "google_maps_url": pc.google_maps_url,
        "phone_number": pc.phone,
        "price_range": pc.price_range,
        "image_url": f"/api/v1/places/photo?ref=places/{pid}/photos/p1" if source == "google" else None,
        "photo_attributions": pc.photo_attributions,
        "tourism_tier": "major_attraction",
        "tourism_score": 0.90,
        "source": source,
        "verification": ver,
    }


def _vizag_candidate_pool() -> tuple[list[dict], list[dict]]:
    attractions = [
        _cand("gp_kailasa", "Kailasagiri", "nature", 17.749, 83.342),
        _cand("gp_rkbeach", "RK Beach", "nature", 17.714, 83.323),
        _cand("gp_sub", "INS Kursura Submarine Museum", "culture", 17.716, 83.330),
        _cand("gp_tu142", "TU-142 Aircraft Museum", "culture", 17.717, 83.331),
        _cand("gp_rush", "Rushikonda Beach", "nature", 17.782, 83.385),
        _cand("gp_tenneti", "Tenneti Park", "nature", 17.747, 83.347),
        _cand("gp_visakha", "Visakha Museum", "culture", 17.721, 83.333),
        _cand("gp_simha", "Simhachalam Temple", "culture", 17.766, 83.250),
        _cand("gp_thotla", "Thotlakonda Buddhist Complex", "culture", 17.826, 83.410),
        _cand("gp_yarada", "Yarada Beach", "nature", 17.656, 83.271),
        _cand("gp_dolphin", "Dolphin's Nose", "sights", 17.676, 83.293),
        _cand("gp_zoo", "Indira Gandhi Zoological Park", "nature", 17.768, 83.345),
        _cand("gp_bheemi", "Bheemili Beach", "nature", 17.890, 83.455),
        _cand("gp_victory", "Victory at Sea Memorial", "sights", 17.715, 83.326),
        _cand("gp_vuda", "VUDA Park", "nature", 17.723, 83.335),
    ]
    restaurants = [
        _cand("gp_r1", "Sairam Parlour", "meal", 17.725, 83.306),
        _cand("gp_r2", "Dharani Restaurant", "meal", 17.719, 83.318),
        _cand("gp_r3", "Sea Inn Coastal Kitchen", "meal", 17.716, 83.328),
        _cand("gp_r4", "Spicy Venue Vizag", "meal", 17.728, 83.314),
        _cand("gp_r5", "Mekong Pan-Asian", "meal", 17.720, 83.329),
        _cand("gp_r6", "Bamboo Bay Kitchen", "meal", 17.712, 83.316),
    ]
    return attractions, restaurants


def _make_mock_provider(model_name: str, side_effect) -> BaseLLMProvider:
    prov = MagicMock(spec=BaseLLMProvider)
    prov.provider_name = "groq"
    prov.model_name = model_name

    async def _gen_json(
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        json_schema: dict | None = None,
        schema_name: str = "smarttrip_response",
    ) -> str:
        res = side_effect(
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            json_schema=json_schema,
            schema_name=schema_name,
        )
        return res if isinstance(res, str) else json.dumps(res)

    prov.generate_json = AsyncMock(side_effect=_gen_json)
    prov.generate = AsyncMock()
    return prov


def _build_staged_engine(
    *,
    llm_service,
    destination: str = "Visakhapatnam",
    attractions: list[dict] | None = None,
    restaurants: list[dict] | None = None,
    interests: list[str] | None = None,
    disliked: list[str] | None = None,
    weather_status: str = "available",
) -> PlanningEngine:
    attr_list, rest_list = _vizag_candidate_pool()
    if attractions is not None:
        attr_list = attractions
    if restaurants is not None:
        rest_list = restaurants

    # Build geographical clusters compatible with Stage A
    objs = [
        PlaceCandidate(
            place_id=c["place_id"], name=c["name"], lat=c["lat"], lon=c["lon"],
            types=c["types"], source=c["source"],
        )
        for c in attr_list
    ]
    raw_clusters = cluster_attractions_geographically(
        objs, num_days=3, center_lat=17.7231, center_lon=83.3012
    )
    clusters = [
        {
            "cluster_id": cl.get("cluster_id") or f"cluster_{idx}",
            "label": cl.get("label") or f"Zone {idx + 1}",
            "centroid_lat": cl.get("center_lat"),
            "centroid_lon": cl.get("center_lon"),
            "member_ids": cl.get("member_ids") or [x.place_id for x in cl.get("items", []) if getattr(x, "place_id", None)],
        }
        for idx, cl in enumerate(raw_clusters)
    ]

    # SCIF orchestrator mock matching SCIFOrchestrator.run() signature & 3-tuple return
    scif_orch = MagicMock()
    prefs_obj = MagicMock(
        interests=list(interests or ["beaches", "museums"]),
        food_preference="no_preference",
        accommodation="hotel",
        transport="cab",
        disliked_categories=list(disliked or []),
        budget_style="moderate",
    )

    async def _run_scif(
        *,
        user_id: str,
        destination: str,
        start_date: date,
        end_date: date,
        budget: float,
        currency: str = "USD",
        travel_style: str = "balanced",
        transport: str = "any",
        interests: list[str] | None = None,
        **_extra,
    ):
        n_days = max(1, (end_date - start_date).days + 1)
        daily_b = float(budget) / n_days
        p_ctx = CognitivePlanningContext(
            destination=destination,
            start_date_iso=start_date.isoformat(),
            end_date_iso=end_date.isoformat(),
            num_days=n_days,
            budget=float(budget),
            currency=currency,
            lat=17.7231,
            lon=83.3012,
            budget_context=BudgetContext(
                total_budget=float(budget),
                currency=currency,
                num_days=n_days,
                daily_budget=daily_b,
                meal_budget_per_day=daily_b * 0.25,
                activity_budget_per_day=daily_b * 0.35,
                transport_budget_per_day=daily_b * 0.20,
                accommodation_budget_per_day=daily_b * 0.20,
                tier="mid_range",
            ),
            profile_interests=list(interests or prefs_obj.interests),
            memory_preferences=[f"Avoid {d}" for d in (disliked or [])],
            scif_constraints=[f"Stay under ₹{int(budget)} total budget"],
            candidate_attractions=list(attr_list),
            candidate_restaurants=list(rest_list),
            geo_clusters=clusters,
        )
        if disliked:
            p_ctx.scif_constraints.append(f"Avoid categories: {', '.join(disliked)}")
        if weather_status == "unavailable":
            p_ctx.weather_constraints.append("Open-Meteo weather unavailable due to HTTP 429 cooldown")
        return p_ctx, prefs_obj, None

    scif_orch.run = AsyncMock(side_effect=_run_scif)

    prof = MagicMock()
    prof.get_preferences = AsyncMock(return_value=prefs_obj)
    mem = MagicMock()
    mem.get_context = AsyncMock(return_value=None)
    live_eng = MagicMock()
    live_eng.ingest_opening_hours = MagicMock()
    live_eng.evaluate_activities = MagicMock(return_value=[])
    risk = MagicMock()
    risk.score_trip = MagicMock(return_value=0.1)
    rec = MagicMock()

    async def _score(acts, *args, **kwargs):
        out = []
        for a in acts:
            s = MagicMock()
            s.activity = a
            s.composite_score = 0.9
            s.budget_match = 0.9
            s.interest_match = 0.9
            s.weather_match = 0.9
            s.personalization_score = 0.9
            out.append(s)
        return out

    rec.score_and_rank = AsyncMock(side_effect=_score)
    exp = MagicMock()
    eobj = MagicMock()
    eobj.to_dict.return_value = {
        "reason_text": "Matches your beach and museum preferences.",
        "budget_match": 0.9, "interest_match": 0.9,
        "weather_match": 0.9, "context_score": 0.9,
        "confidence": 0.9, "unavailable_factors": [],
    }
    exp.explain = MagicMock(return_value=eobj)
    ctx_eng = MagicMock()
    ctx_eng.adjust_for_context = MagicMock(return_value=None)

    enrichment = MagicMock(spec=PlaceEnrichmentService)
    enrichment.fetch_slot_candidates = AsyncMock(return_value=(False, []))
    enrichment.select_best_from_candidates = MagicMock(return_value=None)
    enrichment._resolve_destination_coords = AsyncMock(return_value={"lat": 17.7231, "lon": 83.3012})

    remap = ReMAPEngine(context_builder=ContextBuilder())

    engine = PlanningEngine(
        prof,
        mem,
        rec,
        exp,
        risk,
        ctx_eng,
        MagicMock(),
        enrichment,
        llm_service=llm_service,
        context_builder=ContextBuilder(),
        live_context_engine=live_eng,
        place_consistency_validator=PlaceConsistencyValidator(),
        remap_engine=remap,
    )
    engine._scif_orchestrator = scif_orch
    return engine


def _staged_llm_responder(attr_list: list[dict], rest_list: list[dict], *, num_days: int):
    """Build deterministic Stage A + Stage B LLM mock responses returning A1..An & R1..Rn."""
    def _respond(system_prompt, user_prompt, **kwargs):
        import re
        m_day = re.search(r"\|\s*Day\s+(\d+)\s+\(", user_prompt)
        if m_day is None:
            days = []
            idx = 0
            for d in range(1, num_days + 1):
                picked = []
                for _ in range(3):
                    if idx < len(attr_list):
                        picked.append(f"A{idx + 1}")
                        idx += 1
                days.append({
                    "day_number": d,
                    "theme": f"Day {d} Discovery",
                    "cluster_id": f"cluster_{(d - 1) % 2}",
                    "attraction_ids": picked,
                    "meal_focus": ["Local breakfast", "Seafood lunch", "Coastal dinner"],
                })
            return json.dumps({"days": days})

        # Stage B daily call — extract day number & aliases from daily user prompt
        d_num = int(m_day.group(1))
        assigned_r = re.findall(r"\[(R\d+)\]", user_prompt)
        a_offset = (d_num - 1) * 3
        day_a = [
            f"A{a_offset + k + 1}"
            for k in range(3)
            if (a_offset + k) < len(attr_list)
        ]
        r1 = assigned_r[(d_num - 1) % len(assigned_r)] if assigned_r else "R1"
        r2 = assigned_r[(d_num) % len(assigned_r)] if assigned_r else "R2"
        r3 = assigned_r[(d_num + 1) % len(assigned_r)] if assigned_r else "R3"

        def _name(alias: str, is_rest: bool = False) -> str:
            i = int(alias[1:]) - 1
            pool = rest_list if is_rest else attr_list
            return pool[i]["name"] if 0 <= i < len(pool) else alias

        acts = [
            {
                "name": _name(r1, True), "category": "meal", "meal_type": "breakfast",
                "start_time": "08:30", "end_time": "09:15",
                "description": f"Breakfast at {_name(r1, True)}.", "candidate_id": r1,
            },
        ]
        times = [("09:45", "11:15"), ("11:45", "13:00"), ("15:00", "16:45")]
        for k, aid in enumerate(day_a[:3]):
            st, en = times[k]
            idx_a = int(aid[1:]) - 1
            cat = attr_list[idx_a]["category"] if 0 <= idx_a < len(attr_list) else "sights"
            acts.append({
                "name": _name(aid), "category": cat,
                "start_time": st, "end_time": en,
                "description": f"Visit {_name(aid)}.", "candidate_id": aid,
            })
            if k == 1:
                acts.append({
                    "name": _name(r2, True), "category": "meal", "meal_type": "lunch",
                    "start_time": "13:15", "end_time": "14:15",
                    "description": f"Lunch at {_name(r2, True)}.", "candidate_id": r2,
                })
        acts.append({
            "name": _name(r3, True), "category": "meal", "meal_type": "dinner",
            "start_time": "19:30", "end_time": "20:30",
            "description": f"Dinner at {_name(r3, True)}.", "candidate_id": r3,
        })
        return json.dumps({
            "day_number": d_num,
            "title": f"Day {d_num} — Coastal & Heritage Exploration",
            "activities": acts,
        })

    return _respond


# ---------------------------------------------------------------------------
# 1–5. Staged Multi-Day Itineraries (1, 2, 3, 4, 5 days) + Token Budgets
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("num_days", [1, 2, 3, 4, 5])
@pytest.mark.asyncio
async def test_staged_itinerary_generation_1_to_5_days(num_days: int):
    attr_list, rest_list = _vizag_candidate_pool()
    prov = _make_mock_provider("openai/gpt-oss-120b", _staged_llm_responder(attr_list, rest_list, num_days=num_days))
    llm = LLMService(provider=prov)
    engine = _build_staged_engine(llm_service=llm, attractions=attr_list, restaurants=rest_list)

    start = date(2026, 6, 1)
    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=start,
        end_date=start + timedelta(days=num_days - 1),
        budget=25000.0,
        travelers=2,
        transport="cab",
    )
    plan = await engine.generate_plan("user-1", req)

    # All N days assembled in order, non-empty
    assert len(plan.days) == num_days
    assert [d["day_number"] for d in plan.days] == list(range(1, num_days + 1))

    # Stage A + N Stage B calls occurred (1 + num_days)
    assert prov.generate_json.await_count == 1 + num_days

    # Check Google Places provenance preserved WITHOUT redundant Stage 6 fetch_slot_candidates
    assert engine._place_enrichment.fetch_slot_candidates.await_count == 0

    all_attraction_titles = []
    for day in plan.days:
        acts = day["activities"]
        assert len(acts) >= 4
        meals = [a for a in acts if a["category"] == "meal"]
        attractions = [a for a in acts if a["category"] != "meal"]
        assert len(meals) >= 2
        assert len(attractions) >= 3
        for a in attractions:
            all_attraction_titles.append(a["title"])
            assert a["verification"]["verification_badge"] == "Google Places Verified"
            assert a["place_enrichment"]["image_url"].startswith("/api/v1/places/photo?ref=")

    # Cross-day deduplication: no attraction repeated across days
    assert len(all_attraction_titles) == len(set(all_attraction_titles))

    # Stage token diagnostics stayed well below 8000 TPM budget
    tok_diag = plan.cognitive_context.to_trace_dict()["scif_pipeline"]["llm"]["token_diagnostics"]
    assert "stage_a" in tok_diag
    assert len(tok_diag["stage_b_days"]) == num_days
    for stage_diag in [tok_diag["stage_a"], *tok_diag["stage_b_days"]]:
        assert stage_diag["total_request_tokens"] < 8000


def test_operation_specific_token_budgets():
    struct_b = get_budget_for_operation("openai/gpt-oss-120b", "trip_structure")
    daily_b = get_budget_for_operation("openai/gpt-oss-120b", "daily_itinerary")
    rest_b = get_budget_for_operation("openai/gpt-oss-120b", "restaurant_selection")
    desc_b = get_budget_for_operation("openai/gpt-oss-120b", "activity_description")
    asm_b = get_budget_for_operation("openai/gpt-oss-120b", "itinerary_assembly")
    chat_b = get_budget_for_operation("openai/gpt-oss-20b", "chat")
    qwen_b = get_budget_for_operation("qwen/qwen3.8-27b", "daily_itinerary")

    assert struct_b.max_output_tokens == 1800  # fixed from 900
    assert daily_b.max_output_tokens == 2400
    assert rest_b.max_output_tokens == 1000
    assert desc_b.max_output_tokens == 800
    assert asm_b.max_output_tokens == 1600
    assert chat_b.max_output_tokens == 1200

    # Clearly separate context window, max_output, and TPM limit
    assert daily_b.tpm_limit == 8000
    assert daily_b.context_window == 131072
    assert qwen_b.tpm_limit == 6000
    assert qwen_b.safe_total_budget == 5100
    assert qwen_b.context_window == 32768
    assert qwen_b.max_input_tokens < daily_b.max_input_tokens


# ---------------------------------------------------------------------------
# 6–10. Groq Output Truncation, HTTP 413 TPM, Fallback, Invalid & Incomplete JSON
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_truncation_finish_reason_length_uses_concise_recovery_not_3x_identical_retry():
    calls = []

    def _side_effect(system_prompt, user_prompt, **kwargs):
        calls.append((user_prompt, kwargs.get("max_tokens"), kwargs.get("json_schema") is not None))
        if len(calls) == 1:
            raise RuntimeError(
                "The model output was truncated because the completion token limit was reached (finish_reason='length')."
            )
        return {"day_number": 1, "title": "Day 1 Concise", "activities": [{"name": "RK Beach"}]}

    primary = _make_mock_provider("openai/gpt-oss-120b", _side_effect)
    fallback = _make_mock_provider("qwen/qwen3.8-27b", lambda *a, **k: {"ok": True})
    llm = LLMService(provider=primary, fallback_provider=fallback)

    compressor_calls = []

    def _compress(level, budget):
        compressor_calls.append((level, budget.max_output_tokens))
        return ("compact sys", f"compact prompt ({level})", budget.max_output_tokens, False)

    res = await llm.generate_json(
        "sys",
        "full prompt",
        max_tokens=1400,
        task="itinerary",
        operation="daily_itinerary",
        stage_name="STAGE_B_DAY_1",
        json_schema=DAILY_ITINERARY_JSON_SCHEMA,
        prompt_compressor=_compress,
    )
    assert res["day_number"] == 1
    assert len(calls) == 2
    # Must NOT retry identical payload or identical max_tokens!
    assert calls[0][0] != calls[1][0]
    assert calls[1][1] > calls[0][1]
    assert calls[1][2] is False
    assert fallback.generate_json.await_count == 0
    assert llm.last_execution_meta.retry_reason == "output_truncation_finish_reason_length"
    assert llm.last_execution_meta.stage_name == "STAGE_B_DAY_1"


@pytest.mark.asyncio
async def test_900_token_truncation_expands_output_budget_instead_of_repeating_900():
    seen_max_tokens: list[int] = []

    def _fail_900(sys_p, usr_p, **kwargs):
        seen_max_tokens.append(kwargs.get("max_tokens"))
        if kwargs.get("max_tokens", 0) <= 900:
            raise RuntimeError(
                "The model output was truncated because the completion token limit was reached "
                "(finish_reason='length', model=openai/gpt-oss-120b, max_tokens=900)."
            )
        return {"days": [{"day_number": 1, "theme": "Coast", "cluster_id": "c0", "attraction_ids": ["A1"], "meal_focus": []}]}

    primary = _make_mock_provider("openai/gpt-oss-120b", _fail_900)
    fallback = _make_mock_provider("qwen/qwen3.8-27b", lambda *a, **k: {})
    llm = LLMService(provider=primary, fallback_provider=fallback)

    res = await llm.generate_json(
        "sys",
        "plan vizag structure",
        max_tokens=900,
        task="itinerary",
        operation="trip_structure",
        stage_name="STAGE_A_TRIP_STRUCTURE",
    )
    assert len(res["days"]) == 1
    assert seen_max_tokens[0] == 900
    assert len(seen_max_tokens) == 2
    assert seen_max_tokens[1] > 900
    assert fallback.generate_json.await_count == 0


@pytest.mark.asyncio
async def test_truncation_exhausted_on_primary_falls_back_to_qwen_with_model_budget():
    primary_calls = []

    def _primary_fail(*args, **kwargs):
        primary_calls.append(kwargs.get("max_tokens"))
        raise RuntimeError("Output truncated: finish_reason='length'")

    fallback_calls = []

    def _fallback_ok(*args, **kwargs):
        fallback_calls.append(kwargs.get("max_tokens"))
        return {"day_number": 1, "title": "Qwen Day 1", "activities": [{"name": "Kailasagiri"}]}

    primary = _make_mock_provider("openai/gpt-oss-120b", _primary_fail)
    fallback = _make_mock_provider("qwen/qwen3.8-27b", _fallback_ok)
    llm = LLMService(provider=primary, fallback_provider=fallback)

    res = await llm.generate_json(
        "sys",
        "user",
        max_tokens=1400,
        task="itinerary",
        operation="daily_itinerary",
        prompt_compressor=lambda lvl, b: ("csys", f"cuser_{lvl}", b.max_output_tokens, False),
    )
    assert res["title"] == "Qwen Day 1"
    assert len(primary_calls) == 2
    assert primary_calls[1] > primary_calls[0]
    assert len(fallback_calls) == 1
    # Qwen budget stays strictly inside safe_total_budget (5100)
    assert fallback_calls[0] <= 5100
    assert llm.last_execution_meta.fallback_used is True
    assert llm.last_execution_meta.model == "qwen/qwen3.8-27b"
    assert llm.last_execution_meta.fallback_model == "qwen/qwen3.8-27b"


def test_fallback_budget_guard_rejects_over_tpm_qwen_requests():
    qwen_budget = get_budget_for_model("qwen/qwen3.8-27b")
    ok, alloc, reason = can_fallback_fit_budget(qwen_budget, estimated_input_tokens=1000, required_output_tokens=2000)
    assert ok is True
    assert alloc >= 2000
    assert alloc + 1000 <= qwen_budget.safe_total_budget

    # Input tokens leave < min_output_tokens inside Qwen 5100 safe TPM budget -> rejected!
    ok_fail, _, reason_fail = can_fallback_fit_budget(qwen_budget, estimated_input_tokens=4800, required_output_tokens=1500)
    assert ok_fail is False
    assert "insufficient_fallback_tpm_headroom" in reason_fail


@pytest.mark.asyncio
async def test_stage_b_day_split_recovery_preserves_validated_days():
    attr_list, rest_list = _vizag_candidate_pool()
    base_responder = _staged_llm_responder(attr_list, rest_list, num_days=3)
    call_log: list[str] = []

    def _split_day2(system_prompt, user_prompt, **kwargs):
        import re
        m = re.search(r"\|\s*Day\s+(\d+)\s+\(", user_prompt)
        if m is None:
            call_log.append("stage_a")
            return base_responder(system_prompt, user_prompt, **kwargs)
        d = int(m.group(1))
        if "MORNING + LUNCH only" in system_prompt:
            call_log.append(f"day_{d}_morning")
            return json.dumps({
                "day_number": d,
                "title": f"Day {d} Split Recovery",
                "activities": [
                    {"name": "Sairam Parlour", "category": "meal", "meal_type": "breakfast", "start_time": "08:30", "end_time": "09:15", "description": "Breakfast.", "candidate_id": "R1"},
                    {"name": "TU-142 Aircraft Museum", "category": "culture", "start_time": "10:00", "end_time": "11:30", "description": "Aircraft museum.", "candidate_id": "A4"},
                    {"name": "Dharani Restaurant", "category": "meal", "meal_type": "lunch", "start_time": "13:00", "end_time": "14:00", "description": "Lunch.", "candidate_id": "R2"},
                ],
            })
        if "AFTERNOON + DINNER only" in system_prompt:
            call_log.append(f"day_{d}_afternoon")
            return json.dumps({
                "day_number": d,
                "title": f"Day {d} Split Recovery",
                "activities": [
                    {"name": "Rushikonda Beach", "category": "nature", "start_time": "15:30", "end_time": "17:00", "description": "Beach visit.", "candidate_id": "A5"},
                    {"name": "Sea Inn Coastal Kitchen", "category": "meal", "meal_type": "dinner", "start_time": "19:30", "end_time": "20:30", "description": "Dinner.", "candidate_id": "R3"},
                ],
            })
        call_log.append(f"day_{d}_full")
        if d == 2:
            raise RuntimeError("finish_reason='length'")
        return base_responder(system_prompt, user_prompt, **kwargs)

    prov = _make_mock_provider("openai/gpt-oss-120b", _split_day2)
    llm = LLMService(provider=prov)
    engine = _build_staged_engine(llm_service=llm, attractions=attr_list, restaurants=rest_list)

    plan = await engine.generate_plan(
        "user-split",
        GenerateItineraryRequest(
            destination="Visakhapatnam",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 3),
            budget=20000.0,
            travelers=2,
        ),
    )
    assert len(plan.days) == 3
    # Day 1 and Day 3 never regenerated; ONLY Day 2 split into morning + afternoon
    assert call_log.count("day_1_full") == 1
    assert call_log.count("day_3_full") == 1
    assert "day_2_morning" in call_log and "day_2_afternoon" in call_log


@pytest.mark.asyncio
async def test_groq_provider_passes_low_reasoning_effort_for_gpt_oss():
    from app.services.providers.groq_provider import GroqProvider
    gp = GroqProvider(api_key="test_key", model="openai/gpt-oss-120b")
    recorded_kwargs = {}

    async def _fake_create(**kwargs):
        recorded_kwargs.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"ok": true}'))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120),
        )

    gp._client = MagicMock()
    gp._client.chat.completions.create = AsyncMock(side_effect=_fake_create)
    out = await gp.generate_json("sys", "usr", max_tokens=1800)
    assert out == '{"ok": true}'
    assert recorded_kwargs.get("reasoning_effort") == "low"
    assert gp.last_finish_reason == "stop"


@pytest.mark.asyncio
async def test_fallback_model_output_truncation_raises_clean_error_no_partial_save():
    def _always_trunc(*args, **kwargs):
        raise RuntimeError("Output truncated: finish_reason='length'")

    primary = _make_mock_provider("openai/gpt-oss-120b", _always_trunc)
    fallback = _make_mock_provider("qwen/qwen3.8-27b", _always_trunc)
    llm = LLMService(provider=primary, fallback_provider=fallback)

    with pytest.raises(RuntimeError, match="length"):
        await llm.generate_json(
            "sys",
            "usr",
            max_tokens=1800,
            task="itinerary",
            operation="trip_structure",
            stage_name="STAGE_A_TRIP_STRUCTURE",
        )
    assert primary.generate_json.await_count == 2
    assert fallback.generate_json.await_count == 1


@pytest.mark.asyncio
async def test_http_413_input_tpm_compresses_before_retry_and_no_identical_repeat():
    prompts_seen = []

    def _side_effect(sys_p, usr_p, **kwargs):
        prompts_seen.append(usr_p)
        if len(prompts_seen) == 1:
            raise RuntimeError("HTTP 413 Request too large for model: TPM Limit 8000 Requested 8951")
        return {"days": [{"day_number": 1, "theme": "Compact", "cluster_id": "cluster_0", "attraction_ids": ["A1"], "meal_focus": []}]}

    primary = _make_mock_provider("openai/gpt-oss-120b", _side_effect)
    llm = LLMService(provider=primary)

    res = await llm.generate_json(
        "sys",
        "long prompt " * 200,
        max_tokens=900,
        task="itinerary",
        operation="trip_structure",
        prompt_compressor=lambda lvl, b: ("short sys", f"short usr {lvl}", 700, False),
    )
    assert len(res["days"]) == 1
    assert len(prompts_seen) == 2
    assert prompts_seen[0] != prompts_seen[1]


@pytest.mark.asyncio
async def test_incomplete_and_invalid_json_rejected_cleanly():
    # Truncated JSON must be rejected rather than regex-repaired into garbage
    assert _is_json_complete('{"days": [{"day_number": 1, "activities": [{"name": "RK') is False
    assert _is_json_complete("not json at all") is False

    # Non-retryable malformed JSON error fails cleanly without silent corruption
    def _raise_bad_json(*a, **k):
        raise RuntimeError("Groq HTTP 400 invalid JSON output")

    bad_prov = _make_mock_provider("openai/gpt-oss-120b", _raise_bad_json)
    bad_llm = LLMService(provider=bad_prov, fallback_provider=_make_mock_provider("qwen/qwen3.8-27b", lambda *a, **k: {}))
    with pytest.raises(RuntimeError):
        await bad_llm.generate_json("sys", "usr", task="itinerary", operation="daily_itinerary")


# ---------------------------------------------------------------------------
# 11–17. Daily Checkpoints, Single-Day Recovery, SCIF, ReMAP & Restaurants
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_daily_checkpoint_retries_only_failed_day_without_regenerating_valid_days():
    attr_list, rest_list = _vizag_candidate_pool()
    base_responder = _staged_llm_responder(attr_list, rest_list, num_days=3)
    call_log: list[str] = []
    day2_attempts = 0

    def _flaky_day2(system_prompt, user_prompt, **kwargs):
        nonlocal day2_attempts
        import re
        m = re.search(r"\|\s*Day\s+(\d+)\s+\(", user_prompt)
        if m is None:
            call_log.append("stage_a")
            return base_responder(system_prompt, user_prompt, **kwargs)
        d = int(m.group(1))
        call_log.append(f"day_{d}")
        if d == 2:
            day2_attempts += 1
            if day2_attempts == 1:
                # Truncated / empty activities on Day 2 first attempt
                raise RuntimeError("finish_reason='length'")
        return base_responder(system_prompt, user_prompt, **kwargs)

    prov = _make_mock_provider("openai/gpt-oss-120b", _flaky_day2)
    llm = LLMService(provider=prov)
    engine = _build_staged_engine(llm_service=llm, attractions=attr_list, restaurants=rest_list)

    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 3),
        budget=20000.0,
        travelers=2,
    )
    plan = await engine.generate_plan("user-1", req)

    assert len(plan.days) == 3
    # Day 1 and Day 3 called ONCE; Day 2 called twice (primary + single concise retry)
    assert call_log.count("day_1") == 1
    assert call_log.count("day_3") == 1
    assert call_log.count("day_2") == 2


@pytest.mark.asyncio
async def test_restaurant_category_and_scif_remap_preserved():
    attr_list, rest_list = _vizag_candidate_pool()
    seen_prompts: list[str] = []
    base = _staged_llm_responder(attr_list, rest_list, num_days=1)

    def _spy(sys_p, usr_p, **kwargs):
        seen_prompts.append(usr_p)
        return base(sys_p, usr_p, **kwargs)

    prov = _make_mock_provider("openai/gpt-oss-120b", _spy)
    llm = LLMService(provider=prov)
    engine = _build_staged_engine(
        llm_service=llm,
        attractions=attr_list,
        restaurants=rest_list,
        interests=["beaches", "museums"],
        disliked=["nightlife"],
    )

    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 1),
        budget=12000.0,
        travelers=2,
    )
    plan = await engine.generate_plan("user-scif", req)
    day1 = plan.days[0]

    # SCIF negative preference & ReMAP constraints injected into compact prompts
    assert any("nightlife" in p.lower() for p in seen_prompts)
    assert any("12000" in p for p in seen_prompts)

    # Restaurants stay category=="meal", never "sights"
    meals = [a for a in day1["activities"] if a["title"] in ("Sairam Parlour", "Dharani Restaurant", "Sea Inn Coastal Kitchen") or a["category"] == "meal"]
    assert all(m["category"] == "meal" for m in meals)


# ---------------------------------------------------------------------------
# 18. Weather HTTP 429 Optional Fallback
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_weather_http_429_does_not_block_staged_itinerary():
    weather = WeatherService()
    d1 = date.today() + timedelta(days=1)
    d2 = date.today() + timedelta(days=2)
    d3 = date.today() + timedelta(days=3)
    d4 = date.today() + timedelta(days=4)

    # Force 429 cooldown via _http_get_with_retry returning (None, True)
    with patch("app.integrations.weather_service._http_get_with_retry", new=AsyncMock(return_value=(None, True))) as mock_get:
        res = await weather.get_forecast_range(17.72, 83.30, d1, d2)
        assert all(v["status"] == "unavailable" for v in res.values())
        assert mock_get.await_count == 1
        assert weather._is_rate_limited() is True

        # Second call during cooldown makes zero HTTP calls
        res2 = await weather.get_forecast_range(17.72, 83.30, d3, d4)
        assert all(v["status"] == "unavailable" for v in res2.values())
        assert mock_get.await_count == 1

    # Staged itinerary still succeeds cleanly when weather is unavailable
    attr_list, rest_list = _vizag_candidate_pool()
    prov = _make_mock_provider("openai/gpt-oss-120b", _staged_llm_responder(attr_list, rest_list, num_days=2))
    llm = LLMService(provider=prov)
    engine = _build_staged_engine(llm_service=llm, weather_status="unavailable")
    plan = await engine.generate_plan(
        "u-w",
        GenerateItineraryRequest(
            destination="Visakhapatnam",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 2),
            budget=15000.0,
            travelers=2,
        ),
    )
    assert len(plan.days) == 2


# ---------------------------------------------------------------------------
# 19 & 20. Firestore Persistence Guard & Failed Recovery Safety
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_firestore_never_saves_partial_or_failed_itinerary():
    trip_repo = MagicMock()
    trip_repo.create = AsyncMock()
    planning_engine = MagicMock()

    # Case 1: Incomplete partial days returned (e.g., 1 of 3 days) -> rejected, never saved!
    partial_plan = MagicMock()
    partial_plan.days = [{"day_number": 1, "title": "Only Day 1", "activities": [{"title": "RK Beach"}]}]
    planning_engine.generate_plan = AsyncMock(return_value=partial_plan)

    service = TripPlannerService(
        trip_repository=trip_repo,
        planning_engine=planning_engine,
        adaptive_learning_engine=MagicMock(),
    )
    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 3),
        budget=20000.0,
        travelers=2,
    )
    with pytest.raises(RuntimeError, match="incomplete"):
        await service.generate_itinerary("user-1", req)
    trip_repo.create.assert_not_awaited()

    # Case 2: PlanningEngine raises when Stage B day exhausts retries -> never saved!
    attr_list, rest_list = _vizag_candidate_pool()
    base = _staged_llm_responder(attr_list, rest_list, num_days=2)

    def _day2_permanent_fail(sys_p, usr_p, **kwargs):
        import re
        m = re.search(r"\|\s*Day\s+(\d+)\s+\(", usr_p)
        if m is None:
            return base(sys_p, usr_p, **kwargs)
        if int(m.group(1)) == 2:
            raise RuntimeError("finish_reason='length'")
        return base(sys_p, usr_p, **kwargs)

    fail_llm = LLMService(provider=_make_mock_provider("openai/gpt-oss-120b", _day2_permanent_fail))
    fail_engine = _build_staged_engine(llm_service=fail_llm, attractions=attr_list, restaurants=rest_list)
    fail_service = TripPlannerService(
        trip_repository=trip_repo,
        planning_engine=fail_engine,
        adaptive_learning_engine=MagicMock(),
    )

    with pytest.raises(RuntimeError, match="Staged itinerary generation failed"):
        await fail_service.generate_itinerary(
            "user-1",
            GenerateItineraryRequest(
                destination="Visakhapatnam",
                start_date=date(2026, 6, 1),
                end_date=date(2026, 6, 2),
                budget=15000.0,
                travelers=2,
            ),
        )
    trip_repo.create.assert_not_awaited()


# ---------------------------------------------------------------------------
# Live Provider Verification (Skipped Locally When Credentials Absent)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not os.getenv("GROQ_API_KEY"), reason="GROQ_API_KEY not configured in local environment.")
@pytest.mark.asyncio
async def test_live_groq_staged_generation_smoke():
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_key:
        pytest.skip("GROQ_API_KEY not configured in local environment.")

    from app.integrations.groq_provider import GroqProvider
    provider = GroqProvider(api_key=groq_key, model="openai/gpt-oss-120b")
    llm = LLMService(provider=provider)
    res = await llm.generate_json(
        "Return compact JSON trip structure.",
        '{"destination": "Hyderabad", "days": 1, "candidates": ["Charminar", "Golconda Fort"]}',
        max_tokens=400,
        task="itinerary",
        operation="trip_structure",
        json_schema=TRIP_STRUCTURE_JSON_SCHEMA,
    )
    assert isinstance(res.get("days"), list) and len(res["days"]) >= 1
