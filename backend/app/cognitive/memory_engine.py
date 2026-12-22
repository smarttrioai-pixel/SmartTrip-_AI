"""
Memory Engine (SCIF Section 6 / Phase 3 design doc Section 7).

This is the stable interface later phases (Cognitive Engines, Multi-Agent
Layer) will call through - `get_context()` is the one method Phase 4's
Recommendation Engine needs for pipeline stage 2 (Memory Retrieval).

Promotion note: the design doc specifies promotion should trigger "after
every trip completion." There's no trip-completion event in the system yet
(trips don't have an end-date-passed lifecycle hook - that's Phase 10
territory). For Phase 3, `run_promotion` is exposed as a method any caller
can invoke (wired to trip-save in trip_service.py for now, as a reasonable
proxy signal) rather than a background job - revisit once a real
completion event exists.
"""
from __future__ import annotations

import logging

from app.integrations.embeddings import cosine_similarity, embed_text
from app.models.memory import BehavioralEvent, InferredPreference, PreferenceEmbedding, new_id
from app.models.scpm import SCPMTrainingRecord
from app.repositories.chat_repository import ChatRepository
from app.repositories.memory_repository import MemoryRepository

logger = logging.getLogger(__name__)

LEARNING_RATE = 0.1
TOP_K_PREFERENCES = 10
SIMILARITY_THRESHOLD = 0.6
# Threshold for feature weight before a behavioral pattern qualifies for promotion
# to a named InferredPreference. Lowered from 0.4 to 0.3 to enable earlier promotion
# once genuine per-activity feedback (not just trip-save events) is collected.
PROMOTION_THRESHOLD = 0.3
# How many recent events are needed before promotion is evaluated.
# Lowered from 25 (which required ~25 trip saves) to 5 (achievable from
# per-activity feedback in a single trip session).
PROMOTION_LOOKBACK_EVENTS = 5  # approx. 1 trip's worth of per-activity feedback

# SCPM retraining threshold — retrain whenever this many new records accumulate.
# Configurable via SCPM_RETRAIN_THRESHOLD env var (see core/config.py).
SCPM_RETRAIN_THRESHOLD = 10

# Templated statements for the promotion algorithm (Phase 3 design doc,
# Section 5) - intentionally NOT freely LLM-generated, so every inferred
# preference is traceable to the exact feature/threshold that produced it,
# consistent with the Explainability Engine's grounding principle.
PROMOTION_TEMPLATES = {
    ("distance_tolerance", "low"): "You tend to prefer activities close to your accommodation.",
    ("distance_tolerance", "high"): "You're comfortable traveling further for the right activity.",
    ("budget_sensitivity", "low"): "You tend to prioritize value and lower-cost options.",
    ("budget_sensitivity", "high"): "You're comfortable spending more for higher-quality experiences.",
    ("crowd_aversion", "low"): "You don't mind crowded, popular attractions.",
    ("crowd_aversion", "high"): "You tend to prefer quieter, less crowded destinations.",
    ("novelty_seeking", "low"): "You tend to gravitate toward familiar, well-known experiences.",
    ("novelty_seeking", "high"): "You tend to seek out novel, off-the-beaten-path experiences.",
    ("pace_preference", "low"): "You prefer a relaxed, unhurried itinerary pace.",
    ("pace_preference", "high"): "You prefer a packed, activity-dense itinerary.",
}


class MemoryContext:
    """Combined output of get_context() - Phase 4 consumes this as-is."""

    def __init__(
        self,
        *,
        recent_conversation: list[dict],
        relevant_preferences: list[PreferenceEmbedding],
        feature_weights: dict,
    ) -> None:
        self.recent_conversation = recent_conversation
        self.relevant_preferences = relevant_preferences
        self.feature_weights = feature_weights

    def as_prompt_context(self, *, compact: bool = False, max_prefs: int = 5) -> str:
        """Renders the memory context as concise text a planning prompt can include."""
        lines: list[str] = []
        if self.relevant_preferences:
            seen_prefs: set[str] = set()
            prefs_out: list[str] = []
            for pref in self.relevant_preferences:
                txt = (getattr(pref, "source_text", None) or str(pref)).strip()
                if txt and txt.lower() not in seen_prefs:
                    seen_prefs.add(txt.lower())
                    prefs_out.append(txt[:100] if compact else txt)
                if len(prefs_out) >= max_prefs:
                    break
            if prefs_out:
                if compact:
                    lines.append("Preferences: " + "; ".join(prefs_out))
                else:
                    lines.append("Known user preferences, from past behavior:")
                    lines.extend(f"- {p}" for p in prefs_out)
        weight_notes = [
            f"{k}={v:+.2f}"
            for k, v in (self.feature_weights or {}).items()
            if isinstance(v, (int, float)) and abs(v) > 0.1
        ]
        if weight_notes:
            lines.append("Tendencies: " + ", ".join(weight_notes[:6]))
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Feature-delta resolution helpers
# ---------------------------------------------------------------------------

