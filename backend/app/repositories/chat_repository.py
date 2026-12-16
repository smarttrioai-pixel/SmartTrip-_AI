from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from google.cloud.firestore import AsyncClient, Query, Increment
from google.cloud.firestore_v1.base_query import FieldFilter

from app.models.chat import COLLECTION, MESSAGES_SUBCOLLECTION, ChatMessage

_UNSET = object()


class ChatRepository:
    def __init__(self, db: AsyncClient) -> None:
        self._db = db
        self._chats = db.collection(COLLECTION)

    def _generate_title(self, message: str) -> str:
        """Generate a concise conversation title from the first user message."""
        title = " ".join(message.strip().split())
        if not title:
            return "New conversation"
        if len(title) > 48:
            return title[:48] + "..."
        return title

    async def get_chat(self, chat_id: str) -> dict[str, Any] | None:
        snapshot = await self._chats.document(chat_id).get()
        if not snapshot.exists:
            return None
        data = snapshot.to_dict() or {}
        data["id"] = snapshot.id
        return data

    async def ensure_chat(
        self,
        chat_id: str,
        user_id: str,
        *,
        trip_id: str | None = None,
        trip_title: str | None = None,
        mode: str | None = None,
    ) -> None:
        doc_ref = self._chats.document(chat_id)
        snapshot = await doc_ref.get()

        if not snapshot.exists:
            now = datetime.now(timezone.utc)
            await doc_ref.set(
                {
                    "user_id": user_id,
                    "title": "New conversation",
                    "created_at": now,
                    "updated_at": now,
                    "message_count": 0,
                    "pinned": False,
                    "archived": False,
                    "trip_id": trip_id,
                    "trip_title": trip_title,
                    "mode": mode or ("trip_assistant" if trip_id else "general"),
                    "last_message_preview": "",
                }
            )
            return

        existing = snapshot.to_dict() or {}
        if existing.get("user_id") != user_id:
            raise PermissionError("Not authorized to access this conversation")

        updates: dict[str, Any] = {}
        if trip_id is not None and existing.get("trip_id") != trip_id:
            updates["trip_id"] = trip_id
        if trip_title is not None and existing.get("trip_title") != trip_title:
            updates["trip_title"] = trip_title
        if mode is not None and existing.get("mode") != mode:
            updates["mode"] = mode
        if updates:
            updates["updated_at"] = datetime.now(timezone.utc)
            await doc_ref.update(updates)

    async def add_message(
        self,
        chat_id: str,
        role: str,
        content: str,
    ) -> ChatMessage:
        message = ChatMessage(
            id=str(uuid.uuid4()),
            role=role,
            content=content,
        )

        messages = self._chats.document(chat_id).collection(MESSAGES_SUBCOLLECTION)
        await messages.document(message.id).set(message.to_dict())

        chat_ref = self._chats.document(chat_id)
        preview = " ".join((content or "").strip().split())[:120]
        updates: dict[str, Any] = {
            "updated_at": datetime.now(timezone.utc),
            "message_count": Increment(1),
            "last_message_preview": preview,
        }

        if role == "user":
            snapshot = await chat_ref.get()
            data = snapshot.to_dict() or {}
            if data.get("title") == "New conversation":
                updates["title"] = self._generate_title(content)

        await chat_ref.update(updates)
        return message

    async def get_history(
        self,
        chat_id: str,
        *,
        limit: int = 40,
    ) -> list[ChatMessage]:
        messages = self._chats.document(chat_id).collection(MESSAGES_SUBCOLLECTION)
        query = messages.order_by("created_at", direction=Query.ASCENDING).limit_to_last(limit)

        history: list[ChatMessage] = []
        snapshots = await query.get()
        for snapshot in snapshots:
            history.append(ChatMessage.from_snapshot(snapshot.id, snapshot.to_dict()))
        return history

    async def list_chats_for_user(
        self,
        user_id: str,
        *,
        include_archived: bool = True,
    ) -> list[dict[str, Any]]:
        query = (
            self._chats
            .where(filter=FieldFilter("user_id", "==", user_id))
            .order_by("updated_at", direction=Query.DESCENDING)
        )

        chats: list[dict[str, Any]] = []
        async for snapshot in query.stream():
            data = snapshot.to_dict() or {}
            archived = bool(data.get("archived", False))
            if not include_archived and archived:
                continue
            updated = data.get("updated_at")
            updated_iso = updated.isoformat() if isinstance(updated, datetime) else (str(updated) if updated else None)
            chats.append(
                {
                    "id": snapshot.id,
                    "title": data.get("title", "New conversation"),
                    "created_at": data.get("created_at"),
                    "updated_at": updated_iso,
                    "message_count": data.get("message_count", 0),
                    "pinned": bool(data.get("pinned", False)),
                    "archived": archived,
                    "trip_id": data.get("trip_id"),
                    "trip_title": data.get("trip_title"),
                    "mode": data.get("mode") or ("trip_assistant" if data.get("trip_id") else "general"),
                    "last_message_preview": data.get("last_message_preview") or "",
                }
            )

        # Keep pinned chats at the top while preserving updated_at descending order
        chats.sort(key=lambda c: (0 if c["pinned"] else 1, 1 if c["archived"] else 0))
        return chats

    async def update_chat(
        self,
        chat_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
        trip_id: Any = _UNSET,
        trip_title: Any = _UNSET,
        mode: str | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {"updated_at": datetime.now(timezone.utc)}
        if title is not None and title.strip():
            updates["title"] = title.strip()[:120]
        if pinned is not None:
            updates["pinned"] = bool(pinned)
        if archived is not None:
            updates["archived"] = bool(archived)
        if trip_id is not _UNSET:
            updates["trip_id"] = trip_id
        if trip_title is not _UNSET:
            updates["trip_title"] = trip_title
        if mode is not None:
            updates["mode"] = mode

        await self._chats.document(chat_id).update(updates)
        return await self.get_chat(chat_id)

    async def rename_chat(self, chat_id: str, title: str) -> None:
        await self._chats.document(chat_id).update(
            {
                "title": title.strip()[:120],
                "updated_at": datetime.now(timezone.utc),
            }
        )

    async def clear_chat(self, chat_id: str) -> None:
        messages = self._chats.document(chat_id).collection(MESSAGES_SUBCOLLECTION)
        snapshots = await messages.get()
        for snapshot in snapshots:
            await snapshot.reference.delete()

        await self._chats.document(chat_id).update(
            {
                "message_count": 0,
                "last_message_preview": "",
                "updated_at": datetime.now(timezone.utc),
            }
        )

    async def delete_chat(self, chat_id: str) -> None:
        chat_ref = self._chats.document(chat_id)
        messages = chat_ref.collection(MESSAGES_SUBCOLLECTION)
        snapshots = await messages.get()
        for snapshot in snapshots:
            await snapshot.reference.delete()
        await chat_ref.delete()
