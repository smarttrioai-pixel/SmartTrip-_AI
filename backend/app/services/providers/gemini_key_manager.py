"""
Centralized Gemini API Key Manager for SmartTrip AI.

Manages all Gemini API keys across every Gemini-powered service:
  - Text & JSON generation (GeminiTextProvider)
  - Multimodal Vision & Photo analysis (app/core/gemini.py, GeminiVisionService, DiaryService)

Features:
  - Parses comma-separated keys from GEMINI_API_KEYS (with GEMINI_API_KEY fallback)
  - Strips whitespace, drops empty values, deduplicates while preserving order
  - Concurrency-safe key selection using asyncio.Lock
  - Automatic round-robin key rotation on HTTP 429 / 503 / RESOURCE_EXHAUSTED
  - Per-key cooldown tracking so rate-limited keys are skipped immediately
  - Invalid/permission-denied key isolation (HTTP 400 API_KEY_INVALID, 401, 403)
  - Strict bounded retries (never infinite) and per-call timeouts
  - Never logs or exposes API keys anywhere
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, TypeVar

from google import genai
from google.genai import errors

from app.core.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

_RATE_LIMIT_CODES = {429, 503, 8}  # 8 = gRPC RESOURCE_EXHAUSTED
_INVALID_KEY_CODES = {401, 403}
_DEFAULT_COOLDOWN_SECONDS = 30.0
_MAX_COOLDOWN_SECONDS = 60.0
_SHORT_WAIT_THRESHOLD_SECONDS = 2.0
_DEFAULT_TIMEOUT_SECONDS = 60.0


@dataclass
class _KeySlot:
    index: int
    client: genai.Client
    cooldown_until: float = 0.0
    disabled: bool = False
    disabled_reason: str | None = None


def _is_rate_limit_error(exc: Exception) -> bool:
    """Return True if the error indicates quota exhaustion, 429, or 503 overload."""
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        if code in _RATE_LIMIT_CODES:
            return True
    msg = str(exc).lower()
    return any(
        kw in msg
        for kw in (
            "429",
            "503",
            "quota",
            "rate limit",
            "resource_exhausted",
            "high demand",
            "overloaded",
            "service unavailable",
        )
    )


def _is_invalid_key_error(exc: Exception) -> bool:
    """Return True if the error indicates an invalid API key or permission failure."""
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        if code in _INVALID_KEY_CODES:
            return True
    msg = str(exc).lower()
    return any(
        kw in msg
        for kw in (
            "api_key_invalid",
            "api key not valid",
            "invalid api key",
            "permission_denied",
            "permission denied",
            "api key expired",
            "unauthenticated",
        )
    )


def _extract_retry_after_seconds(exc: Exception) -> float | None:
    """Best-effort extraction of retry delay from Gemini API error text."""
    msg = str(exc)
    match = re.search(r"retry(?:\s+in|\s*_?after)?[=:\s]+(\d+(?:\.\d+)?)\s*s", msg, re.IGNORECASE)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    return None


class GeminiKeyManager:
    """
    Singleton, concurrency-safe manager for Gemini genai.Client instances.
    Keys are identified in logs solely by zero-based index (e.g., key[0]).
    """

    def __init__(self, api_keys: list[str]) -> None:
        cleaned_keys: list[str] = []
        seen: set[str] = set()
        for raw in api_keys:
            key = raw.strip()
            if key and key not in seen:
                seen.add(key)
                cleaned_keys.append(key)

        if not cleaned_keys:
            raise RuntimeError(
                "No Gemini API keys configured. Set GEMINI_API_KEYS (comma-separated) "
                "or GEMINI_API_KEY in environment variables."
            )

        self._slots: list[_KeySlot] = [
            _KeySlot(index=idx, client=genai.Client(api_key=key))
            for idx, key in enumerate(cleaned_keys)
        ]
        self._num_keys = len(self._slots)
        self._cursor = 0
        self._lock = asyncio.Lock()
        logger.info("GeminiKeyManager initialized with %d key(s)", self._num_keys)

    @property
    def num_keys(self) -> int:
        return self._num_keys

    async def _acquire_slot(self, tried_indices: set[int]) -> _KeySlot | None:
        """
        Select the next healthy key slot not in `tried_indices`.
        Skips disabled keys and keys currently in cooldown unless all remaining
        keys are in a very short cooldown (<= _SHORT_WAIT_THRESHOLD_SECONDS).
        """
        sleep_seconds = 0.0
        chosen: _KeySlot | None = None

        async with self._lock:
            now = time.monotonic()

            # Pass 1: find an active, non-cooled-down slot starting from cursor
            for offset in range(self._num_keys):
                idx = (self._cursor + offset) % self._num_keys
                slot = self._slots[idx]
                if idx in tried_indices or slot.disabled:
                    continue
                if slot.cooldown_until <= now:
                    self._cursor = (idx + 1) % self._num_keys
                    chosen = slot
                    break

            # Pass 2: if all remaining non-disabled keys are in cooldown,
            # check if the soonest cooldown expires within a brief wait window.
            if chosen is None:
                candidates = [
                    s for s in self._slots
                    if s.index not in tried_indices and not s.disabled
                ]
                if candidates:
                    soonest = min(candidates, key=lambda s: s.cooldown_until)
                    remaining = max(0.0, soonest.cooldown_until - now)
                    if remaining <= _SHORT_WAIT_THRESHOLD_SECONDS:
                        self._cursor = (soonest.index + 1) % self._num_keys
                        chosen = soonest
                        sleep_seconds = remaining

        if sleep_seconds > 0:
            await asyncio.sleep(sleep_seconds)

        return chosen

    async def _mark_cooldown(self, index: int, cooldown_seconds: float) -> None:
        bounded = max(1.0, min(cooldown_seconds, _MAX_COOLDOWN_SECONDS))
        async with self._lock:
            slot = self._slots[index]
            slot.cooldown_until = time.monotonic() + bounded
        logger.warning(
            "GeminiKeyManager: key[%d] rate-limited/unavailable — cooldown %.1fs",
            index,
            bounded,
        )

    async def _mark_disabled(self, index: int, reason: str) -> None:
        async with self._lock:
            slot = self._slots[index]
            if not slot.disabled:
                slot.disabled = True
                slot.disabled_reason = reason
                logger.error(
                    "GeminiKeyManager: key[%d] disabled permanently (%s)",
                    index,
                    reason,
                )

    async def _status_summary(self) -> tuple[int, int, int]:
        """Return (total, disabled_count, cooled_down_count)."""
        async with self._lock:
            now = time.monotonic()
            disabled = sum(1 for s in self._slots if s.disabled)
            cooling = sum(1 for s in self._slots if not s.disabled and s.cooldown_until > now)
            return self._num_keys, disabled, cooling

    async def execute(
        self,
        coro_factory: Callable[[genai.Client], Awaitable[T]],
        *,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        operation: str = "gemini_call",
    ) -> T:
        """
        Execute `coro_factory(client)` with centralized key selection and bounded rotation.
        At most one attempt per configured key; never loops infinitely.
        """
        tried: set[int] = set()
        last_error: Exception | None = None

        while len(tried) < self._num_keys:
            slot = await self._acquire_slot(tried)
            if slot is None:
                break

            tried.add(slot.index)
            try:
                return await asyncio.wait_for(
                    coro_factory(slot.client),
                    timeout=timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                last_error = exc
                logger.warning(
                    "GeminiKeyManager: %s timed out after %.1fs on key[%d]",
                    operation,
                    timeout_seconds,
                    slot.index,
                )
                raise RuntimeError(
                    f"Gemini request timed out after {timeout_seconds:.0f}s."
                ) from exc
            except Exception as exc:
                last_error = exc
                if _is_invalid_key_error(exc):
                    code = getattr(exc, "code", "auth_error")
                    await self._mark_disabled(slot.index, f"invalid_or_denied:{code}")
                    continue
                if _is_rate_limit_error(exc):
                    retry_after = _extract_retry_after_seconds(exc) or _DEFAULT_COOLDOWN_SECONDS
                    await self._mark_cooldown(slot.index, retry_after)
                    continue
                # Non-key / non-quota error (e.g., bad request payload, safety block, etc.)
                if isinstance(exc, errors.APIError):
                    raise RuntimeError(
                        f"Gemini API error ({exc.code}): {exc.message}"
                    ) from exc
                raise RuntimeError(f"Gemini request failed: {exc}") from exc

        total, disabled, cooling = await self._status_summary()
        if disabled == total:
            raise RuntimeError(
                f"All {total} Gemini API key(s) failed authentication or permission checks. "
                "Verify GEMINI_API_KEYS in environment variables."
            )
        if last_error is not None and (disabled + cooling) >= total:
            raise RuntimeError(
                f"All {total} Gemini API key(s) are temporarily rate-limited or unavailable "
                f"(disabled={disabled}, cooldown={cooling}). Please try again shortly."
            ) from last_error
        raise RuntimeError(
            "Gemini API request could not complete across configured keys. "
            "Please try again shortly."
        )


_key_manager: GeminiKeyManager | None = None


def get_gemini_key_manager() -> GeminiKeyManager:
    """Return the process-wide GeminiKeyManager singleton."""
    global _key_manager
    if _key_manager is None:
        settings = get_settings()
        keys = settings.get_gemini_api_keys()
        _key_manager = GeminiKeyManager(keys)
    return _key_manager