# Maps (rejection_reason) → {feature: direction}
# IMPORTANT: These directions are fed into record_event() which uses:
#   target = direction * signal   where signal=-1.0 for "reject"
# So to make budget_sensitivity go NEGATIVE after "too_expensive":
#   direction=+1.0 → target=(+1.0)*(-1.0)=-1.0 → weight moves negative ✓
#
# Desired semantic:
#   too_expensive  → budget_sensitivity goes NEGATIVE  (low = "prefers value")
#   too_crowded    → crowd_aversion goes POSITIVE       (high = "avoids crowds")
#   too_far        → distance_tolerance goes NEGATIVE   (low = "prefers nearby")
#   not_interested → novelty_seeking goes NEGATIVE      (low = "less novelty")
#   already_visited→ novelty_seeking goes POSITIVE      (high = "seek new things")
_REJECTION_REASON_DELTAS: dict[str, dict[str, float]] = {
    "too_expensive":   {"budget_sensitivity": 1.0},    # reject: target = 1.0*(-1.0) = -1.0 ✓
    "too_crowded":     {"crowd_aversion": -1.0},        # reject: target = (-1.0)*(-1.0) = +1.0 ✓
    "too_far":         {"distance_tolerance": 1.0},     # reject: target = 1.0*(-1.0) = -1.0 ✓
    "not_interested":  {"novelty_seeking": 0.5},        # reject: target = 0.5*(-1.0) = -0.5 ✓
    "already_visited": {"novelty_seeking": -0.5},       # reject: target = (-0.5)*(-1.0) = +0.5 ✓
    "wrong_type":      {},
    "other":           {},
}

# Maps activity category → feature directions for ACCEPT event (signal=+1.0)
# To increase novelty_seeking: direction=+1.0 → target=(+1.0)*(+1.0)=+1.0 ✓
_CATEGORY_ACCEPT_DELTAS: dict[str, dict[str, float]] = {
    "culture":     {"novelty_seeking": 0.3},
    "attraction":  {"novelty_seeking": 0.2},
    "museum":      {"novelty_seeking": 0.3},
    "nature":      {"novelty_seeking": 0.4, "crowd_aversion": 0.2},
    "shopping":    {"novelty_seeking": -0.2},
    "meal":        {},
    "transport":   {},
    "other":       {},
}



def _resolve_feature_deltas(
    activity_category: str,
    event_type: str,
    rejection_reason: str | None,
) -> dict[str, float]:
    """
    Map an activity feedback event to behavioral feature deltas.

    Rules:
    - On reject: deltas primarily come from the rejection_reason (what the user
      disliked). Category gives a weaker secondary signal.
    - On accept: deltas come from the category (what kind of thing the user liked).
    - On edit:  mild deltas, half the strength of accept.

    Returns: dict[feature_name → direction] where direction is in [-1, +1].
    The actual update magnitude is controlled by LEARNING_RATE in record_event().
    """
    deltas: dict[str, float] = {}

    if event_type == "reject":
        # Primary signal: rejection reason
        if rejection_reason and rejection_reason in _REJECTION_REASON_DELTAS:
            deltas.update(_REJECTION_REASON_DELTAS[rejection_reason])
        # Secondary signal: category (mild — -0.1 interest bias)
        cat = (activity_category or "").lower()
        if cat in ("attraction", "culture", "museum", "nature"):
            # Rejected a cultural/nature activity: mild novelty-seeking reduction
            deltas.setdefault("novelty_seeking", -0.1)

    elif event_type == "accept":
        cat = (activity_category or "").lower()
        category_deltas = _CATEGORY_ACCEPT_DELTAS.get(cat, {})
        deltas.update(category_deltas)

    elif event_type == "edit":
        # Edit = mild positive signal (user liked it enough to keep, just changed it)
        cat = (activity_category or "").lower()
        category_deltas = _CATEGORY_ACCEPT_DELTAS.get(cat, {})
        # Half the strength of accept
        deltas.update({k: v * 0.5 for k, v in category_deltas.items()})

    return deltas


