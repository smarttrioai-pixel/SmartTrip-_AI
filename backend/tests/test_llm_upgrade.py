"""
Comprehensive tests for the SmartTrip AI LLM Architecture Upgrade:
  - GroqCloud text intelligence:
      * openai/gpt-oss-120b for itinerary generation & alternatives
      * openai/gpt-oss-20b for travel chatbot & diary text
      * qwen/qwen3.8-27b fallback on retryable/429 failures (NOT on auth errors)
      * Structured JSON output, local repair, controlled structural repair, timeout, rate-limit
  - Google Gemini Vision intelligence:
      * Real image landmark recognition, image Q&A, diary photo descriptions
      * Invalid image & low-confidence uncertainty handling
  - SCIF + ReMAP integration:
      * Personalized prompt building, intent classification, multi-turn chat, trace metadata
  - End-to-End scenarios (create itinerary, memory-backed itinerary, chat follow-up,
    alternatives, replace & save, feedback, landmark vision, travel diary, 429 + fallback)

All external API calls are mocked. Zero real quota is consumed.
"""
from __future__ import annotations

import base64
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from openai import APIStatusError, APITimeoutError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_api_status_error(status_code: int, message: str = "error", headers: dict | None = None) -> APIStatusError:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(status_code=status_code, request=req, headers=headers or {})
    return APIStatusError(message=message, response=resp, body={"error": {"message": message}})


def _fake_groq_completion(
    content: str,
    *,
    finish_reason: str = "stop",
    prompt_tokens: int = 50,
    completion_tokens: int = 80,
):
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )
    choice = SimpleNamespace(
        finish_reason=finish_reason,
        message=SimpleNamespace(content=content),
    )
    return SimpleNamespace(choices=[choice], usage=usage)


# 1x1 valid PNG bytes
_TINY_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


# ===========================================================================
# 1. Configuration Validation
# ===========================================================================

class TestConfigUpgrade:
    def test_default_groq_and_gemini_vision_models(self):
        from app.core.config import Settings

        s = Settings(FIREBASE_PROJECT_ID="test-proj")
        assert s.LLM_PROVIDER == "groq"
        assert s.GROQ_ITINERARY_MODEL == "openai/gpt-oss-120b"
        assert s.GROQ_CHAT_MODEL == "openai/gpt-oss-20b"
        assert s.GROQ_FALLBACK_MODEL == "qwen/qwen3.8-27b"
        assert s.get_gemini_vision_model() == "gemini-2.5-flash"

    def test_empty_model_rejected(self):
        from pydantic import ValidationError
        from app.core.config import Settings

        with pytest.raises(ValidationError):
            Settings(FIREBASE_PROJECT_ID="test-proj", GROQ_ITINERARY_MODEL="   ")

        with pytest.raises(ValidationError):
            Settings(FIREBASE_PROJECT_ID="test-proj", GEMINI_VISION_MODEL="")


# ===========================================================================
# 2. GroqProvider + LLMService Routing, Rate Limits & Fallback
# ===========================================================================

