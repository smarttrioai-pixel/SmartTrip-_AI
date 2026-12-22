"""
Tests for registration validation, profile schema hardening, duplicate-email
protection, mass-assignment rejection, rate limiting, and verification sync.
"""
from __future__ import annotations

import logging
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

import app.api.deps as deps
from app.api.routes import auth as auth_routes
from app.api.routes import profile as profile_routes
from app.core.validators import (
    normalize_and_validate_email,
    normalize_and_validate_full_name,
    sanitize_fallback_full_name,
    validate_password_policy,
)
from app.models.user import User


def _build_test_app(fake_repo=None, fake_user=None) -> FastAPI:
    app = FastAPI()
    app.include_router(auth_routes.router, prefix="/api/v1")
    app.include_router(profile_routes.router, prefix="/api/v1")

    if fake_user is not None:
        async def _override_user():
            return fake_user

        app.dependency_overrides[deps.get_current_user] = _override_user

    if fake_repo is not None:
        async def _override_repo():
            return fake_repo

        app.dependency_overrides[deps.get_user_repository] = _override_repo

    return app


@pytest.fixture(autouse=True)
def _reset_rate_limit():
    auth_routes.reset_registration_rate_limiter()
    yield
    auth_routes.reset_registration_rate_limiter()


class _FakeRepo:
    def __init__(self) -> None:
        self.users: dict[str, User] = {}
        self.updated_verified_calls: list[tuple[str, bool]] = []

    async def get_by_id(self, user_id: str) -> User | None:
        return self.users.get(user_id)

    async def create(
        self,
        *,
        uid: str,
        email: str,
        full_name: str,
        is_email_verified: bool = False,
    ) -> User:
        user = User(
            id=uid,
            email=email.strip().lower(),
            full_name=full_name.strip(),
            is_email_verified=is_email_verified,
            profile_completed=True,
        )
        self.users[uid] = user
        return user

    async def update_profile(
        self,
        user_id: str,
        *,
        full_name: str,
        is_email_verified: bool | None = None,
    ) -> User:
        user = self.users[user_id]
        user.full_name = full_name.strip()
        user.profile_completed = bool(user.full_name)
        if is_email_verified is not None:
            user.is_email_verified = is_email_verified
        return user

    async def update_email_verified(self, user_id: str, *, is_email_verified: bool) -> User:
        user = self.users[user_id]
        user.is_email_verified = is_email_verified
        self.updated_verified_calls.append((user_id, is_email_verified))
        return user


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Navaneeth Chowdary", "Navaneeth Chowdary"),
        ("John Smith", "John Smith"),
        ("Mary-Jane", "Mary-Jane"),
        ("O'Connor", "O'Connor"),
        ("  José   María  ", "José María"),
    ],
)
def test_full_name_valid_cases(raw: str, expected: str):
    assert normalize_and_validate_full_name(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "A",
        "123",
        "99999",
        "@#$%",
        "John123",
        "John 😊",
        "-John",
        "John-",
        "A" * 61,
        "John\nSmith",
    ],
)
def test_full_name_invalid_cases(raw: str):
    with pytest.raises(ValueError):
        normalize_and_validate_full_name(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("user@gmail.com", "user@gmail.com"),
        ("navaneeth@example.com", "navaneeth@example.com"),
        ("User.Name+trip@Gmail.COM", "user.name+trip@gmail.com"),
        ("a.b@sub.company.co.in", "a.b@sub.company.co.in"),
    ],
)
def test_email_valid_cases(raw: str, expected: str):
    assert normalize_and_validate_email(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "123",
        "123@123mail.com",
        "999@456.com",
        "user@",
        "@gmail.com",
        "user@gmail",
        "user name@gmail.com",
        " user@gmail.com",
        "user..name@gmail.com",
        ".user@gmail.com",
        "user@-gmail.com",
    ],
)
def test_email_invalid_cases(raw: str):
    with pytest.raises(ValueError):
        normalize_and_validate_email(raw)


def test_password_policy_accepts_strong_and_rejects_weak():
    assert validate_password_policy("SmartTrip@2026") == "SmartTrip@2026"

    for bad in [
        "",
        "Ab1!abc",         # < 8 chars
        "smarttrip@2026",  # missing uppercase
        "SMARTTRIP@2026",  # missing lowercase
        "SmartTrip@pass",  # missing number
        "SmartTrip2026",   # missing special char
        "A" + "a" * 126 + "1!",  # > 128 chars
    ]:
        with pytest.raises(ValueError):
            validate_password_policy(bad)


def test_validate_registration_endpoint_accepts_valid_and_never_logs_password(caplog):
    client = TestClient(_build_test_app())
    secret_pw = "SmartTrip@2026!"
    with caplog.at_level(logging.INFO):
        res = client.post(
            "/api/v1/auth/validate-registration",
            json={
                "full_name": "  Navaneeth Chowdary ",
                "email": "Navaneeth@Example.COM",
                "password": secret_pw,
                "confirm_password": secret_pw,
            },
        )
    assert res.status_code == 200
    assert res.json() == {
        "valid": True,
        "normalized_full_name": "Navaneeth Chowdary",
        "normalized_email": "navaneeth@example.com",
    }
    assert secret_pw not in caplog.text


