"""
Firestore-backed repository for the User profile.

Document id is always the Firebase Authentication uid — there is no
separate id generation here, unlike a typical repository, because identity
is owned by Firebase, not this collection.
"""
from __future__ import annotations

from datetime import datetime, timezone

from google.cloud.firestore import AsyncClient, AsyncCollectionReference

from app.models.user import COLLECTION, User


class UserRepository:
    def __init__(self, db: AsyncClient) -> None:
        self._collection: AsyncCollectionReference = db.collection(COLLECTION)

    async def get_by_id(self, user_id: str) -> User | None:
        snapshot = await self._collection.document(user_id).get()
        if not snapshot.exists:
            return None
        return User.from_snapshot(snapshot.id, snapshot.to_dict())

    async def create(
        self,
        *,
        uid: str,
        email: str,
        full_name: str,
        is_email_verified: bool = False,
    ) -> User:
        normalized_email = email.strip().lower()
        cleaned_name = full_name.strip()
        user = User(
            id=uid,
            email=normalized_email,
            full_name=cleaned_name,
            is_email_verified=is_email_verified,
            profile_completed=bool(cleaned_name),
        )
        await self._collection.document(uid).set(user.to_dict())
        return user

    async def update_preferences(self, user_id: str, preferences: dict) -> User:
        await self._collection.document(user_id).update(
            {"preferences": preferences, "updated_at": datetime.now(timezone.utc)}
        )
        return await self.get_by_id(user_id)  # type: ignore[return-value]

    async def update_profile(
        self,
        user_id: str,
        *,
        full_name: str,
        is_email_verified: bool | None = None,
    ) -> User:
        updates: dict = {
            "full_name": full_name.strip(),
            "profile_completed": bool(full_name.strip()),
            "updated_at": datetime.now(timezone.utc),
        }
        if is_email_verified is not None:
            updates["is_email_verified"] = is_email_verified
        await self._collection.document(user_id).update(updates)
        return await self.get_by_id(user_id)  # type: ignore[return-value]

    async def update_email_verified(self, user_id: str, *, is_email_verified: bool) -> User:
        await self._collection.document(user_id).update(
            {
                "is_email_verified": is_email_verified,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        return await self.get_by_id(user_id)  # type: ignore[return-value]
