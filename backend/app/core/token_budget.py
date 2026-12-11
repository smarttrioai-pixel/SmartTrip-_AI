"""
Token estimation, diagnostics, and model-specific TPM budget management
for SmartTrip AI's GroqCloud models.

Distinguishes clearly between:
  - Model context window (e.g., 128K tokens)
  - Groq on-demand service-tier TPM (tokens-per-minute) limit per request
    (e.g., 8,000 TPM for openai/gpt-oss-120b, where input + max_tokens reserves
    against TPM and requests >= TPM return HTTP 413).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ModelTokenBudget:
    model_name: str
    tpm_limit: int
    safe_total_budget: int
    max_input_tokens: int
    max_output_tokens: int
    min_output_tokens: int = 900
    supports_json_schema: bool = True


# Conservative baseline TPM limits for Groq models on on_demand tier.
# Configurable via Settings (GROQ_ITINERARY_TPM_LIMIT, GROQ_CHAT_TPM_LIMIT, etc.).
_DEFAULT_MODEL_SPECS: dict[str, dict[str, Any]] = {
    "openai/gpt-oss-120b": {
        "tpm_limit": 8000,
        "max_input_tokens": 3100,
        "max_output_tokens": 3200,
        "min_output_tokens": 1100,
        "supports_json_schema": True,
    },
    "openai/gpt-oss-20b": {
        "tpm_limit": 8000,
        "max_input_tokens": 4200,
        "max_output_tokens": 1800,
        "min_output_tokens": 400,
        "supports_json_schema": True,
    },
    "qwen/qwen3.8-27b": {
        "tpm_limit": 6000,
        "max_input_tokens": 2600,
        "max_output_tokens": 2400,
        "min_output_tokens": 900,
        "supports_json_schema": False,
    },
}


# Per-operation output limits (separate from model context window & TPM limits)
OPERATION_OUTPUT_LIMITS: dict[str, tuple[int, int]] = {
    # operation_name: (default_max_output_tokens, min_output_tokens)
    "trip_structure": (900, 450),
    "daily_itinerary": (1400, 700),
    "itinerary": (3200, 1100),
    "chat": (1024, 300),
    "diary": (1536, 400),
    "repair": (1200, 600),
}


def estimate_tokens(text: str | None) -> int:
    """
    Fast deterministic token estimator (no network or heavy tokenizer required).
    Uses conservative ~3.5 chars/token average (safe for JSON/English/URLs).
    """
    if not text:
        return 0
    # Slight safety margin so estimates never dangerously undercount BPE tokens
    return max(1, math.ceil(len(text) / 3.5))


def estimate_messages_tokens(
    system_prompt: str = "",
    user_prompt: str = "",
    history: list[dict] | None = None,
    *,
    json_schema: dict | None = None,
) -> int:
    """Estimate total request input tokens including chat framing and optional schema."""
    import json as _json

    total = 12  # OpenAI message wrapper overhead
    if system_prompt:
        total += estimate_tokens(system_prompt) + 4
    if user_prompt:
        total += estimate_tokens(user_prompt) + 4
    for turn in history or []:
        content = str(turn.get("content") or "")
        if content:
            total += estimate_tokens(content) + 4
    if json_schema is not None:
        try:
            total += estimate_tokens(_json.dumps(json_schema, separators=(",", ":")))
        except Exception:
            total += 220
    return total


def get_budget_for_model(
    model_name: str,
    *,
    safety_ratio: float | None = None,
    override_tpm_limit: int | None = None,
    override_max_output: int | None = None,
) -> ModelTokenBudget:
    """
    Resolve configurable ModelTokenBudget for a given Groq model.
    Never assumes all models share identical TPM limits.
    """
    try:
        from app.core.config import get_settings

        settings = get_settings()
    except Exception:
        settings = None

    m_key = (model_name or "").strip()
    m_low = m_key.lower()
    spec = _DEFAULT_MODEL_SPECS.get(m_low)
    if spec is None:
        if "120b" in m_low:
            spec = _DEFAULT_MODEL_SPECS["openai/gpt-oss-120b"]
        elif "20b" in m_low:
            spec = _DEFAULT_MODEL_SPECS["openai/gpt-oss-20b"]
        elif "qwen" in m_low:
            spec = _DEFAULT_MODEL_SPECS["qwen/qwen3.8-27b"]
        else:
            spec = {
                "tpm_limit": 6000,
                "max_input_tokens": 2600,
                "max_output_tokens": 2200,
                "min_output_tokens": 800,
                "supports_json_schema": False,
            }

    ratio = safety_ratio
    if ratio is None:
        ratio = getattr(settings, "GROQ_TPM_SAFETY_RATIO", 0.85) if settings else 0.85
    ratio = max(0.50, min(0.95, float(ratio)))

    tpm = override_tpm_limit or int(spec["tpm_limit"])
    if override_tpm_limit is None and settings is not None:
        if m_low == (getattr(settings, "GROQ_ITINERARY_MODEL", "") or "").lower():
            tpm = getattr(settings, "GROQ_ITINERARY_TPM_LIMIT", tpm)
        elif m_low == (getattr(settings, "GROQ_CHAT_MODEL", "") or "").lower():
            tpm = getattr(settings, "GROQ_CHAT_TPM_LIMIT", tpm)
        elif m_low == (getattr(settings, "GROQ_FALLBACK_MODEL", "") or "").lower():
            tpm = getattr(settings, "GROQ_FALLBACK_TPM_LIMIT", tpm)

    safe_total = max(1500, int(tpm * ratio))
    configured_out = override_max_output or int(spec["max_output_tokens"])
    if override_max_output is None and settings is not None:
        if "120b" in m_low or m_low == (getattr(settings, "GROQ_ITINERARY_MODEL", "") or "").lower():
            configured_out = min(
                safe_total - 800,
                int(getattr(settings, "GROQ_ITINERARY_MAX_TOKENS", configured_out)),
            )

    max_out = max(int(spec["min_output_tokens"]), min(configured_out, safe_total - 800))
    max_in = min(int(spec["max_input_tokens"]), max(800, safe_total - max_out))

    return ModelTokenBudget(
        model_name=m_key or "unknown",
        tpm_limit=tpm,
        safe_total_budget=safe_total,
        max_input_tokens=max_in,
        max_output_tokens=max_out,
        min_output_tokens=int(spec["min_output_tokens"]),
        supports_json_schema=bool(spec["supports_json_schema"]),
    )


def get_budget_for_operation(
    model_name: str,
    operation: str = "itinerary",
    *,
    safety_ratio: float | None = None,
) -> ModelTokenBudget:
    """Resolve operation-scoped ModelTokenBudget (e.g. 'trip_structure', 'daily_itinerary')."""
    base = get_budget_for_model(model_name, safety_ratio=safety_ratio)
    op_default, op_min = OPERATION_OUTPUT_LIMITS.get(
        (operation or "itinerary").lower(),
        (base.max_output_tokens, base.min_output_tokens),
    )
    try:
        from app.core.config import get_settings

        settings = get_settings()
        if operation == "trip_structure":
            op_default = int(getattr(settings, "GROQ_STRUCTURE_MAX_TOKENS", op_default))
        elif operation == "daily_itinerary":
            op_default = int(getattr(settings, "GROQ_DAILY_MAX_TOKENS", op_default))
    except Exception:
        pass

    op_max_out = max(op_min, min(op_default, base.safe_total_budget - 600))
    op_max_in = min(base.max_input_tokens, max(500, base.safe_total_budget - op_max_out))
    return ModelTokenBudget(
        model_name=base.model_name,
        tpm_limit=base.tpm_limit,
        safe_total_budget=base.safe_total_budget,
        max_input_tokens=op_max_in,
        max_output_tokens=op_max_out,
        min_output_tokens=op_min,
        supports_json_schema=base.supports_json_schema,
    )


def compute_safe_max_output_tokens(
    budget: ModelTokenBudget,
    estimated_input_tokens: int,
    requested_max_tokens: int,
) -> int:
    """
    Clamp output token reservation so `estimated_input_tokens + max_tokens`
    stays inside `budget.safe_total_budget` (protecting against Groq 413 TPM).
    """
    headroom = max(budget.min_output_tokens, budget.safe_total_budget - max(0, estimated_input_tokens))
    capped = min(requested_max_tokens, budget.max_output_tokens, headroom)
    return max(256, int(capped))


@dataclass
class TokenDiagnostics:
    model_name: str
    operation: str = "itinerary"
    system_prompt_tokens: int = 0
    user_prompt_tokens: int = 0
    candidate_context_tokens: int = 0
    scif_context_tokens: int = 0
    remap_context_tokens: int = 0
    memory_context_tokens: int = 0
    weather_context_tokens: int = 0
    total_estimated_input_tokens: int = 0
    expected_output_tokens: int = 0
    max_output_tokens: int = 0
    total_request_tokens: int = 0
    compression_level: str = "normal"
    tpm_limit: int = 0
    safe_total_budget: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
