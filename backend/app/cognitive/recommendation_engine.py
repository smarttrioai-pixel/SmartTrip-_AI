"""
Recommendation Engine for SmartTrip AI (SCIF Framework).

Previously this class had two competing scoring methods:
- `score_and_rank` (sync) - the one actually called by PlanningEngine, but
  every factor except budget_match and interest_match was a hardcoded
  fixed constant (weather_match=0.85, crowd_match=0.80, safety_match=0.90,
  popularity_score=0.85, distance_match=0.9 - always, regardless of the
  actual activity).
- `score_and_rank_async` - genuinely called ContextEngine for real
  weather/opening-hours scoring, but was never invoked anywhere (dead
  code), and still had its own hardcoded distance_match/popularity_score
  constants plus the Paris-default coordinate bug (now fixed separately in
  context_engine.py).

Phase 4 changes:
- Consolidated to one real, async method (was already done in Phase 3).
- Added `personalization_score` factor — computed from the user's behavioral
  feature_weights (loaded from memory_behavioral/{uid}) against the
  activity's category and estimated cost. This is a real, computed value —
  not a placeholder.
- Updated composite formula: 0.30*budget + 0.30*interest + 0.25*context + 0.15*personalization
  (redistributed from 0.35/0.35/0.30 to accommodate personalization)
- distance_match and popularity_score still have no real data source —
  explicitly excluded and marked unavailable.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.cognitive.context_engine import ContextEngine, ContextScoreBreakdown
from app.models.user import UserPreferences

logger = logging.getLogger(__name__)


@dataclass
class ScoredActivity:
    activity: dict
    budget_match: float
    interest_match: float
    context: ContextScoreBreakdown
    composite_score: float
    personalization_score: float = 0.5
    personalization_source: str = "heuristic"  # "SCPM" or "heuristic"
    scpm_probability: float | None = None       # raw SCPM output (for debug/observability)
    unavailable_factors: list[str] = field(default_factory=list)


class RecommendationEngine:
    def __init__(self, context_engine: ContextEngine) -> None:
        self._context = context_engine

    async def score_and_rank(
        self,
        activities: list[dict],
        preferences: UserPreferences,
        daily_budget_hint: float,
        destination_lat: float | None = None,
        destination_lon: float | None = None,
        feature_weights: dict[str, float] | None = None,
        scpm_metadata=None,  # ModelMetadata | None — injected by PlanningEngine
        weather_by_date: dict | None = None,
        day_date=None,
    ) -> list[ScoredActivity]:
        """
        Real scoring pipeline. Resolves weather ONCE per batch/day (or reuses
        `weather_by_date` from Stage 1 LiveContext) instead of hitting Open-Meteo
        inside the per-activity loop.
        """
        scored: list[ScoredActivity] = []
        weights = feature_weights or {}

        # Resolve single batch weather snapshot (reuse Stage 1 LiveContext if present)
        prefetched_weather: dict | None = None
        if weather_by_date:
            snap = weather_by_date.get(day_date) if day_date is not None else None
            if snap is None and weather_by_date:
                snap = next(iter(weather_by_date.values()), None)
            if snap is not None:
                prefetched_weather = {
                    "status": getattr(snap, "status", "unavailable"),
                    "suitability_score": getattr(snap, "suitability_score", 0.5),
                }
        if prefetched_weather is None and destination_lat is not None and destination_lon is not None:
            weather_svc = getattr(self._context, "_weather", None)
            if weather_svc is not None and callable(getattr(weather_svc, "get_forecast", None)):
                try:
                    prefetched_weather = await weather_svc.get_forecast(destination_lat, destination_lon)
                except Exception:
                    prefetched_weather = {"status": "unavailable", "suitability_score": 0.5}

        # Initialise SCPM predictor once if model is active
        scpm_predictor = None
        if scpm_metadata is not None and scpm_metadata.is_active:
            try:
                from app.cognitive.scpm.predictor import SCPMPredictor
                scpm_predictor = SCPMPredictor()
            except Exception as exc:
                logger.warning("SCPM_PREDICTOR_INIT_ERROR: %s", exc)

        for activity in activities:
            if prefetched_weather is not None:
                context = await self._context.evaluate_context(
                    activity, lat=destination_lat, lon=destination_lon, weather_data=prefetched_weather
                )
            else:
                context = await self._context.evaluate_context(
                    activity, lat=destination_lat, lon=destination_lon
                )
            b_match = self._score_budget_fit(activity, daily_budget_hint)
            i_match = self._score_interest_match(activity, preferences.interests)

            # Personalization: SCPM when active, heuristic as fallback
            p_source = "heuristic"
            scpm_prob = None
            if scpm_predictor is not None and scpm_metadata is not None:
                try:
                    result = scpm_predictor.predict(
                        scpm_metadata,
                        category=activity.get("category", "other"),
                        estimated_cost=activity.get("estimated_cost", 0.0) or 0.0,
                        daily_budget_hint=daily_budget_hint,
                        weather_score=context.weather_score,
                        opening_hrs_score=context.opening_hours_score,
                        context_composite=context.composite,
                        budget_sensitivity=weights.get("budget_sensitivity", 0.0),
                        crowd_aversion=weights.get("crowd_aversion", 0.0),
                        novelty_seeking=weights.get("novelty_seeking", 0.0),
                        distance_tolerance=weights.get("distance_tolerance", 0.0),
                        pace_preference=weights.get("pace_preference", 0.0),
                    )
                    if result.model_active:
                        p_score = result.probability
                        p_source = "SCPM"
                        scpm_prob = result.probability
                    else:
                        p_score = self._score_personalization(activity, weights, daily_budget_hint)
                except Exception as exc:
                    logger.warning("SCPM_PREDICT_FAIL activity=%r error=%s",
                                   activity.get("title"), exc)
                    p_score = self._score_personalization(activity, weights, daily_budget_hint)
            else:
                p_score = self._score_personalization(activity, weights, daily_budget_hint)

            composite = round(
                0.30 * b_match
                + 0.30 * i_match
                + 0.25 * context.composite
                + 0.15 * p_score,
                2,
            )

            scored.append(
                ScoredActivity(
                    activity=activity,
                    budget_match=b_match,
                    interest_match=i_match,
                    context=context,
                    composite_score=composite,
                    personalization_score=p_score,
                    personalization_source=p_source,
                    scpm_probability=scpm_prob,
                    unavailable_factors=["distance_match", "popularity_score"] + context.unavailable_components,
                )
            )

        scored.sort(key=lambda s: s.composite_score, reverse=True)
        return scored

    @staticmethod
    def _score_budget_fit(activity: dict, daily_budget_hint: float) -> float:
        if daily_budget_hint <= 0:
            return 0.5
        cost = activity.get("estimated_cost", 0) or 0
        ratio = cost / daily_budget_hint
        if ratio <= 0.5:
            return 1.0
        if ratio <= 1.0:
            return 0.8
        if ratio <= 1.5:
            return 0.4
        return 0.1

    @staticmethod
    def _score_interest_match(activity: dict, interests: list[str]) -> float:
        if not interests:
            return 0.5
        text = f"{activity.get('title', '')} {activity.get('description', '')}".lower()
        matches = sum(1 for interest in interests if interest.lower() in text)
        if matches == 0:
            return 0.3
        return min(1.0, 0.5 + 0.25 * matches)

    @staticmethod
    def _score_personalization(
        activity: dict,
        feature_weights: dict[str, float],
        daily_budget_hint: float,
    ) -> float:
        """
        Compute a personalization score from the user's behavioral feature_weights.

        This translates learned tendencies (stored in memory_behavioral/{uid} and
        updated by user feedback via POST /memory/feedback) into a numeric score
        that directly affects activity ranking.

        Scoring logic:
        - budget_sensitivity < 0 (user tends to reject expensive items):
          Penalize high-cost activities.
        - crowd_aversion > 0 (user avoids crowds):
          Activities with "crowd" in enrichment types get penalized.
        - novelty_seeking > 0 (user seeks novel experiences):
          Penalize familiar/generic activities; reward unique categories.
        - pace_preference: high = prefer more activities per day (no direct
          per-activity effect, omitted to avoid gaming).

        Returns 0.0–1.0. Default is 0.5 (neutral, no personalization).
        If feature_weights is empty, returns 0.5 (equivalent to no personalization).
        """
        if not feature_weights or all(abs(v) < 0.05 for v in feature_weights.values()):
            # No meaningful personalization data yet — neutral score
            return 0.5

        score = 0.5  # start neutral
        adjustments = 0

        # --- Budget sensitivity ---
        budget_weight = feature_weights.get("budget_sensitivity", 0.0)
        if abs(budget_weight) > 0.05 and daily_budget_hint > 0:
            cost = activity.get("estimated_cost", 0) or 0
            ratio = cost / daily_budget_hint if daily_budget_hint > 0 else 0
            if budget_weight < -0.1:  # user is budget-sensitive (rejects expensive things)
                # High-cost activities get penalized proportional to how budget-sensitive the user is
                cost_penalty = ratio * abs(budget_weight) * 0.3
                score -= cost_penalty
            elif budget_weight > 0.1:  # user is comfortable spending more
                # High-cost activities get a small bonus
                if ratio > 0.8:
                    score += abs(budget_weight) * 0.1
            adjustments += 1

        # --- Novelty seeking ---
        novelty_weight = feature_weights.get("novelty_seeking", 0.0)
        if abs(novelty_weight) > 0.05:
            category = str(activity.get("category") or "").lower()
            enrichment = activity.get("place_enrichment") or {}
            place_types = enrichment.get("place_types") or []
            # "novel" categories: nature, museum, culture (less common)
            novel_categories = {"nature", "museum", "culture"}
            generic_categories = {"meal", "transport", "shopping"}
            if novelty_weight > 0.1 and category in novel_categories:
                score += novelty_weight * 0.15
            elif novelty_weight < -0.1 and category in novel_categories:
                score -= abs(novelty_weight) * 0.1
            if novelty_weight > 0.1 and category in generic_categories:
                score -= novelty_weight * 0.05
            adjustments += 1

        # --- Crowd aversion ---
        crowd_weight = feature_weights.get("crowd_aversion", 0.0)
        if abs(crowd_weight) > 0.05:
            enrichment = activity.get("place_enrichment") or {}
            user_ratings_total = enrichment.get("user_ratings_total") or 0
            # Use number of reviews as a rough proxy for crowd/popularity
            if crowd_weight > 0.1 and user_ratings_total > 10000:
                # Very popular (crowded) place — user avoids crowds
                score -= crowd_weight * 0.15
            elif crowd_weight < -0.1 and user_ratings_total > 10000:
                # User doesn't mind crowds
                score += abs(crowd_weight) * 0.05
            adjustments += 1

        # Clamp to [0.0, 1.0]
        return round(max(0.0, min(1.0, score)), 3)
