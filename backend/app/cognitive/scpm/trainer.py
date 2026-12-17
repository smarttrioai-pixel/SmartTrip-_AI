"""
SCPM Trainer — trains a Logistic Regression model on user feedback records.

Design decisions:
  - Model: LogisticRegression(class_weight='balanced') — handles class imbalance
    without requiring equal positive/negative counts.
  - Zero-leakage evaluation: cross_val_predict evaluates a full
    sklearn Pipeline(StandardScaler, LogisticRegression) so scaling statistics
    are fitted strictly inside each training fold, never leaked from validation folds.
  - Coefficients stored as plain lists (not pickle) for Firestore compatibility.
  - Never fabricates evaluation metrics when sample count < MIN_FOR_SPLIT or
    minority class size < 2 (sets metrics to None honestly).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.cognitive.scpm.feature_extractor import FEATURE_NAMES, FeatureExtractor
from app.cognitive.scpm.model_metadata import ModelMetadata, ModelStatus

logger = logging.getLogger(__name__)

# Cold-start thresholds (override via env: SCPM_MIN_TOTAL_SAMPLES etc.)
MIN_TOTAL_SAMPLES = 10
MIN_POSITIVE_SAMPLES = 3
MIN_NEGATIVE_SAMPLES = 3

# Minimum samples needed for a train/validation split
MIN_FOR_SPLIT = 20


class SCPMTrainer:
    """
    Trains a Logistic Regression model from SCPMTrainingRecord dicts.
    """

    def __init__(
        self,
        min_total: int = MIN_TOTAL_SAMPLES,
        min_positive: int = MIN_POSITIVE_SAMPLES,
        min_negative: int = MIN_NEGATIVE_SAMPLES,
    ) -> None:
        self._min_total = min_total
        self._min_positive = min_positive
        self._min_negative = min_negative
        self._extractor = FeatureExtractor()

    @staticmethod
    def _deduplicate_records(records: list[dict]) -> list[dict]:
        """
        Deduplicate repeated feedback on the same (trip_id, activity_title) when both
        identifiers are present, preserving the latest record. Records lacking
        trip_id/activity_title (e.g., anonymous/synthetic records) are kept as-is.
        """
        deduped_anonymous: list[dict] = []
        by_key: dict[tuple[str, str], dict] = {}
        order_keys: list[tuple[str, str]] = []

        for r in records:
            trip_id = str(r.get("trip_id") or "").strip()
            title = str(r.get("activity_title") or "").strip().lower()
            if trip_id and title:
                key = (trip_id, title)
                if key not in by_key:
                    order_keys.append(key)
                by_key[key] = r
            else:
                deduped_anonymous.append(r)

        return [by_key[k] for k in order_keys] + deduped_anonymous

    def train(self, user_id: str, records: list[dict]) -> ModelMetadata:
        """
        Train SCPM on labelled records. Returns updated ModelMetadata.
        """
        meta = ModelMetadata(user_id=user_id)

        # ---- 1. Validate labels & deduplicate ----
        valid = [r for r in records if r.get("label") in (0, 1)]
        if len(valid) < len(records):
            logger.warning(
                "SCPM_TRAIN_WARN user=%s dropped %d records with invalid labels",
                user_id, len(records) - len(valid),
            )
        deduped = self._deduplicate_records(valid)
        if len(deduped) < len(valid):
            logger.info(
                "SCPM_TRAIN_DEDUP user=%s removed %d duplicate feedback records",
                user_id, len(valid) - len(deduped),
            )
        records = deduped
        n = len(records)

        labels = [int(r["label"]) for r in records]
        n_pos = sum(labels)
        n_neg = n - n_pos
        meta.sample_count = n
        meta.positive_count = n_pos
        meta.negative_count = n_neg

        # ---- 2. Cold-start check ----
        if n < self._min_total or n_pos < self._min_positive or n_neg < self._min_negative:
            logger.info(
                "SCPM_COLD_START user=%s total=%d pos=%d neg=%d — model inactive",
                user_id, n, n_pos, n_neg,
            )
            meta.status = ModelStatus.INSUFFICIENT_DATA
            return meta

        # ---- 3. Build raw feature matrix (no scaling before CV!) ----
        X = np.array([self._extractor.extract_from_record(r) for r in records], dtype=np.float64)
        y = np.array(labels, dtype=np.int32)

        def _make_lr() -> LogisticRegression:
            return LogisticRegression(
                max_iter=1000,
                class_weight="balanced",
                solver="lbfgs",
                C=1.0,
                random_state=42,
            )

        # ---- 4. Zero-leakage Cross-Validated Evaluation ----
        meta.baseline_accuracy = float(max(n_pos, n_neg) / n)
        min_class = min(n_pos, n_neg)
        k = min(5, max(2, n // 10), min_class)

        if n >= MIN_FOR_SPLIT and min_class >= 2 and k >= 2:
            cv_pipe = make_pipeline(StandardScaler(), _make_lr())
            cv = StratifiedKFold(n_splits=k, shuffle=True, random_state=42)
            y_pred = cross_val_predict(cv_pipe, X, y, cv=cv)
            y_prob = cross_val_predict(cv_pipe, X, y, cv=cv, method="predict_proba")[:, 1]

            meta.accuracy = float(accuracy_score(y, y_pred))
            meta.precision = float(precision_score(y, y_pred, zero_division=0))
            meta.recall = float(recall_score(y, y_pred, zero_division=0))
            meta.f1 = float(f1_score(y, y_pred, zero_division=0))
            try:
                meta.roc_auc = float(roc_auc_score(y, y_prob))
            except ValueError:
                meta.roc_auc = None

            logger.info(
                "SCPM_EVAL user=%s n=%d folds=%d acc=%.3f baseline=%.3f f1=%.3f",
                user_id, n, k, meta.accuracy, meta.baseline_accuracy, meta.f1,
            )
        else:
            # Dataset too small or minority class < 2 folds — report None honestly
            meta.accuracy = None
            meta.precision = None
            meta.recall = None
            meta.f1 = None
            meta.roc_auc = None
            logger.info(
                "SCPM_EVAL_SKIP user=%s n=%d min_class=%d — metrics unavailable",
                user_id, n, min_class,
            )

        # ---- 5. Final fit on all data AFTER unbiased CV evaluation ----
        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X)
        lr = _make_lr()
        lr.fit(X_scaled, y)

        # ---- 6. Store serialisable parameters ----
        meta.coefficients = lr.coef_[0].tolist()
        meta.intercept = float(lr.intercept_[0])
        meta.feature_names = list(FEATURE_NAMES)
        meta.scaler_mean = scaler.mean_.tolist()
        meta.scaler_scale = scaler.scale_.tolist()

        meta.status = ModelStatus.ACTIVE
        meta.trained_at = datetime.now(timezone.utc)
        meta.last_updated = datetime.now(timezone.utc)
        meta.records_since_last_train = 0

        logger.info(
            "SCPM_TRAINED user=%s status=active coefficients=%d",
            user_id, len(meta.coefficients),
        )
        return meta

    def get_feature_importances(self, meta: ModelMetadata) -> list[dict]:
        """Return sorted list of (feature_name, coefficient) pairs."""
        if not meta.coefficients or not meta.feature_names:
            return []
        pairs = sorted(
            zip(meta.feature_names, meta.coefficients),
            key=lambda x: abs(x[1]),
            reverse=True,
        )
        return [{"feature": name, "coefficient": round(coef, 4)} for name, coef in pairs]
