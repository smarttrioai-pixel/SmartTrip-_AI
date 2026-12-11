"""
Tests for SmartTrip AI Groq Token Limit, Prompt Optimisation, HTTP 413 Adaptive
Compression/Fallback, and Open-Meteo 429 Prevention.
"""
from __future__ import annotations

import json
import os
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from openai import APIStatusError

from app.cognitive.context_engine import ContextEngine
from app.cognitive.live_context import (
    BudgetContext,
    CognitivePlanningContext,
    LiveContext,
    WeatherSnapshot,
)
from app.cognitive.memory_engine import MemoryContext
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.remap_engine import ReMAPEngine
from app.core.token_budget import (
    compute_safe_max_output_tokens,
    estimate_messages_tokens,
    estimate_tokens,
    get_budget_for_model,
)
from app.integrations.weather_service import WeatherService
from app.models.memory import PreferenceEmbedding
from app.models.user import UserPreferences
from app.schemas.trip import GenerateItineraryRequest
from app.services.context_builder import (
    ITINERARY_INTENT_JSON_SCHEMA,
    ITINERARY_MAX_TOKENS,
    ContextBuilder,
)
from app.services.llm_service import LLMService
from app.services.providers.groq_provider import GroqProvider


def _fake_api_status_error(
    status_code: int, message: str = "error", headers: dict | None = None
) -> APIStatusError:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(status_code=status_code, request=req, headers=headers or {})
    return APIStatusError(message=message, response=resp, body={"error": {"message": message}})


def _fake_groq_completion(content: str, *, prompt_tokens: int = 1200, completion_tokens: int = 800):
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )
    choice = SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content=content),
    )
    return SimpleNamespace(choices=[choice], usage=usage)


# ---------------------------------------------------------------------------
# 1. Model-specific Token Budgets
# ---------------------------------------------------------------------------

def test_model_specific_tpm_budgets_distinct_and_safe():
    assert ITINERARY_MAX_TOKENS <= 3200
    b_120 = get_budget_for_model("openai/gpt-oss-120b")
    b_20 = get_budget_for_model("openai/gpt-oss-20b")
    b_qwen = get_budget_for_model("qwen/qwen3.8-27b")

    assert b_120.tpm_limit == 8000
    assert b_120.safe_total_budget == 6800
    assert b_qwen.tpm_limit == 6000
    assert b_qwen.safe_total_budget < b_120.safe_total_budget
    assert b_20.max_output_tokens <= 1800

    clamped = compute_safe_max_output_tokens(b_120, estimated_input_tokens=4500, requested_max_tokens=8192)
    assert clamped + 4500 <= b_120.safe_total_budget


# ---------------------------------------------------------------------------
# 2. Candidate, Memory, SCIF, ReMAP & Weather Prompt Compression + Diagnostics
# ---------------------------------------------------------------------------

