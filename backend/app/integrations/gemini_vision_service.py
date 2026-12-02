"""
Gemini Vision Integration for SmartTrip AI.

Handles ALL multimodal image-understanding tasks using Google Gemini:
  1. Landmark recognition & tourist attraction identification
  2. Image-based questions and answers (AR Explore / Camera understanding)
  3. Travel diary photograph descriptions

Design guarantees:
  - Actual image bytes MUST be provided — never guesses from text hints alone.
  - Invalid base64 or empty images raise a clear RuntimeError.
  - Low-confidence results honestly communicate uncertainty instead of fabricating.
  - Completely separate from text itinerary generation & chatbot (GroqCloud).
"""
from __future__ import annotations

import base64
import binascii
import logging
from typing import Any

from app.core.gemini import generate_json_from_image, generate_text_from_image
from app.integrations.wikipedia_service import get_wikipedia_service

logger = logging.getLogger(__name__)

VISION_PROMPT = """Analyze this image of a travel landmark, tourist attraction, or scene.
Return ONLY a valid JSON object matching this schema:
{
  "landmark_name": "Exact name of the landmark or attraction, or null if not clearly identifiable",
  "confidence": 0.0,
  "category": "Architecture | Nature | Historic | Cultural | Unknown",
  "historical_background": "Short 2-3 sentence overview of historical significance, if identifiable.",
  "architectural_highlights": ["Key visual/architectural feature 1", "Key feature 2"],
  "cultural_importance": "Cultural context or local tradition, if identifiable.",
  "photography_spots": ["Best angle or lighting tip"],
  "nearby_attractions": ["Nearby attraction if confidently known"]
}
Strict rules:
- Base your identification on what is ACTUALLY visible in the image.
- If the image is blurry, generic, or does not clearly show a recognizable landmark, set "landmark_name": null, "confidence" below 0.35, and state honestly in "historical_background" that the landmark cannot be reliably identified from the photo.
- Never guess or fabricate a famous landmark."""

PHOTO_DESCRIPTION_PROMPT = """Describe this travel photograph concisely for a personal travel diary.
Return ONLY a valid JSON object with:
{
  "description": "1-2 accurate sentences describing what is visibly shown in the photo.",
  "detected_subject": "Short label of the main subject or landmark, or null if unclear",
  "confidence": 0.0
}
Only describe what is visibly present in the image; do not invent locations or events."""

IMAGE_QA_SYSTEM_PROMPT = """You are a knowledgeable visual tour guide. Answer the user's \
question based directly on the provided photograph and any confirmed landmark context. \
Keep the answer accurate and concise (2-4 sentences). If the image does not show enough \
detail to answer confidently, state that clearly rather than guessing."""