def test_validate_registration_rejects_invalid_inputs_and_mass_assignment():
    client = TestClient(_build_test_app())

    bad_name = client.post(
        "/api/v1/auth/validate-registration",
        json={
            "full_name": "123",
            "email": "user@gmail.com",
            "password": "SmartTrip@2026",
            "confirm_password": "SmartTrip@2026",
        },
    )
    assert bad_name.status_code == 422

    bad_email = client.post(
        "/api/v1/auth/validate-registration",
        json={
            "full_name": "John Smith",
            "email": "123@123mail.com",
            "password": "SmartTrip@2026",
            "confirm_password": "SmartTrip@2026",
        },
    )
    assert bad_email.status_code == 422

    mismatch = client.post(
        "/api/v1/auth/validate-registration",
        json={
            "full_name": "John Smith",
            "email": "user@gmail.com",
            "password": "SmartTrip@2026",
            "confirm_password": "OtherPassword@2026",
        },
    )
    assert mismatch.status_code == 422

    mass_assign = client.post(
        "/api/v1/auth/validate-registration",
        json={
            "full_name": "John Smith",
            "email": "user@gmail.com",
            "password": "SmartTrip@2026",
            "confirm_password": "SmartTrip@2026",
            "is_email_verified": True,
            "role": "admin",
        },
    )
    assert mass_assign.status_code == 422


def test_validate_registration_detects_duplicate_email(monkeypatch):
    class _UserNotFoundError(Exception):
        pass

    fake_fb_auth = types.SimpleNamespace(
        UserNotFoundError=_UserNotFoundError,
        get_user_by_email=lambda email: {"uid": "existing-uid", "email": email},
    )
    fake_fb_admin = types.SimpleNamespace(_apps={"[DEFAULT]": object()}, auth=fake_fb_auth)
    monkeypatch.setitem(sys.modules, "firebase_admin", fake_fb_admin)
    monkeypatch.setitem(sys.modules, "firebase_admin.auth", fake_fb_auth)

    client = TestClient(_build_test_app())
    res = client.post(
        "/api/v1/auth/validate-registration",
        json={
            "full_name": "John Smith",
            "email": "user@gmail.com",
            "password": "SmartTrip@2026",
            "confirm_password": "SmartTrip@2026",
        },
    )
    assert res.status_code == 409
    assert "already exists" in res.json()["detail"].lower()


def test_validate_registration_rate_limit():
    client = TestClient(_build_test_app())
    payload = {
        "full_name": "John Smith",
        "email": "user@gmail.com",
        "password": "SmartTrip@2026",
        "confirm_password": "SmartTrip@2026",
    }
    for _ in range(20):
        res = client.post("/api/v1/auth/validate-registration", json=payload)
        assert res.status_code == 200

    limited = client.post("/api/v1/auth/validate-registration", json=payload)
    assert limited.status_code == 429


def test_profile_sync_and_update_enforce_full_name_and_forbid_extra_fields():
    repo = _FakeRepo()
    user = User(
        id="uid-1",
        email="navaneeth@example.com",
        full_name="Navaneeth",
        is_email_verified=False,
    )
    repo.users["uid-1"] = user
    client = TestClient(_build_test_app(fake_repo=repo, fake_user=user))

    assert client.post("/api/v1/profile/sync", json={"full_name": "123"}).status_code == 422
    assert client.put("/api/v1/profile", json={"full_name": "@#$%"}).status_code == 422
    assert (
        client.post(
            "/api/v1/profile/sync",
            json={"full_name": "Navaneeth Chowdary", "is_email_verified": True},
        ).status_code
        == 422
    )

    ok_res = client.post("/api/v1/profile/sync", json={"full_name": "  Mary-Jane  "})
    assert ok_res.status_code == 200
    assert ok_res.json()["full_name"] == "Mary-Jane"
    assert ok_res.json()["profile_completed"] is True


def test_user_from_snapshot_legacy_document_compatibility():
    legacy = User.from_snapshot(
        "uid-legacy",
        {
            "email": "old@example.com",
            "full_name": "Old User",
            "is_email_verified": True,
        },
    )
    assert legacy.profile_completed is True
    assert legacy.full_name == "Old User"
    assert sanitize_fallback_full_name(None, "123@gmail.com") == "Traveler"


@pytest.mark.asyncio
async def test_get_current_user_syncs_email_verified_claim(monkeypatch):
    async def _fake_verify(_token: str):
        return {
            "uid": "uid-verified",
            "email": "Navaneeth@Example.COM",
            "name": "Navaneeth Chowdary",
            "email_verified": True,
        }

    monkeypatch.setattr(deps, "verify_firebase_token", _fake_verify)
    repo = _FakeRepo()
    repo.users["uid-verified"] = User(
        id="uid-verified",
        email="navaneeth@example.com",
        full_name="Navaneeth Chowdary",
        is_email_verified=False,
    )
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="token")
    resolved = await deps.get_current_user(credentials=creds, user_repository=repo)  # type: ignore[arg-type]

    assert resolved.is_email_verified is True
    assert repo.updated_verified_calls == [("uid-verified", True)]
