"""
Centralized application configuration.

All environment-dependent values are read once here via pydantic-settings
so the rest of the codebase never touches `os.environ` directly.
"""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # App
    # ------------------------------------------------------------------
    APP_NAME: str = "SmartTrip AI 2.0"
    ENVIRONMENT: str = Field(
        default="development",
        description="development | staging | production",
    )
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = Field(default=True)

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    ALLOWED_ORIGINS: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _parse_allowed_origins(cls, value):
        """
        Supports either:
        1. JSON array:
           ["https://site1.com","https://site2.com"]

        2. Comma-separated string:
           https://site1.com,https://site2.com
        """
        if isinstance(value, str) and not value.strip().startswith("["):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    # ------------------------------------------------------------------
    # Firebase
    # ------------------------------------------------------------------
    FIREBASE_PROJECT_ID: str = Field(
        ...,
        description="Firebase Project ID",
    )

    FIREBASE_SERVICE_ACCOUNT_JSON: str | None = Field(
        default=None,
        description="Firebase Service Account JSON",
    )

    FIREBASE_STORAGE_BUCKET: str | None = Field(
        default=None,
        description="Optional Firebase Cloud Storage bucket name for diary photo uploads.",
    )

    # ------------------------------------------------------------------
    # Redis
    # ------------------------------------------------------------------
    REDIS_URL: str | None = None

    # ------------------------------------------------------------------
    # LLM Provider selection
    # ------------------------------------------------------------------
    LLM_PROVIDER: str = Field(
        default="groq",
        description="Primary text LLM provider: 'groq' (default)",
    )

    # ------------------------------------------------------------------
    # GroqCloud — PRIMARY TEXT INTELLIGENCE
    #   Itinerary / Planning / Modification -> openai/gpt-oss-120b
    #   Chatbot / Diary / Quick QA          -> openai/gpt-oss-20b
    #   Fallback on transient rate limits   -> qwen/qwen3.8-27b
    # ------------------------------------------------------------------
    GROQ_API_KEY: str | None = Field(
        default=None,
        description="GroqCloud API key for text generation, itinerary planning, and chat.",
    )

    GROQ_ITINERARY_MODEL: str = Field(
        default="openai/gpt-oss-120b",
        description="Primary Groq model for itinerary generation and structured planning.",
    )

    GROQ_CHAT_MODEL: str = Field(
        default="openai/gpt-oss-20b",
        description="Primary Groq model for travel chatbot, diary stories, and quick text QA.",
    )

    GROQ_FALLBACK_MODEL: str = Field(
        default="qwen/qwen3.8-27b",
        description="Fallback Groq reasoning model used on transient failures or 429 rate limits.",
    )

    GROQ_TIMEOUT_SECONDS: float = Field(
        default=45.0,
        description="HTTP request timeout in seconds for GroqCloud requests.",
    )

    GROQ_ITINERARY_TPM_LIMIT: int = Field(
        default=8000,
        description="Per-minute token (TPM) limit for GROQ_ITINERARY_MODEL on active tier.",
    )

    GROQ_CHAT_TPM_LIMIT: int = Field(
        default=8000,
        description="Per-minute token (TPM) limit for GROQ_CHAT_MODEL on active tier.",
    )

    GROQ_FALLBACK_TPM_LIMIT: int = Field(
        default=6000,
        description="Per-minute token (TPM) limit for GROQ_FALLBACK_MODEL on active tier.",
    )

    GROQ_TPM_SAFETY_RATIO: float = Field(
        default=0.85,
        description="Fraction of model TPM_LIMIT targeted per request (e.g. 0.85 of 8000 = 6800).",
    )

    GROQ_ITINERARY_MAX_TOKENS: int = Field(
        default=3200,
        description="Maximum completion tokens reserved for single-shot itinerary JSON.",
    )

    GROQ_STRUCTURE_MAX_TOKENS: int = Field(
        default=1800,
        description="Maximum completion tokens for Stage A trip structure allocation JSON (accounts for reasoning + JSON).",
    )

    GROQ_DAILY_MAX_TOKENS: int = Field(
        default=2400,
        description="Maximum completion tokens per day for Stage B daily itinerary JSON.",
    )

    GROQ_RESTAURANT_MAX_TOKENS: int = Field(
        default=1000,
        description="Maximum completion tokens for restaurant/alternative selection.",
    )

    GROQ_DESCRIPTION_MAX_TOKENS: int = Field(
        default=800,
        description="Maximum completion tokens for activity descriptions / itinerary modifications.",
    )

    GROQ_ASSEMBLY_MAX_TOKENS: int = Field(
        default=1600,
        description="Maximum completion tokens for final itinerary assembly / repair.",
    )

    GROQ_CHAT_MAX_TOKENS: int = Field(
        default=1200,
        description="Maximum completion tokens for conversational chatbot responses.",
    )

    TRIP_GENERATION_TIMEOUT_SECONDS: float = Field(
        default=110.0,
        description="Overall server deadline (seconds) for staged multi-day trip generation.",
    )

    @field_validator("GROQ_ITINERARY_MODEL", "GROQ_CHAT_MODEL", "GROQ_FALLBACK_MODEL")
    @classmethod
    def _validate_non_empty_model(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("Groq model identifier cannot be empty.")
        return cleaned

    # ------------------------------------------------------------------
    # PDF export
    # ------------------------------------------------------------------
    DIARY_PDF_ENABLED: bool = Field(
        default=True,
        description="Enable real PDF export via reportlab",
    )

    # ------------------------------------------------------------------
    # Hugging Face Inference API  — EMBEDDINGS ONLY
    # HuggingFace is used exclusively for sentence-transformer embeddings
    # (MemoryEngine similarity search). Text generation uses GroqCloud above.
    # ------------------------------------------------------------------
    HF_API_TOKEN: str | None = Field(
        default=None,
        description="Hugging Face API token (required for embedding service)",
    )

    HF_EMBEDDING_MODEL: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        description="Hugging Face model for text embeddings via feature_extraction.",
    )

    # ------------------------------------------------------------------
    # Google Gemini — VISION INTELLIGENCE ONLY
    # Handles multimodal image understanding: landmark recognition, AR Explore,
    # image Q&A, and travel diary photo descriptions. Kept separate from text
    # itinerary generation and chatbot (which run on GroqCloud).
    # ------------------------------------------------------------------
    GEMINI_API_KEY: str | None = Field(
        default=None,
        description="Google Gemini API Key for vision / image understanding.",
    )

    GEMINI_API_KEYS: str | None = Field(
        default=None,
        description="Optional comma-separated Google Gemini API Keys for rotation.",
    )

    GEMINI_VISION_MODEL: str = Field(
        default="gemini-2.5-flash",
        description="Supported image-capable Gemini model for vision tasks.",
    )

    GEMINI_MODEL: str = Field(
        default="gemini-2.5-flash",
        description="Legacy alias for GEMINI_VISION_MODEL (kept for backward compatibility).",
    )

    @field_validator("GEMINI_VISION_MODEL")
    @classmethod
    def _validate_gemini_vision_model(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("GEMINI_VISION_MODEL cannot be empty.")
        return cleaned

    def get_gemini_vision_model(self) -> str:
        """Return the configured image-capable Gemini model ID."""
        return (self.GEMINI_VISION_MODEL or self.GEMINI_MODEL or "gemini-2.5-flash").strip()

    def get_gemini_api_keys(self) -> list[str]:
        """
        Return the list of Gemini API keys (prefers GEMINI_API_KEY / GEMINI_API_KEYS).
        Strips whitespace, removes empty values, and deduplicates while preserving order.
        """
        raw_sources: list[str] = []
        if self.GEMINI_API_KEY:
            raw_sources.append(self.GEMINI_API_KEY)
        if self.GEMINI_API_KEYS:
            raw_sources.extend(self.GEMINI_API_KEYS.split(","))

        keys: list[str] = []
        seen: set[str] = set()
        for raw in raw_sources:
            cleaned = raw.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                keys.append(cleaned)
        return keys

    # ------------------------------------------------------------------
    # External integrations
    # ------------------------------------------------------------------

    # OpenTripMap — kept for backward-compat with existing .env files.
    # No longer used in the active runtime place-discovery path.
    OPENTRIPMAP_API_KEY: str | None = Field(
        default=None,
        description="OpenTripMap API key — retained for backward compatibility, superseded by Geoapify",
    )

    # ------------------------------------------------------------------
    # Geoapify Places API  — PRIMARY place discovery / verification
    # Qwen proposes intent; Geoapify verifies real geographic places.
    # Never expose this key to frontend code.
    # ------------------------------------------------------------------
    GEOAPIFY_API_KEY: str | None = Field(
        default=None,
        description=(
            "Geoapify API key — required for place enrichment, attraction search, "
            "restaurant discovery, and geocoding. If unset the enrichment service "
            "returns controlled empty results; the app continues to run."
        ),
    )

    GEOAPIFY_BASE_URL: str = Field(
        default="https://api.geoapify.com",
        description="Geoapify API base URL",
    )

    GEOAPIFY_TIMEOUT_SECONDS: int = Field(
        default=10,
        description="HTTP timeout in seconds for Geoapify API requests",
    )

    # ------------------------------------------------------------------
    # Google Places API (New)  — PRIMARY place discovery / enrichment
    # Uses places.googleapis.com/v1/places:searchNearby and :searchText.
    # Requires "Places API (New)" enabled in Google Cloud Console.
    # Geoapify is used as fallback when Google is unavailable or returns
    # insufficient results.
    # NEVER expose this key to frontend code or logs.
    # ------------------------------------------------------------------
    GOOGLE_PLACES_API_KEY: str | None = Field(
        default=None,
        description=(
            "Google Places API (New) key. Required for primary place discovery. "
            "If unset, the system falls back to Geoapify automatically."
        ),
    )

    GOOGLE_PLACES_BASE_URL: str = Field(
        default="https://places.googleapis.com/v1",
        description="Google Places API (New) base URL",
    )

    GOOGLE_PLACES_TIMEOUT_SECONDS: int = Field(
        default=10,
        description="HTTP timeout in seconds for Google Places API requests",
    )

    GOOGLE_ROUTES_API_KEY: str | None = Field(
        default=None,
        description=(
            "Dedicated server-side Google Routes API key (directions/v2:computeRoutes). "
            "Kept separate from frontend Maps JS key and server Places key."
        ),
    )

    GOOGLE_ROUTES_TIMEOUT_SECONDS: float = Field(
        default=8.0,
        description="HTTP timeout in seconds for Google Routes API requests.",
    )

    # ------------------------------------------------------------------
    # Place provider selection
    # ------------------------------------------------------------------
    PLACE_PROVIDER: str = Field(
        default="google",
        description=(
            "Primary place provider: 'google' (default) | 'geoapify'. "
            "Set to 'geoapify' to skip Google and use only Geoapify."
        ),
    )

    ENABLE_GEOAPIFY_FALLBACK: bool = Field(
        default=True,
        description=(
            "When True, Geoapify is used as fallback if Google Places fails "
            "or returns 0 results. Set False to disable Geoapify entirely."
        ),
    )


@lru_cache
def get_settings() -> Settings:
    """
    Returns a cached Settings instance.
    """
    return Settings()
