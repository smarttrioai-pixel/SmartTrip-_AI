from typing import Any, Literal

from pydantic import BaseModel, Field

ChatMode = Literal["general", "trip_assistant", "trip_modification"]


class SendMessageRequest(BaseModel):
    chat_id: str | None = Field(default=None, description="Omit to start a new conversation")
    message: str = Field(..., min_length=1, max_length=4000)
    trip_id: str | None = Field(
        default=None,
        description="Active saved trip ID — injects current itinerary as context",
    )
    mode: ChatMode = Field(
        default="general",
        description="Conversation mode: general | trip_assistant | trip_modification",
    )


class ChatMessageResponse(BaseModel):
    role: str
    content: str


class SendMessageResponse(BaseModel):
    chat_id: str
    reply: str
    action: dict[str, Any] | None = None


class ChatSummary(BaseModel):
    id: str
    title: str
    trip_id: str | None = None
    trip_title: str | None = None
    mode: str = "general"
    pinned: bool = False
    archived: bool = False
    message_count: int = 0
    updated_at: str | None = None
    last_message_preview: str | None = None


class UpdateChatRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    pinned: bool | None = None
    archived: bool | None = None
    trip_id: str | None = None
    trip_title: str | None = None
    clear_trip: bool = False
    mode: ChatMode | None = None


class ConfirmModificationRequest(BaseModel):
    trip_id: str = Field(..., min_length=1)
    proposal: dict[str, Any]
    chat_id: str | None = None


class ConfirmModificationResponse(BaseModel):
    success: bool
    message: str
    updated_trip: dict[str, Any] | None = None
    conflict: str | None = None