class TestGroqProviderAndRouting:
    @pytest.mark.asyncio
    async def test_groq_provider_structured_json_and_token_tracking(self):
        from app.services.providers.groq_provider import GroqProvider

        provider = GroqProvider(api_key="gsk-test", model="openai/gpt-oss-120b")
        payload = json.dumps({"days": [{"day_number": 1, "title": "Arrival", "activities": []}], "estimated_total_cost": 100.0})

        create_mock = AsyncMock(return_value=_fake_groq_completion(payload, prompt_tokens=120, completion_tokens=200))
        provider._client = MagicMock()
        provider._client.chat.completions.create = create_mock

        out = await provider.generate_json(
            "sys",
            "user",
            json_schema={"type": "object"},
            schema_name="itinerary_schema",
        )
        assert json.loads(out)["estimated_total_cost"] == 100.0
        assert provider.total_tokens_used == 320
        call_kwargs = create_mock.call_args.kwargs
        assert call_kwargs["model"] == "openai/gpt-oss-120b"
        assert call_kwargs["response_format"]["type"] == "json_schema"

    @pytest.mark.asyncio
    async def test_groq_provider_degrades_json_schema_400_to_json_object(self):
        from app.services.providers.groq_provider import GroqProvider

        provider = GroqProvider(api_key="gsk-test", model="openai/gpt-oss-120b")
        payload = json.dumps({"days": [], "estimated_total_cost": 0.0})

        create_mock = AsyncMock(
            side_effect=[
                _fake_api_status_error(400, "json_schema unsupported"),
                _fake_groq_completion(payload),
            ]
        )
        provider._client = MagicMock()
        provider._client.chat.completions.create = create_mock

        out = await provider.generate_json("sys", "user", json_schema={"type": "object"})
        assert json.loads(out)["days"] == []
        assert create_mock.call_count == 2
        assert create_mock.call_args_list[1].kwargs["response_format"] == {"type": "json_object"}

    @pytest.mark.asyncio
    async def test_llm_service_routes_itinerary_to_120b_and_chat_to_20b(self):
        from app.services.llm_service import LLMService

        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"
        p120.last_usage = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
        p120.generate_json = AsyncMock(return_value='{"days": [], "estimated_total_cost": 0}')

        p20 = MagicMock()
        p20.provider_name = "groq"
        p20.model_name = "openai/gpt-oss-20b"
        p20.last_usage = {"prompt_tokens": 5, "completion_tokens": 15, "total_tokens": 20}
        p20.chat = AsyncMock(return_value="Pack light layers for October!")

        p_fb = MagicMock()
        p_fb.provider_name = "groq"
        p_fb.model_name = "qwen/qwen3.8-27b"

        svc = LLMService(p120, chat_provider=p20, fallback_provider=p_fb)

        res_json = await svc.generate_json("sys", "user", task="itinerary")
        assert res_json == {"days": [], "estimated_total_cost": 0}
        p120.generate_json.assert_awaited_once()
        assert svc.last_execution_meta.model == "openai/gpt-oss-120b"
        assert svc.last_execution_meta.fallback_used is False

        reply = await svc.chat("sys", [], "What should I pack?")
        assert "October" in reply
        p20.chat.assert_awaited_once()
        assert svc.last_execution_meta.model == "openai/gpt-oss-20b"
        assert svc.total_tokens_used == 50

    @pytest.mark.asyncio
    async def test_llm_service_switches_to_qwen_fallback_on_429_rate_limit(self):
        from app.services.llm_service import LLMService

        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"
        p120.generate_json = AsyncMock(
            side_effect=RuntimeError("Groq rate limit exceeded (429). retry_after=1s.")
        )

        p_fb = MagicMock()
        p_fb.provider_name = "groq"
        p_fb.model_name = "qwen/qwen3.8-27b"
        p_fb.last_usage = {"prompt_tokens": 40, "completion_tokens": 60, "total_tokens": 100}
        p_fb.generate_json = AsyncMock(return_value='{"days": [{"day_number": 1}], "estimated_total_cost": 50}')

        svc = LLMService(p120, fallback_provider=p_fb)
        with patch("asyncio.sleep", new=AsyncMock()):
            res = await svc.generate_json("sys", "user", task="itinerary")

        assert res["days"][0]["day_number"] == 1
        assert p120.generate_json.await_count == 3  # 1 initial + 2 retries
        assert p_fb.generate_json.await_count == 1
        assert svc.last_execution_meta.model == "qwen/qwen3.8-27b"
        assert svc.last_execution_meta.fallback_used is True

    @pytest.mark.asyncio
    async def test_llm_service_never_falls_back_on_auth_error(self):
        from app.services.llm_service import LLMService

        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"
        p120.generate_json = AsyncMock(
            side_effect=RuntimeError("Groq API authentication failed (401). Check GROQ_API_KEY.")
        )

        p_fb = MagicMock()
        p_fb.provider_name = "groq"
        p_fb.model_name = "qwen/qwen3.8-27b"
        p_fb.generate_json = AsyncMock()

        svc = LLMService(p120, fallback_provider=p_fb)
        with pytest.raises(RuntimeError, match="authentication failed"):
            await svc.generate_json("sys", "user")

        assert p120.generate_json.await_count == 1
        assert p_fb.generate_json.await_count == 0

    @pytest.mark.asyncio
    async def test_llm_service_local_json_repair_recovers_trailing_comma(self):
        from app.services.llm_service import LLMService

        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"
        p120.last_usage = None
        p120.generate_json = AsyncMock(return_value='{"days": [{"day_number": 1,}], "estimated_total_cost": 25,}')

        svc = LLMService(p120)
        parsed = await svc.generate_json("sys", "user")
        assert parsed["estimated_total_cost"] == 25

    @pytest.mark.asyncio
    async def test_groq_timeout_triggers_fallback(self):
        from app.services.providers.groq_provider import GroqProvider
        from app.services.llm_service import LLMService

        req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        p20 = GroqProvider(api_key="gsk-test", model="openai/gpt-oss-20b")
        p20._client = MagicMock()
        p20._client.chat.completions.create = AsyncMock(side_effect=APITimeoutError(request=req))

        fb = MagicMock()
        fb.provider_name = "groq"
        fb.model_name = "qwen/qwen3.8-27b"
        fb.last_usage = None
        fb.chat = AsyncMock(return_value="Fallback reply from Qwen 3.8 27B")

        svc = LLMService(p20, chat_provider=p20, fallback_provider=fb)
        with patch("asyncio.sleep", new=AsyncMock()):
            reply = await svc.chat("sys", [], "hello")

        assert "Qwen 3.8 27B" in reply
        assert svc.last_execution_meta.fallback_used is True