class MemoryEngine:

    def __init__(
        self,
        memory_repository: MemoryRepository,
        chat_repository: ChatRepository,
        scpm_repository=None,   # SCPMRepository | None — optional, injected by deps.py
        trip_repository=None,   # TripRepository | None — optional, enables grounded cost/context lookup
    ) -> None:
        self._memory = memory_repository
        self._chats = chat_repository
        self._scpm = scpm_repository   # None = SCPM disabled for this request
        self._trips = trip_repository

    async def get_context(self, user_id: str, current_request_text: str, *, chat_id: str | None = None) -> MemoryContext:
        longterm = await self._memory.get_longterm(user_id)
        behavioral = await self._memory.get_behavioral(user_id)

        relevant_preferences: list[PreferenceEmbedding] = []
        if longterm.embeddings:
            query_vector = await embed_text(current_request_text)
            scored = [
                (cosine_similarity(query_vector, e.vector) * e.weight, e)
                for e in longterm.embeddings
            ]
            scored.sort(key=lambda pair: pair[0], reverse=True)
            relevant_preferences = [e for score, e in scored[:TOP_K_PREFERENCES] if score >= SIMILARITY_THRESHOLD]

        recent_conversation: list[dict] = []
        if chat_id:
            history = await self._chats.get_history(chat_id, limit=30)
            recent_conversation = [{"role": m.role, "content": m.content} for m in history]

        return MemoryContext(
            recent_conversation=recent_conversation,
            relevant_preferences=relevant_preferences,
            feature_weights=behavioral.feature_weights,
        )

    async def record_event(
        self, user_id: str, recommendation_id: str, event_type: str, feature_deltas: dict[str, float]
    ) -> None:
        behavioral = await self._memory.get_behavioral(user_id)

        signal = {"accept": 1.0, "reject": -1.0, "edit": 0.3}.get(event_type, 0.0)
        for feature, direction in feature_deltas.items():
            if feature not in behavioral.feature_weights:
                continue
            old_weight = behavioral.feature_weights[feature]
            target = max(-1.0, min(1.0, direction * signal))
            behavioral.feature_weights[feature] = old_weight + LEARNING_RATE * (target - old_weight)

        behavioral.recent_events.append(
            BehavioralEvent(recommendation_id=recommendation_id, event_type=event_type, feature_deltas=feature_deltas)
        )
        await self._memory.save_behavioral(behavioral)

    async def record_activity_event(
        self,
        *,
        user_id: str,
        trip_id: str,
        activity_title: str,
        activity_category: str,
        event_type: str,          # "accept" | "reject" | "edit"
        rejection_reason: str | None = None,
        rating: int | None = None,
        free_text: str | None = None,
        # SCPM context fields (pre-feedback state — no leakage)
        estimated_cost: float | None = None,
        daily_budget_hint: float | None = None,
        weather_score: float | None = None,
        opening_hrs_score: float | None = None,
        context_composite: float | None = None,
    ) -> None:
        """
        High-level method called by the /memory/feedback API endpoint.

        1. Resolves feature_deltas from activity category + rejection_reason.
        2. Calls record_event() to update behavioral feature_weights in Firestore.
        3. Persists a FeedbackMemory document to memory_feedback collection.
        4. Writes a SCPMTrainingRecord to Firestore (if SCPM repository available).
        5. Triggers run_promotion() to promote strong patterns to InferredPreferences.
        6. Auto-triggers SCPM retraining when threshold is met.
        """
        feature_deltas = _resolve_feature_deltas(activity_category, event_type, rejection_reason)

        # 1. Update behavioral memory (feature weights)
        await self.record_event(user_id, trip_id, event_type, feature_deltas)

        # 2. Persist feedback document to memory_feedback collection
        #    Derive sentiment from event_type + rating
        if event_type == "accept":
            sentiment = "positive"
        elif event_type == "reject":
            sentiment = "negative"
        else:
            sentiment = "neutral"

        if rating is not None:
            if rating >= 4:
                sentiment = "positive"
            elif rating <= 2:
                sentiment = "negative"
            else:
                sentiment = "neutral"

        full_text = activity_title
        if rejection_reason:
            full_text += f" | reason: {rejection_reason}"
        if free_text:
            full_text += f" | note: {free_text}"

        await self._memory.add_feedback(
            user_id=user_id,
            trip_id=trip_id,
            rating=rating if rating is not None else (5 if event_type == "accept" else 1),
            sentiment=sentiment,
            would_revisit=(event_type == "accept"),
            free_text=full_text if full_text != activity_title else free_text,
        )

        # 3. Write SCPM training record — only for accept/reject (not edit)
        #    Edit events have an ambiguous label so we skip them.
        if self._scpm and event_type in ("accept", "reject"):
            await self._write_scpm_record(
                user_id=user_id,
                trip_id=trip_id,
                activity_title=activity_title,
                activity_category=activity_category,
                event_type=event_type,
                rejection_reason=rejection_reason,
                estimated_cost=estimated_cost,
                daily_budget_hint=daily_budget_hint,
                weather_score=weather_score,
                opening_hrs_score=opening_hrs_score,
                context_composite=context_composite,
            )

        # 4. Attempt to promote behavioral patterns to InferredPreferences
        try:
            await self.run_promotion(user_id)
        except Exception:
            pass  # promotion is non-critical; don't fail the feedback call

    async def _write_scpm_record(
        self,
        *,
        user_id: str,
        trip_id: str,
        activity_title: str,
        activity_category: str,
        event_type: str,
        rejection_reason: str | None,
        estimated_cost: float | None,
        daily_budget_hint: float | None,
        weather_score: float | None,
        opening_hrs_score: float | None,
        context_composite: float | None,
    ) -> None:
        """
        Write one deduplicated SCPMTrainingRecord to Firestore and potentially trigger retraining.

        When `estimated_cost`, `daily_budget_hint`, `weather_score`, or `context_composite`
        are omitted by the caller, attempts a ground-truth lookup on the stored Trip/activity
        (never fabricating unknown costs). Missing values remain `None` rather than silent `0.0`.
        """
        import hashlib
        import math

        try:
            # Look up genuine activity/trip metrics if omitted by caller
            if self._trips is not None and trip_id and (
                estimated_cost is None
                or daily_budget_hint is None
                or weather_score is None
                or context_composite is None
            ):
                try:
                    trip = await self._trips.get_by_id(trip_id)
                    if trip is not None and getattr(trip, "user_id", None) == user_id:
                        days = getattr(trip, "days", None) or []
                        t_budget = getattr(trip, "budget", None)
                        if daily_budget_hint is None and t_budget is not None and float(t_budget) > 0 and days:
                            daily_budget_hint = round(float(t_budget) / max(len(days), 1), 2)

                        norm_target = (activity_title or "").strip().lower()
                        for d in days:
                            for act in (d.get("activities") or []):
                                if str(act.get("title") or "").strip().lower() == norm_target:
                                    if estimated_cost is None and act.get("estimated_cost") is not None:
                                        c_val = float(act["estimated_cost"])
                                        if math.isfinite(c_val) and c_val >= 0:
                                            estimated_cost = c_val
                                    expl = act.get("explanation") or {}
                                    if isinstance(expl, dict):
                                        if weather_score is None and expl.get("weather_match") is not None:
                                            weather_score = float(expl["weather_match"])
                                        if context_composite is None and expl.get("context_score") is not None:
                                            context_composite = float(expl["context_score"])
                                    break
                except Exception as trip_exc:
                    logger.debug("SCPM trip context lookup skipped trip=%s: %s", trip_id, trip_exc)

            behavioral = await self._memory.get_behavioral(user_id)
            weights = behavioral.feature_weights

            clean_trip = (trip_id or "").strip()
            clean_title = (activity_title or "").strip()
            record_kwargs: dict = {}
            if clean_trip and clean_title:
                dedup_key = f"{clean_trip}:{clean_title.lower()}"
                record_kwargs["id"] = hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()[:24]

            record = SCPMTrainingRecord(
                **record_kwargs,
                user_id=user_id,
                trip_id=trip_id,
                activity_title=activity_title,
                category=activity_category,
                estimated_cost=float(estimated_cost) if estimated_cost is not None else None,
                daily_budget_hint=float(daily_budget_hint) if daily_budget_hint is not None else None,
                weather_score=float(weather_score) if weather_score is not None else 0.5,
                opening_hrs_score=float(opening_hrs_score) if opening_hrs_score is not None else 0.75,
                context_composite=float(context_composite) if context_composite is not None else 0.5,
                budget_sensitivity=weights.get("budget_sensitivity", 0.0),
                crowd_aversion=weights.get("crowd_aversion", 0.0),
                novelty_seeking=weights.get("novelty_seeking", 0.0),
                distance_tolerance=weights.get("distance_tolerance", 0.0),
                pace_preference=weights.get("pace_preference", 0.0),
                label=1 if event_type == "accept" else 0,
                event_type=event_type,
                rejection_reason=rejection_reason,
            )
            added_result = await self._scpm.add_training_record(record)
            is_new_record = True if added_result is None else bool(added_result)

            # Auto-trigger retraining only when new unique feedback events accumulate
            if is_new_record:
                new_count = await self._scpm.increment_records_since_train(user_id)
                if new_count >= SCPM_RETRAIN_THRESHOLD:
                    await self._auto_retrain(user_id)

        except Exception as exc:
            # SCPM record failures must never crash the feedback endpoint
            logger.warning("SCPM_RECORD_WRITE_ERROR user=%s error=%s", user_id, exc)

    async def _auto_retrain(self, user_id: str) -> None:
        """Auto-trigger SCPM retraining in-process (lightweight for LR on small datasets)."""
        try:
            from app.cognitive.scpm.trainer import SCPMTrainer
            records = await self._scpm.get_training_records(user_id)
            trainer = SCPMTrainer()
            meta = trainer.train(user_id, records)
            await self._scpm.save_model_metadata(meta)
            logger.info(
                "SCPM_AUTO_RETRAIN user=%s status=%s samples=%d",
                user_id, meta.status.value, meta.sample_count,
            )
        except Exception as exc:
            logger.warning("SCPM_AUTO_RETRAIN_ERROR user=%s error=%s", user_id, exc)



    async def save_preference(self, user_id: str, source_text: str, source_type: str) -> None:
        vector = await embed_text(source_text)
        longterm = await self._memory.get_longterm(user_id)
        longterm.embeddings.append(
            PreferenceEmbedding(id=new_id(), vector=vector, source_text=source_text, source_type=source_type)
        )
        await self._memory.save_longterm(longterm)

    async def update_preference(self, user_id: str, preference_id: str, source_text: str) -> bool:
        longterm = await self._memory.get_longterm(user_id)
        target = next((p for p in longterm.embeddings if p.id == preference_id), None)
        if target is None:
            return False
        target.source_text = source_text.strip()
        target.vector = await embed_text(target.source_text)
        await self._memory.save_longterm(longterm)
        return True

    async def delete_preference(self, user_id: str, preference_id: str) -> bool:
        longterm = await self._memory.get_longterm(user_id)
        before = len(longterm.embeddings)
        longterm.embeddings = [p for p in longterm.embeddings if p.id != preference_id]
        if len(longterm.embeddings) == before:
            return False
        await self._memory.save_longterm(longterm)
        return True

    async def run_promotion(self, user_id: str) -> list[InferredPreference]:
        behavioral = await self._memory.get_behavioral(user_id)
        recent = behavioral.recent_events[-PROMOTION_LOOKBACK_EVENTS:]
        if len(recent) < PROMOTION_LOOKBACK_EVENTS:
            return []  # not enough signal yet to promote anything

        promoted: list[InferredPreference] = []
        longterm = await self._memory.get_longterm(user_id)
        already_promoted_features = {
            p.statement for p in longterm.inferred_preferences if p.status == "active"
        }

        for feature, weight in behavioral.feature_weights.items():
            if abs(weight) < PROMOTION_THRESHOLD:
                continue
            direction = "high" if weight > 0 else "low"
            statement = PROMOTION_TEMPLATES.get((feature, direction))
            if not statement or statement in already_promoted_features:
                continue

            supporting_events = sum(1 for e in recent if feature in e.feature_deltas)
            confidence = min(1.0, abs(weight) * (supporting_events / len(recent)))

            inference = InferredPreference(
                id=new_id(),
                statement=statement,
                confidence=round(confidence, 2),
                supporting_event_count=supporting_events,
            )
            longterm.inferred_preferences.append(inference)
            promoted.append(inference)

        if promoted:
            await self._memory.save_longterm(longterm)
        return promoted

    async def get_insights(self, user_id: str) -> dict:
        longterm = await self._memory.get_longterm(user_id)
        behavioral = await self._memory.get_behavioral(user_id)
        return {
            "preferences": longterm.embeddings,
            "inferred_preferences": [p for p in longterm.inferred_preferences if p.status == "active"],
            "feature_weights": behavioral.feature_weights,
        }

    async def reject_inference(self, user_id: str, inference_id: str) -> None:
        longterm = await self._memory.get_longterm(user_id)
        for pref in longterm.inferred_preferences:
            if pref.id == inference_id:
                pref.status = "user_rejected"
        await self._memory.save_longterm(longterm)