def test_prompt_compression_stays_within_8000_tpm_and_preserves_key_signals():
    today = date.today()
    live = LiveContext()
    for d_off in range(4):
        dt = today + timedelta(days=d_off)
        live.weather_by_date[dt] = WeatherSnapshot(
            date=dt,
            status="available",
            condition="Mostly Clear",
            temperature_max=31.0,
            temperature_min=24.0,
            rain_probability=0.1,
            precipitation_mm=0.0,
            wind_speed=12.0,
            is_suitable_outdoor=True,
            suitability_score=0.9,
            source="open-meteo",
        )

    # Simulate large 30-attraction + 12-restaurant pool that caused 8951 tokens previously
    attractions = [
        {
            "place_id": f"ChIJ_attr_{i}_long_google_identifier_string",
            "name": nm,
            "category": cat,
            "source": "google",
            "tourism_tier": "iconic" if i < 6 else "major",
            "tourism_score": 0.9 - i * 0.01,
            "lat": 17.71 + i * 0.005,
            "lon": 83.30 + i * 0.005,
            "rating": 4.6,
            "user_ratings_total": 12000 - i * 200,
            "address": f"Plot {i}, Beach Coastal Highway Corridor, Sector {i}, Visakhapatnam 530003, India",
            "opening_hours": "Monday: 9:00 AM - 6:00 PM; Tuesday: 9:00 AM - 6:00 PM; Wednesday: 9:00 AM - 6:00 PM",
            "verification": {"identity_verified": True},
        }
        for i, (nm, cat) in enumerate([
            ("Kailasagiri", "sights"),
            ("INS Kursura Submarine Museum", "culture"),
            ("Simhachalam Temple", "culture"),
            ("Rushikonda Beach", "sights"),
            ("TU-142 Aircraft Museum", "culture"),
            ("Dolphin's Nose Lighthouse", "sights"),
        ] + [(f"Attraction {j}", ["sights", "nature", "culture", "shopping"][j % 4]) for j in range(24)])
    ]
    restaurants = [
        {
            "place_id": f"ChIJ_rest_{i}_long_identifier",
            "name": f"Dining Spot {i}",
            "category": "meal",
            "source": "google",
            "lat": 17.72 + i * 0.002,
            "lon": 83.31 + i * 0.002,
            "rating": 4.4,
            "user_ratings_total": 2000,
            "address": f"Street {i}, MVP Colony, Visakhapatnam 530017, India",
            "verification": {"identity_verified": True},
        }
        for i in range(12)
    ]

    ctx = CognitivePlanningContext(
        destination="Visakhapatnam",
        start_date_iso=today.isoformat(),
        end_date_iso=(today + timedelta(days=3)).isoformat(),
        num_days=4,
        budget=20000.0,
        currency="INR",
        travel_style="cultural",
        transport="train",
        interests=["history", "beaches"],
        live_context=live,
        budget_context=BudgetContext(
            total_budget=20000.0,
            currency="INR",
            num_days=4,
            daily_budget=5000.0,
            meal_budget_per_day=1500.0,
            activity_budget_per_day=1500.0,
            transport_budget_per_day=500.0,
            accommodation_budget_per_day=1500.0,
            tier="mid_range",
        ),
        scif_constraints=[
            "Avoid crowded nightclubs or bars.",
            "Include cultural landmarks and scenic coastline viewpoints.",
            "Keep travel corridors grouped geographically each day.",
        ],
        candidate_attractions=attractions,
        candidate_restaurants=restaurants,
        places_provider_used="google",
        geo_clusters=[
            {"suggested_day": 1, "places": ["Kailasagiri", "Rushikonda Beach", "Tenneti Park"]},
            {"suggested_day": 2, "places": ["INS Kursura Submarine Museum", "TU-142 Aircraft Museum", "RK Beach"]},
        ],
        memory_items=3,
        memory_summary="Prefers historical landmarks and local tiffin breakfasts; avoids noisy malls.",
        memory_preferences=["historical landmarks", "coastal viewpoints"],
    )

    mem = MemoryContext(
        recent_conversation=[{"role": "user", "content": "Very long old conversation..." * 50}],
        relevant_preferences=[
            PreferenceEmbedding(id="1", vector=[], source_text="Prefers historical landmarks", source_type="memory"),
        ],
        feature_weights={"crowd_aversion": 0.45, "budget_sensitivity": -0.3},
    )
    compact_mem = mem.as_prompt_context(compact=True)
    assert "Very long old conversation" not in compact_mem
    assert "crowd_aversion=+0.45" in compact_mem

    prefs = UserPreferences(
        interests=["history", "beaches"],
        food_preference="south indian",
        accommodation="hotel",
    )
    prefs.disliked_categories = ["nightlife"]
    req = GenerateItineraryRequest(
        destination="Visakhapatnam",
        start_date=today,
        end_date=today + timedelta(days=3),
        budget=20000.0,
        currency="INR",
        travel_style="cultural",
        interests=["history", "beaches"],
        transport="train",
    )

    remap = ReMAPEngine(ContextBuilder())
    sys_p, usr_p, max_out, use_schema, diag = remap.build_budgeted_planning_prompt(
        planning_context=ctx,
        request=req,
        num_days=4,
        preferences=prefs,
        memory_context=mem,
        model_name="openai/gpt-oss-120b",
        requested_max_tokens=ITINERARY_MAX_TOKENS,
        json_schema=ITINERARY_INTENT_JSON_SCHEMA,
    )

    # All 8 required diagnostic fields populated
    d = diag.to_dict()
    for key in (
        "system_prompt_tokens",
        "user_prompt_tokens",
        "candidate_context_tokens",
        "memory_context_tokens",
        "weather_context_tokens",
        "total_estimated_input_tokens",
        "max_output_tokens",
        "model_name",
    ):
        assert key in d

    # Total request (input + max_output) stays strictly under 8000 TPM limit
    assert diag.total_estimated_input_tokens + max_out <= diag.safe_total_budget
    assert diag.total_estimated_input_tokens + max_out < 8000

    # Key signals preserved
    assert "VERIFIED CANDIDATE PLACES" in sys_p
    assert "VERIFIED CANDIDATE PLACES" in usr_p
    assert "Kailasagiri" in usr_p
    assert "INS Kursura Submarine Museum" in usr_p
    assert "Simhachalam Temple" in usr_p
    assert "nightlife" in usr_p  # negative preference preserved
    assert "GEO CLUSTERS" in usr_p
    assert "WEATHER (open-meteo)" in usr_p
    assert "Beach Coastal Highway Corridor" not in usr_p  # verbose redundant addresses omitted

    # Compact/minimal strips opaque place_ids completely
    _, usr_compact, _, _, _ = remap.build_budgeted_planning_prompt(
        planning_context=ctx,
        request=req,
        num_days=4,
        preferences=prefs,
        memory_context=mem,
        model_name="openai/gpt-oss-120b",
        requested_max_tokens=ITINERARY_MAX_TOKENS,
        json_schema=ITINERARY_INTENT_JSON_SCHEMA,
        start_level="compact",
    )
    assert "ChIJ_attr_0_long_google_identifier_string" not in usr_compact


