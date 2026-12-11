"""Firestore document shapes for the itinerary/trips feature."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.services.cost_estimator import calculate_trip_cost_estimate

COLLECTION = "trips"


@dataclass
class DayPlan:
    day_number: int
    title: str
    activities: list[dict]  # [{time, title, description, location, estimated_cost}]


@dataclass
class Trip:
    id: str
    user_id: str
    destination: str
    start_date: str
    end_date: str
    budget: float
    currency: str
    travel_style: str
    days: list[dict]
    estimated_total_cost: float
    cost_estimate_status: str = "estimated"
    cost_estimate_note: str | None = None
    is_saved: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "destination": self.destination,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "budget": self.budget,
            "currency": self.currency,
            "travel_style": self.travel_style,
            "days": self.days,
            "estimated_total_cost": self.estimated_total_cost,
            "cost_estimate_status": self.cost_estimate_status,
            "cost_estimate_note": self.cost_estimate_note,
            "is_saved": self.is_saved,
            "created_at": self.created_at,
        }

    @staticmethod
    def from_snapshot(doc_id: str, data: dict) -> "Trip":
        days = data.get("days") or []
        cost_res = calculate_trip_cost_estimate(
            raw_estimated_cost=data.get("estimated_total_cost"),
            days=days,
            budget=data.get("budget"),
        )
        raw_status = data.get("cost_estimate_status")
        return Trip(
            id=doc_id,
            user_id=data["user_id"],
            destination=data["destination"],
            start_date=data["start_date"],
            end_date=data["end_date"],
            budget=data["budget"],
            currency=data["currency"],
            travel_style=data["travel_style"],
            days=days,
            estimated_total_cost=cost_res.estimated_total_cost,
            cost_estimate_status=raw_status if raw_status in ("estimated", "approximate", "unavailable") else cost_res.status,
            cost_estimate_note=data.get("cost_estimate_note") or cost_res.note,
            is_saved=data.get("is_saved", False),
            created_at=data.get("created_at", datetime.now(timezone.utc)),
        )