def _decode_image_bytes(
    image_bytes: bytes | None = None,
    image_b64: str | None = None,
) -> tuple[bytes, str]:
    """
    Decode raw bytes or base64/data-URL string and infer MIME type.
    Raises RuntimeError if no valid image bytes are present.
    """
    mime_type = "image/jpeg"
    if image_bytes is None and image_b64:
        raw_str = image_b64.strip()
        if raw_str.startswith("data:") and "," in raw_str:
            header, raw_str = raw_str.split(",", 1)
            if ";" in header:
                mime_candidate = header[5:].split(";", 1)[0].strip()
                if mime_candidate.startswith("image/"):
                    mime_type = mime_candidate
        try:
            image_bytes = base64.b64decode(raw_str, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise RuntimeError("Invalid image data provided (malformed base64).") from exc

    if not image_bytes:
        raise RuntimeError("No image provided for visual analysis.")

    # Infer PNG/WebP signature if raw bytes passed
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        mime_type = "image/png"
    elif image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        mime_type = "image/webp"

    return image_bytes, mime_type


class GeminiVisionService:
    def __init__(self) -> None:
        self.wiki = get_wikipedia_service()

    async def analyze_landmark_image(
        self,
        image_bytes: bytes | None = None,
        image_b64: str | None = None,
        prompt_hint: str = "",
    ) -> dict[str, Any]:
        """
        Analyze a landmark photo using Gemini Vision.
        Communicates uncertainty clearly when confidence is low (< 0.5) or unidentified.
        """
        decoded_bytes, mime_type = _decode_image_bytes(image_bytes=image_bytes, image_b64=image_b64)

        user_prompt = f"User note/hint (secondary to visual evidence): '{prompt_hint or 'none provided'}'"
        ai_data = await generate_json_from_image(
            system_prompt=VISION_PROMPT,
            user_prompt=user_prompt,
            image_bytes=decoded_bytes,
            mime_type=mime_type,
        )

        landmark_name = ai_data.get("landmark_name")
        try:
            confidence = max(0.0, min(1.0, float(ai_data.get("confidence", 0.0))))
        except (TypeError, ValueError):
            confidence = 0.0

        uncertain = not landmark_name or confidence < 0.5
        historical_bg = ai_data.get("historical_background") or ""
        if uncertain and not historical_bg:
            historical_bg = (
                "The landmark could not be identified with high confidence from this image. "
                "Try capturing a clearer or wider angle of the structure."
            )

        result: dict[str, Any] = {
            "landmark_name": landmark_name if confidence >= 0.35 else None,
            "confidence": round(confidence, 2),
            "uncertain": uncertain,
            "category": ai_data.get("category", "Unknown"),
            "historical_background": historical_bg,
            "architectural_highlights": ai_data.get("architectural_highlights") or [],
            "cultural_importance": ai_data.get("cultural_importance") or "",
            "photography_spots": ai_data.get("photography_spots") or [],
            "nearby_attractions": ai_data.get("nearby_attractions") or [],
            "thumbnail_url": "",
            "wikipedia_url": "",
        }

        if result["landmark_name"] and confidence >= 0.5:
            try:
                wiki_data = await self.wiki.get_landmark_info(result["landmark_name"])
                if wiki_data:
                    result["thumbnail_url"] = wiki_data.get("thumbnail_url", "")
                    result["wikipedia_url"] = wiki_data.get("wikipedia_url", "")
                    if not result["historical_background"]:
                        result["historical_background"] = wiki_data.get("summary", "")
            except Exception as exc:
                logger.warning("Wikipedia enrichment failed for '%s': %s", result["landmark_name"], exc)

        return result

    async def describe_travel_photo(
        self,
        image_bytes: bytes | None = None,
        image_b64: str | None = None,
        prompt_hint: str = "",
    ) -> dict[str, Any]:
        """Generate an accurate description of an uploaded travel diary photo via Gemini Vision."""
        decoded_bytes, mime_type = _decode_image_bytes(image_bytes=image_bytes, image_b64=image_b64)
        user_prompt = f"Describe this travel photo. Optional user note: '{prompt_hint or 'none'}'"
        ai_data = await generate_json_from_image(
            system_prompt=PHOTO_DESCRIPTION_PROMPT,
            user_prompt=user_prompt,
            image_bytes=decoded_bytes,
            mime_type=mime_type,
        )
        return {
            "description": (ai_data.get("description") or "Travel photograph.").strip(),
            "detected_subject": ai_data.get("detected_subject"),
            "confidence": float(ai_data.get("confidence") or 0.0),
        }

    async def answer_image_question(
        self,
        *,
        question: str,
        image_bytes: bytes | None = None,
        image_b64: str | None = None,
        landmark_name: str = "",
    ) -> str:
        """Answer a user's question about an uploaded photo using actual image bytes."""
        decoded_bytes, mime_type = _decode_image_bytes(image_bytes=image_bytes, image_b64=image_b64)
        user_prompt = (
            f"Landmark context (if identified): {landmark_name or 'Unknown'}\n"
            f"Question about this image: {question}"
        )
        return await generate_text_from_image(
            system_prompt=IMAGE_QA_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            image_bytes=decoded_bytes,
            mime_type=mime_type,
        )


_gemini_vision_service = GeminiVisionService()


def get_gemini_vision_service() -> GeminiVisionService:
    return _gemini_vision_service