def test_weather_section_omitted_when_unavailable():
    ctx = CognitivePlanningContext(
        destination="Hyderabad",
        start_date_iso="2026-12-10",
        end_date_iso="2026-12-11",
        num_days=2,
        live_context=LiveContext(),  # empty / unavailable weather
    )
    sec, tokens = ContextBuilder._build_full_scif_section(ctx)
    assert "WEATHER" not in sec
    assert tokens["weather"] == 0


# ---------------------------------------------------------------------------
# 3. Groq HTTP 413 Adaptive Compression & Fallback (NO Identical Retries)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_groq_413_compresses_instead_of_retrying_identical_prompt():
    primary = GroqProvider(api_key="gsk-test", model="openai/gpt-oss-120b")
    fallback = GroqProvider(api_key="gsk-test", model="qwen/qwen3.8-27b")

    valid_json = json.dumps({
        "days": [{"day_number": 1, "title": "Day 1", "activities": []}],
        "estimated_total_cost": 5000.0,
    })

    calls: list[dict] = []

    async def _create(**kwargs):
        calls.append({
            "model": kwargs["model"],
            "user_len": len(kwargs["messages"][-1]["content"]),
            "max_tokens": kwargs["max_tokens"],
            "has_schema": "response_format" in kwargs and kwargs["response_format"].get("type") == "json_schema",
        })
        if len(calls) == 1:
            raise _fake_api_status_error(
                413,
                "Request too large for model `openai/gpt-oss-120b` in organization on service tier `on_demand` on tokens per minute (TPM): Limit 8000, Requested 8951",
            )
        return _fake_groq_completion(valid_json)

    primary._client = MagicMock()
    primary._client.chat.completions.create = AsyncMock(side_effect=_create)

    def _custom_compressor(level: str, budget):
        return ("compact sys", "short compressed prompt", 2000, False)

    svc = LLMService(primary, fallback_provider=fallback)
    big_user_prompt = "Verbose context line\n" * 400
    result = await svc.generate_json(
        "system prompt",
        big_user_prompt,
        max_tokens=3200,
        task="itinerary",
        json_schema=ITINERARY_INTENT_JSON_SCHEMA,
        prompt_compressor=_custom_compressor,
    )

    assert result["estimated_total_cost"] == 5000.0
    assert len(calls) == 2
    # Must NOT retry identical prompt: second call MUST be strictly smaller!
    assert calls[1]["user_len"] < calls[0]["user_len"]
    assert calls[1]["max_tokens"] <= 2000
    assert calls[1]["has_schema"] is False


