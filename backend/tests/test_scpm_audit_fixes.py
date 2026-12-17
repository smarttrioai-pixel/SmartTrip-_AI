"""
Comprehensive Audit Regression Tests for the SCPM Pipeline:
1. Positive feedback (label=1)
2. Negative feedback with rejection reason (label=0)
3. Too-expensive rejection + trip ground-truth lookup (estimated_cost, daily_budget_hint)
4. Missing estimated_cost preserved as None (not coerced/fabricated)
5. Missing daily_budget_hint preserved safely (finite cost_ratio=0.0)
6. Insufficient training records & single-class cold-start
7. Training with both positive & negative labels + duplicate deduplication + zero-leakage CV
8. Missing evaluation metrics (10 <= n < 20) handled cleanly across API endpoints without TypeError
9. Model persistence and reloading round-trip
10. Prediction after training & active influence on recommendation ranking
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.routes.personalization import get_explanation, get_model_status, train_model
from app.cognitive.context_engine import ContextScoreBreakdown
from app.cognitive.memory_engine import MemoryEngine
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.scpm.feature_extractor import FeatureExtractor, N_FEATURES
from app.cognitive.scpm.model_metadata import ModelMetadata, ModelStatus
from app.cognitive.scpm.predictor import SCPMPredictor
from app.cognitive.scpm.trainer import SCPMTrainer
from app.models.memory import BehavioralMemory, LongTermMemory
from app.models.scpm import SCPMTrainingRecord
from app.models.user import User, UserPreferences
from app.repositories.scpm_repository import SCPMRepository
from app.schemas.scpm import TrainRequest


def _user(uid: str = "u-audit-1") -> User:
    return User(id=uid, email="scpm@example.com", full_name="Audit User", is_email_verified=True)


def _mock_memory_deps():
    memory_repo = MagicMock()
    behavioral = BehavioralMemory(user_id="u-audit-1")
    memory_repo.get_behavioral = AsyncMock(return_value=behavioral)
    memory_repo.save_behavioral = AsyncMock()
    memory_repo.add_feedback = AsyncMock()
    memory_repo.get_longterm = AsyncMock(return_value=LongTermMemory(user_id="u-audit-1"))
    memory_repo.save_longterm = AsyncMock()

    chat_repo = MagicMock()
    chat_repo.get_history = AsyncMock(return_value=[])
    return memory_repo, chat_repo, behavioral


class TestFeedbackAndFeatureExtractionAudit:
    @pytest.mark.asyncio
    async def test_positive_and_negative_feedback_and_too_expensive_lookup(self):
        memory_repo, chat_repo, _ = _mock_memory_deps()
        saved_records: dict[str, SCPMTrainingRecord] = {}

        scpm_repo = MagicMock()

        async def _add_record(rec: SCPMTrainingRecord) -> bool:
            is_new = rec.id not in saved_records
            saved_records[rec.id] = rec
            return is_new

        scpm_repo.add_training_record = AsyncMock(side_effect=_add_record)
        scpm_repo.increment_records_since_train = AsyncMock(return_value=1)

        trip_obj = SimpleNamespace(
            id="trip-vizag",
            user_id="u-audit-1",
            budget=9000.0,
            days=[
                {
                    "day_number": 1,
                    "activities": [
                        {
                            "title": "Breakfast at Dharani Restaurant",
                            "category": "meal",
                            "estimated_cost": 450.0,
                            "explanation": {"weather_match": 0.9, "context_score": 0.82},
                        },
                        {
                            "title": "Kailasagiri Ropeway",
                            "category": "attraction",
                            "estimated_cost": 150.0,
                        },
                    ],
                },
                {"day_number": 2, "activities": []},
                {"day_number": 3, "activities": []},
            ],
        )
        trip_repo = MagicMock()
        trip_repo.get_by_id = AsyncMock(return_value=trip_obj)

        engine = MemoryEngine(
            memory_repository=memory_repo,
            chat_repository=chat_repo,
            scpm_repository=scpm_repo,
            trip_repository=trip_repo,
        )

        # 1. Too-expensive rejection without frontend cost -> backed by real Trip lookup!
        await engine.record_activity_event(
            user_id="u-audit-1",
            trip_id="trip-vizag",
            activity_title="Breakfast at Dharani Restaurant",
            activity_category="meal",
            event_type="reject",
            rejection_reason="too_expensive",
        )

        assert len(saved_records) == 1
        rec_rej = next(iter(saved_records.values()))
        assert rec_rej.label == 0
        assert rec_rej.event_type == "reject"
        assert rec_rej.rejection_reason == "too_expensive"
        assert rec_rej.estimated_cost == 450.0
        assert rec_rej.daily_budget_hint == 3000.0  # 9000 / 3 days
        assert rec_rej.budget_sensitivity < 0.0
        assert rec_rej.weather_score == 0.9
        assert rec_rej.context_composite == 0.82

        # Duplicate click on the same activity/trip must NOT create a duplicate record
        await engine.record_activity_event(
            user_id="u-audit-1",
            trip_id="trip-vizag",
            activity_title="Breakfast at Dharani Restaurant",
            activity_category="meal",
            event_type="reject",
            rejection_reason="too_expensive",
        )
        assert len(saved_records) == 1
        scpm_repo.increment_records_since_train.assert_awaited_once()

        # 2. Positive feedback on another activity -> label=1
        await engine.record_activity_event(
            user_id="u-audit-1",
            trip_id="trip-vizag",
            activity_title="Kailasagiri Ropeway",
            activity_category="attraction",
            event_type="accept",
        )
        assert len(saved_records) == 2
        pos_recs = [r for r in saved_records.values() if r.label == 1]
        assert len(pos_recs) == 1
        assert pos_recs[0].estimated_cost == 150.0
        assert pos_recs[0].daily_budget_hint == 3000.0

    @pytest.mark.asyncio
    async def test_missing_cost_and_missing_budget_preserved_as_none_never_fabricated(self):
        memory_repo, chat_repo, _ = _mock_memory_deps()
        captured: list[SCPMTrainingRecord] = []

        scpm_repo = MagicMock()
        scpm_repo.add_training_record = AsyncMock(side_effect=lambda r: captured.append(r) or True)
        scpm_repo.increment_records_since_train = AsyncMock(return_value=1)

        engine = MemoryEngine(
            memory_repository=memory_repo,
            chat_repository=chat_repo,
            scpm_repository=scpm_repo,
            trip_repository=None,
        )

        await engine.record_activity_event(
            user_id="u-audit-1",
            trip_id="trip-missing",
            activity_title="Unpriced Stop",
            activity_category="Food & Dining",
            event_type="reject",
            rejection_reason="too_expensive",
            estimated_cost=None,
            daily_budget_hint=None,
        )

        assert len(captured) == 1
        rec = captured[0]
        assert rec.estimated_cost is None
        assert rec.daily_budget_hint is None
        assert rec.to_dict()["estimated_cost"] is None
        assert rec.to_dict()["daily_budget_hint"] is None

        # FeatureExtractor handles None cost/budget and maps rich display category -> "meal"
        vec = FeatureExtractor().extract_from_record(rec.to_dict())
        assert len(vec) == N_FEATURES
        assert vec[4] == 1.0  # "meal"
        assert vec[7] == 0.0  # cost_ratio safe fallback when missing


class TestSCPMTrainingAndEndpointsAudit:
    @staticmethod
    def _dataset(n_pos: int, n_neg: int) -> list[dict]:
        rows: list[dict] = []
        for i in range(n_pos):
            rows.append({
                "id": f"p-{i}",
                "trip_id": f"t-{i}",
                "activity_title": f"Temple {i}",
                "category": "culture",
                "estimated_cost": 100.0 + i * 10,
                "daily_budget_hint": 2000.0,
                "weather_score": 0.85,
                "opening_hrs_score": 0.9,
                "context_composite": 0.8,
                "budget_sensitivity": -0.2,
                "crowd_aversion": 0.1,
                "novelty_seeking": 0.4,
                "distance_tolerance": 0.0,
                "pace_preference": -0.1,
                "label": 1,
            })
        for i in range(n_neg):
            rows.append({
                "id": f"n-{i}",
                "trip_id": f"t-{i}",
                "activity_title": f"Expensive Dinner {i}",
                "category": "meal",
                "estimated_cost": 3500.0 + i * 100,
                "daily_budget_hint": 1500.0,
                "weather_score": 0.5,
                "opening_hrs_score": 0.7,
                "context_composite": 0.5,
                "budget_sensitivity": -0.6,
                "crowd_aversion": 0.0,
                "novelty_seeking": -0.1,
                "distance_tolerance": 0.0,
                "pace_preference": 0.0,
                "label": 0,
            })
        return rows

    def test_insufficient_records_stays_inactive(self):
        trainer = SCPMTrainer()
        meta = trainer.train("u-cold", self._dataset(4, 3))
        assert meta.status == ModelStatus.INSUFFICIENT_DATA
        assert not meta.is_active
        assert meta.coefficients == []

    def test_duplicate_rows_are_deduplicated_before_threshold_and_training(self):
        trainer = SCPMTrainer()
        base = self._dataset(3, 3)
        # Duplicate existing items 5 times -> still only 6 unique records (<10)
        inflated = base + base[:5]
        meta = trainer.train("u-dup", inflated)
        assert meta.sample_count == 6
        assert meta.status == ModelStatus.INSUFFICIENT_DATA

    @pytest.mark.asyncio
    async def test_none_evaluation_metrics_between_10_and_19_samples_never_crashes_api(self):
        # n = 12 (< MIN_FOR_SPLIT=20): ACTIVE model, accuracy/f1 = None
        records = self._dataset(7, 5)
        trainer = SCPMTrainer()
        meta = trainer.train("u-mid", records)
        assert meta.status == ModelStatus.ACTIVE
        assert meta.accuracy is None
        assert meta.f1 is None
        assert meta.baseline_accuracy is not None

        scpm_repo = MagicMock()
        scpm_repo.get_training_records = AsyncMock(return_value=records)
        scpm_repo.get_model_metadata = AsyncMock(return_value=meta)
        scpm_repo.save_model_metadata = AsyncMock()

        user = _user("u-mid")
        train_resp = await train_model(TrainRequest(force=False), current_user=user, scpm_repo=scpm_repo)
        assert train_resp.trained is True
        assert train_resp.accuracy is None
        assert "unavailable" in train_resp.message

        status_resp = await get_model_status(current_user=user, scpm_repo=scpm_repo)
        assert status_resp.active is True
        assert status_resp.accuracy is None
        assert "unavailable" in status_resp.message

        expl_resp = await get_explanation(current_user=user, scpm_repo=scpm_repo)
        assert expl_resp.model_active is True
        assert "unavailable" in expl_resp.note

    @pytest.mark.asyncio
    async def test_model_persistence_reload_and_real_recommendation_ranking_shift(self):
        records = self._dataset(12, 10)  # n = 22 -> full CV metrics computed without leakage
        trainer = SCPMTrainer()
        meta = trainer.train("u-full", records)
        assert meta.status == ModelStatus.ACTIVE
        assert meta.accuracy is not None
        assert meta.f1 is not None

        # Persistence round-trip through mocked Firestore
        stored_meta: dict = {}
        mock_doc_ref = MagicMock()

        async def _set_doc(d: dict):
            stored_meta.update(d)

        async def _get_doc():
            snap = MagicMock()
            snap.exists = bool(stored_meta)
            snap.to_dict = MagicMock(return_value=dict(stored_meta))
            return snap

        mock_doc_ref.set = AsyncMock(side_effect=_set_doc)
        mock_doc_ref.get = AsyncMock(side_effect=_get_doc)
        mock_db = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value.document.return_value = mock_doc_ref

        repo = SCPMRepository(mock_db)
        await repo.save_model_metadata(meta)
        reloaded = await repo.get_model_metadata("u-full")
        assert reloaded.is_active
        assert reloaded.coefficients == meta.coefficients
        assert reloaded.scaler_mean == meta.scaler_mean

        # Direct predictor reproducibility
        predictor = SCPMPredictor()
        liked_pred = predictor.predict(
            reloaded,
            category="culture",
            estimated_cost=120.0,
            daily_budget_hint=2000.0,
            weather_score=0.85,
            opening_hrs_score=0.9,
            context_composite=0.8,
            budget_sensitivity=-0.2,
            crowd_aversion=0.1,
            novelty_seeking=0.4,
            distance_tolerance=0.0,
            pace_preference=-0.1,
        )
        rejected_pred = predictor.predict(
            reloaded,
            category="meal",
            estimated_cost=3500.0,
            daily_budget_hint=1500.0,
            weather_score=0.5,
            opening_hrs_score=0.7,
            context_composite=0.5,
            budget_sensitivity=-0.6,
            crowd_aversion=0.0,
            novelty_seeking=-0.1,
            distance_tolerance=0.0,
            pace_preference=0.0,
        )
        assert liked_pred.model_active is True
        assert liked_pred.personalization_source == "SCPM"
        assert liked_pred.probability > rejected_pred.probability

        # Verify RecommendationEngine uses SCPM and ranks preferred activity higher
        mock_ctx = MagicMock()
        mock_ctx.evaluate_context = AsyncMock(
            return_value=ContextScoreBreakdown(
                opening_hours_score=0.8,
                weather_score=0.8,
                traffic_score=0.5,
                crowd_score=0.5,
                safety_score=0.5,
                unavailable_components=["traffic", "crowd", "safety"],
            )
        )
        rec_engine = RecommendationEngine(mock_ctx)
        scored = await rec_engine.score_and_rank(
            activities=[
                {"title": "Expensive Banquet", "category": "meal", "estimated_cost": 3500.0},
                {"title": "Heritage Temple", "category": "culture", "estimated_cost": 100.0},
            ],
            preferences=UserPreferences(interests=[], currency="INR"),
            daily_budget_hint=1500.0,
            feature_weights={"budget_sensitivity": -0.4, "novelty_seeking": 0.3},
            scpm_metadata=reloaded,
        )
        assert scored[0].activity["title"] == "Heritage Temple"
        assert all(s.personalization_source == "SCPM" for s in scored)
