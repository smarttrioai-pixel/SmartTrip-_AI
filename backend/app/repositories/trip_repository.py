from __future__ import annotations

import uuid

from google.cloud.firestore import AsyncClient, AsyncCollectionReference, Query
from google.cloud.firestore_v1.base_query import FieldFilter

from app.models.trip import COLLECTION, Trip


class TripRepository:
    def __init__(self, db: AsyncClient) -> None:
        self._collection: AsyncCollectionReference = db.collection(COLLECTION)

    async def create(self, trip_data: dict) -> Trip:
        trip = Trip(id=str(uuid.uuid4()), **trip_data)
        await self._collection.document(trip.id).set(trip.to_dict())
        return trip

    async def get_by_id(self, trip_id: str) -> Trip | None:
        snapshot = await self._collection.document(trip_id).get()
        if not snapshot.exists:
            return None
        return Trip.from_snapshot(snapshot.id, snapshot.to_dict())

    async def list_for_user(
        self,
        user_id: str,
        *,
        saved_only: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Trip]:
        query = self._collection.where(filter=FieldFilter("user_id", "==", user_id))
        if saved_only:
            query = query.where(filter=FieldFilter("is_saved", "==", True))
        query = query.order_by("created_at", direction=Query.DESCENDING)
        if offset > 0:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)

        trips: list[Trip] = []
        async for snapshot in query.stream():
            trips.append(Trip.from_snapshot(snapshot.id, snapshot.to_dict()))
        return trips

    async def set_saved(self, trip_id: str, is_saved: bool) -> None:
        await self._collection.document(trip_id).update({"is_saved": is_saved})

    async def update_days(self, trip_id: str, days: list[dict]) -> None:
        """Update only the days/activities of an existing trip (for itinerary modifications)."""
        await self._collection.document(trip_id).update({"days": days})

    async def delete(self, trip_id: str) -> None:
        await self._collection.document(trip_id).delete()