@pytest.mark.asyncio
async def test_groq_413_falls_back_to_qwen_within_qwen_budget_and_401_no_retry():
    primary = GroqProvider(api_key="gsk-test", model="openai/gpt-oss-120b")
    fallback = GroqProvider(api_key="gsk-test", model="qwen/qwen3.8-27b")

    valid_json = json.dumps({
        "days": [{"day_number": 1, "title": "Day 1", "activities": []}],
        "estimated_total_cost": 4000.0,
    })

    primary._client = MagicMock()
    primary._client.chat.completions.create = AsyncMock(
        side_effect=_fake_api_status_error(413, "TPM: Limit 8000, Requested 8951")
    )
    fb_mock = AsyncMock(return_value=_fake_groq_completion(valid_json))
    fallback._client = MagicMock()
    fallback._client.chat.completions.create = fb_mock

    svc = LLMService(primary, fallback_provider=fallback)
    out = await svc.generate_json(
        "sys",
        "Detailed prompt " * 300,
        max_tokens=3000,
        task="itinerary",
    )
    assert out["estimated_total_cost"] == 4000.0
    assert svc.last_execution_meta is not None
    assert svc.last_execution_meta.fallback_used is True
    assert svc.last_execution_meta.model == "qwen/qwen3.8-27b"
    # Fallback request max_tokens must respect Qwen's 6000 TPM budget
    assert fb_mock.call_args.kwargs["max_tokens"] <= 2400

    # Non-retryable 401 auth failure MUST NOT retry or trigger fallback
    primary._client.chat.completions.create = AsyncMock(
        side_effect=_fake_api_status_error(401, "Invalid API key")
    )
    fb_mock.reset_mock()
    with pytest.raises(RuntimeError, match="authentication failed"):
        await svc.generate_json("sys", "hi", max_tokens=1000)
    assert fb_mock.call_count == 0


# ---------------------------------------------------------------------------
# 4. Open-Meteo Retry-After Window & Zero Redundant Stage 9 Calls
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_weather_429_respects_long_retry_after_and_stage9_reuses_snapshot():
    ws = WeatherService()
    req_429 = httpx.Request("GET", "https://api.open-meteo.com/v1/forecast")
    resp_429 = httpx.Response(429, request=req_429, headers={"Retry-After": "180"})

    with patch("app.integrations.weather_service.httpx.AsyncClient") as client_cls:
        client_inst = AsyncMock()
        client_inst.get = AsyncMock(return_value=resp_429)
        client_cls.return_value.__aenter__ = AsyncMock(return_value=client_inst)
        client_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        today = date.today()
        res = await ws.get_forecast_range(17.72, 83.30, today, today + timedelta(days=1))

    assert all(v["status"] == "unavailable" for v in res.values())
    assert ws._is_rate_limited() is True
    # Cooldown must honor Retry-After=180s rather than dropping back to 60s
    assert ws._rate_limited_until > 0

    # Stage 9 RecommendationEngine reusing Stage 1 LiveContext fires 0 Open-Meteo HTTP calls
    ws_mock = MagicMock(spec=WeatherService)
    ws_mock.get_forecast = AsyncMock()
    ctx_eng = ContextEngine(weather_service=ws_mock)
    rec = RecommendationEngine(ctx_eng)

    today = date.today()
    snap = WeatherSnapshot(
        date=today,
        status="available",
        condition="Clear",
        temperature_max=30.0,
        temperature_min=23.0,
        rain_probability=0.0,
        precipitation_mm=0.0,
        wind_speed=8.0,
        is_suitable_outdoor=True,
        suitability_score=0.9,
        source="open-meteo",
    )
    scored = await rec.score_and_rank(
        [
            {"title": "Kailasagiri", "category": "sights", "time": "10:00 AM", "estimated_cost": 100.0},
            {"title": "Submarine Museum", "category": "culture", "time": "11:30 AM", "estimated_cost": 80.0},
        ],
        UserPreferences(interests=["sights", "culture"]),
        daily_budget_hint=2000.0,
        destination_lat=17.72,
        destination_lon=83.30,
        weather_by_date={today: snap},
        day_date=today,
    )
    assert len(scored) == 2
    assert ws_mock.get_forecast.call_count == 0


# ---------------------------------------------------------------------------
# 5. Live Groq API Verification (honestly skipped locally when key unset)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_live_groq_itinerary_generation_when_key_present():
    key = (os.getenv("GROQ_API_KEY") or "").strip()
    if not key:
        pytest.skip("Live GROQ_API_KEY not configured in local environment.")
    provider = GroqProvider(api_key=key, model="openai/gpt-oss-120b")
    svc = LLMService(provider)
    out = await svc.generate_json(
        ContextBuilder._planning_system_prompt(compact=True),
        "Plan a 1-day trip to Hyderabad with 4 sightseeing stops and meals. Keep JSON concise.",
        max_tokens=1600,
        task="itinerary",
    )
    assert isinstance(out.get("days"), list) and len(out["days"]) >= 1
