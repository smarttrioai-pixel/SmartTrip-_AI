from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from google.cloud.firestore import AsyncClient, Query
from google.cloud.firestore_v1.base_query import FieldFilter


def _normalize_entry(doc_id: str, data: dict[str, Any] | None, trip_id: str, user_id: str) -> dict[str, Any]:
    raw = dict(data or {})
    entry_id = str(raw.get("entry_id") or raw.get("id") or doc_id)
    created = raw.get("created_at")
    updated = raw.get("updated_at")
    created_iso = created.isoformat() if isinstance(created, datetime) else (str(created) if created else None)
    updated_iso = updated.isoformat() if isinstance(updated, datetime) else (str(updated) if updated else None)

    places = list(raw.get("places_visited") or [])
    place_name = raw.get("place_name") or (places[0] if places else None)
    notes = list(raw.get("notes") or [])
    description = raw.get("description")
    if description is None and notes:
        description = "\n".join(str(n) for n in notes)

    rating = raw.get("rating")
    if rating is not None:
        try:
            rating = max(1, min(5, int(rating)))
        except (TypeError, ValueError):
            rating = None

    return {
        "id": entry_id,
        "entry_id": entry_id,
        "trip_id": str(raw.get("trip_id") or trip_id),
        "user_id": str(raw.get("user_id") or user_id),
        "title": str(raw.get("title") or place_name or "Travel Memory"),
        "date": str(raw.get("date") or ""),
        "time": str(raw.get("time") or ""),
        "place_name": place_name,
        "category": str(raw.get("category") or "Other"),
        "description": str(description or ""),
        "photos": list(raw.get("photos") or []),
        "rating": rating,
        "places_visited": places,
        "notes": notes,
        "expenses": list(raw.get("expenses") or []),
        "ratings": dict(raw.get("ratings") or {}),
        "ai_story": raw.get("ai_story"),
        "writing_style": str(raw.get("writing_style") or "journal"),
        "mood": (str(raw.get("mood")).strip() or None) if raw.get("mood") else None,
        "lat": raw.get("lat"),
        "lon": raw.get("lon"),
        "is_completed_activity": bool(raw.get("is_completed_activity", False)),
        "created_at": created_iso,
        "updated_at": updated_iso,
    }