# ===========================================================================
# 3. Google Gemini Vision Tests
# ===========================================================================

class TestGeminiVisionUpgrade:
    @pytest.mark.asyncio
    async def test_landmark_recognition_uses_real_image_bytes(self):
        from app.integrations.gemini_vision_service import GeminiVisionService

        svc = GeminiVisionService()
        svc.wiki = MagicMock()
        svc.wiki.get_landmark_info = AsyncMock(
            return_value={"thumbnail_url": "https://img/charminar.jpg", "wikipedia_url": "https://wiki/Charminar"}
        )

        vision_json = {
            "landmark_name": "Charminar",
            "confidence": 0.94,
            "category": "Historic",
            "historical_background": "Built in 1591 in Hyderabad.",
            "architectural_highlights": ["Four minarets", "Indo-Islamic arches"],
            "cultural_importance": "Symbol of Hyderabad",
            "photography_spots": ["Laad Bazaar entrance"],
            "nearby_attractions": ["Mecca Masjid"],
        }

        b64 = base64.b64encode(_TINY_PNG_BYTES).decode()
        with patch(
            "app.integrations.gemini_vision_service.generate_json_from_image",
            new=AsyncMock(return_value=vision_json),
        ) as mock_vision:
            result = await svc.analyze_landmark_image(image_b64=b64, prompt_hint="Hyderabad")

        assert result["landmark_name"] == "Charminar"
        assert result["confidence"] == 0.94
        assert result["uncertain"] is False
        assert result["thumbnail_url"] == "https://img/charminar.jpg"
        assert mock_vision.await_args.kwargs["image_bytes"] == _TINY_PNG_BYTES
        assert mock_vision.await_args.kwargs["mime_type"] == "image/png"

    @pytest.mark.asyncio
    async def test_low_confidence_communicates_uncertainty_and_skips_wiki(self):
        from app.integrations.gemini_vision_service import GeminiVisionService

        svc = GeminiVisionService()
        svc.wiki = MagicMock()
        svc.wiki.get_landmark_info = AsyncMock()

        low_conf_json = {
            "landmark_name": "Uncertain Arch",
            "confidence": 0.25,
            "category": "Unknown",
            "historical_background": "",
        }
        with patch(
            "app.integrations.gemini_vision_service.generate_json_from_image",
            new=AsyncMock(return_value=low_conf_json),
        ):
            result = await svc.analyze_landmark_image(image_bytes=_TINY_PNG_BYTES)

        assert result["landmark_name"] is None
        assert result["uncertain"] is True
        assert "confidence" in result["historical_background"].lower()
        svc.wiki.get_landmark_info.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_image_raises_clear_error(self):
        from app.integrations.gemini_vision_service import GeminiVisionService

        svc = GeminiVisionService()
        with pytest.raises(RuntimeError, match="Malformed|Invalid image|No image"):
            await svc.analyze_landmark_image(image_b64="!!!not-valid-base64!!!")

        with pytest.raises(RuntimeError, match="No image"):
            await svc.analyze_landmark_image(image_bytes=b"")

    @pytest.mark.asyncio
    async def test_image_based_qa_uses_gemini_vision(self):
        from app.integrations.gemini_vision_service import GeminiVisionService

        svc = GeminiVisionService()
        with patch(
            "app.integrations.gemini_vision_service.generate_text_from_image",
            new=AsyncMock(return_value="The photo shows four granite minarets with arched balconies."),
        ) as mock_qa:
            ans = await svc.answer_image_question(
                question="How many minarets are visible?",
                image_bytes=_TINY_PNG_BYTES,
                landmark_name="Charminar",
            )

        assert "four" in ans.lower()
        assert mock_qa.await_args.kwargs["image_bytes"] == _TINY_PNG_BYTES


