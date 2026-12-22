"""
Shared input validators and normalizers for user identity, registration,
and profile management.

Keeps validation strict and uniform across auth pre-checks, profile sync,
and profile updates without relying solely on frontend checks.
"""
from __future__ import annotations

import re
import unicodedata

FULL_NAME_MIN_LEN = 2
FULL_NAME_MAX_LEN = 60
PASSWORD_MIN_LEN = 8
PASSWORD_MAX_LEN = 128

_ALLOWED_NAME_PUNCTUATION = frozenset({" ", "-", "'", "\u2019"})
_EMAIL_LOCAL_RE = re.compile(r"^[a-z0-9._+-]{1,64}$")
_EMAIL_LABEL_RE = re.compile(r"^[a-z0-9-]{1,63}$")
_EMAIL_TLD_RE = re.compile(r"^[a-z]{2,24}$")
_ASCII_LETTER_RE = re.compile(r"[a-z]")


def _is_unicode_letter(ch: str) -> bool:
    return unicodedata.category(ch).startswith("L")


def normalize_and_validate_full_name(value: str) -> str:
    """Trim, collapse repeated spaces, and validate a human display name."""
    if not isinstance(value, str):
        raise ValueError("Full name is required.")

    if any(ch in ("\r", "\n", "\t") for ch in value):
        raise ValueError("Full name cannot contain line breaks or tabs.")

    collapsed = " ".join(value.strip().split())
    if not collapsed:
        raise ValueError("Full name is required.")

    if len(collapsed) < FULL_NAME_MIN_LEN:
        raise ValueError(f"Full name must be at least {FULL_NAME_MIN_LEN} characters.")
    if len(collapsed) > FULL_NAME_MAX_LEN:
        raise ValueError(f"Full name must be {FULL_NAME_MAX_LEN} characters or fewer.")

    has_letter = False
    for ch in collapsed:
        if _is_unicode_letter(ch):
            has_letter = True
        elif ch in _ALLOWED_NAME_PUNCTUATION:
            continue
        else:
            raise ValueError(
                "Full name may only contain letters, spaces, hyphens, and apostrophes."
            )

    if not has_letter:
        raise ValueError("Full name must contain alphabetic characters.")

    if collapsed[0] in ("-", "'", "\u2019") or collapsed[-1] in ("-", "'", "\u2019"):
        raise ValueError("Full name must start and end with a letter.")

    return collapsed


def sanitize_fallback_full_name(raw_name: str | None, email: str = "") -> str:
    """Derive a safe default display name from Firebase claims without failing login."""
    candidates: list[str] = []
    if raw_name:
        candidates.append(raw_name)
    if email and "@" in email:
        candidates.append(email.split("@", 1)[0])

    for candidate in candidates:
        try:
            return normalize_and_validate_full_name(candidate)
        except ValueError:
            continue
    return "Traveler"


def normalize_and_validate_email(value: str) -> str:
    """Reject whitespace/malformed structures and normalize email to lowercase."""
    if not isinstance(value, str) or not value:
        raise ValueError("Email address is required.")

    if any(ch.isspace() for ch in value):
        raise ValueError("Email address cannot contain spaces.")

    normalized = value.lower()
    if len(normalized) > 254 or normalized.count("@") != 1:
        raise ValueError("Enter a valid email address.")

    local, domain = normalized.split("@", 1)
    if (
        not _EMAIL_LOCAL_RE.match(local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or not _ASCII_LETTER_RE.search(local)
    ):
        raise ValueError("Enter a valid email address.")

    if ".." in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Enter a valid email address.")

    labels = domain.split(".")
    if len(labels) < 2:
        raise ValueError("Enter a valid email address.")

    for label in labels:
        if not _EMAIL_LABEL_RE.match(label) or label.startswith("-") or label.endswith("-"):
            raise ValueError("Enter a valid email address.")

    tld = labels[-1]
    registrable_label = labels[-2]
    if not _EMAIL_TLD_RE.match(tld) or not _ASCII_LETTER_RE.search(registrable_label):
        raise ValueError("Enter a valid email address.")

    return normalized


def validate_password_policy(value: str) -> str:
    """Enforce strong password rules without mutating or logging the secret."""
    if not isinstance(value, str) or not value:
        raise ValueError("Password is required.")
    if len(value) < PASSWORD_MIN_LEN:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LEN} characters.")
    if len(value) > PASSWORD_MAX_LEN:
        raise ValueError(f"Password must be {PASSWORD_MAX_LEN} characters or fewer.")
    if not re.search(r"[A-Z]", value):
        raise ValueError("Password must include at least one uppercase letter.")
    if not re.search(r"[a-z]", value):
        raise ValueError("Password must include at least one lowercase letter.")
    if not re.search(r"[0-9]", value):
        raise ValueError("Password must include at least one number.")
    if not re.search(r"[^A-Za-z0-9\s]", value):
        raise ValueError("Password must include at least one special character.")
    return value
