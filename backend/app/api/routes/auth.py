"""
Authentication pre-validation and registration hardening endpoints.

Firebase Authentication remains the sole source of truth for credential storage,
passwords, and email verification tokens; this router enforces backend field
validation, rate limiting, and duplicate-account checks without logging secrets.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request, status

from app.schemas.profile import ValidateRegistrationRequest, ValidateRegistrationResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

_RATE_LIMIT_MAX_ATTEMPTS = 20
_RATE_LIMIT_WINDOW_SECONDS = 60.0
_rate_limit_lock = threading.Lock()
_rate_limit_buckets: dict[str, deque[float]] = defaultdict(deque)


def reset_registration_rate_limiter() -> None:
    """Clear in-memory sliding-window buckets (primarily for deterministic tests)."""
    _rate_limit_buckets.clear()


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first_hop = forwarded.split(",", 1)[0].strip()
        if first_hop:
            return first_hop
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def _enforce_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    cutoff = now - _RATE_LIMIT_WINDOW_SECONDS
    with _rate_limit_lock:
        bucket = _rate_limit_buckets[client_ip]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= _RATE_LIMIT_MAX_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many registration attempts. Please wait a minute and try again.",
            )
        bucket.append(now)


async def _check_email_available_in_firebase(normalized_email: str) -> None:
    """Reject duplicate email registrations when Firebase Admin is configured."""
    try:
        import firebase_admin
        from firebase_admin import auth as fb_auth
    except ImportError:
        return

    if not firebase_admin._apps:
        return

    try:
        await asyncio.to_thread(fb_auth.get_user_by_email, normalized_email)
    except fb_auth.UserNotFoundError:
        return
    except HTTPException:
        raise
    except Exception:
        # Never block registration or expose internal credential config errors;
        # Firebase client SDK will still enforce uniqueness on createUser.
        logger.debug("Skipping Firebase Admin duplicate pre-check; lookup unavailable.")
        return

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="An account with this email already exists. Please log in instead.",
    )


@router.post("/validate-registration", response_model=ValidateRegistrationResponse)
async def validate_registration(
    payload: ValidateRegistrationRequest,
    request: Request,
) -> ValidateRegistrationResponse:
    """
    Validate registration inputs server-side (full name, email, password policy)
    and check duplicate accounts before Firebase creates the user.
    Never logs passwords or raw personal identifiers.
    """
    client_ip = _extract_client_ip(request)
    await _enforce_rate_limit(client_ip)
    await _check_email_available_in_firebase(payload.email)

    domain = payload.email.split("@", 1)[1] if "@" in payload.email else "unknown"
    logger.info("registration_precheck_passed domain=%s", domain)

    return ValidateRegistrationResponse(
        valid=True,
        normalized_full_name=payload.full_name,
        normalized_email=payload.email,
    )