# ===========================================================================
# 4. ReMAP, SCIF, Chat, Diary & End-to-End Flows
# ===========================================================================

class TestSCIFReMAPAndE2E:
    def test_remap_intent_classification_and_prompt_builder(self):
        from app.cognitive.remap_engine import ReMAPEngine
        from app.cognitive.memory_engine import MemoryContext
        from app.models.memory import PreferenceEmbedding
        from app.models.user import UserPreferences

        assert ReMAPEngine.classify_turn_intent("What should I pack for Japan?") == "travel_tips"
        assert ReMAPEngine.classify_turn_intent("Replace the museum with a monument", has_active_trip=True) == "activity_replacement"
        assert ReMAPEngine.classify_turn_intent("Make day 2 budget cheaper", has_active_trip=True) == "budget_modification"

        remap = ReMAPEngine()
        mem = MemoryContext(
            recent_conversation=[],
            relevant_preferences=[
                PreferenceEmbedding(id="m1", vector=[], source_text="Likes historic monuments", source_type="explicit")
            ],
            feature_weights={"novelty_seeking": 0.6},
        )
        prefs = UserPreferences(food_preference="vegetarian", interests=["history"])
        prompt, turn_ctx = remap.build_chat_turn_prompt(
            user_message="Replace the museum with a historical monument",
            intent="activity_replacement",
            preferences=prefs,
            memory_context=mem,
            active_trip_context="Destination: Hyderabad\nDay 2:\n  [a2] 10:00 AM — Salar Jung Museum",
        )
        assert turn_ctx.intent == "activity_replacement"
        assert "vegetarian" in prompt
        assert "Salar Jung Museum" in prompt
        assert "Likes historic monuments" in prompt

    @pytest.mark.asyncio
    async def test_e2e_itinerary_generation_with_memories_and_fallback_trace(self):
        from app.cognitive.planning_engine import PlanningEngine
        from app.cognitive.context_engine import ContextEngine
        from app.cognitive.explainability_engine import ExplainabilityEngine
        from app.cognitive.recommendation_engine import RecommendationEngine
        from app.cognitive.risk_assessment_engine import RiskAssessmentEngine
        from app.cognitive.memory_engine import MemoryContext
        from app.models.memory import PreferenceEmbedding
        from app.models.user import UserPreferences
        from app.schemas.trip import GenerateItineraryRequest
        from app.services.context_builder import ContextBuilder
        from app.services.llm_service import LLMService

        user_profile_engine = MagicMock()
        user_profile_engine.get_preferences = AsyncMock(
            return_value=UserPreferences(food_preference="vegetarian", interests=["heritage"])
        )

        memory_engine = MagicMock()
        memory_engine.get_context = AsyncMock(
            return_value=MemoryContext(
                recent_conversation=[],
                relevant_preferences=[
                    PreferenceEmbedding(id="m1", vector=[], source_text="Prefers early morning heritage walks", source_type="explicit")
                ],
                feature_weights={"novelty_seeking": 0.4},
            )
        )

        nav_svc = MagicMock()
        nav_svc.geocode = AsyncMock(return_value={"lat": 17.385, "lon": 78.4867})

        place_enrichment = MagicMock()
        place_enrichment._resolve_destination_coords = AsyncMock(return_value={"lat": 17.385, "lon": 78.4867})
        place_enrichment.fetch_slot_candidates = AsyncMock(return_value=(False, []))
        place_enrichment.select_best_from_candidates = MagicMock(return_value=None)

        # Primary 120B hits 429; Qwen 3.8 27B fallback succeeds
        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"
        p120.generate_json = AsyncMock(side_effect=RuntimeError("Groq rate limit exceeded (429)."))

        p_fb = MagicMock()
        p_fb.provider_name = "groq"
        p_fb.model_name = "qwen/qwen3.8-27b"
        p_fb.last_usage = {"prompt_tokens": 200, "completion_tokens": 300, "total_tokens": 500}
        p_fb.generate_json = AsyncMock(
            return_value=json.dumps({
                "days": [{
                    "day_number": 1,
                    "title": "Hyderabad Heritage",
                    "activities": [
                        {
                            "time": "02:00 PM",
                            "slot_intent": "Walk through local bazaar",
                            "place_query": "Laad Bazaar Hyderabad",
                            "place_type_hint": "shopping_mall",
                            "category": "other",
                            "meal_type": None,
                            "food_query": None,
                            "estimated_cost": 10.0,
                            "preferred_duration_minutes": 90,
                            "reason": "Fits heritage walk preference",
                        },
                        {
                            "time": "09:00 AM",
                            "slot_intent": "Morning heritage walk",
                            "place_query": "Charminar Hyderabad",
                            "place_type_hint": "historical_landmark",
                            "category": "other",
                            "meal_type": None,
                            "food_query": None,
                            "estimated_cost": 5.0,
                            "preferred_duration_minutes": 90,
                            "reason": "Early morning heritage walk",
                        },
                    ],
                }],
                "estimated_total_cost": 15.0,
            })
        )

        llm_svc = LLMService(p120, fallback_provider=p_fb)
        weather_svc = MagicMock()
        weather_svc.get_forecast = AsyncMock(return_value={"status": "unavailable", "suitability_score": 0.5})
        ctx_engine = ContextEngine(weather_service=weather_svc, navigation_service=nav_svc)

        engine = PlanningEngine(
            user_profile_engine,
            memory_engine,
            RecommendationEngine(ctx_engine),
            ExplainabilityEngine(),
            RiskAssessmentEngine(),
            ctx_engine,
            nav_svc,
            place_enrichment,
            llm_service=llm_svc,
            context_builder=ContextBuilder(),
        )

        req = GenerateItineraryRequest(
            destination="Hyderabad",
            start_date=date(2026, 12, 10),
            end_date=date(2026, 12, 10),
            budget=200.0,
            currency="USD",
            travel_style="cultural",
            interests=["heritage"],
            starting_location="Bengaluru",
            num_travelers=2,
        )

        with patch("asyncio.sleep", new=AsyncMock()):
            plan = await engine.generate_plan("u1", req)

        # Chronological sorting preserved (09:00 AM before 02:00 PM)
        times = [a["time"] for a in plan.days[0]["activities"]]
        assert times == ["09:00 AM", "02:00 PM"]
        assert all(a.get("id") for a in plan.days[0]["activities"])

        # SCIF + ReMAP + fallback trace recorded
        trace = plan.cognitive_context.to_trace_dict()["scif_pipeline"]
        assert trace["llm"]["primary_model"] == "openai/gpt-oss-120b"
        assert trace["llm"]["model_used"] == "qwen/qwen3.8-27b"
        assert trace["llm"]["fallback_used"] is True
        assert trace["llm"]["validation_passed"] is True
        assert trace["llm"]["tokens_used"] == 500
        stage_names = [s["stage"] for s in trace["pipeline_stages"]]
        assert "REMAP_REASONING" in stage_names
        assert "LLM_GENERATION" in stage_names

    @pytest.mark.asyncio
    async def test_e2e_chat_followup_and_action_extraction(self):
        from app.services.chat_service import ChatService
        from app.services.context_builder import ContextBuilder
        from app.services.llm_service import LLMService
        from app.schemas.chat import SendMessageRequest
        from app.models.user import UserPreferences

        chat_repo = MagicMock()
        chat_repo.ensure_chat = AsyncMock()
        chat_repo.get_history = AsyncMock(return_value=[
            SimpleNamespace(role="user", content="Plan a 3-day trip to Hyderabad"),
            SimpleNamespace(role="assistant", content="Here is your 3-day Hyderabad plan."),
        ])
        chat_repo.add_message = AsyncMock()

        trip_obj = SimpleNamespace(
            id="t1",
            user_id="u1",
            destination="Hyderabad",
            start_date="2026-12-10",
            end_date="2026-12-12",
            budget=300.0,
            currency="USD",
            travel_style="cultural",
            days=[{"day_number": 2, "title": "Museums", "activities": [{"id": "act-m1", "time": "10:00 AM", "title": "Salar Jung Museum", "category": "museum"}]}],
        )
        trip_repo = MagicMock()
        trip_repo.list_for_user = AsyncMock(return_value=[trip_obj])
        trip_repo.get_by_id = AsyncMock(return_value=trip_obj)

        profile_engine = MagicMock()
        profile_engine.get_preferences = AsyncMock(return_value=UserPreferences(interests=["monuments"]))

        p20 = MagicMock()
        p20.provider_name = "groq"
        p20.model_name = "openai/gpt-oss-20b"
        p20.last_usage = None
        p20.chat = AsyncMock(
            return_value='I can swap Salar Jung Museum for Golconda Fort.\n[ACTION: {"action": "replace_activity", "target_day": 2, "target_activity_id": "act-m1", "replacement_category": "monument"}]'
        )

        svc = ChatService(
            chat_repo,
            None,
            llm_service=LLMService(p20, chat_provider=p20),
            context_builder=ContextBuilder(),
            trip_repository=trip_repo,
            user_profile_engine=profile_engine,
        )

        resp = await svc.send_message(
            "u1",
            SendMessageRequest(chat_id="c1", message="Replace the museum with a historical monument", trip_id="t1"),
        )
        assert resp.action is not None
        assert resp.action["action"] == "replace_activity"
        assert resp.action["target_activity_id"] == "act-m1"
        assert "[ACTION:" not in resp.reply

    @pytest.mark.asyncio
    async def test_e2e_diary_photo_uses_gemini_vision_and_story_uses_groq_20b(self):
        from app.services.diary_service import DiaryService
        from app.services.llm_service import LLMService

        diary_repo = MagicMock()
        entry_data = {
            "id": "e1",
            "date": "2026-12-10",
            "places_visited": ["Charminar"],
            "notes": ["Tried Irani chai"],
            "expenses": [{"name": "Chai", "amount": 2.0, "currency": "USD"}],
            "photos": [],
            "ratings": {"Charminar": 5},
        }
        diary_repo.get_entry = AsyncMock(return_value=entry_data)
        diary_repo.update_entry = AsyncMock(side_effect=lambda _t, _e, _u, updates: {**entry_data, **updates})

        trip_repo = MagicMock()
        vision_svc = MagicMock()
        vision_svc.describe_travel_photo = AsyncMock(return_value={"description": "Sunset view of Charminar arches."})

        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"

        p20 = MagicMock()
        p20.provider_name = "groq"
        p20.model_name = "openai/gpt-oss-20b"
        p20.last_usage = None
        p20.generate_json = AsyncMock(return_value=json.dumps({"story": "Visited Charminar and enjoyed Irani chai at sunset."}))

        llm_svc = LLMService(p120, chat_provider=p20)
        diary_svc = DiaryService(diary_repo, trip_repo, llm_svc, vision_svc)

        updated_photo = await diary_svc.analyze_photo_and_add("t1", "e1", "u1", _TINY_PNG_BYTES, "")
        assert updated_photo["photos"][0]["gemini_description"] == "Sunset view of Charminar arches."
        vision_svc.describe_travel_photo.assert_awaited_once()

        entry_data["photos"] = updated_photo["photos"]
        updated_story = await diary_svc.generate_day_story("t1", "e1", "u1", "journal")
        assert "Charminar" in updated_story["ai_story"]
        p20.generate_json.assert_awaited_once()
        p120.generate_json.assert_not_called()

    @pytest.mark.asyncio
    async def test_e2e_alternatives_and_replace_records_feedback(self):
        from app.services.alternatives_service import AlternativeRecommendationService
        from app.services.itinerary_modifier import ItineraryModifier
        from app.integrations.place_provider import PlaceCandidate
        from app.services.llm_service import LLMService
        from app.models.trip import Trip

        place_enrichment = MagicMock()
        place_enrichment._google_enabled = True
        place_enrichment._geoapify_fallback_enabled = False
        place_enrichment._google = MagicMock()
        place_enrichment._google.search_attractions = AsyncMock(return_value=[
            PlaceCandidate(
                place_id="p_alt_1",
                name="Golconda Fort",
                lat=17.3833,
                lon=78.4011,
                address="Khair Complex, Hyderabad",
                rating=4.6,
                user_ratings_total=5000,
                types=["historical_landmark", "fort"],
                distance_m=4200,
                source="google",
            )
        ])

        rec_engine = MagicMock()
        rec_engine.score_and_rank = AsyncMock(side_effect=lambda activities, **kw: [
            SimpleNamespace(activity=activities[0], composite_score=0.91)
        ])

        mem_engine = MagicMock()
        mem_engine.get_context = AsyncMock(return_value=SimpleNamespace(feature_weights={}))
        mem_engine.record_event = AsyncMock()

        p120 = MagicMock()
        p120.provider_name = "groq"
        p120.model_name = "openai/gpt-oss-120b"
        p120.last_usage = None
        p120.generate = AsyncMock(return_value="Golconda Fort offers sweeping views and rich Qutb Shahi history.")

        alt_svc = AlternativeRecommendationService(
            place_enrichment,
            rec_engine,
            mem_engine,
            LLMService(p120),
        )

        alts = await alt_svc.get_alternatives(
            activity={"id": "a1", "title": "Salar Jung Museum", "category": "museum"},
            trip={"destination": "Hyderabad", "budget": 300.0, "days": [{"day_number": 2}]},
            user_id="u1",
            dislike_reason="Prefer outdoors",
            surrounding_activities=[{"place_enrichment": {"lat": 17.385, "lon": 78.486}}],
        )
        assert len(alts) == 1
        assert alts[0].title == "Golconda Fort"

        trip_repo = MagicMock()
        trip_repo.update_days = AsyncMock()
        modifier = ItineraryModifier(trip_repo, LLMService(p120))
        trip = Trip(
            id="t1",
            user_id="u1",
            destination="Hyderabad",
            start_date="2026-12-10",
            end_date="2026-12-12",
            budget=300.0,
            currency="USD",
            travel_style="cultural",
            days=[{
                "day_number": 2,
                "title": "Day 2",
                "activities": [
                    {"id": "a0", "time": "08:00 AM", "title": "Breakfast", "place_enrichment": {"lat": 17.385, "lon": 78.486}},
                    {"id": "a1", "time": "11:00 AM", "title": "Salar Jung Museum", "duration_minutes": 90},
                ],
            }],
            estimated_total_cost=100.0,
            is_saved=True,
        )
        mod_res = await modifier.replace_activity(
            trip,
            2,
            "a1",
            {"title": "Golconda Fort", "place_id": "p_alt_1", "place_enrichment": {"lat": 17.3833, "lon": 78.4011}},
            "u1",
        )
        assert mod_res["success"] is True
        assert mod_res["updated_trip"]["days"][0]["activities"][1]["title"] == "Golconda Fort"
        assert mod_res["updated_trip"]["days"][0]["activities"][1]["travel_time_minutes"] >= 5

        await alt_svc.record_replacement_feedback(
            user_id="u1", trip_id="t1", rejected_activity={"estimated_cost": 20}, chosen_title="Golconda Fort"
        )
        mem_engine.record_event.assert_awaited_once()
