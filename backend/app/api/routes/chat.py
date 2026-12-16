from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import CurrentUser, get_chat_service
from app.schemas.chat import (
    ChatMessageResponse,
    ChatSummary,
    ConfirmModificationRequest,
    ConfirmModificationResponse,
    SendMessageRequest,
    SendMessageResponse,
    UpdateChatRequest,
)
from app.services.chat_service import ChatService

router = APIRouter(prefix="/chat", tags=["AI Chat"])


@router.post("/messages", response_model=SendMessageResponse)
async def send_message(
    payload: SendMessageRequest,
    current_user: CurrentUser,
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> SendMessageResponse:
    try:
        return await chat_service.send_message(current_user.id, payload)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.post("/modifications/confirm", response_model=ConfirmModificationResponse)
async def confirm_chat_modification(
    payload: ConfirmModificationRequest,
    current_user: CurrentUser,
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> ConfirmModificationResponse:
    try:
        return await chat_service.confirm_modification(current_user.id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{chat_id}/messages", response_model=list[ChatMessageResponse])
async def get_history(
    chat_id: str,
    current_user: CurrentUser,
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> list[ChatMessageResponse]:
    try:
        return await chat_service.get_history(chat_id, user_id=current_user.id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("", response_model=list[ChatSummary])
async def list_chats(
    current_user: CurrentUser,
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
    include_archived: bool = Query(True),
) -> list[ChatSummary]:
    return await chat_service.list_chats(current_user.id, include_archived=include_archived)


@router.patch("/{chat_id}", response_model=ChatSummary)
async def update_chat(
    chat_id: str,
    payload: UpdateChatRequest,
    current_user: CurrentUser,
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> ChatSummary:
    try:
        updated = await chat_service.update_chat(chat_id, current_user.id, payload)
        return ChatSummary(
            id=updated["id"],
            title=updated.get("title", "New conversation"),
            trip_id=updated.get("trip_id"),
            trip_title=updated.get("trip_title"),
            mode=updated.get("mode", "general"),
            pinned=bool(updated.get("pinned", False)),
            archived=bool(updated.get("archived", False)),
            message_count=int(updated.get("message_count", 0)),
            updated_at=updated["updated_at"].isoformat() if hasattr(updated.get("updated_at"), "isoformat") else updated.get("updated_at"),
            last_message_preview=updated.get("last_message_preview"),
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.delete("/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(
    chat_id: str,
    current_user: CurrentUser,
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> Response:
    try:
        await chat_service.delete_chat(chat_id, current_user.id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
