from __future__ import annotations

from typing import Annotated, Any, Literal
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, get_diary_service
from app.services.diary_service import DiaryService
from app.services.diary_storage import get_diary_photo_storage

router = APIRouter(prefix="/diary", tags=["Travel Diary"])

DiaryCategory = Literal[
    "Sightseeing",
    "Food",
    "Adventure",
    "Nature",
    "Religious & Spiritual",
    "Shopping",
    "Personal Experience",
    "Other",
]


class PhotoRecordInput(BaseModel):
    photo_id: str | None = None
    url: str = Field(..., min_length=1, max_length=1500)
    caption: str | None = Field(default=None, max_length=300)
    gemini_description: str | None = Field(default=None, max_length=1000)
    added_at: str | None = None


class CreateDiaryEntryRequest(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    date: str = Field(..., min_length=4, max_length=30)
    time: str = Field(default="", max_length=30)
    place_name: str | None = Field(default=None, max_length=160)
    category: str = Field(default="Other", max_length=60)
    description: str = Field(default="", max_length=4000)
    photos: list[PhotoRecordInput] = Field(default_factory=list, max_length=12)
    rating: int | None = Field(default=None, ge=1, le=5)
    mood: str | None = Field(default=None, max_length=40)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    is_completed_activity: bool = False
    # Backward compatibility for legacy clients sending {date, data}
    data: dict[str, Any] | None = None


class UpdateDiaryEntryRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    date: str | None = Field(default=None, min_length=4, max_length=30)
    time: str | None = Field(default=None, max_length=30)
    place_name: str | None = Field(default=None, max_length=160)
    category: str | None = Field(default=None, max_length=60)
    description: str | None = Field(default=None, max_length=4000)
    photos: list[PhotoRecordInput] | None = Field(default=None, max_length=12)
    rating: int | None = Field(default=None, ge=1, le=5)
    mood: str | None = Field(default=None, max_length=40)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    is_completed_activity: bool | None = None
    clear_rating: bool = False


class NoteRequest(BaseModel):
    note: str


class ExpenseRequest(BaseModel):
    name: str
    amount: float
    currency: str


class PlaceRequest(BaseModel):
    place: str


class GenerateStoryRequest(BaseModel):
    writing_style: str = "journal"


@router.get("/trips", summary="List unique saved trips eligible for Travel Diary")
async def list_diary_trips(
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> list[dict[str, Any]]:
    return await diary_service.list_diary_trips(current_user.id)


@router.post("/trips/{trip_id}/remove", status_code=status.HTTP_204_NO_CONTENT, summary="Remove trip from Diary view only")
async def remove_trip_from_diary(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> Response:
    await diary_service.remove_trip_from_diary_view(trip_id, current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/photos/{user_id}/{filename}", summary="Serve uploaded diary photo bytes")
async def get_uploaded_diary_photo(user_id: str, filename: str) -> Response:
    storage = get_diary_photo_storage()
    loaded = storage.read_local_photo(user_id, filename)
    if not loaded:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not found")
    content, media_type = loaded
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{trip_id}/summary", summary="Get diary statistics summary for a trip")
async def get_diary_summary(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict[str, Any]:
    return await diary_service.get_summary(trip_id, current_user.id)


@router.get("/{trip_id}/entries", summary="Get all diary entries for a trip")
async def get_entries(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> list[dict[str, Any]]:
    return await diary_service.get_entries(trip_id, current_user.id)


@router.post("/{trip_id}/entries", status_code=status.HTTP_201_CREATED, summary="Create a new diary entry")
async def create_entry(
    trip_id: str,
    request: CreateDiaryEntryRequest,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict[str, Any]:
    if request.title or request.description or request.place_name or request.photos or request.rating is not None:
        payload = {
            "title": (request.title or "").strip() or (request.place_name or "").strip() or "Travel Memory",
            "date": request.date,
            "time": request.time,
            "place_name": request.place_name,
            "category": request.category,
            "description": request.description,
            "photos": [p.model_dump() for p in request.photos],
            "rating": request.rating,
            "mood": request.mood,
            "lat": request.lat,
            "lon": request.lon,
            "is_completed_activity": request.is_completed_activity,
        }
        return await diary_service.create_entry(trip_id, current_user.id, payload)
    if request.data:
        return await diary_service.create_entry(trip_id, current_user.id, {"date": request.date, **request.data})
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="Entry title or description is required.",
    )


@router.put("/{trip_id}/entries/{entry_id}", summary="Update a diary entry")
async def update_entry(
    trip_id: str,
    entry_id: str,
    request: UpdateDiaryEntryRequest,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict[str, Any]:
    updates = request.model_dump(exclude_unset=True)
    clear_rating = updates.pop("clear_rating", False)
    if clear_rating:
        updates["rating"] = None
    if "photos" in updates and updates["photos"] is not None:
        updates["photos"] = [p.model_dump() if hasattr(p, "model_dump") else p for p in request.photos or []]
    return await diary_service.update_entry(trip_id, entry_id, current_user.id, updates)


@router.delete("/{trip_id}/entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a diary entry")
async def delete_entry(
    trip_id: str,
    entry_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> Response:
    await diary_service.delete_entry(trip_id, entry_id, current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{trip_id}/photos/upload", summary="Upload one or more diary photos to storage")
async def upload_diary_photos(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
    files: list[UploadFile] = File(...),
) -> list[dict[str, Any]]:
    uploaded: list[dict[str, Any]] = []
    for f in files[:10]:
        content = await f.read()
        try:
            meta = await diary_service.upload_photo_file(
                trip_id=trip_id,
                user_id=current_user.id,
                content=content,
                content_type=f.content_type,
                filename=f.filename,
            )
            uploaded.append(meta)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return uploaded


@router.post("/{trip_id}/entries/{id}/note", summary="Add note")
async def add_note(
    trip_id: str,
    id: str,
    request: NoteRequest,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict:
    return await diary_service.add_note(trip_id, id, current_user.id, request.note)


@router.post("/{trip_id}/entries/{id}/expense", summary="Add expense")
async def add_expense(
    trip_id: str,
    id: str,
    request: ExpenseRequest,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict:
    return await diary_service.add_expense(trip_id, id, current_user.id, request.name, request.amount, request.currency)


@router.post("/{trip_id}/entries/{id}/place", summary="Add place visited")
async def add_place(
    trip_id: str,
    id: str,
    request: PlaceRequest,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict:
    return await diary_service.add_place_visited(trip_id, id, current_user.id, request.place)


@router.post("/{trip_id}/entries/{id}/photo", summary="Upload and analyze photo")
async def upload_photo(
    trip_id: str,
    id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
    file: UploadFile = File(None),
    image_b64: str = Form(None),
) -> dict:
    if not file and not image_b64:
        raise HTTPException(status_code=400, detail="Must provide file or image_b64")

    image_bytes = None
    if file:
        image_bytes = await file.read()

    return await diary_service.analyze_photo_and_add(
        trip_id,
        id,
        current_user.id,
        image_bytes,
        image_b64,
        content_type=file.content_type if file else "image/jpeg",
        filename=file.filename if file else "photo.jpg",
    )


@router.post("/{trip_id}/entries/{id}/generate", summary="Generate AI day story")
async def generate_day_story(
    trip_id: str,
    id: str,
    request: GenerateStoryRequest,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict:
    return await diary_service.generate_day_story(trip_id, id, current_user.id, request.writing_style)


@router.get("/{trip_id}/story", summary="Get trip story")
async def get_trip_story(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict:
    story = await diary_service._diary.get_trip_story(trip_id, current_user.id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    return story


@router.post("/{trip_id}/story/generate", summary="Generate trip story")
async def generate_trip_story(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> dict:
    return await diary_service.generate_trip_story(trip_id, current_user.id)


@router.get("/{trip_id}/export-pdf", summary="Export PDF")
async def export_pdf(
    trip_id: str,
    current_user: CurrentUser,
    diary_service: Annotated[DiaryService, Depends(get_diary_service)],
) -> Response:
    pdf_bytes = await diary_service.export_pdf(trip_id, current_user.id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=SmartTrip_Diary_{trip_id}.pdf"},
    )
