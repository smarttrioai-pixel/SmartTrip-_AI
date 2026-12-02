"""
Gemini Vision wrapper using the Google Gen AI SDK (google-genai).

Dedicated strictly to image understanding & multimodal vision tasks:
  - Landmark identification (`generate_json_from_image`)
  - Image-based Q&A (`generate_text_from_image`)
  - Travel diary photo descriptions (`generate_json_from_image`)

Text-only itinerary generation, chatbot, and diary story writing run on
GroqCloud (`app/services/providers/groq_provider.py`).

Routes all vision calls through `get_gemini_key_manager()` for key validation,
timeouts, and optional multi-key rotation.
"""
from __future__ import annotations

import json

from google import genai
from google.genai import types

from app.core.config import get_settings
from app.services.providers.gemini_key_manager import get_gemini_key_manager

settings = get_settings()

_VISION_TIMEOUT_SECONDS = 45.0


def _vision_model() -> str:
    return settings.get_gemini_vision_model()


def _extract_text(response: types.GenerateContentResponse) -> str:
    """Extract usable text from a Gemini response or raise RuntimeError."""
    try:
        text = response.text
    except Exception as exc:
        raise RuntimeError("Gemini Vision returned no usable text in its response") from exc

    if not text or not text.strip():
        finish_reason = (
            getattr(response.candidates[0], "finish_reason", None)
            if response.candidates
            else None
        )
        raise RuntimeError(
            f"Gemini Vision returned an empty response (finish_reason={finish_reason})"
        )

    return text.strip()


async def generate_json_from_image(
    *,
    system_prompt: str,
    user_prompt: str,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
) -> dict:
    """
    Multimodal JSON call: sends actual image bytes alongside prompt to Gemini Vision.
    """
    if not image_bytes:
        raise RuntimeError("Actual image bytes are required for Gemini Vision analysis.")

    image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
    prompt = f"{system_prompt}\n\nUser:\n{user_prompt}"
    manager = get_gemini_key_manager()
    model_id = _vision_model()

    async def _do(client: genai.Client) -> str:
        response = await client.aio.models.generate_content(
            model=model_id,
            contents=[image_part, prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        return _extract_text(response)

    text = await manager.execute(
        _do, timeout_seconds=_VISION_TIMEOUT_SECONDS, operation=f"gemini_vision_json:{model_id}"
    )

    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Gemini Vision did not return valid JSON") from exc


async def generate_text_from_image(
    *,
    system_prompt: str,
    user_prompt: str,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
) -> str:
    """
    Multimodal text Q&A call: answers questions about actual uploaded image bytes.
    """
    if not image_bytes:
        raise RuntimeError("Actual image bytes are required for Gemini Vision Q&A.")

    image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
    prompt = f"{system_prompt}\n\nUser:\n{user_prompt}"
    manager = get_gemini_key_manager()
    model_id = _vision_model()

    async def _do(client: genai.Client) -> str:
        response = await client.aio.models.generate_content(
            model=model_id,
            contents=[image_part, prompt],
        )
        return _extract_text(response)

    return await manager.execute(
        _do, timeout_seconds=_VISION_TIMEOUT_SECONDS, operation=f"gemini_vision_qa:{model_id}"
    )
