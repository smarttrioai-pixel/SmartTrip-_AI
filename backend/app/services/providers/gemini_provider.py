"""
Gemini Text Provider for SmartTrip AI — Multi-Key Rotation.

This provider wraps the Google Gemini generative API for ALL text generation tasks:
  - Itinerary generation (planning_engine.py)
  - AI Tour Guide / Chat (chat_service.py)
  - Travel Diary story generation (diary_service.py)
  - Landmark Q&A (explore.py)
  - Alternatives recommendation (alternatives_service.py)

MULTI-KEY ROTATION:
  - Accepts a list of API keys via GEMINI_API_KEYS env var (comma-separated).
  - On 429 ResourceExhausted / quota errors, automatically rotates to the next key.
  - Cycles through ALL keys before raising a final RuntimeError.
  - Each key gets its own genai.Client instance for clean isolation.

VISION is NOT part of this provider.
Vision stays in app/integrations/gemini_vision_service.py and
app/core/gemini.py — completely separate from the LLM provider layer.

All SDK errors are normalized to RuntimeError before returning.
"""
from __future__ import annotations

import logging
from typing import AsyncIterator

from google import genai
from google.genai import types

from app.services.providers.base import BaseLLMProvider
from app.services.providers.gemini_key_manager import (
    GeminiKeyManager,
    get_gemini_key_manager,
)

logger = logging.getLogger(__name__)

# Per-call timeout: prevents a hung Gemini request from blocking forever.
_CALL_TIMEOUT_SECONDS = 60.0


class GeminiTextProvider(BaseLLMProvider):
    """
    Concrete LLM provider backed by the Google Gemini generative API.

    Delegates key selection, multi-key rotation, cooldown tracking, and
    invalid-key handling to the centralized GeminiKeyManager.
    """

    def __init__(
        self,
        api_keys: list[str] | None = None,
        model: str = "gemini-2.5-flash",
        key_manager: GeminiKeyManager | None = None,
    ) -> None:
        if not model:
            raise RuntimeError("GEMINI_MODEL is not set.")

        self._model = model.strip()
        if key_manager is not None:
            self._key_manager = key_manager
        elif api_keys is not None:
            self._key_manager = GeminiKeyManager(api_keys)
        else:
            self._key_manager = get_gemini_key_manager()

        logger.info(
            "GeminiTextProvider initialized: model=%s, keys=%d",
            self._model,
            self._key_manager.num_keys,
        )

    async def _call_with_rotation(self, coro_factory) -> str:
        """Execute coro_factory(client) via the centralized GeminiKeyManager."""
        return await self._key_manager.execute(
            coro_factory,
            timeout_seconds=_CALL_TIMEOUT_SECONDS,
            operation=f"gemini:{self._model}",
        )

    # ------------------------------------------------------------------
    # BaseLLMProvider interface
    # ------------------------------------------------------------------

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> str:
        prompt = f"{system_prompt}\n\nUser:\n{user_prompt}"
        return await self._call_with_rotation(
            lambda client: self._raw_call(
                client, prompt, temperature=temperature, max_tokens=max_tokens
            )
        )

    async def chat(
        self,
        system_prompt: str,
        history: list[dict],
        user_prompt: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> str:
        conversation = system_prompt + "\n\n"
        for message in history:
            role = "User" if message.get("role") == "user" else "Assistant"
            conversation += f"{role}: {message.get('content', '')}\n"
        conversation += f"User: {user_prompt}"
        return await self._call_with_rotation(
            lambda client: self._raw_call(
                client, conversation, temperature=temperature, max_tokens=max_tokens
            )
        )

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str:
        prompt = f"{system_prompt}\n\nUser:\n{user_prompt}"

        async def _do(client: genai.Client) -> str:
            try:
                response = await client.aio.models.generate_content(
                    model=self._model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=temperature,
                        max_output_tokens=max_tokens,
                    ),
                )
            except Exception:
                raise  # Let _call_with_rotation handle it
            return self._extract_text(response)

        return await self._call_with_rotation(_do)

    async def summarize(
        self,
        text: str,
        *,
        max_tokens: int = 512,
    ) -> str:
        prompt = (
            "Summarize the following text concisely in a few sentences. "
            "Preserve all key facts. Output only the summary.\n\n"
            f"{text}"
        )
        return await self._call_with_rotation(
            lambda client: self._raw_call(
                client, prompt, temperature=0.3, max_tokens=max_tokens
            )
        )

    async def stream(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> AsyncIterator[str]:
        # Gemini streaming not implemented — fall back to full generate() as single chunk.
        result = await self.generate(
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        yield result

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _raw_call(
        self,
        client: genai.Client,
        prompt: str,
        *,
        temperature: float,
        max_tokens: int,
    ) -> str:
        response = await client.aio.models.generate_content(
            model=self._model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=temperature,
                max_output_tokens=max_tokens,
            ),
        )
        return self._extract_text(response)

    @staticmethod
    def _extract_text(response: types.GenerateContentResponse) -> str:
        try:
            text = response.text
        except Exception as exc:
            raise RuntimeError("Gemini returned no usable text in its response") from exc

        if not text or not text.strip():
            finish_reason = (
                getattr(response.candidates[0], "finish_reason", None)
                if response.candidates
                else None
            )
            raise RuntimeError(
                f"Gemini returned an empty response (finish_reason={finish_reason})"
            )
        return text.strip()
