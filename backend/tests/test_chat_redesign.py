"""
Tests for AI Chat UI/UX & Backend Redesign:
- Chat ownership verification (403/404 on history, rename, pin, archive, delete)
- Delete chat does NOT delete associated saved trip
- Saved Trip Assistant answers strictly from actual trip data and stays read-only (action=None)
- Trip Modification mode produces a dry-run Google Places proposal (requires_confirmation=True) without mutating Firestore
- Explicit confirmation executes ItineraryModifier and persists updated days
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.routes.chat import confirm_chat_modification, delete_chat, get_history, update_chat
from app.integrations.place_provider import GeoPoint, PlaceCandidate
from app.models.chat import ChatMessage
from app.models.trip import Trip
from app.models.user import User
from app.schemas.chat import (
    ConfirmModificationRequest,
    SendMessageRequest,
    UpdateChatRequest,
)
from app.services.chat_service import ChatService
from app.services.context_builder import ContextBuilder


def _user(uid: str = "u-1") -> User:
    return User(id=uid, email="chat@example.com", full_name="Traveler", is_email_verified=True)


def _sample_trip(user_id: str = "u-1") -> Trip:
    return Trip(
        id="trip-vizag-1",
        user_id=user_id,
        destination="Visakhapatnam",
        start_date="2026-12-20",
        end_date="2026-12-22",
        budget=12000.0,
        currency="INR",
        travel_style="relaxed",
        estimated_total_cost=9500.0,
        is_saved=True,
        days=[
            {
                "day_number": 1,
                "title": "Coastal Highlights",
                "activities": [
                    {
                        "id": "act-1",
                        "time": "10:00 AM",
                        "title": "INS Kursura Submarine Museum",
                        "category": "museum",
                        "estimated_cost": 100.0,
                        "opening_hours": "Tuesday: 2:00 PM - 8:30 PM",
                    },
                    {
                        "id": "act-2",
                        "time": "01:00 PM",
                        "title": "Dharani Restaurant",
                        "category": "meal",
                        "estimated_cost": 600.0,
                    },
                ],
            }
        ],
    )


class TestChatRedesignService:
    @pytest.mark.asyncio
    async def test_saved_trip_assistant_is_readonly_and_grounded_in_trip_data(self):
        chat_repo = MagicMock()
        chat_repo.ensure_chat = AsyncMock()
        chat_repo.get_history = AsyncMock(return_value=[])
        chat_repo.add_message = AsyncMock(return_value=ChatMessage(id="m1", role="assistant", content="ok"))

        trip = _sample_trip("u-1")
        trip_repo = MagicMock()
        trip_repo.get_by_id = AsyncMock(return_value=trip)
        trip_repo.list_for_user = AsyncMock(return_value=[trip])
        trip_repo.update_days = AsyncMock()

        captured_prompt = {}

        async def _fake_chat(system_prompt, history, user_prompt, max_tokens=1024):
            captured_prompt["user_prompt"] = user_prompt
            # Even if the model tries emitting an ACTION tag in read-only mode, service strips/blocks it
            return 'Your Day 1 visits INS Kursura Submarine Museum.\n[ACTION: {"action": "remove_activity", "target_day": 1}]'

        llm = MagicMock()
        llm.chat = AsyncMock(side_effect=_fake_chat)

        svc = ChatService(
            chat_repository=chat_repo,
            llm_service=llm,
            context_builder=ContextBuilder(),
            trip_repository=trip_repo,
        )

        res = await svc.send_message(
            "u-1",
            SendMessageRequest(
                message="What is scheduled on Day 1 and what are its hours?",
                trip_id="trip-vizag-1",
                mode="trip_assistant",
            ),
        )

        assert res.action is None  # Read-only mode must never emit mutations!
        assert "INS Kursura Submarine Museum" in captured_prompt["user_prompt"]
        assert "Estimated Total Cost: 9500.0 INR" in captured_prompt["user_prompt"]
        trip_repo.update_days.assert_not_called()

    @pytest.mark.asyncio
    async def test_trip_modification_proposes_google_candidate_without_saving_until_confirmed(self):
        chat_repo = MagicMock()
        chat_repo.ensure_chat = AsyncMock()
        chat_repo.get_history = AsyncMock(return_value=[])
        chat_repo.get_chat = AsyncMock(return_value={"id": "c-1", "user_id": "u-1"})
        chat_repo.add_message = AsyncMock(return_value=ChatMessage(id="m1", role="assistant", content="ok"))

        trip = _sample_trip("u-1")
        trip_repo = MagicMock()
        trip_repo.get_by_id = AsyncMock(return_value=trip)
        trip_repo.list_for_user = AsyncMock(return_value=[trip])
        trip_repo.update_days = AsyncMock()

        llm = MagicMock()
        llm.chat = AsyncMock(return_value="I found **Kailasagiri** on Google Places for Day 1. Review and confirm below.")
        llm.generate_json = AsyncMock(
            return_value={
                "action": "add_activity",
                "target_day": 1,
                "preferred_place_name": "Kailasagiri",
                "constraints": {"category": "attraction", "time": "04:00 PM"},
                "explanation": "Add Kailasagiri at 04:00 PM on Day 1.",
            }
        )

        google_mock = MagicMock()
        google_mock.is_available = True
        google_mock.geocode = AsyncMock(return_value=GeoPoint(lat=17.6868, lon=83.2185, display_name="Visakhapatnam"))
        google_mock.search_attractions_by_text = AsyncMock(
            return_value=[
                PlaceCandidate(
                    place_id="ChIJKailasagiri",
                    name="Kailasagiri",
                    lat=17.7492,
                    lon=83.3422,
                    address="Hill Top Rd, Visakhapatnam",
                    rating=4.5,
                    user_ratings_total=22000,
                    types=["tourist_attraction", "viewpoint"],
                    opening_hours="Daily: 10:00 AM - 8:00 PM",
                    source="google",
                )
            ]
        )

        svc = ChatService(
            chat_repository=chat_repo,
            llm_service=llm,
            context_builder=ContextBuilder(),
            trip_repository=trip_repo,
        )

        with patch("app.integrations.google_places_provider.get_google_places_provider", return_value=google_mock):
            res = await svc.send_message(
                "u-1",
                SendMessageRequest(
                    chat_id="c-1",
                    message="Add Kailasagiri to Day 1 at 4 PM",
                    trip_id="trip-vizag-1",
                    mode="trip_modification",
                ),
            )

        # Proposal is returned with requires_confirmation=True, and trip is NOT mutated yet
        assert res.action is not None
        assert res.action["requires_confirmation"] is True
        assert res.action["action"] == "add_activity"
        assert res.action["candidate_place"]["title"] == "Kailasagiri"
        assert res.action["candidate_place"]["verified"] is True
        trip_repo.update_days.assert_not_called()

        # Confirming persists the modification to Firestore
        confirm_res = await confirm_chat_modification(
            payload=ConfirmModificationRequest(
                trip_id="trip-vizag-1",
                proposal=res.action,
                chat_id="c-1",
            ),
            current_user=_user("u-1"),
            chat_service=svc,
        )
        assert confirm_res.success is True
        assert confirm_res.updated_trip is not None
        titles = [a["title"] for a in confirm_res.updated_trip["days"][0]["activities"]]
        assert "Kailasagiri" in titles
        trip_repo.update_days.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_chat_ownership_rename_pin_archive_and_safe_delete(self):
        chat_repo = MagicMock()
        chat_repo.get_chat = AsyncMock(
            return_value={
                "id": "chat-1",
                "user_id": "owner-1",
                "title": "Vizag Plan",
                "trip_id": "trip-vizag-1",
                "pinned": False,
                "archived": False,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        chat_repo.get_history = AsyncMock(return_value=[ChatMessage(id="m1", role="user", content="Hi")])
        chat_repo.update_chat = AsyncMock(
            return_value={
                "id": "chat-1",
                "title": "Renamed Vizag Chat",
                "trip_id": "trip-vizag-1",
                "trip_title": "Visakhapatnam – 1 Days",
                "mode": "trip_assistant",
                "pinned": True,
                "archived": False,
                "message_count": 2,
                "updated_at": datetime.now(timezone.utc),
                "last_message_preview": "Hi",
            }
        )
        chat_repo.delete_chat = AsyncMock()

        trip_repo = MagicMock()
        trip_repo.delete = AsyncMock()

        svc = ChatService(
            chat_repository=chat_repo,
            llm_service=MagicMock(),
            context_builder=ContextBuilder(),
            trip_repository=trip_repo,
        )

        # Another user cannot read, update, or delete
        with pytest.raises(HTTPException) as exc_hist:
            await get_history("chat-1", current_user=_user("intruder"), chat_service=svc)
        assert exc_hist.value.status_code == 403

        with pytest.raises(HTTPException) as exc_upd:
            await update_chat(
                "chat-1",
                payload=UpdateChatRequest(title="Hacked"),
                current_user=_user("intruder"),
                chat_service=svc,
            )
        assert exc_upd.value.status_code == 403

        with pytest.raises(HTTPException) as exc_del:
            await delete_chat("chat-1", current_user=_user("intruder"), chat_service=svc)
        assert exc_del.value.status_code == 403

        # Owner can rename/pin and delete conversation WITHOUT deleting the linked saved trip!
        updated = await update_chat(
            "chat-1",
            payload=UpdateChatRequest(title="Renamed Vizag Chat", pinned=True),
            current_user=_user("owner-1"),
            chat_service=svc,
        )
        assert updated.title == "Renamed Vizag Chat"
        assert updated.pinned is True

        await delete_chat("chat-1", current_user=_user("owner-1"), chat_service=svc)
        chat_repo.delete_chat.assert_awaited_once_with("chat-1")
        trip_repo.delete.assert_not_called()