class DiaryRepository:
    def __init__(self, db: AsyncClient):
        self._db = db

    async def _verify_trip_ownership(self, trip_id: str, user_id: str) -> dict[str, Any]:
        trip_doc = await self._db.collection("trips").document(trip_id).get()
        if not trip_doc.exists:
            raise HTTPException(status_code=404, detail="Trip not found")
        trip_data = trip_doc.to_dict() or {}
        if trip_data.get("user_id") != user_id:
            raise HTTPException(status_code=403, detail="Not authorized to access this trip")
        return trip_data

    async def get_hidden_trip_ids(self, user_id: str) -> set[str]:
        doc = await self._db.collection("users").document(user_id).get()
        if not doc.exists:
            return set()
        raw = doc.to_dict() or {}
        return {str(tid) for tid in (raw.get("diary_hidden_trip_ids") or []) if tid}

    async def hide_trip_from_diary(self, user_id: str, trip_id: str) -> None:
        await self._verify_trip_ownership(trip_id, user_id)
        hidden = await self.get_hidden_trip_ids(user_id)
        hidden.add(trip_id)
        await self._db.collection("users").document(user_id).set(
            {"diary_hidden_trip_ids": sorted(hidden)},
            merge=True,
        )

    async def unhide_trip_in_diary(self, user_id: str, trip_id: str) -> None:
        hidden = await self.get_hidden_trip_ids(user_id)
        if trip_id in hidden:
            hidden.discard(trip_id)
            await self._db.collection("users").document(user_id).set(
                {"diary_hidden_trip_ids": sorted(hidden)},
                merge=True,
            )

    async def get_entries(self, trip_id: str, user_id: str) -> list[dict[str, Any]]:
        """Get all diary entries for a trip, ordered chronologically by date and time."""
        await self._verify_trip_ownership(trip_id, user_id)

        query = (
            self._db.collection("trips")
            .document(trip_id)
            .collection("diary_entries")
            .where(filter=FieldFilter("user_id", "==", user_id))
            .order_by("date", direction=Query.ASCENDING)
        )

        entries: list[dict[str, Any]] = []
        async for doc in query.stream():
            entries.append(_normalize_entry(doc.id, doc.to_dict(), trip_id, user_id))

        entries.sort(key=lambda e: (e.get("date") or "", e.get("time") or "00:00", e.get("created_at") or ""))
        return entries

    async def get_entry(self, trip_id: str, entry_id: str, user_id: str) -> dict[str, Any] | None:
        """Get a specific diary entry with ownership enforcement."""
        await self._verify_trip_ownership(trip_id, user_id)

        doc = (
            await self._db.collection("trips")
            .document(trip_id)
            .collection("diary_entries")
            .document(entry_id)
            .get()
        )
        if not doc.exists:
            return None

        data = doc.to_dict() or {}
        if data.get("user_id") != user_id:
            raise HTTPException(status_code=403, detail="Not authorized")

        return _normalize_entry(doc.id, data, trip_id, user_id)

    async def create_entry(
        self,
        trip_id: str,
        user_id: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a dedicated diary entry without overwriting existing entries on the same date."""
        await self._verify_trip_ownership(trip_id, user_id)

        collection = self._db.collection("trips").document(trip_id).collection("diary_entries")
        entry_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        place_name = (data.get("place_name") or "").strip() or None
        description = (data.get("description") or "").strip()
        places_visited = list(data.get("places_visited") or ([place_name] if place_name else []))
        notes = list(data.get("notes") or ([description] if description else []))

        rating = data.get("rating")
        if rating is not None:
            rating = max(1, min(5, int(rating)))

        entry_data = {
            "id": entry_id,
            "entry_id": entry_id,
            "trip_id": trip_id,
            "user_id": user_id,
            "title": (data.get("title") or place_name or "Travel Memory").strip(),
            "date": str(data.get("date") or ""),
            "time": str(data.get("time") or "").strip(),
            "place_name": place_name,
            "category": str(data.get("category") or "Other").strip(),
            "description": description,
            "photos": list(data.get("photos") or []),
            "rating": rating,
            "places_visited": places_visited,
            "notes": notes,
            "expenses": list(data.get("expenses") or []),
            "ratings": dict(data.get("ratings") or ({place_name: rating} if place_name and rating else {})),
            "ai_story": None,
            "writing_style": str(data.get("writing_style") or "journal"),
            "mood": (str(data.get("mood")).strip() or None) if data.get("mood") else None,
            "lat": data.get("lat"),
            "lon": data.get("lon"),
            "is_completed_activity": bool(data.get("is_completed_activity", False)),
            "created_at": now,
            "updated_at": now,
        }

        await collection.document(entry_id).set(entry_data)
        return _normalize_entry(entry_id, entry_data, trip_id, user_id)

    async def create_or_update_entry(
        self,
        trip_id: str,
        user_id: str,
        date: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Legacy helper preserved for backward compatibility when no distinct title is supplied."""
        return await self.create_entry(trip_id, user_id, {"date": date, **data})

    async def update_entry(
        self,
        trip_id: str,
        entry_id: str,
        user_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Update specific fields of an existing diary entry."""
        await self._verify_trip_ownership(trip_id, user_id)

        doc_ref = (
            self._db.collection("trips")
            .document(trip_id)
            .collection("diary_entries")
            .document(entry_id)
        )
        snapshot = await doc_ref.get()
        if not snapshot.exists:
            raise HTTPException(status_code=404, detail="Entry not found")

        entry = dict(snapshot.to_dict() or {})
        if entry.get("user_id") != user_id:
            raise HTTPException(status_code=403, detail="Not authorized")

        clean_updates = {k: v for k, v in updates.items() if k not in ("id", "entry_id", "user_id", "trip_id", "created_at")}
        clean_updates["updated_at"] = datetime.now(timezone.utc)

        if "place_name" in clean_updates:
            pname = (clean_updates["place_name"] or "").strip() or None
            clean_updates["place_name"] = pname
            if pname and not clean_updates.get("places_visited"):
                clean_updates["places_visited"] = [pname]

        if "description" in clean_updates:
            desc = (clean_updates["description"] or "").strip()
            clean_updates["description"] = desc
            if not clean_updates.get("notes"):
                clean_updates["notes"] = [desc] if desc else []

        if "rating" in clean_updates and clean_updates["rating"] is not None:
            clean_updates["rating"] = max(1, min(5, int(clean_updates["rating"])))

        entry.update(clean_updates)
        await doc_ref.set(entry)
        return _normalize_entry(entry_id, entry, trip_id, user_id)

    async def delete_entry(self, trip_id: str, entry_id: str, user_id: str) -> None:
        """Delete a diary entry."""
        entry = await self.get_entry(trip_id, entry_id, user_id)
        if not entry:
            raise HTTPException(status_code=404, detail="Entry not found")

        await (
            self._db.collection("trips")
            .document(trip_id)
            .collection("diary_entries")
            .document(entry_id)
            .delete()
        )

    async def get_trip_story(self, trip_id: str, user_id: str) -> dict[str, Any] | None:
        """Get the trip-level story document from trips/{trip_id}/trip_story/main."""
        await self._verify_trip_ownership(trip_id, user_id)

        doc = await self._db.collection("trips").document(trip_id).collection("trip_story").document("main").get()
        if not doc.exists:
            return None

        data = doc.to_dict() or {}
        if data.get("user_id") != user_id:
            raise HTTPException(status_code=403, detail="Not authorized")

        return data

    async def save_trip_story(self, trip_id: str, user_id: str, story: dict[str, Any]) -> dict[str, Any]:
        """Save/update the trip story."""
        await self._verify_trip_ownership(trip_id, user_id)

        story["user_id"] = user_id
        story["trip_id"] = trip_id
        story["updated_at"] = datetime.now(timezone.utc)

        await self._db.collection("trips").document(trip_id).collection("trip_story").document("main").set(story)
        return story
