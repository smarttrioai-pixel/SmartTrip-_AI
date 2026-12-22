from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.validators import (
    FULL_NAME_MAX_LEN,
    FULL_NAME_MIN_LEN,
    normalize_and_validate_email,
    normalize_and_validate_full_name,
    validate_password_policy,
)


class UserPreferencesSchema(BaseModel):
    budget: float | None = None
    currency: str = "USD"
    language: str = "en"
    travel_style: str = "balanced"
    food_preference: str = "no_preference"
    accommodation: str = "hotel"
    transport: str = "any"
    accessibility_needs: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)


class SyncProfileRequest(BaseModel):
    """Sent once right after client-side Firebase signup/login to make sure
    the Firestore profile reflects the display name the user just chose."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=FULL_NAME_MIN_LEN, max_length=FULL_NAME_MAX_LEN)

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_and_validate_full_name(value)


class UpdateProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=FULL_NAME_MIN_LEN, max_length=FULL_NAME_MAX_LEN)

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_and_validate_full_name(value)


class ValidateRegistrationRequest(BaseModel):
    """Server-side validation payload executed before client-side Firebase signup."""

    model_config = ConfigDict(extra="forbid")

    full_name: str
    email: str
    password: str
    confirm_password: str | None = None

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str) -> str:
        return normalize_and_validate_full_name(value)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_and_validate_email(value)

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        return validate_password_policy(value)

    @model_validator(mode="after")
    def _validate_password_match(self) -> "ValidateRegistrationRequest":
        if self.confirm_password is not None and self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class ValidateRegistrationResponse(BaseModel):
    valid: bool = True
    normalized_full_name: str
    normalized_email: str


class ProfileResponse(BaseModel):
    id: str
    email: str
    full_name: str
    is_email_verified: bool
    profile_completed: bool = True
    preferences: UserPreferencesSchema
