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
    ModelTokenBudget,
    can_fallback_fit_budget,
    compute_safe_max_output_tokens,
    compute_truncation_recovery_max_tokens,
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
    finish_reason: str = "stop"
    retry_reason: str = ""
    stage_name: str = ""
    estimated_input_tokens: int = 0
    max_output_tokens: int = 0
    fallback_model: str = ""
    json_validation_result: str = "valid"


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
        stage_name: str = "",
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

        resolved_stage = stage_name or operation or task
        cleaned = await self._execute_with_retry_and_fallback(
            "generate_json",
            primary,
            "generate_json",
            system_prompt,
            user_prompt,
            prompt_compressor=prompt_compressor,
            operation_type=operation or task,
            stage_name=resolved_stage,
            temperature=temperature,
            max_tokens=effective_max_tokens,
            **extra_kwargs,
        )

        # Parse JSON, attempting deterministic local repair before raising
        json_validation_status = "valid"
        try:
            result = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            repaired = _repair_json_locally(cleaned)
            try:
                result = json.loads(repaired)
                json_validation_status = "repaired"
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
                json_validation_status = "truncated" if is_truncation else "invalid_json"
                if self.last_execution_meta is not None:
                    self.last_execution_meta.json_validation_result = json_validation_status
                logger.error(
                    "LLM_STAGE_DIAGNOSTICS stage_name=%s model=%s estimated_input_tokens=%d "
                    "max_output_tokens=%d finish_reason=%s actual_output_tokens=%d "
                    "retry_reason=%s fallback_model=%s json_validation_result=%s",
                    resolved_stage,
                    used_model,
                    self.last_execution_meta.estimated_input_tokens if self.last_execution_meta else est_in,
                    self.last_execution_meta.max_output_tokens if self.last_execution_meta else effective_max_tokens,
                    self.last_execution_meta.finish_reason if self.last_execution_meta else "unknown",
                    self.last_execution_meta.completion_tokens if self.last_execution_meta else 0,
                    self.last_execution_meta.retry_reason if self.last_execution_meta else "none",
                    self.last_execution_meta.fallback_model if self.last_execution_meta else "none",
                    json_validation_status,
                )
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
        if self.last_execution_meta is not None:
            self.last_execution_meta.json_validation_result = json_validation_status
        logger.info(
            "LLM_STAGE_DIAGNOSTICS stage_name=%s model=%s estimated_input_tokens=%d "
            "max_output_tokens=%d finish_reason=%s actual_output_tokens=%d "
            "retry_reason=%s fallback_model=%s json_validation_result=%s latency=%.3fs",
            resolved_stage,
            self.last_execution_meta.model if self.last_execution_meta else primary.model_name,
            self.last_execution_meta.estimated_input_tokens if self.last_execution_meta else est_in,
            self.last_execution_meta.max_output_tokens if self.last_execution_meta else effective_max_tokens,
            self.last_execution_meta.finish_reason if self.last_execution_meta else "stop",
            self.last_execution_meta.completion_tokens if self.last_execution_meta else 0,
            (self.last_execution_meta.retry_reason or "none") if self.last_execution_meta else "none",
            (self.last_execution_meta.fallback_model or "none") if self.last_execution_meta else "none",
            json_validation_status,
            elapsed,
        )
        return result

    async def discover_landmark_queries(
        self,
        destination: str,
        *,
        resolved_city: str | None = None,
        interests: list[str] | None = None,
        max_landmarks: int = 12,
    ) -> list[str]:
        """
        Knowledge-aware destination discovery (Phase 3):
        Use fast LLM destination knowledge solely to suggest real tourist attraction
        SEARCH QUERIES (viewpoints, landmarks, beaches, museums, temples, nature,
        local experiences) for downstream verification against Google Places / Geoapify.
        Never fabricates verified place records or coordinates.
        """
        dest_label = (resolved_city or destination or "").strip()
        if not dest_label:
            return []
        if destination and resolved_city and destination.lower() not in resolved_city.lower():
            dest_label = f"{destination} ({resolved_city})"

        interest_str = ", ".join((interests or [])[:5]) or "major landmarks, viewpoints, beaches, museums, heritage, nature, local experiences"
        sys_p = (
            "List notable real-world tourist attractions and landmarks for the destination as a JSON object "
            '{"landmarks": ["Name 1", "Name 2", ...]}. '
            f"Include iconic viewpoints, beaches, museums, historical sites, religious sites, nature/wildlife, and local culture ({max_landmarks} max). "
            "Names only — no descriptions, no coordinates, no hotels/restaurants."
        )
        usr_p = f"Destination: {dest_label}\nFocus: {interest_str}\nReturn JSON."
        try:
            raw = await asyncio.wait_for(
                self._chat_provider.generate_text(
                    sys_p,
                    usr_p,
                    temperature=0.2,
                    max_tokens=260,
                ),
                timeout=4.0,
            )
            txt = (raw or "").strip()
            # Extract JSON object or array safely
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            names: list[str] = []
            if m:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict) and isinstance(parsed.get("landmarks"), list):
                    names = [str(x).strip() for x in parsed["landmarks"] if str(x).strip()]
            elif txt.startswith("["):
                parsed_arr = json.loads(txt)
                if isinstance(parsed_arr, list):
                    names = [str(x).strip() for x in parsed_arr if str(x).strip()]
            cleaned: list[str] = []
            seen: set[str] = set()
            for item in names:
                item_clean = re.sub(r"^\d+[\).\s-]+", "", item).strip()
                low = item_clean.lower()
                if not item_clean or len(item_clean) < 3 or len(item_clean) > 70 or low in seen:
                    continue
                seen.add(low)
                cleaned.append(item_clean)
                if len(cleaned) >= max_landmarks:
                    break
            return cleaned
        except Exception as exc:
            logger.debug("Knowledge landmark query discovery skipped for %r: %s", destination, exc)
            return []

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
        stage_name: str = "",
        **kwargs,
    ):
        """
        Execute `getattr(provider, method_name)(*args, **kwargs)` with:
          1. Circuit-breaker check.
          2. Exponential backoff + jitter on transient 429/5xx errors.
          3. NEVER retry identical oversized HTTP 413 or finish_reason='length' payloads —
             apply controlled output expansion + scope compression first, then retry once.
          4. Controlled fallback verifying context window and TPM headroom BEFORE invocation.
        """
        if _circuit_breaker.is_open():
            raise RuntimeError(
                "LLM service circuit breaker is open due to repeated failures. "
                "Please try again later."
            )

        resolved_stage = stage_name or operation_type or operation
        last_error: RuntimeError | None = None
        retry_reason: str = ""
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
            est_cur_in = estimate_messages_tokens(
                str(cur_args[0]) if len(cur_args) > 0 and isinstance(cur_args[0], str) else "",
                str(cur_args[-1]) if cur_args and isinstance(cur_args[-1], str) else "",
                json_schema=call_kwargs.get("json_schema"),
            )
            cur_max_out = int(call_kwargs.get("max_tokens") or 0)
            try:
                result = await primary_fn(*cur_args, **call_kwargs)
                elapsed = time.monotonic() - start
                _circuit_breaker.record_success()
                self._record_meta(
                    provider=primary_provider,
                    primary_model=primary_provider.model_name,
                    fallback_used=False,
                    latency_ms=elapsed * 1000,
                    finish_reason=getattr(primary_provider, "last_finish_reason", None) or "stop",
                    retry_reason=retry_reason,
                    stage_name=resolved_stage,
                    estimated_input_tokens=est_cur_in,
                    max_output_tokens=cur_max_out,
                )
                logger.info(
                    "%s succeeded | stage=%s provider=%s model=%s attempt=%d "
                    "est_in=%d max_out=%d actual_out=%d finish_reason=%s latency=%.3fs",
                    operation,
                    resolved_stage,
                    primary_provider.provider_name,
                    primary_provider.model_name,
                    attempt,
                    est_cur_in,
                    cur_max_out,
                    self.last_execution_meta.completion_tokens if self.last_execution_meta else 0,
                    self.last_execution_meta.finish_reason if self.last_execution_meta else "stop",
                    elapsed,
                )
                return result

            except RuntimeError as exc:
                elapsed = time.monotonic() - start
                last_error = exc
                is_413 = _is_payload_too_large_error(exc)
                is_trunc = _is_truncation_error(exc)
                is_retryable = _is_retryable_error(exc)
                actual_usage = getattr(primary_provider, "last_usage", None) or {}
                actual_out_tok = int(actual_usage.get("completion_tokens", 0) or 0)
                detected_finish = (
                    getattr(primary_provider, "last_finish_reason", None)
                    or ("length" if is_trunc else "error")
                )

                logger.warning(
                    "%s failed (attempt %d/%d) | stage=%s provider=%s model=%s "
                    "est_input_tokens=%d max_output_tokens=%d actual_output_tokens=%d "
                    "finish_reason=%s latency=%.3fs retryable=%s payload_too_large=%s "
                    "truncated=%s error=%s",
                    operation,
                    attempt,
                    _MAX_API_RETRIES + 1,
                    resolved_stage,
                    primary_provider.provider_name,
                    primary_provider.model_name,
                    est_cur_in,
                    cur_max_out,
                    actual_out_tok,
                    detected_finish,
                    elapsed,
                    is_retryable,
                    is_413,
                    is_trunc,
                    exc,
                )

                # On finish_reason='length' / incomplete JSON:
                # NEVER retry identical request! Expand max_tokens safely within model TPM headroom
                # and drop verbose schema / switch to concise scope before retrying ONCE.
                if is_trunc and truncation_recovery_attempts < 1:
                    truncation_recovery_attempts += 1
                    retry_reason = "output_truncation_finish_reason_length"
                    model_budget = get_budget_for_model(primary_provider.model_name)
                    est_no_schema = estimate_messages_tokens(
                        str(cur_args[0]) if len(cur_args) > 0 and isinstance(cur_args[0], str) else "",
                        str(cur_args[-1]) if cur_args and isinstance(cur_args[-1], str) else "",
                    )
                    expanded_max, _ = compute_truncation_recovery_max_tokens(
                        model_budget, est_no_schema, cur_max_out
                    )
                    recovery_budget = ModelTokenBudget(
                        model_name=model_budget.model_name,
                        tpm_limit=model_budget.tpm_limit,
                        safe_total_budget=model_budget.safe_total_budget,
                        max_input_tokens=model_budget.max_input_tokens,
                        max_output_tokens=expanded_max,
                        min_output_tokens=min(expanded_max, model_budget.min_output_tokens),
                        supports_json_schema=False,
                        context_window=model_budget.context_window,
                        model_max_output_tokens=model_budget.model_max_output_tokens,
                    )
                    if prompt_compressor is not None and len(cur_args) == 2:
                        try:
                            recovered = prompt_compressor("concise_retry", recovery_budget)
                            if recovered is not None:
                                r_sys, r_usr, r_out, _ = recovered
                                r_in = estimate_messages_tokens(r_sys, r_usr)
                                rec_avail = max(256, model_budget.safe_total_budget - r_in - 80)
                                final_out = min(
                                    max(int(r_out), expanded_max),
                                    model_budget.model_max_output_tokens,
                                    rec_avail,
                                )
                                cur_args = (r_sys, r_usr)
                                call_kwargs = dict(call_kwargs)
                                call_kwargs.pop("json_schema", None)
                                call_kwargs.pop("schema_name", None)
                                call_kwargs["max_tokens"] = final_out
                                logger.info(
                                    "%s truncation_recovery applied | stage=%s model=%s "
                                    "prev_max_tokens=%d new_max_tokens=%d new_est_in=%d",
                                    operation, resolved_stage, primary_provider.model_name,
                                    cur_max_out, final_out, r_in,
                                )
                                continue
                        except Exception as comp_exc:
                            logger.warning("Truncation prompt_compressor failed: %s", comp_exc)
                    if len(cur_args) == 2 and isinstance(cur_args[1], str):
                        call_kwargs = dict(call_kwargs)
                        call_kwargs.pop("json_schema", None)
                        call_kwargs.pop("schema_name", None)
                        concise_note = "\n\nCRITICAL RECOVERY: Output ultra-compact valid JSON only (no extra prose, concise descriptions)."
                        cur_args = (cur_args[0], cur_args[1] + concise_note)
                        est_in_rec = estimate_messages_tokens(str(cur_args[0]), str(cur_args[1]))
                        rec_avail = max(256, model_budget.safe_total_budget - est_in_rec - 80)
                        call_kwargs["max_tokens"] = min(expanded_max, model_budget.model_max_output_tokens, rec_avail)
                        logger.info(
                            "%s truncation_recovery inline expansion applied | stage=%s model=%s "
                            "prev_max_tokens=%d new_max_tokens=%s",
                            operation, resolved_stage, primary_provider.model_name,
                            cur_max_out, call_kwargs.get("max_tokens"),
                        )
                        continue
                    break

                # On HTTP 413 (TPM exceeded): compress context & reduce max_tokens instead of retrying identical payload
                if is_413 and compressed_413_attempts < 1:
                    retry_reason = "http_413_tpm_exceeded"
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
                            "%s 413_adaptive_compression applied | stage=%s model=%s "
                            "new_prompt_chars=%d new_max_tokens=%s",
                            operation,
                            resolved_stage,
                            primary_provider.model_name,
                            _estimate_prompt_length(cur_args),
                            call_kwargs.get("max_tokens"),
                        )
                        continue
                    break

                if not is_retryable or attempt >= _MAX_API_RETRIES + 1:
                    break

                retry_reason = "transient_429_or_5xx"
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

            # Fit request strictly inside fallback model's own context window + TPM + operation budget
            fb_model_budget = get_budget_for_model(fb.model_name)
            fb_op_budget = (
                get_budget_for_operation(fb.model_name, operation_type)
                if operation_type
                else fb_model_budget
            )
            if not fb_model_budget.supports_json_schema:
                fb_kwargs.pop("json_schema", None)
                fb_kwargs.pop("schema_name", None)

            fb_est_in = estimate_messages_tokens(
                str(fb_args[0]) if fb_args and isinstance(fb_args[0], str) else "",
                str(fb_args[-1]) if fb_args and isinstance(fb_args[-1], str) else "",
                json_schema=fb_kwargs.get("json_schema") if fb_model_budget.supports_json_schema else None,
            )
            prev_req_out = int(fb_kwargs.get("max_tokens") or fb_op_budget.max_output_tokens)
            required_out = (
                max(fb_op_budget.max_output_tokens, prev_req_out)
                if _is_truncation_error(last_error)
                else fb_op_budget.max_output_tokens
            )
            can_fit, fb_alloc_out, fit_reason = can_fallback_fit_budget(
                fb_model_budget, fb_est_in, required_out
            )
            if not can_fit or fb_est_in > fb_op_budget.max_input_tokens:
                fb_args, fb_kwargs, _ = self._shrink_payload_for_tpm(
                    fb_args,
                    fb_kwargs,
                    fb.model_name,
                    level="minimal",
                    prompt_compressor=prompt_compressor,
                )
                fb_est_in = estimate_messages_tokens(
                    str(fb_args[0]) if fb_args and isinstance(fb_args[0], str) else "",
                    str(fb_args[-1]) if fb_args and isinstance(fb_args[-1], str) else "",
                )
                can_fit, fb_alloc_out, fit_reason = can_fallback_fit_budget(
                    fb_model_budget, fb_est_in, required_out
                )

            if not can_fit:
                logger.error(
                    "LLM_STAGE_DIAGNOSTICS stage_name=%s model=%s estimated_input_tokens=%d "
                    "max_output_tokens=0 finish_reason=aborted actual_output_tokens=0 "
                    "retry_reason=%s fallback_model=%s json_validation_result=fallback_budget_exceeded reason=%s",
                    resolved_stage,
                    primary_provider.model_name,
                    fb_est_in,
                    retry_reason or "fallback_budget_check",
                    fb.model_name,
                    fit_reason,
                )
                last_error = RuntimeError(
                    f"Fallback model {fb.model_name} (TPM={fb_model_budget.tpm_limit}, "
                    f"context={fb_model_budget.context_window}) cannot fit request safely: {fit_reason}. "
                    f"Primary failure: {last_error}"
                )
            else:
                if "max_tokens" in fb_kwargs or fb_alloc_out:
                    fb_kwargs["max_tokens"] = fb_alloc_out

                logger.warning(
                    "%s switching to fallback model | stage=%s primary=%s fallback=%s "
                    "fallback_tpm=%d fallback_context=%d fb_est_in=%d fb_max_out=%d reason=%s",
                    operation,
                    resolved_stage,
                    primary_provider.model_name,
                    fb.model_name,
                    fb_model_budget.tpm_limit,
                    fb_model_budget.context_window,
                    fb_est_in,
                    fb_alloc_out,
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
                        finish_reason=getattr(fb, "last_finish_reason", None) or "stop",
                        retry_reason=retry_reason or "primary_failed_fallback",
                        stage_name=resolved_stage,
                        estimated_input_tokens=fb_est_in,
                        max_output_tokens=fb_alloc_out,
                        fallback_model=fb.model_name,
                    )
                    logger.info(
                        "%s fallback succeeded | stage=%s provider=%s model=%s "
                        "est_in=%d max_out=%d actual_out=%d latency=%.3fs",
                        operation,
                        resolved_stage,
                        fb.provider_name,
                        fb.model_name,
                        fb_est_in,
                        fb_alloc_out,
                        self.last_execution_meta.completion_tokens if self.last_execution_meta else 0,
                        fb_elapsed,
                    )
                    return result
                except RuntimeError as fb_exc:
                    logger.error(
                        "%s fallback also failed | stage=%s fallback_model=%s fb_max_out=%d error=%s",
                        operation, resolved_stage, fb.model_name, fb_alloc_out, fb_exc,
                    )
                    last_error = fb_exc

        _circuit_breaker.record_failure()
        logger.error(
            "%s exhausted all retries | stage=%s provider=%s model=%s error=%s",
            operation,
            resolved_stage,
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
        finish_reason: str = "stop",
        retry_reason: str = "",
        stage_name: str = "",
        estimated_input_tokens: int = 0,
        max_output_tokens: int = 0,
        fallback_model: str = "",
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
            finish_reason=finish_reason,
            retry_reason=retry_reason,
            stage_name=stage_name,
            estimated_input_tokens=estimated_input_tokens,
            max_output_tokens=max_output_tokens,
            fallback_model=fallback_model if fallback_used else "",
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
