from __future__ import annotations

import base64
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.repositories.diary_repository import DiaryRepository
from app.repositories.trip_repository import TripRepository
from app.services.diary_storage import DiaryPhotoStorage, get_diary_photo_storage
from app.services.llm_service import LLMService

logger = logging.getLogger(__name__)


class DiaryService:
    def __init__(
        self,
        diary_repo: DiaryRepository,
        trip_repo: TripRepository,
        llm_service: LLMService,
        gemini_provider,
        photo_storage: DiaryPhotoStorage | None = None,
    ):
        self._diary = diary_repo
        self._trips = trip_repo
        self._llm = llm_service
        self._gemini = gemini_provider
        self._storage = photo_storage or get_diary_photo_storage()

    # ------------------------------------------------------------------
    # Diary Trips Selection & Isolation (Never deletes saved trips)
    # ------------------------------------------------------------------

    async def list_diary_trips(self, user_id: str) -> list[dict[str, Any]]:
        """
        Return unique saved trips belonging to the authenticated user,
        excluding trips explicitly removed from the Diary view.
        """
        all_saved = await self._trips.list_for_user(user_id, saved_only=True)
        hidden_ids = await self._diary.get_hidden_trip_ids(user_id)

        seen_ids: set[str] = set()
        results: list[dict[str, Any]] = []
        for t in all_saved:
            if t.id in seen_ids or t.id in hidden_ids:
                continue
            seen_ids.add(t.id)
            results.append(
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
            )
        return results

    async def remove_trip_from_diary_view(self, trip_id: str, user_id: str) -> None:
        """Hide a trip from the Travel Diary selector without deleting the saved trip itself."""
        await self._diary.hide_trip_from_diary(user_id, trip_id)

    # ------------------------------------------------------------------
    # Journal Entry CRUD & Summary
    # ------------------------------------------------------------------

    async def get_entries(self, trip_id: str, user_id: str) -> list[dict[str, Any]]:
        return await self._diary.get_entries(trip_id, user_id)

    async def create_entry(self, trip_id: str, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._diary.create_entry(trip_id, user_id, payload)

    async def get_or_create_entry(self, trip_id: str, date: str, user_id: str) -> dict[str, Any]:
        return await self._diary.create_or_update_entry(trip_id, user_id, date, {})

    async def update_entry(
        self,
        trip_id: str,
        entry_id: str,
        user_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        return await self._diary.update_entry(trip_id, entry_id, user_id, updates)

    async def delete_entry(self, trip_id: str, entry_id: str, user_id: str) -> None:
        await self._diary.delete_entry(trip_id, entry_id, user_id)

    async def get_summary(self, trip_id: str, user_id: str) -> dict[str, Any]:
        trip = await self._trips.get_by_id(trip_id)
        if trip is None or trip.user_id != user_id:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Trip not found")

        entries = await self._diary.get_entries(trip_id, user_id)
        unique_places: set[str] = set()
        total_photos = 0
        ratings: list[int] = []

        for e in entries:
            pname = (e.get("place_name") or "").strip()
            if pname:
                unique_places.add(pname.lower())
            for p in e.get("places_visited") or []:
                s = str(p or "").strip()
                if s:
                    unique_places.add(s.lower())
            total_photos += len(e.get("photos") or [])
            if e.get("rating") is not None:
                ratings.append(int(e["rating"]))

        return {
            "trip_id": trip.id,
            "destination": trip.destination,
            "start_date": trip.start_date,
            "end_date": trip.end_date,
            "entry_count": len(entries),
            "places_visited_count": len(unique_places),
            "photos_count": total_photos,
            "average_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        }

    # ------------------------------------------------------------------
    # Photo Upload
    # ------------------------------------------------------------------

    async def upload_photo_file(
        self,
        *,
        trip_id: str,
        user_id: str,
        content: bytes,
        content_type: str | None,
        filename: str | None,
    ) -> dict[str, Any]:
        await self._diary._verify_trip_ownership(trip_id, user_id)
        stored = self._storage.save_photo(
            user_id=user_id,
            trip_id=trip_id,
            content=content,
            content_type=content_type,
            original_filename=filename,
        )
        return {
            "photo_id": stored["photo_id"],
            "url": stored["url"],
            "storage": stored["storage"],
            "added_at": datetime.now(timezone.utc).isoformat(),
        }

    # ------------------------------------------------------------------
    # Legacy Quick-Append Helpers (preserved for compatibility)
    # ------------------------------------------------------------------

    async def add_note(self, trip_id: str, entry_id: str, user_id: str, note: str) -> dict:
        entry = await self._diary.get_entry(trip_id, entry_id, user_id)
        if not entry:
            raise ValueError("Entry not found")
        notes = list(entry.get("notes") or [])
        notes.append(note)
        desc = "\n".join(notes)
        return await self._diary.update_entry(trip_id, entry_id, user_id, {"notes": notes, "description": desc})

    async def add_expense(self, trip_id: str, entry_id: str, user_id: str, name: str, amount: float, currency: str) -> dict:
        entry = await self._diary.get_entry(trip_id, entry_id, user_id)
        if not entry:
            raise ValueError("Entry not found")
        expenses = list(entry.get("expenses") or [])
        expenses.append({"name": name, "amount": amount, "currency": currency})
        return await self._diary.update_entry(trip_id, entry_id, user_id, {"expenses": expenses})

    async def add_place_visited(self, trip_id: str, entry_id: str, user_id: str, place: str) -> dict:
        entry = await self._diary.get_entry(trip_id, entry_id, user_id)
        if not entry:
            raise ValueError("Entry not found")
        places = list(entry.get("places_visited") or [])
        places.append(place)
        return await self._diary.update_entry(
            trip_id,
            entry_id,
            user_id,
            {"places_visited": places, "place_name": entry.get("place_name") or place},
        )

    async def analyze_photo_and_add(
        self,
        trip_id: str,
        entry_id: str,
        user_id: str,
        image_bytes: bytes | None,
        image_b64: str | None,
        content_type: str | None = "image/jpeg",
        filename: str | None = "photo.jpg",
    ) -> dict:
        entry = await self._diary.get_entry(trip_id, entry_id, user_id)
        if not entry:
            raise ValueError("Entry not found")

        if not image_bytes and image_b64:
            image_bytes = base64.b64decode(image_b64)

        if not image_bytes:
            raise ValueError("No image bytes provided")

        stored = self._storage.save_photo(
            user_id=user_id,
            trip_id=trip_id,
            content=image_bytes,
            content_type=content_type,
            original_filename=filename,
        )

        description = ""
        try:
            if hasattr(self._gemini, "describe_travel_photo"):
                ai_data = await self._gemini.describe_travel_photo(
                    image_bytes=image_bytes, image_b64=image_b64
                )
            else:
                ai_data = await self._gemini.analyze_landmark_image(
                    image_bytes=image_bytes, image_b64=image_b64
                )
            description = (
                ai_data.get("description")
                or ai_data.get("historical_background")
                or ""
            )
        except Exception as e:
            logger.warning("Photo analysis skipped: %s", e)

        photo_obj = {
            "photo_id": stored["photo_id"],
            "url": stored["url"],
            "gemini_description": description or None,
            "added_at": datetime.now(timezone.utc).isoformat(),
        }

        photos = list(entry.get("photos") or [])
        photos.append(photo_obj)
        return await self._diary.update_entry(trip_id, entry_id, user_id, {"photos": photos})

    # ------------------------------------------------------------------
    # AI Story Generation (unchanged grounded prompts)
    # ------------------------------------------------------------------

    async def generate_day_story(
        self,
        trip_id: str,
        entry_id: str,
        user_id: str,
        writing_style: str = "journal",
    ) -> dict:
        entry = await self._diary.get_entry(trip_id, entry_id, user_id)
        if not entry:
            raise ValueError("Entry not found")

        system_prompt = (
            f"Generate a {writing_style} travel diary entry based ONLY on the following recorded data. "
            "Do not invent any places, events, expenses, or experiences not listed here. "
            "Return ONLY a JSON object with a single field 'story' containing the readable diary narrative."
        )

        ratings_str = json.dumps(entry.get("ratings", {})) if entry.get("ratings") else "None"
        user_prompt = (
            f"Title: {entry.get('title') or 'Travel Entry'}\n"
            f"Date: {entry.get('date')} {entry.get('time') or ''}\n"
            f"Category: {entry.get('category') or 'Other'}\n"
            f"Place: {entry.get('place_name') or 'Not specified'}\n"
            f"Description: {entry.get('description') or 'None recorded'}\n"
            f"Places visited: {', '.join(entry.get('places_visited', [])) or 'None recorded'}\n"
            f"Notes: {', '.join(entry.get('notes', [])) or 'None recorded'}\n"
            f"Expenses: {json.dumps(entry.get('expenses', []))}\n"
            f"Ratings: {entry.get('rating') or ratings_str}\n"
            f"Photo descriptions: {', '.join([p.get('gemini_description', '') for p in entry.get('photos', []) if p.get('gemini_description')]) or 'None'}\n"
        )

        try:
            ai_data = await self._llm.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                task="chat",
                max_tokens=1536,
            )
            story = ai_data.get("story", "")
        except Exception as e:
            story = f"Story generation failed: {e}"

        return await self._diary.update_entry(
            trip_id,
            entry_id,
            user_id,
            {"ai_story": story, "writing_style": writing_style},
        )

    async def generate_trip_story(self, trip_id: str, user_id: str) -> dict:
        trip = await self._trips.get_by_id(trip_id)
        entries = await self._diary.get_entries(trip_id, user_id)

        system_prompt = (
            "Generate an end-of-trip story from the provided diary entries and trip metadata. "
            "Only mention actual visited places, notes, expenses, and photo descriptions recorded in the diary entries. "
            "Return ONLY a JSON object with fields 'title' and 'story'."
        )

        all_places = []
        all_notes = []
        all_photos = []
        for e in entries:
            if e.get("place_name"):
                all_places.append(e["place_name"])
            all_places.extend(e.get("places_visited", []))
            if e.get("description"):
                all_notes.append(e["description"])
            all_notes.extend(e.get("notes", []))
            all_photos.extend([p.get("gemini_description", "") for p in e.get("photos", []) if p.get("gemini_description")])

        user_prompt = (
            f"Destination: {trip.destination if trip else 'Unknown'}\n"
            f"Dates: {f'{trip.start_date} to {trip.end_date}' if trip else 'Unknown'}\n"
            f"Total entries recorded: {len(entries)}\n"
            f"All places visited: {', '.join(all_places) or 'None recorded'}\n"
            f"Highlights & notes: {'; '.join(all_notes[:12]) or 'None recorded'}\n"
            f"Photo moments: {'; '.join(all_photos[:10]) or 'None'}\n"
        )

        try:
            ai_data = await self._llm.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                task="chat",
                max_tokens=2048,
            )
        except Exception:
            ai_data = {"title": "Trip Summary", "story": "Failed to generate story."}

        return await self._diary.save_trip_story(trip_id, user_id, ai_data)

    # ------------------------------------------------------------------
    # Rich Printable PDF Export (entries, places, notes, photos)
    # ------------------------------------------------------------------

    async def export_pdf(self, trip_id: str, user_id: str) -> bytes:
        trip = await self._trips.get_by_id(trip_id)
        if trip is None or trip.user_id != user_id:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Trip not found")

        entries = await self._diary.get_entries(trip_id, user_id)
        trip_story = await self._diary.get_trip_story(trip_id, user_id)
        summary = await self.get_summary(trip_id, user_id)

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=44, rightMargin=44, topMargin=44, bottomMargin=44)
        styles = getSampleStyleSheet()
        elements: list[Any] = []

        dest_safe = xml_escape(trip.destination or "Travel Diary")
        dates_safe = xml_escape(f"{trip.start_date} to {trip.end_date}")
        elements.append(Paragraph(f"Travel Diary: {dest_safe}", styles["Title"]))
        elements.append(Paragraph(f"Travel Dates: {dates_safe}", styles["Normal"]))
        elements.append(
            Paragraph(
                f"Entries: {summary['entry_count']}  |  Places Visited: {summary['places_visited_count']}  |  Photos: {summary['photos_count']}",
                styles["Normal"],
            )
        )
        elements.append(Spacer(1, 14))

        if trip_story and trip_story.get("story"):
            elements.append(Paragraph(xml_escape(str(trip_story.get("title") or "Trip Story")), styles["Heading2"]))
            elements.append(Paragraph(xml_escape(str(trip_story.get("story") or "")), styles["Normal"]))
            elements.append(Spacer(1, 14))

        if not entries:
            elements.append(Paragraph("No diary entries have been recorded for this trip yet.", styles["Normal"]))

        current_date = None
        for entry in entries:
            edate = str(entry.get("date") or "Undated")
            if edate != current_date:
                current_date = edate
                elements.append(Paragraph(f"Date: {xml_escape(edate)}", styles["Heading2"]))

            etitle = xml_escape(str(entry.get("title") or "Travel Memory"))
            etime = xml_escape(str(entry.get("time") or ""))
            ecat = xml_escape(str(entry.get("category") or "Other"))
            header_line = f"{etime + ' — ' if etime else ''}{etitle} ({ecat})"
            elements.append(Paragraph(header_line, styles["Heading3"]))

            meta_parts: list[str] = []
            if entry.get("place_name"):
                meta_parts.append(f"Place: {xml_escape(str(entry['place_name']))}")
            if entry.get("rating"):
                meta_parts.append(f"Rating: {int(entry['rating'])}/5 stars")
            if meta_parts:
                elements.append(Paragraph(" | ".join(meta_parts), styles["Normal"]))

            desc = str(entry.get("description") or "").strip()
            if desc:
                elements.append(Paragraph(xml_escape(desc).replace("\n", "<br/>"), styles["Normal"]))

            if entry.get("ai_story"):
                elements.append(Paragraph(f"<i>{xml_escape(str(entry['ai_story']))}</i>", styles["Normal"]))

            extra_places = [p for p in (entry.get("places_visited") or []) if p and p != entry.get("place_name")]
            if extra_places:
                elements.append(Paragraph(f"Additional places: {xml_escape(', '.join(str(p) for p in extra_places))}", styles["Normal"]))

            if entry.get("expenses"):
                data = [["Item", "Amount", "Currency"]]
                for exp in entry.get("expenses") or []:
                    data.append([
                        str(exp.get("name") or ""),
                        str(exp.get("amount") or ""),
                        str(exp.get("currency") or ""),
                    ])
                table = Table(data)
                table.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#059669")),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            ("ALIGN", (0, 0), (-1, -1), "LEFT"),
                            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                            ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
                            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                        ]
                    )
                )
                elements.append(Spacer(1, 6))
                elements.append(table)

            # Embed uploaded photos when bytes are readable
            for photo in entry.get("photos") or []:
                img_bytes = self._storage.read_bytes_from_photo_record(photo)
                if img_bytes:
                    try:
                        img_buf = io.BytesIO(img_bytes)
                        reader = ImageReader(io.BytesIO(img_bytes))
                        iw, ih = reader.getSize()
                        max_w, max_h = 380.0, 220.0
                        scale = min(max_w / max(iw, 1), max_h / max(ih, 1), 1.0)
                        elements.append(Spacer(1, 6))
                        elements.append(RLImage(img_buf, width=iw * scale, height=ih * scale))
                        if photo.get("gemini_description"):
                            elements.append(
                                Paragraph(
                                    f"<i>Photo note: {xml_escape(str(photo['gemini_description']))}</i>",
                                    styles["Normal"],
                                )
                            )
                    except Exception as exc:
                        logger.debug("Skipping non-embeddable diary PDF photo: %s", exc)

            elements.append(Spacer(1, 14))

        doc.build(elements)
        return buffer.getvalue()
