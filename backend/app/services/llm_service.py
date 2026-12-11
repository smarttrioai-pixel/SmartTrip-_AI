"""
LLMService for SmartTrip AI.

Central orchestration layer between application services (PlanningEngine,
ChatService, ReMAP, DiaryService, ItineraryModifier, AlternativeRecommendationService)
and GroqCloud text providers.

Model Routing:
  - Itinerary / Planning / Modification / Alternatives -> openai/gpt-oss-120b
  - Travel Chatbot / Diary Text / Quick Q&A            -> openai/gpt-oss-20b
  - Fallback on retryable rate limits / 5xx            -> qwen/qwen3.8-27b

Policies:
  - Exponential backoff with jitter on transient errors (429, 5xx, timeout).
  - Honours Retry-After header when present (capped to preserve HTTP deadlines).
  - Switches to fallback model ONLY on retryable / rate-limit errors, NEVER on
    authentication (401/403), invalid key, or malformed request (400/404) errors.
  - Controlled local JSON repair on parse errors before failing.
  - Tracks token usage and execution metadata (model used, fallback status) for SCIF trace.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from typing import AsyncIterator, Callable

from app.core.token_budget import (
    compute_safe_max_output_tokens,
    estimate_messages_tokens,
    get_budget_for_model,
    get_budget_for_operation,
)
from app.services.providers.base import BaseLLMProvider

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------
# Circuit-breaker constants
# -----------------------------------------------------------------------
_CIRCUIT_FAILURE_THRESHOLD = 5
_CIRCUIT_RESET_SECONDS = 60

# -----------------------------------------------------------------------
# Retry & fallback policy
# -----------------------------------------------------------------------
_RETRYABLE_PHRASES = (
    "rate limit",
    "429",
    "503",
    "502",
    "500",
    "504",
    "408",
    "service unavailable",
    "overloaded",
    "high demand",
    "timed out",
    "timeout",
    "connection",
    "resource_exhausted",
)

# Auth, permission, malformed payload, or truncation errors MUST NOT retry or trigger fallback
_NON_FALLBACK_PHRASES = (
    "authentication failed",
    "access denied",
    "api key",
    "invalid_api_key",
    "401",
    "403",
    "400",
    "404",
    "not found",
    "model not found",
    "malformed",
    "token limit",
    "finish_reason",
    "empty response",
    "unparseable json",
)

_MAX_API_RETRIES = 2          # up to 2 retries on primary before switching to fallback
_DEFAULT_RETRY_BACKOFF = 1.5  # seconds base; doubles with jitter
_MAX_RETRY_AFTER = 10.0       # cap wait so generation never misses HTTP deadline


@dataclass
class ExecutionMeta:
    provider: str
    model: str
    primary_model: str
    fallback_used: bool
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class _CircuitBreaker:
    """Lightweight circuit breaker for text LLM calls."""

    def __init__(self) -> None:
        self._failures = 0
        self._opened_at: float | None = None

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= _CIRCUIT_FAILURE_THRESHOLD and self._opened_at is None:
            self._opened_at = time.monotonic()
            logger.error(
                "LLMService circuit breaker OPENED after %d consecutive failures.",
                self._failures,
            )

    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        elapsed = time.monotonic() - self._opened_at
        if elapsed >= _CIRCUIT_RESET_SECONDS:
            logger.info(
                "LLMService circuit breaker HALF-OPEN — attempting reset after %.0fs.",
                elapsed,
            )
            self._opened_at = None
            return False
        return True


_circuit_breaker = _CircuitBreaker()


def _is_payload_too_large_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return (
        "413" in text
        or "payload too large" in text
        or "request too large" in text
        or "tpm limit exceeded" in text
    )


def _is_truncation_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return (
        "finish_reason" in text
        or "truncated" in text
        or "completion token limit" in text
        or "incomplete json" in text
    )


def _is_retryable_error(exc: Exception) -> bool:
    if _is_payload_too_large_error(exc) or _is_truncation_error(exc):
        return False  # Never retry identical payload blindly — handled via adaptive recovery
    text = str(exc).lower()
    if any(p in text for p in _NON_FALLBACK_PHRASES):
        return False
    return any(p in text for p in _RETRYABLE_PHRASES)


def _supports_kwarg(fn, kwarg_name: str) -> bool:
    try:
        sig = inspect.signature(fn)
        return kwarg_name in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        return False


def _repair_json_locally(raw: str) -> str:
    """
    Attempt deterministic local repairs on slightly malformed JSON:
    - remove trailing commas before '}' or ']'
    - strip leading/trailing junk outside outer {...}
    """
    text = (raw or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    # Remove trailing commas like {"a": 1,} or [1, 2,]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return text


class LLMService:
    """
    Central orchestration service for all text LLM operations in SmartTrip AI.

    Maintains backward compatibility with single-provider construction
    `LLMService(provider)` while supporting dedicated task routing:
      - `provider` (primary / itinerary): Groq openai/gpt-oss-120b
      - `chat_provider` (chat / diary):   Groq openai/gpt-oss-20b
      - `fallback_provider`:              Groq qwen/qwen3.8-27b
    """

    def __init__(
        self,
        provider: BaseLLMProvider,
        *,
        chat_provider: BaseLLMProvider | None = None,
        fallback_provider: BaseLLMProvider | None = None,
    ) -> None:
        self._provider = provider
        self._chat_provider = chat_provider or provider
        self._fallback_provider = fallback_provider
        self.last_execution_meta: ExecutionMeta | None = None
        self.total_tokens_used: int = 0

    def _select_provider(self, task: str) -> BaseLLMProvider:
        if task == "chat":
            return self._chat_provider
        return self._provider

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        task: str = "chat",
    ) -> str:
        """Generate a plain text response with retry, jitter, and fallback."""
        primary = self._select_provider(task)
        return await self._execute_with_retry_and_fallback(
            "generate",
            primary,
            "generate",
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def chat(
        self,
        system_prompt: str,
        history: list[dict],
        user_prompt: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> str:
        """Multi-turn chat completion routed to chat model (GPT-OSS 20B) with Qwen fallback."""
        return await self._execute_with_retry_and_fallback(
            "chat",
            self._chat_provider,
            "chat",
            system_prompt,
            history,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        task: str = "itinerary",
        operation: str = "",
        json_schema: dict | None = None,
        schema_name: str = "smarttrip_response",
        prompt_compressor: Callable | None = None,
    ) -> dict:
        """
        Generate and parse a JSON object response.

        Routes `task="itinerary"` to `openai/gpt-oss-120b` and `task="chat"` to
        `openai/gpt-oss-20b`, with `qwen/qwen3.8-27b` fallback on transient/429,
        unrecoverable 413 after context compression, or persistent truncation recovery.
        """
        if _circuit_breaker.is_open():
            raise RuntimeError(
                "LLM service circuit breaker is open due to repeated failures. "
                "Please try again later."
            )

        primary = self._select_provider(task)
        start = time.monotonic()

        budget = (
            get_budget_for_operation(primary.model_name, operation)
            if operation
            else get_budget_for_model(primary.model_name)
        )
        est_in = estimate_messages_tokens(
            system_prompt, user_prompt,
            json_schema=json_schema if budget.supports_json_schema else None,
        )
        effective_max_tokens = compute_safe_max_output_tokens(budget, est_in, max_tokens)

        extra_kwargs: dict = {}
        if json_schema is not None and _supports_kwarg(primary.generate_json, "json_schema"):
            if budget.supports_json_schema and (est_in + effective_max_tokens) <= budget.safe_total_budget:
                extra_kwargs["json_schema"] = json_schema
                extra_kwargs["schema_name"] = schema_name

        cleaned = await self._execute_with_retry_and_fallback(
            "generate_json",
            primary,
            "generate_json",
            system_prompt,
            user_prompt,
            prompt_compressor=prompt_compressor,
            operation_type=operation or task,
            temperature=temperature,
            max_tokens=effective_max_tokens,
            **extra_kwargs,
        )

        # Parse JSON, attempting deterministic local repair before raising
        try:
            result = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            repaired = _repair_json_locally(cleaned)
            try:
                result = json.loads(repaired)
                logger.info(
                    "generate_json recovered via local JSON repair | model=%s",
                    self.last_execution_meta.model if self.last_execution_meta else primary.model_name,
                )
            except json.JSONDecodeError:
                elapsed = time.monotonic() - start
                _circuit_breaker.record_failure()
                used_model = (
                    self.last_execution_meta.model if self.last_execution_meta else primary.model_name
                )
                is_truncation = (
                    "unterminated string" in str(exc).lower()
                    or "expecting value" in str(exc).lower()
                ) and len(cleaned) > 500
                if is_truncation:
                    logger.warning(
                        "generate_json truncated response | provider=%s model=%s latency=%.3fs len=%d",
                        primary.provider_name, used_model, elapsed, len(cleaned),
                    )
                    raise RuntimeError(
                        f"LLM returned truncated JSON (likely token limit). "
                        f"Provider={primary.provider_name} model={used_model}. Parse error: {exc}"
                    ) from exc

                logger.error(
                    "generate_json parse failure (NO retry) | provider=%s model=%s "
                    "latency=%.3fs error=%s cleaned_preview=%.200r",
                    primary.provider_name, used_model, elapsed, exc, cleaned,
                )
                raise RuntimeError(
                    f"LLM returned unparseable JSON after local cleaning. "
                    f"Provider={primary.provider_name} model={used_model}. "
                    f"Parse error: {exc}. Cleaned preview: {cleaned[:200]!r}"
                ) from exc

        elapsed = time.monotonic() - start
        _circuit_breaker.record_success()
        logger.info(
            "generate_json succeeded | provider=%s model=%s fallback=%s latency=%.3fs",
            primary.provider_name,
            self.last_execution_meta.model if self.last_execution_meta else primary.model_name,
            self.last_execution_meta.fallback_used if self.last_execution_meta else False,
            elapsed,
        )
        return result

    async def summarize(
        self,
        text: str,
        *,
        max_tokens: int = 512,
    ) -> str:
        """Summarize text via chat model (GPT-OSS 20B) with retry and fallback."""
        return await self._execute_with_retry_and_fallback(
            "summarize",
            self._chat_provider,
            "summarize",
            text,
            max_tokens=max_tokens,
        )

    async def stream(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        """Stream generated text using the chat model (GPT-OSS 20B)."""
        if _circuit_breaker.is_open():
            raise RuntimeError(
                "LLM service circuit breaker is open due to repeated failures. "
                "Please try again later."
            )
        provider = self._chat_provider
        start = time.monotonic()
        try:
            async for chunk in provider.stream(
                system_prompt, user_prompt,
                temperature=temperature, max_tokens=max_tokens,
            ):
                yield chunk
            _circuit_breaker.record_success()
        except RuntimeError:
            _circuit_breaker.record_failure()
            raise
        finally:
            elapsed = time.monotonic() - start
            logger.debug(
                "stream completed | provider=%s model=%s latency=%.3fs",
                provider.provider_name, provider.model_name, elapsed,
            )

    # ------------------------------------------------------------------
    # Internal: retry with jitter + controlled fallback + logging
    # ------------------------------------------------------------------

    @staticmethod
    def _shrink_payload_for_tpm(
        cur_args: tuple,
        cur_kwargs: dict,
        model_name: str,
        *,
        level: str = "minimal",
        prompt_compressor: Callable | None = None,
    ) -> tuple[tuple, dict, bool]:
        """
        Compress prompt + clamp max_tokens + drop strict schema overhead after 413
        or when switching to a tighter-TPM fallback model.
        Returns (new_args, new_kwargs, reduced_bool).
        """
        budget = get_budget_for_model(model_name)
        old_max = int(cur_kwargs.get("max_tokens", budget.max_output_tokens))
        old_est = estimate_messages_tokens(
            str(cur_args[0]) if len(cur_args) > 0 and isinstance(cur_args[0], str) else "",
            str(cur_args[-1]) if cur_args and isinstance(cur_args[-1], str) else "",
            json_schema=cur_kwargs.get("json_schema"),
        ) + old_max

        new_kwargs = dict(cur_kwargs)
        # Drop verbose JSON schema on compression to reclaim ~220 TPM tokens cleanly
        new_kwargs.pop("json_schema", None)
        new_kwargs.pop("schema_name", None)

        if prompt_compressor is not None and len(cur_args) == 2:
            try:
                compressed = prompt_compressor(level, budget)
                if compressed is not None:
                    c_sys, c_usr, c_out, _ = compressed
                    new_args = (c_sys, c_usr)
                    new_kwargs["max_tokens"] = min(c_out, max(budget.min_output_tokens, int(old_max * 0.8)))
                    new_est = estimate_messages_tokens(c_sys, c_usr) + int(new_kwargs["max_tokens"])
                    return new_args, new_kwargs, (new_est < old_est)
            except Exception as exc:
                logger.warning("Custom prompt_compressor failed: %s", exc)

        # Generic compression fallback for 2-arg (system, user) or 3-arg (system, history, user)
        new_args_list = list(cur_args)
        if len(new_args_list) == 3 and isinstance(new_args_list[1], list):
            # Trim older chat turns on 413
            hist = new_args_list[1]
            new_args_list[1] = hist[-3:] if len(hist) > 3 else hist[-1:]
        if new_args_list and isinstance(new_args_list[-1], str):
            usr = new_args_list[-1]
            if len(usr) > 1800:
                lines = usr.splitlines()
                kept = lines[:max(6, int(len(lines) * 0.55))]
                new_args_list[-1] = "\n".join(kept)[: max(900, int(len(usr) * 0.55))]

        sys_p = str(new_args_list[0]) if new_args_list and isinstance(new_args_list[0], str) else ""
        usr_p = str(new_args_list[-1]) if new_args_list and isinstance(new_args_list[-1], str) else ""
        new_in = estimate_messages_tokens(sys_p, usr_p)
        tightened_out = compute_safe_max_output_tokens(
            budget,
            new_in,
            max(budget.min_output_tokens, int(old_max * 0.65)),
        )
        new_kwargs["max_tokens"] = tightened_out
        new_est = new_in + tightened_out
        return tuple(new_args_list), new_kwargs, (new_est < old_est)

    async def _execute_with_retry_and_fallback(
        self,
        operation: str,
        primary_provider: BaseLLMProvider,
        method_name: str,
        *args,
        prompt_compressor: Callable | None = None,
        operation_type: str = "",
        **kwargs,
    ):
        """
        Execute `getattr(provider, method_name)(*args, **kwargs)` with:
          1. Circuit-breaker check.
          2. Exponential backoff + jitter on transient 429/5xx errors.
          3. NEVER retry identical oversized HTTP 413 or finish_reason='length' payloads —
             apply controlled context/output recovery first, then retry at most once before fallback.
          4. Controlled fallback honoring the fallback model's own TPM budget.
        """
        if _circuit_breaker.is_open():
            raise RuntimeError(
                "LLM service circuit breaker is open due to repeated failures. "
                "Please try again later."
            )

        last_error: RuntimeError | None = None
        cur_args = args
        primary_fn = getattr(primary_provider, method_name)

        # Strip provider-specific kwargs if a mock/alternate provider doesn't accept them
        call_kwargs = dict(kwargs)
        if "json_schema" in call_kwargs and not _supports_kwarg(primary_fn, "json_schema"):
            call_kwargs.pop("json_schema", None)
            call_kwargs.pop("schema_name", None)

        compressed_413_attempts = 0
        truncation_recovery_attempts = 0
        for attempt in range(1, _MAX_API_RETRIES + 2):
            start = time.monotonic()
            prompt_len = _estimate_prompt_length(cur_args)
            try:
                result = await primary_fn(*cur_args, **call_kwargs)
                elapsed = time.monotonic() - start
                _circuit_breaker.record_success()
                self._record_meta(
                    provider=primary_provider,
                    primary_model=primary_provider.model_name,
                    fallback_used=False,
                    latency_ms=elapsed * 1000,
                )
                logger.info(
                    "%s succeeded | provider=%s model=%s attempt=%d "
                    "latency=%.3fs prompt_chars=%d response_chars=%d",
                    operation,
                    primary_provider.provider_name,
                    primary_provider.model_name,
                    attempt,
                    elapsed,
                    prompt_len,
                    len(result) if isinstance(result, str) else 0,
                )
                return result

            except RuntimeError as exc:
                elapsed = time.monotonic() - start
                last_error = exc
                is_413 = _is_payload_too_large_error(exc)
                is_trunc = _is_truncation_error(exc)
                is_retryable = _is_retryable_error(exc)

                logger.warning(
                    "%s failed (attempt %d/%d) | provider=%s model=%s "
                    "latency=%.3fs retryable=%s payload_too_large=%s truncated=%s error=%s",
                    operation,
                    attempt,
                    _MAX_API_RETRIES + 1,
                    primary_provider.provider_name,
                    primary_provider.model_name,
                    elapsed,
                    is_retryable,
                    is_413,
                    is_trunc,
                    exc,
                )

                # On finish_reason='length' / incomplete JSON: shrink output scope, drop schema, retry once
                if is_trunc and truncation_recovery_attempts < 1:
                    truncation_recovery_attempts += 1
                    op_budget = (
                        get_budget_for_operation(primary_provider.model_name, operation_type)
                        if operation_type
                        else get_budget_for_model(primary_provider.model_name)
                    )
                    if prompt_compressor is not None and len(cur_args) == 2:
                        try:
                            recovered = prompt_compressor("concise_retry", op_budget)
                            if recovered is not None:
                                r_sys, r_usr, r_out, _ = recovered
                                cur_args = (r_sys, r_usr)
                                call_kwargs = dict(call_kwargs)
                                call_kwargs.pop("json_schema", None)
                                call_kwargs.pop("schema_name", None)
                                call_kwargs["max_tokens"] = r_out
                                logger.info(
                                    "%s truncation_recovery applied | model=%s new_prompt_chars=%d new_max_tokens=%d",
                                    operation, primary_provider.model_name, _estimate_prompt_length(cur_args), r_out,
                                )
                                continue
                        except Exception as comp_exc:
                            logger.warning("Truncation prompt_compressor failed: %s", comp_exc)
                    elif len(cur_args) == 2 and isinstance(cur_args[1], str):
                        # Strip strict schema and add concise-output constraint cleanly (never retrying identical payload)
                        call_kwargs = dict(call_kwargs)
                        call_kwargs.pop("json_schema", None)
                        call_kwargs.pop("schema_name", None)
                        concise_note = "\n\nCRITICAL RECOVERY: Output compact JSON with max 6 items and <=10 word descriptions."
                        cur_args = (cur_args[0], cur_args[1] + concise_note)
                        if "max_tokens" in call_kwargs:
                            est_in_rec = estimate_messages_tokens(str(cur_args[0]), str(cur_args[1]))
                            call_kwargs["max_tokens"] = compute_safe_max_output_tokens(
                                op_budget, est_in_rec, max(op_budget.max_output_tokens, int(call_kwargs["max_tokens"]))
                            )
                        logger.info(
                            "%s truncation_recovery inline concise note applied | model=%s max_tokens=%s",
                            operation, primary_provider.model_name, call_kwargs.get("max_tokens"),
                        )
                        continue
                    break

                # On HTTP 413 (TPM exceeded): compress context & reduce max_tokens instead of retrying identical payload
                if is_413 and compressed_413_attempts < 1:
                    comp_level = "compact" if compressed_413_attempts == 0 else "minimal"
                    shrunk_args, shrunk_kwargs, reduced = self._shrink_payload_for_tpm(
                        cur_args,
                        call_kwargs,
                        primary_provider.model_name,
                        level=comp_level,
                        prompt_compressor=prompt_compressor,
                    )
                    if reduced:
                        compressed_413_attempts += 1
                        cur_args = shrunk_args
                        call_kwargs = shrunk_kwargs
                        logger.info(
                            "%s 413_adaptive_compression applied | model=%s new_prompt_chars=%d new_max_tokens=%s",
                            operation,
                            primary_provider.model_name,
                            _estimate_prompt_length(cur_args),
                            call_kwargs.get("max_tokens"),
                        )
                        continue
                    break

                if not is_retryable or attempt >= _MAX_API_RETRIES + 1:
                    break

                backoff = min(_DEFAULT_RETRY_BACKOFF * (2 ** (attempt - 1)), _MAX_RETRY_AFTER)
                error_text = str(exc).lower()
                if "429" in error_text or "rate limit" in error_text:
                    extracted = _extract_retry_after(str(exc))
                    if extracted is not None:
                        backoff = min(extracted, _MAX_RETRY_AFTER)
                jitter = random.uniform(0.05, 0.45)
                wait_seconds = min(backoff + jitter, _MAX_RETRY_AFTER)
                logger.info(
                    "%s retrying in %.2fs (attempt %d -> %d)",
                    operation, wait_seconds, attempt, attempt + 1,
                )
                await asyncio.sleep(wait_seconds)

        # Fallback path: ONLY if primary failed with retryable/429, 413 TPM, OR truncation recovery exhausted
        if (
            last_error is not None
            and (_is_retryable_error(last_error) or _is_payload_too_large_error(last_error) or _is_truncation_error(last_error))
            and self._fallback_provider is not None
            and self._fallback_provider.model_name != primary_provider.model_name
        ):
            fb = self._fallback_provider
            fb_fn = getattr(fb, method_name)
            fb_args = cur_args
            fb_kwargs = dict(call_kwargs)
            if "json_schema" in fb_kwargs and not _supports_kwarg(fb_fn, "json_schema"):
                fb_kwargs.pop("json_schema", None)
                fb_kwargs.pop("schema_name", None)

            # Fit request strictly inside fallback model's own TPM + operation budget (never assume unlimited!)
            fb_budget = (
                get_budget_for_operation(fb.model_name, operation_type)
                if operation_type
                else get_budget_for_model(fb.model_name)
            )
            fb_est_in = estimate_messages_tokens(
                str(fb_args[0]) if fb_args and isinstance(fb_args[0], str) else "",
                str(fb_args[-1]) if fb_args and isinstance(fb_args[-1], str) else "",
                json_schema=fb_kwargs.get("json_schema") if fb_budget.supports_json_schema else None,
            )
            if not fb_budget.supports_json_schema:
                fb_kwargs.pop("json_schema", None)
                fb_kwargs.pop("schema_name", None)
            if "max_tokens" in fb_kwargs:
                fb_kwargs["max_tokens"] = compute_safe_max_output_tokens(
                    fb_budget, fb_est_in, int(fb_kwargs["max_tokens"])
                )
            if fb_est_in > fb_budget.max_input_tokens:
                fb_args, fb_kwargs, _ = self._shrink_payload_for_tpm(
                    fb_args,
                    fb_kwargs,
                    fb.model_name,
                    level="minimal",
                    prompt_compressor=prompt_compressor,
                )

            logger.warning(
                "%s switching to fallback model | primary=%s fallback=%s fallback_tpm=%d reason=%s",
                operation,
                primary_provider.model_name,
                fb.model_name,
                fb_budget.tpm_limit,
                last_error,
            )
            fb_start = time.monotonic()
            try:
                result = await fb_fn(*fb_args, **fb_kwargs)
                fb_elapsed = time.monotonic() - fb_start
                _circuit_breaker.record_success()
                self._record_meta(
                    provider=fb,
                    primary_model=primary_provider.model_name,
                    fallback_used=True,
                    latency_ms=fb_elapsed * 1000,
                )
                logger.info(
                    "%s fallback succeeded | provider=%s model=%s latency=%.3fs",
                    operation, fb.provider_name, fb.model_name, fb_elapsed,
                )
                return result
            except RuntimeError as fb_exc:
                logger.error(
                    "%s fallback also failed | fallback_model=%s error=%s",
                    operation, fb.model_name, fb_exc,
                )
                last_error = fb_exc

        _circuit_breaker.record_failure()
        logger.error(
            "%s exhausted all retries | provider=%s model=%s error=%s",
            operation,
            primary_provider.provider_name,
            primary_provider.model_name,
            last_error,
        )
        raise last_error  # type: ignore[misc]

    def _record_meta(
        self,
        *,
        provider: BaseLLMProvider,
        primary_model: str,
        fallback_used: bool,
        latency_ms: float,
    ) -> None:
        usage = getattr(provider, "last_usage", None) or {}
        p_tok = int(usage.get("prompt_tokens", 0))
        c_tok = int(usage.get("completion_tokens", 0))
        t_tok = int(usage.get("total_tokens", 0))
        self.total_tokens_used += t_tok
        self.last_execution_meta = ExecutionMeta(
            provider=provider.provider_name,
            model=provider.model_name,
            primary_model=primary_model,
            fallback_used=fallback_used,
            latency_ms=round(latency_ms, 1),
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
        )


# ------------------------------------------------------------------
# Module-level helpers
# ------------------------------------------------------------------

def _extract_retry_after(error_message: str) -> float | None:
    """Extract retry_after seconds embedded in a 429 error message."""
    match = re.search(r"retry_after=(\d+(?:\.\d+)?)s?", error_message, re.IGNORECASE)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            pass
    return None


def _estimate_prompt_length(args: tuple) -> int:
    total = 0
    for arg in args:
        if isinstance(arg, str):
            total += len(arg)
        elif isinstance(arg, list):
            for item in arg:
                if isinstance(item, str):
                    total += len(item)
                elif isinstance(item, dict):
                    total += len(str(item))
    return total
