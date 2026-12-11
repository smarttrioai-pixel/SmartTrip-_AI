"""
Deterministic Cost Estimation & Sanitization Service for SmartTrip AI.

Guarantees that `estimated_total_cost` is ALWAYS a finite, non-negative float
before Pydantic validation, Firestore persistence, or API serialization, while
tracking transparent estimation provenance:
  - "estimated"   : grounded in explicit LLM/activity cost data
  - "approximate" : derived via fallback calculation from trip budget / days / activities
  - "unavailable" : insufficient valid data; 0.0 returned purely for numeric schema compatibility
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CostEstimateResult:
    estimated_total_cost: float
    status: str   # "estimated" | "approximate" | "unavailable"
    source: str
    note: str | None = None


def sanitize_finite_cost(value: Any) -> float | None:
    """
    Coerce a raw cost value into a finite non-negative float, or return None.
    Safely rejects None, booleans, NaN, +/-inf, negative numbers, and unparseable strings.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        for prefix in ("₹", "$", "€", "£", "INR", "USD"):
            if cleaned.upper().startswith(prefix):
                cleaned = cleaned[len(prefix):].strip()
        if not cleaned:
            return None
        try:
            num = float(cleaned)
        except ValueError:
            return None
    else:
        return None

    if not math.isfinite(num) or num < 0.0:
        return None
    return round(num, 2)


def _estimate_from_price_level(price_range: Any, *, is_meal: bool) -> float | None:
    """Map Google/provider price level symbols ($..$$$$ / FREE) to modest baseline INR/unit?"""
    if not price_range or not isinstance(price_range, str):
        return None
    s = price_range.strip().upper()
    if s in ("FREE", "0"):
        return 0.0
    return None


def calculate_trip_cost_estimate(
    *,
    raw_estimated_cost: Any,
    days: list[dict[str, Any]] | None,
    budget: Any = None,
    num_days: int | None = None,
    budget_context: Any = None,
) -> CostEstimateResult:
    """
    Compute a guaranteed-finite `estimated_total_cost` and transparent status.

    Priority:
      1. Valid finite positive `raw_estimated_cost` -> ("estimated", "llm_estimate")
      2. Sum of valid finite positive `activity["estimated_cost"]` across days
         -> ("estimated" if >= half of activities priced, else "approximate", "activity_sum")
      3. Valid finite positive `budget_context` / trip `budget` fallback calculation
         (~85% expected spend across trip days) -> ("approximate", "budget_fallback")
      4. Empty itinerary or no usable cost/budget inputs -> (0.0, "unavailable", "unavailable")
    """
    clean_days = [d for d in (days or []) if isinstance(d, dict)]
    all_activities = [
        act
        for d in clean_days
        for act in (d.get("activities") or [])
        if isinstance(act, dict)
    ]

    # Empty itinerary cannot produce a meaningful trip spend estimate
    if not clean_days or not all_activities:
        return CostEstimateResult(
            estimated_total_cost=0.0,
            status="unavailable",
            source="unavailable",
            note="Cost estimate unavailable because itinerary has no activities.",
        )

    explicit = sanitize_finite_cost(raw_estimated_cost)
    if explicit is not None and explicit > 0.0:
        return CostEstimateResult(
            estimated_total_cost=explicit,
            status="estimated",
            source="llm_estimate",
            note=None,
        )

    # Sum valid finite individual activity & restaurant prices
    priced_sum = 0.0
    priced_count = 0
    for act in all_activities:
        c = sanitize_finite_cost(act.get("estimated_cost"))
        if c is not None and c > 0.0:
            priced_sum += c
            priced_count += 1

    if priced_sum > 0.0:
        coverage = priced_count / max(1, len(all_activities))
        if coverage >= 0.4:
            return CostEstimateResult(
                estimated_total_cost=round(priced_sum, 2),
                status="estimated",
                source="activity_sum",
                note=None,
            )
        # Partial prices available + budget context fallback if budget exists
        valid_budget = sanitize_finite_cost(budget)
        if valid_budget and valid_budget > priced_sum:
            blended = round(max(priced_sum, valid_budget * 0.80), 2)
            return CostEstimateResult(
                estimated_total_cost=blended,
                status="approximate",
                source="partial_activity_plus_budget",
                note="Approximate total combining available prices with your trip budget.",
            )
        return CostEstimateResult(
            estimated_total_cost=round(priced_sum, 2),
            status="approximate",
            source="activity_sum_partial",
            note="Approximate total; several venues had unavailable pricing.",
        )

    # Fallback calculation using SCIF BudgetContext or request budget when venue prices are absent
    daily_b = sanitize_finite_cost(getattr(budget_context, "daily_budget", None)) if budget_context else None
    eff_days = max(1, int(num_days or len(clean_days)))
    if daily_b is not None and daily_b > 0.0:
        est = round(daily_b * eff_days * 0.85, 2)
        return CostEstimateResult(
            estimated_total_cost=est,
            status="approximate",
            source="scif_budget_context",
            note="Approximate estimate based on planned budget allocation (individual venue prices unavailable).",
        )

    valid_budget = sanitize_finite_cost(budget)
    if valid_budget is not None and valid_budget > 0.0:
        est = round(valid_budget * 0.85, 2)
        return CostEstimateResult(
            estimated_total_cost=est,
            status="approximate",
            source="trip_budget_fallback",
            note="Approximate estimate based on trip budget (individual venue prices unavailable).",
        )

    return CostEstimateResult(
        estimated_total_cost=0.0,
        status="unavailable",
        source="unavailable",
        note="Cost estimate unavailable; venue prices and trip budget were not available.",
    )
