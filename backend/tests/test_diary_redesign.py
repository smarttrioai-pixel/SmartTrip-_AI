"""
Tests for Travel Diary & Journal Redesign:
- Unique saved trips selector & removing trip from diary view without deleting saved trip
- Separate entries on same date (no overwrite) with full journal schema
- User authorization (403 on unauthorized trip/entry access)
- Summary statistics accuracy
- Photo storage validation, URL generation, path traversal protection
- PDF export with entries & embedded photo bytes
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.api.routes.diary import (
    CreateDiaryEntryRequest,
    PhotoRecordInput,
    UpdateDiaryEntryRequest,
    create_entry,
    delete_entry,
    export_pdf,
    get_diary_summary,
    list_diary_trips,
    remove_trip_from_diary,
    update_entry,
)
from app.models.trip import Trip
from app.models.user import User
from app.repositories.diary_repository import DiaryRepository
from app.services.diary_service import DiaryService
from app.services.diary_storage import DiaryPhotoStorage

# Minimal valid 1x1 PNG bytes
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _user(uid: str = "u-diary-1") -> User:
    return User(id=uid, email="diary@example.com", full_name="Diarist", is_email_verified=True)


def _trip(tid: str = "trip-1", uid: str = "u-diary-1", dest: str = "Visakhapatnam") -> Trip:
    return Trip(
        id=tid,
        user_id=uid,
        destination=dest,
        start_date="2026-12-23",
        end_date="2026-12-25",
        budget=15000.0,
        currency="INR",
        travel_style="relaxed",
        estimated_total_cost=11200.0,
        is_saved=True,
        days=[{"day_number": 1, "title": "Arrival & Temples", "activities": []}],
    )


class TestDiaryRedesign:
    @pytest.mark.asyncio
    async def test_list_diary_trips_deduplicates_and_respects_hidden_trips(self):
        t1 = _trip("t1", "u1", "Visakhapatnam")
        t2 = _trip("t2", "u1", "Hyderabad")
        t_dup = _trip("t1", "u1", "Visakhapatnam")

        trip_repo = MagicMock()
        trip_repo.list_for_user = AsyncMock(return_value=[t1, t_dup, t2])
        trip_repo.delete = AsyncMock()

        diary_repo = MagicMock()
        diary_repo.get_hidden_trip_ids = AsyncMock(return_value={"t2"})
        diary_repo.hide_trip_from_diary = AsyncMock()

        svc = DiaryService(diary_repo, trip_repo, MagicMock(), MagicMock())
        trips = await list_diary_trips(current_user=_user("u1"), diary_service=svc)

        assert [t["id"] for t in trips] == ["t1"]

        # Removing a trip from diary hides it without calling trip_repo.delete
        await remove_trip_from_diary("t1", current_user=_user("u1"), diary_service=svc)
        diary_repo.hide_trip_from_diary.assert_awaited_once_with("u1", "t1")
        trip_repo.delete.assert_not_called()

    @pytest.mark.asyncio
    async def test_create_edit_delete_summary_and_authorization(self):
        # Build lightweight in-memory fake Firestore repository
        stored_entries: dict[str, dict] = {}
        trip_obj = _trip("t1", "owner-1", "Vizag")

        class _FakeSnapshot:
            def __init__(self, doc_id: str, data: dict | None):
                self.id = doc_id
                self._data = data
                self.exists = data is not None

            def to_dict(self):
                return self._data

        class _FakeEntryDoc:
            def __init__(self, entry_id: str):
                self.id = entry_id

            async def get(self):
                return _FakeSnapshot(self.id, stored_entries.get(self.id))

            async def set(self, data: dict):
                stored_entries[self.id] = dict(data)

            async def delete(self):
                stored_entries.pop(self.id, None)

        class _FakeEntriesQuery:
            def where(self, *args, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return self

            async def stream(self):
                for eid, data in list(stored_entries.items()):
                    yield _FakeSnapshot(eid, data)

        class _FakeEntriesColl(_FakeEntriesQuery):
            def document(self, entry_id: str):
                return _FakeEntryDoc(entry_id)

        class _FakeTripDoc:
            def __init__(self, tid: str):
                self.tid = tid

            async def get(self):
                if self.tid == "t1":
                    return _FakeSnapshot("t1", trip_obj.to_dict())
                return _FakeSnapshot(self.tid, None)

            def collection(self, name: str):
                return _FakeEntriesColl()

        class _FakeTripsColl:
            def document(self, tid: str):
                return _FakeTripDoc(tid)

        db = MagicMock()
        db.collection = MagicMock(side_effect=lambda name: _FakeTripsColl() if name == "trips" else MagicMock())

        repo = DiaryRepository(db)
        trip_repo = MagicMock()
        trip_repo.get_by_id = AsyncMock(return_value=trip_obj)

        svc = DiaryService(repo, trip_repo, MagicMock(), MagicMock())
        owner = _user("owner-1")
        intruder = _user("intruder-2")

        # Create TWO separate entries on the SAME travel date — neither overwrites the other!
        e1 = await create_entry(
            trip_id="t1",
            request=CreateDiaryEntryRequest(
                title="Morning Darshan",
                date="2026-12-23",
                time="08:30",
                place_name="Simhachalam Temple",
                category="Religious & Spiritual",
                description="Peaceful morning walk up the hill.",
                rating=5,
                photos=[PhotoRecordInput(photo_id="p1", url="/api/v1/diary/photos/owner-1/p1.png")],
            ),
            current_user=owner,
            diary_service=svc,
        )
        e2 = await create_entry(
            trip_id="t1",
            request=CreateDiaryEntryRequest(
                title="Beach Sunset",
                date="2026-12-23",
                time="17:30",
                place_name="RK Beach",
                category="Nature",
                description="Watched waves at sunset.",
                rating=4,
            ),
            current_user=owner,
            diary_service=svc,
        )

        assert e1["entry_id"] != e2["entry_id"]
        assert len(stored_entries) == 2

        # Summary reflects both entries, unique places, photo, and rating average (4.5)
        summary = await get_diary_summary("t1", current_user=owner, diary_service=svc)
        assert summary["entry_count"] == 2
        assert summary["places_visited_count"] == 2
        assert summary["photos_count"] == 1
        assert summary["average_rating"] == 4.5

        # Intruder cannot edit or delete owner's entry
        with pytest.raises(HTTPException) as exc_edit:
            await update_entry(
                "t1",
                e1["entry_id"],
                UpdateDiaryEntryRequest(title="Hacked"),
                current_user=intruder,
                diary_service=svc,
            )
        assert exc_edit.value.status_code == 403

        with pytest.raises(HTTPException) as exc_del:
            await delete_entry("t1", e1["entry_id"], current_user=intruder, diary_service=svc)
        assert exc_del.value.status_code == 403

        # Owner updates entry cleanly
        updated = await update_entry(
            "t1",
            e1["entry_id"],
            UpdateDiaryEntryRequest(description="Updated morning notes!", rating=4),
            current_user=owner,
            diary_service=svc,
        )
        assert updated["description"] == "Updated morning notes!"
        assert updated["rating"] == 4

        # Owner deletes one entry
        await delete_entry("t1", e2["entry_id"], current_user=owner, diary_service=svc)
        assert len(stored_entries) == 1

    @pytest.mark.asyncio
    async def test_photo_storage_and_pdf_export_with_embedded_photo(self, tmp_path):
        os.environ["SMARTTRIP_UPLOAD_DIR"] = str(tmp_path)
        try:
            storage = DiaryPhotoStorage()
            saved = storage.save_photo(
                user_id="user-pdf",
                trip_id="trip-pdf",
                content=_TINY_PNG,
                content_type="image/png",
                original_filename="beach.png",
            )
            assert saved["url"].startswith("/api/v1/diary/photos/user-pdf/")
            filename = saved["filename"]

            loaded = storage.read_local_photo("user-pdf", filename)
            assert loaded is not None and loaded[1] == "image/png"

            # Path traversal attempt must return None
            assert storage.read_local_photo("user-pdf", "../../secrets.txt") is None

            # Reject invalid non-image uploads
            with pytest.raises(ValueError):
                storage.save_photo(
                    user_id="user-pdf",
                    trip_id="trip-pdf",
                    content=b"not-an-image",
                    content_type="text/plain",
                    original_filename="notes.txt",
                )

            # Export PDF embedding the stored photo
            trip_obj = _trip("trip-pdf", "user-pdf", "Visakhapatnam")
            trip_repo = MagicMock()
            trip_repo.get_by_id = AsyncMock(return_value=trip_obj)

            diary_repo = MagicMock()
            diary_repo.get_entries = AsyncMock(
                return_value=[
                    {
                        "entry_id": "e-pdf",
                        "title": "Beach Morning",
                        "date": "2026-12-23",
                        "time": "08:00",
                        "place_name": "Yarada Beach",
                        "category": "Nature",
                        "description": "Crystal clear waves & calm cliffs <3",
                        "rating": 5,
                        "photos": [{"photo_id": saved["photo_id"], "url": saved["url"]}],
                    }
                ]
            )
            diary_repo.get_trip_story = AsyncMock(return_value=None)

            svc = DiaryService(diary_repo, trip_repo, MagicMock(), MagicMock(), photo_storage=storage)
            resp = await export_pdf("trip-pdf", current_user=_user("user-pdf"), diary_service=svc)
            assert resp.media_type == "application/pdf"
            assert resp.body.startswith(b"%PDF-")
            assert len(resp.body) > 1000
        finally:
            os.environ.pop("SMARTTRIP_UPLOAD_DIR", None)
