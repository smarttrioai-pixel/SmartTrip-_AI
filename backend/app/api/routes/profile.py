import asyncio
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import (
    CurrentUser,
    get_chat_repository,
    get_memory_engine,
    get_trip_repository,
    get_user_repository,
)
from app.cognitive.memory_engine import MemoryEngine
from app.repositories.chat_repository import ChatRepository
from app.repositories.trip_repository import TripRepository
from app.repositories.user_repository import UserRepository
from app.schemas.profile import (
    ProfileResponse,
    SyncProfileRequest,
    UpdateProfileRequest,
    UserPreferencesSchema,
)

router = APIRouter(prefix="/profile", tags=["Profile"])


def _to_response(user) -> ProfileResponse:
    return ProfileResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_email_verified=user.is_email_verified,
        profile_completed=getattr(user, "profile_completed", bool(user.full_name)),
        preferences=UserPreferencesSchema(**user.preferences.to_dict()),
    )


@router.post("/sync", response_model=ProfileResponse)
async def sync_profile(
    payload: SyncProfileRequest,
    current_user: CurrentUser,
    user_repository: Annotated[UserRepository, Depends(get_user_repository)],
) -> ProfileResponse:
    """
    Called once by the frontend immediately after Firebase signup/login.
    `CurrentUser` already lazily created the Firestore doc if it didn't
    exist; this applies the validated display name from the signup form and
    keeps email verification synchronized with Firebase Auth claims.
    """
    if payload.full_name and payload.full_name != current_user.full_name:
        current_user = await user_repository.update_profile(
            current_user.id,
            full_name=payload.full_name,
        )
    return _to_response(current_user)


@router.get("", response_model=ProfileResponse)
async def get_profile(current_user: CurrentUser) -> ProfileResponse:
    return _to_response(current_user)


@router.put("", response_model=ProfileResponse)
async def update_profile(
    payload: UpdateProfileRequest,
    current_user: CurrentUser,
    user_repository: Annotated[UserRepository, Depends(get_user_repository)],
) -> ProfileResponse:
    if payload.full_name:
        current_user = await user_repository.update_profile(current_user.id, full_name=payload.full_name)
    return _to_response(current_user)


@router.put("/preferences", response_model=ProfileResponse)
async def update_preferences(
    payload: UserPreferencesSchema,
    current_user: CurrentUser,
    user_repository: Annotated[UserRepository, Depends(get_user_repository)],
) -> ProfileResponse:
    updated_user = await user_repository.update_preferences(current_user.id, payload.model_dump())
    return _to_response(updated_user)


@router.get("/export", summary="Export authenticated user's personal data as JSON")
async def export_personal_data(
    current_user: CurrentUser,
    trip_repo: Annotated[TripRepository, Depends(get_trip_repository)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repository)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
) -> Response:
    trips = await trip_repo.list_for_user(current_user.id)
    chats = await chat_repo.list_for_user(current_user.id, include_archived=True)
    insights = await memory_engine.get_insights(current_user.id)

    payload: dict[str, Any] = {
        "profile": _to_response(current_user).model_dump(),
        "trips": [
            {
                "id": t.id,
                "destination": t.destination,
                "start_date": t.start_date,
                "end_date": t.end_date,
                "budget": t.budget,
                "currency": t.currency,
                "travel_style": t.travel_style,
                "is_saved": t.is_saved,
                "days": t.days,
            }
            for t in trips
        ],
        "chats": chats,
        "memory": {
            "preferences": [
                {"id": p.id, "source_text": p.source_text, "source_type": p.source_type, "weight": p.weight}
                for p in insights.get("preferences", [])
            ],
            "inferred_preferences": [
                {
                    "id": p.id,
                    "statement": p.statement,
                    "confidence": p.confidence,
                    "supporting_event_count": p.supporting_event_count,
                    "status": p.status,
                }
                for p in insights.get("inferred_preferences", [])
            ],
            "feature_weights": insights.get("feature_weights", {}),
        },
    }
    return Response(
        content=json.dumps(payload, indent=2, default=str).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename=SmartTrip_Data_{current_user.id}.json"},
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Delete authenticated user's account and data")
async def delete_account(
    current_user: CurrentUser,
    user_repository: Annotated[UserRepository, Depends(get_user_repository)],
    trip_repo: Annotated[TripRepository, Depends(get_trip_repository)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repository)],
) -> Response:
    trips = await trip_repo.list_for_user(current_user.id)
    for t in trips:
        await trip_repo.delete(t.id)

    chats = await chat_repo.list_for_user(current_user.id, include_archived=True)
    for c in chats:
        cid = c.get("id")
        if cid:
            await chat_repo.delete(cid, current_user.id)

    # Delete user profile and memory documents from Firestore if collection handle is present
    if hasattr(user_repository, "_collection"):
        db = user_repository._collection._client
        await user_repository._collection.document(current_user.id).delete()
        if db is not None:
            await db.collection("memory_longterm").document(current_user.id).delete()
            await db.collection("memory_behavioral").document(current_user.id).delete()

    try:
        import firebase_admin
        from firebase_admin import auth as fb_auth

        if firebase_admin._apps:
            await asyncio.to_thread(fb_auth.delete_user, current_user.id)
    except Exception:
        pass

    return Response(status_code=status.HTTP_204_NO_CONTENT)
