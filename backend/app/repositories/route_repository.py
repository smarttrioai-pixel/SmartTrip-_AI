from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from google.cloud.firestore import AsyncClient, AsyncCollectionReference, Query
from google.cloud.firestore_v1.base_query import FieldFilter

COLLECTION = "saved_routes"


@dataclass
class SavedRoute:
    id: str
    user_id: str
    name: str
    origin: dict[str, Any]
    destination: dict[str, Any]
    stops: list[dict[str, Any]] = field(default_factory=list)
    mode: str = "driving"
    avoid_tolls: bool = False
    avoid_highways: bool = False
    routing_preference: str = "fastest"
    distance_km: float | None = None
    duration_minutes: int | None = None
    eta_formatted: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "name": self.name,
            "origin": self.origin,
            "destination": self.destination,
            "stops": self.stops,
            "mode": self.mode,
            "avoid_tolls": self.avoid_tolls,
            "avoid_highways": self.avoid_highways,
            "routing_preference": self.routing_preference,
            "distance_km": self.distance_km,
            "duration_minutes": self.duration_minutes,
            "eta_formatted": self.eta_formatted,
            "created_at": self.created_at,
        }

    @classmethod
    def from_snapshot(cls, doc_id: str, data: dict[str, Any] | None) -> SavedRoute:
        raw = data or {}
        created = raw.get("created_at")
        if not isinstance(created, datetime):
            created = datetime.now(timezone.utc)
        return cls(
            id=doc_id,
            user_id=str(raw.get("user_id") or ""),
            name=str(raw.get("name") or "Saved Route"),
            origin=dict(raw.get("origin") or {}),
            destination=dict(raw.get("destination") or {}),
            stops=[dict(s) for s in (raw.get("stops") or []) if isinstance(s, dict)],
            mode=str(raw.get("mode") or "driving"),
            avoid_tolls=bool(raw.get("avoid_tolls", False)),
            avoid_highways=bool(raw.get("avoid_highways", False)),
            routing_preference=str(raw.get("routing_preference") or "fastest"),
            distance_km=float(raw["distance_km"]) if raw.get("distance_km") is not None else None,
            duration_minutes=int(raw["duration_minutes"]) if raw.get("duration_minutes") is not None else None,
            eta_formatted=raw.get("eta_formatted"),
            created_at=created,
        )


class RouteRepository:
    """Firestore persistence for user-owned saved navigation routes."""

    def __init__(self, db: AsyncClient) -> None:
        self._collection: AsyncCollectionReference = db.collection(COLLECTION)

    async def create(self, route_data: dict[str, Any]) -> SavedRoute:
        route = SavedRoute(id=str(uuid.uuid4()), **route_data)
        await self._collection.document(route.id).set(route.to_dict())
        return route

    async def get_by_id(self, route_id: str) -> SavedRoute | None:
        snapshot = await self._collection.document(route_id).get()
        if not snapshot.exists:
            return None
        return SavedRoute.from_snapshot(snapshot.id, snapshot.to_dict())

    async def list_for_user(self, user_id: str) -> list[SavedRoute]:
        query = (
            self._collection
            .where(filter=FieldFilter("user_id", "==", user_id))
            .order_by("created_at", direction=Query.DESCENDING)
        )
        routes: list[SavedRoute] = []
        async for snapshot in query.stream():
            routes.append(SavedRoute.from_snapshot(snapshot.id, snapshot.to_dict()))
        return routes

    async def delete(self, route_id: str) -> None:
        await self._collection.document(route_id).delete()
