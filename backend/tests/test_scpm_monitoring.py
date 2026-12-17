"""
SCPM Monitoring, Structured Logging, and Recommendation Explainability Tests.
Verifies:
1. RecommendationEngine + ExplainabilityEngine expose base/final/SCPM probability and rank direction
   only when SCPM is active, and emit structured INFO logs without PII or tokens.
2. Cold-start (inactive) SCPM never claims SCPM applied or fabricates probabilities.
3. CognitiveContext.to_trace_dict() preserves scpm_trace from PlanningEngine provider_trace.
4. /analytics/dashboard builder returns model_version, records_since_last_train, and None accuracy (never 0.0) when n < 20.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.routes.analytics import _build_dashboard
from app.cognitive.context_engine import ContextScoreBreakdown
from app.cognitive.explainability_engine import ExplainabilityEngine
from app.cognitive.live_context import CognitiveContext, LiveContext
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.scpm.feature_extractor import N_FEATURES
from app.cognitive.scpm.model_metadata import ModelMetadata, ModelStatus
from app.models.user import User, UserPreferences
from app.schemas.trip import ExplanationResponse


def _active_metadata() -> ModelMetadata:
    # Feature order includes category encoding + numeric signals;
    # set coefficients on first two features so active SCPM shifts predictions.
    coeffs = [0.0] * N_FEATURES
    coeffs[0] = 2.0
    coeffs[1] = -2.0
    return ModelMetadata(
        user_id="secret-user-token-uid",
        status=ModelStatus.ACTIVE,
        model_version="SCPM-v1",
        sample_count=12,
        positive_count=8,
        negative_count=4,
        accuracy=None,          # unavailable for n < 20
        baseline_accuracy=0.667,
        f1=None,
        trained_at=datetime(2026, 12, 17, 5, 0, tzinfo=timezone.utc),
        records_since_last_train=2,
        coefficients=coeffs,
        intercept=0.0,
        scaler_mean=[0.0] * N_FEATURES,
        scaler_scale=[1.0] * N_FEATURES,
    )


def _inactive_metadata() -> ModelMetadata:
    return ModelMetadata(
        user_id="secret-user-token-uid",
        status=ModelStatus.INSUFFICIENT_DATA,
        model_version="SCPM-v1",
        sample_count=4,
        positive_count=2,
        negative_count=2,
        accuracy=None,
        baseline_accuracy=None,
    )


def _make_rec_engine() -> RecommendationEngine:
    ctx_engine = MagicMock()
    ctx_engine.evaluate_context = AsyncMock(
        return_value=ContextScoreBreakdown(
            opening_hours_score=0.75,
            weather_score=0.8,
            traffic_score=0.75,
            crowd_score=0.75,
            safety_score=0.85,
            unavailable_components=[],
        )
    )
    return RecommendationEngine(context_engine=ctx_engine)


class TestSCPMMonitoringLoggingAndExplainability:
    @pytest.mark.asyncio
    async def test_active_scpm_emits_structured_info_logs_and_explainability_no_pii(self, caplog):
        rec_engine = _make_rec_engine()
        expl_engine = ExplainabilityEngine()
        meta = _active_metadata()

        activities = [
            {"title": "Kailasagiri Hilltop Park", "category": "sights", "estimated_cost": 100.0},
            {"title": "Dharani Restaurant", "category": "meal", "estimated_cost": 1500.0},
        ]
        prefs = UserPreferences(interests=["sights", "culture"])

        with caplog.at_level(logging.INFO, logger="app.cognitive.recommendation_engine"):
            scored = await rec_engine.score_and_rank(
                activities=activities,
                preferences=prefs,
                daily_budget_hint=2000.0,
                scpm_metadata=meta,
            )

        assert len(scored) == 2
        for s in scored:
            assert s.personalization_source == "SCPM"
            assert s.scpm_probability is not None
            assert s.base_ranking_score is not None
            assert s.final_ranking_score is not None
            assert s.scpm_rank_direction in ("increased", "decreased", "unchanged")

            exp = expl_engine.explain(s)
            exp_dict = exp.to_dict()
            schema_obj = ExplanationResponse(**exp_dict)
            assert schema_obj.personalization_source == "SCPM"
            assert schema_obj.scpm_probability == s.scpm_probability
            assert schema_obj.base_ranking_score == s.base_ranking_score
            assert schema_obj.final_ranking_score == s.final_ranking_score
            assert schema_obj.scpm_rank_direction == s.scpm_rank_direction

        info_text = "\n".join(r.getMessage() for r in caplog.records if r.levelno == logging.INFO)
        assert "SCPM_MODEL_LOADED" in info_text
        assert "SCPM_ACTIVITY_SCORE" in info_text
        assert "Kailasagiri Hilltop Park" in info_text
        assert "SCPM_STAGE9_SUMMARY" in info_text
        assert "scpm_applied=2" in info_text
        # Must never leak user IDs, emails, or auth tokens
        assert "secret-user-token-uid" not in info_text
        assert "Bearer" not in info_text

    @pytest.mark.asyncio
    async def test_inactive_scpm_never_claims_influence_and_skips_cleanly(self, caplog):
        rec_engine = _make_rec_engine()
        expl_engine = ExplainabilityEngine()
        meta = _inactive_metadata()

        activities = [
            {"title": "RK Beach", "category": "sights", "estimated_cost": 0.0},
        ]
        prefs = UserPreferences(interests=["sights"])

        with caplog.at_level(logging.INFO, logger="app.cognitive.recommendation_engine"):
            scored = await rec_engine.score_and_rank(
                activities=activities,
                preferences=prefs,
                daily_budget_hint=1000.0,
                scpm_metadata=meta,
            )

        assert len(scored) == 1
        assert scored[0].personalization_source == "heuristic"
        assert scored[0].scpm_probability is None
        assert scored[0].scpm_rank_direction is None

        exp_dict = expl_engine.explain(scored[0]).to_dict()
        assert exp_dict["personalization_source"] == "heuristic"
        assert exp_dict["scpm_probability"] is None
        assert exp_dict["scpm_rank_direction"] is None

        info_text = "\n".join(r.getMessage() for r in caplog.records if r.levelno == logging.INFO)
        assert "SCPM_STAGE9_SUMMARY" in info_text
        assert "applied=False" in info_text
        assert "SCPM_MODEL_LOADED" not in info_text

    def test_cognitive_context_to_trace_dict_includes_scpm_trace(self):
        ctx = CognitiveContext(
            current_request={"destination": "Vizag"},
            memory_items=0,
            memory_summary="",
            live_context=LiveContext(),
            constraints=[],
            decisions=[],
            provider_trace={
                "diagnostics": {},
                "scpm_trace": {
                    "applied": True,
                    "reason": "applied",
                    "model_version": "SCPM-v1",
                    "candidates_scored": 4,
                    "increased_count": 2,
                    "decreased_count": 1,
                    "items": [
                        {
                            "activity_name": "Kailasagiri",
                            "pool": "attraction",
                            "base_score": 82.0,
                            "scpm_probability": 0.88,
                            "final_blended_score": 83.2,
                            "rank_before": 3,
                            "rank_after": 1,
                            "direction": "increased",
                        }
                    ],
                },
            },
        )
        trace = ctx.to_trace_dict()
        assert "scpm_trace" in trace
        assert trace["scpm_trace"]["applied"] is True
        assert trace["scpm_trace"]["items"][0]["activity_name"] == "Kailasagiri"
        assert trace["scpm_trace"]["items"][0]["direction"] == "increased"

    @pytest.mark.asyncio
    async def test_analytics_dashboard_preserves_none_accuracy_and_model_version(self):
        user = User(id="u-1", email="test@example.com", full_name="Tester", is_email_verified=True)
        trip_repo = MagicMock()
        trip_repo.list_for_user = AsyncMock(return_value=[])

        mem_engine = MagicMock()
        mem_engine.get_insights = AsyncMock(
            return_value={"preferences": [], "inferred_preferences": [], "feature_weights": {}}
        )

        scpm_repo = MagicMock()
        scpm_repo.get_model_metadata = AsyncMock(return_value=_active_metadata())
        scpm_repo.count_training_records = AsyncMock(return_value=(12, 8, 4))

        dash = await _build_dashboard(user, trip_repo, mem_engine, scpm_repository=scpm_repo)
        pm = dash["personalization_model"]
        assert pm["available"] is True
        assert pm["active"] is True
        assert pm["model_version"] == "SCPM-v1"
        assert pm["records_since_last_train"] == 2
        assert pm["accuracy"] is None          # Must NEVER fabricate 0.0 when n < 20
        assert pm["baseline_accuracy"] == 0.667
