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
    context_window: int = 131072
    model_max_output_tokens: int = 16384


# Conservative baseline limits for Groq models on on_demand tier.
# Clearly separates:
#   - context_window: maximum total context length supported by the model
#   - model_max_output_tokens: model completion cap
#   - tpm_limit: Groq on-demand tokens-per-minute request reservation limit
# Configurable via Settings (GROQ_ITINERARY_TPM_LIMIT, GROQ_CHAT_TPM_LIMIT, etc.).
_DEFAULT_MODEL_SPECS: dict[str, dict[str, Any]] = {
    "openai/gpt-oss-120b": {
        "tpm_limit": 8000,
        "context_window": 131072,
        "model_max_output_tokens": 16384,
        "max_input_tokens": 3100,
        "max_output_tokens": 3200,
        "min_output_tokens": 1100,
        "supports_json_schema": True,
    },
    "openai/gpt-oss-20b": {
        "tpm_limit": 8000,
        "context_window": 131072,
        "model_max_output_tokens": 16384,
        "max_input_tokens": 4200,
        "max_output_tokens": 1800,
        "min_output_tokens": 400,
        "supports_json_schema": True,
    },
    "qwen/qwen3.8-27b": {
        "tpm_limit": 6000,
        "context_window": 32768,
        "model_max_output_tokens": 8192,
        "max_input_tokens": 2600,
        "max_output_tokens": 2400,
        "min_output_tokens": 900,
        "supports_json_schema": False,
    },
}


# Per-operation output limits (separate from model context window & TPM limits).
# Note: Reasoning models (openai/gpt-oss-120b) count internal thinking tokens
# inside max_tokens, so structure & daily planning need generous headroom.
OPERATION_OUTPUT_LIMITS: dict[str, tuple[int, int]] = {
    # operation_name: (default_max_output_tokens, min_output_tokens)
    "trip_structure": (1800, 1100),
    "daily_itinerary": (2400, 1400),
    "restaurant_selection": (1000, 500),
    "activity_description": (800, 400),
    "itinerary_assembly": (1600, 800),
    "itinerary": (3200, 1100),
    "chat": (1200, 400),
    "diary": (1600, 600),
    "repair": (1500, 800),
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
        context_window=int(spec.get("context_window", 32768)),
        model_max_output_tokens=int(spec.get("model_max_output_tokens", 8192)),
    )


def get_budget_for_operation(
    model_name: str,
    operation: str = "itinerary",
    *,
    safety_ratio: float | None = None,
) -> ModelTokenBudget:
    """Resolve operation-scoped ModelTokenBudget (e.g. 'trip_structure', 'daily_itinerary')."""
    base = get_budget_for_model(model_name, safety_ratio=safety_ratio)
    op_key = (operation or "itinerary").lower()
    op_default, op_min = OPERATION_OUTPUT_LIMITS.get(
        op_key,
        (base.max_output_tokens, base.min_output_tokens),
    )
    try:
        from app.core.config import get_settings

        settings = get_settings()
        setting_map = {
            "trip_structure": "GROQ_STRUCTURE_MAX_TOKENS",
            "daily_itinerary": "GROQ_DAILY_MAX_TOKENS",
            "restaurant_selection": "GROQ_RESTAURANT_MAX_TOKENS",
            "activity_description": "GROQ_DESCRIPTION_MAX_TOKENS",
            "itinerary_assembly": "GROQ_ASSEMBLY_MAX_TOKENS",
            "chat": "GROQ_CHAT_MAX_TOKENS",
        }
        attr = setting_map.get(op_key)
        if attr:
            op_default = int(getattr(settings, attr, op_default))
    except Exception:
        pass

    op_max_out = max(op_min, min(op_default, base.model_max_output_tokens, base.safe_total_budget - 600))
    op_max_in = min(base.max_input_tokens, max(500, base.safe_total_budget - op_max_out))
    return ModelTokenBudget(
        model_name=base.model_name,
        tpm_limit=base.tpm_limit,
        safe_total_budget=base.safe_total_budget,
        max_input_tokens=op_max_in,
        max_output_tokens=op_max_out,
        min_output_tokens=op_min,
        supports_json_schema=base.supports_json_schema,
        context_window=base.context_window,
        model_max_output_tokens=base.model_max_output_tokens,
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
    capped = min(requested_max_tokens, budget.max_output_tokens, budget.model_max_output_tokens, headroom)
    return max(256, int(capped))


def compute_truncation_recovery_max_tokens(
    model_budget: ModelTokenBudget,
    estimated_input_tokens: int,
    previous_max_tokens: int,
) -> tuple[int, bool]:
    """
    After `finish_reason='length'`, expand max_tokens safely within TPM & model limits
    instead of retrying the exact same output budget that just truncated.

    Returns (new_max_tokens, increased_bool).
    """
    available_headroom = model_budget.safe_total_budget - max(0, estimated_input_tokens) - 100
    hard_cap = min(model_budget.model_max_output_tokens, available_headroom)
    target = max(
        int(previous_max_tokens * 1.75),
        previous_max_tokens + 700,
        model_budget.max_output_tokens,
    )
    expanded = max(256, min(target, hard_cap))
    return int(expanded), (expanded > previous_max_tokens)


def can_fallback_fit_budget(
    fb_budget: ModelTokenBudget,
    estimated_input_tokens: int,
    required_output_tokens: int,
) -> tuple[bool, int, str]:
    """
    Verify BEFORE switching to fallback model (e.g. qwen/qwen3.8-27b with 6000 TPM)
    that both its context window and TPM budget can fit input + meaningful output.

    Returns (can_fit, safe_output_tokens, reason).
    """
    if estimated_input_tokens >= fb_budget.context_window:
        return False, 0, f"input_exceeds_context_window({estimated_input_tokens}>={fb_budget.context_window})"
    available_tpm = fb_budget.safe_total_budget - max(0, estimated_input_tokens)
    min_viable = min(fb_budget.min_output_tokens, max(450, required_output_tokens))
    if available_tpm < min_viable:
        return False, 0, (
            f"insufficient_fallback_tpm_headroom(available={available_tpm}, "
            f"required_min={min_viable}, tpm_limit={fb_budget.tpm_limit})"
        )
    allocated = min(
        max(required_output_tokens, fb_budget.min_output_tokens),
        fb_budget.max_output_tokens,
        fb_budget.model_max_output_tokens,
        available_tpm,
    )
    return True, max(256, int(allocated)), "ok"


@dataclass
class TokenDiagnostics:
    model_name: str
    operation: str = "itinerary"
    stage_name: str = ""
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
    actual_output_tokens: int = 0
    finish_reason: str = ""
    retry_reason: str = ""
    fallback_model: str = ""
    json_validation_result: str = ""
    total_request_tokens: int = 0
    compression_level: str = "normal"
    tpm_limit: int = 0
    safe_total_budget: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
