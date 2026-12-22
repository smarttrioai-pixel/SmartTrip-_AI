import logging
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.cloud.firestore import AsyncClient

logger = logging.getLogger(__name__)

from app.core.firebase import InvalidFirebaseTokenError, get_firestore_client, verify_firebase_token
from app.core.config import get_settings
from app.cognitive.adaptive_learning_engine import AdaptiveLearningEngine
from app.cognitive.context_engine import ContextEngine
from app.cognitive.explainability_engine import ExplainabilityEngine
from app.cognitive.memory_engine import MemoryEngine
from app.cognitive.planning_engine import PlanningEngine
from app.cognitive.recommendation_engine import RecommendationEngine
from app.cognitive.risk_assessment_engine import RiskAssessmentEngine
from app.cognitive.user_profile_engine import UserProfileEngine
from app.integrations.navigation_service import NavigationService, get_navigation_service
from app.models.user import User
from app.repositories.chat_repository import ChatRepository
from app.repositories.memory_repository import MemoryRepository
from app.repositories.trip_repository import TripRepository
from app.repositories.user_repository import UserRepository
from app.services.chat_service import ChatService
from app.services.context_builder import ContextBuilder
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LLMService
from app.services.providers.base import BaseLLMProvider
from app.services.providers.groq_provider import GroqProvider
from app.services.place_enrichment_service import PlaceEnrichmentService, get_place_enrichment_service
from app.integrations.geoapify_provider import GeoapifyProvider, get_geoapify_provider
from app.integrations.google_places_provider import GooglePlacesProvider, get_google_places_provider
from app.cognitive.tourist_ranker import TouristRanker, get_tourist_ranker
from app.cognitive.place_consistency import PlaceConsistencyValidator, get_place_consistency_validator
from app.cognitive.live_context_engine import LiveContextEngine, get_live_context_engine
from app.services.trip_service import TripPlannerService
from app.repositories.scpm_repository import SCPMRepository
from app.cognitive.scpm.model_metadata import ModelMetadata

# `auto_error=False` so a missing header falls through to our own 401 with a
# consistent shape, instead of FastAPI's default HTTPBearer error body.
bearer_scheme = HTTPBearer(auto_error=False)

_settings = get_settings()


_itinerary_provider_instance: BaseLLMProvider | None = None
_chat_provider_instance: BaseLLMProvider | None = None
_fallback_provider_instance: BaseLLMProvider | None = None


def _require_groq_key() -> str:
    key = (_settings.GROQ_API_KEY or "").strip()
    if not key:
        raise RuntimeError(
            "GROQ_API_KEY is not set. Set GROQ_API_KEY in your environment or .env file."
        )
    return key


def get_llm_provider() -> BaseLLMProvider:
    """Factory: returns shared GroqProvider configured for itinerary generation (GPT-OSS 120B)."""
    global _itinerary_provider_instance
    if _itinerary_provider_instance is None:
        _itinerary_provider_instance = GroqProvider(
            api_key=_require_groq_key(),
            model=_settings.GROQ_ITINERARY_MODEL,
            timeout=_settings.GROQ_TIMEOUT_SECONDS,
        )
    return _itinerary_provider_instance


def get_chat_llm_provider() -> BaseLLMProvider:
    """Factory: returns shared GroqProvider configured for travel chatbot & diary (GPT-OSS 20B)."""
    global _chat_provider_instance
    if _chat_provider_instance is None:
        _chat_provider_instance = GroqProvider(
            api_key=_require_groq_key(),
            model=_settings.GROQ_CHAT_MODEL,
            timeout=_settings.GROQ_TIMEOUT_SECONDS,
        )
    return _chat_provider_instance


def get_fallback_llm_provider() -> BaseLLMProvider | None:
    """Factory: returns shared GroqProvider configured as reasoning fallback (Qwen 3.8 27B)."""
    global _fallback_provider_instance
    fallback_model = (_settings.GROQ_FALLBACK_MODEL or "").strip()
    if not fallback_model:
        return None
    if _fallback_provider_instance is None:
        _fallback_provider_instance = GroqProvider(
            api_key=_require_groq_key(),
            model=fallback_model,
            timeout=_settings.GROQ_TIMEOUT_SECONDS,
        )
    return _fallback_provider_instance


def get_llm_service(
    provider: Annotated[BaseLLMProvider, Depends(get_llm_provider)],
) -> LLMService:
    """Construct LLMService with primary (120B), chat (20B), and fallback (Qwen 27B) Groq providers."""
    return LLMService(
        provider,
        chat_provider=get_chat_llm_provider(),
        fallback_provider=get_fallback_llm_provider(),
    )


def get_embedding_service() -> EmbeddingService:
    """
    Construct EmbeddingService backed by HuggingFace feature_extraction.

    Uses a dedicated sentence-transformers model (HF_EMBEDDING_MODEL) that
    is separate from text generation. Embeddings are always served by
    HuggingFace regardless of the text-generation provider (Groq).
    """
    from huggingface_hub import AsyncInferenceClient

    if not _settings.HF_API_TOKEN:
        raise RuntimeError(
            "HF_API_TOKEN is required for the EmbeddingService. "
            "Set HF_API_TOKEN in your environment or .env file."
        )
    client = AsyncInferenceClient(token=_settings.HF_API_TOKEN)
    return EmbeddingService(client=client, model=_settings.HF_EMBEDDING_MODEL)


def get_context_builder() -> ContextBuilder:
    """Construct a stateless ContextBuilder."""
    return ContextBuilder()


def get_db() -> AsyncClient:
    return get_firestore_client()


def get_user_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> UserRepository:
    return UserRepository(db)


def get_trip_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> TripRepository:
    return TripRepository(db)


def get_chat_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> ChatRepository:
    return ChatRepository(db)


def get_memory_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> MemoryRepository:
    return MemoryRepository(db)


def get_scpm_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> SCPMRepository:
    return SCPMRepository(db)


def get_memory_engine(
    memory_repo: Annotated[MemoryRepository, Depends(get_memory_repository)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repository)],
    scpm_repo: Annotated[SCPMRepository, Depends(get_scpm_repository)],
    trip_repo: Annotated[TripRepository, Depends(get_trip_repository)],
) -> MemoryEngine:
    return MemoryEngine(
        memory_repo,
        chat_repo,
        scpm_repository=scpm_repo,
        trip_repository=trip_repo,
    )


def get_user_profile_engine(
    user_repo: Annotated[UserRepository, Depends(get_user_repository)],
) -> UserProfileEngine:
    return UserProfileEngine(user_repo)


def get_context_engine() -> ContextEngine:
    return ContextEngine()


def get_live_context_engine_dep() -> LiveContextEngine:
    """Construct LiveContextEngine (uses WeatherService singleton internally)."""
    return get_live_context_engine()


def get_recommendation_engine(
    context_engine: Annotated[ContextEngine, Depends(get_context_engine)],
) -> RecommendationEngine:
    return RecommendationEngine(context_engine)


def get_explainability_engine() -> ExplainabilityEngine:
    return ExplainabilityEngine()


def get_risk_assessment_engine() -> RiskAssessmentEngine:
    return RiskAssessmentEngine()


def get_adaptive_learning_engine(
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
) -> AdaptiveLearningEngine:
    return AdaptiveLearningEngine(memory_engine)


def get_google_places_provider_dep() -> GooglePlacesProvider:
    """Return GooglePlacesProvider singleton."""
    return get_google_places_provider()


def get_tourist_ranker_dep() -> TouristRanker:
    """Return TouristRanker singleton."""
    return get_tourist_ranker()


def get_place_consistency_validator_dep() -> PlaceConsistencyValidator:
    """Return PlaceConsistencyValidator singleton."""
    return get_place_consistency_validator()


def get_place_enrichment_engine(
    navigation_service: Annotated[NavigationService, Depends(get_navigation_service)],
    geoapify_provider: Annotated[GeoapifyProvider, Depends(get_geoapify_provider)],
    google_places_provider: Annotated[GooglePlacesProvider, Depends(get_google_places_provider_dep)],
    tourist_ranker: Annotated[TouristRanker, Depends(get_tourist_ranker_dep)],
    place_consistency_validator: Annotated[PlaceConsistencyValidator, Depends(get_place_consistency_validator_dep)],
) -> PlaceEnrichmentService:
    return get_place_enrichment_service(
        navigation_service,
        geoapify_provider,
        google_places_provider=google_places_provider,
        tourist_ranker=tourist_ranker,
        place_consistency_validator=place_consistency_validator,
    )


def get_planning_engine(
    user_profile_engine: Annotated[UserProfileEngine, Depends(get_user_profile_engine)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
    recommendation_engine: Annotated[RecommendationEngine, Depends(get_recommendation_engine)],
    explainability_engine: Annotated[ExplainabilityEngine, Depends(get_explainability_engine)],
    risk_engine: Annotated[RiskAssessmentEngine, Depends(get_risk_assessment_engine)],
    context_engine: Annotated[ContextEngine, Depends(get_context_engine)],
    navigation_service: Annotated[NavigationService, Depends(get_navigation_service)],
    place_enrichment_service: Annotated[PlaceEnrichmentService, Depends(get_place_enrichment_engine)],
    llm_service: Annotated[LLMService, Depends(get_llm_service)],
    context_builder: Annotated[ContextBuilder, Depends(get_context_builder)],
    live_context_engine: Annotated[LiveContextEngine, Depends(get_live_context_engine_dep)],
    scpm_repo: Annotated[SCPMRepository, Depends(get_scpm_repository)],
) -> PlanningEngine:
    return PlanningEngine(
        user_profile_engine,
        memory_engine,
        recommendation_engine,
        explainability_engine,
        risk_engine,
        context_engine,
        navigation_service,
        place_enrichment_service=place_enrichment_service,
        llm_service=llm_service,
        context_builder=context_builder,
        live_context_engine=live_context_engine,
        scpm_repository=scpm_repo,
    )


def get_trip_planner_service(
    repo: Annotated[TripRepository, Depends(get_trip_repository)],
    planning_engine: Annotated[PlanningEngine, Depends(get_planning_engine)],
    adaptive_learning_engine: Annotated[AdaptiveLearningEngine, Depends(get_adaptive_learning_engine)],
) -> TripPlannerService:
    return TripPlannerService(repo, planning_engine, adaptive_learning_engine)


def get_chat_service(
    repo: Annotated[ChatRepository, Depends(get_chat_repository)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
    llm_service: Annotated[LLMService, Depends(get_llm_service)],
    context_builder: Annotated[ContextBuilder, Depends(get_context_builder)],
    trip_repo: Annotated[TripRepository, Depends(get_trip_repository)],
    user_profile_engine: Annotated[UserProfileEngine, Depends(get_user_profile_engine)],
) -> ChatService:
    return ChatService(
        repo,
        memory_engine,
        llm_service=llm_service,
        context_builder=context_builder,
        trip_repository=trip_repo,
        user_profile_engine=user_profile_engine,
    )



def get_alternatives_service(
    place_enrichment_service: Annotated[PlaceEnrichmentService, Depends(get_place_enrichment_engine)],
    recommendation_engine: Annotated[RecommendationEngine, Depends(get_recommendation_engine)],
    memory_engine: Annotated[MemoryEngine, Depends(get_memory_engine)],
    llm_service: Annotated[LLMService, Depends(get_llm_service)],
    scpm_repo: Annotated[SCPMRepository, Depends(get_scpm_repository)],
) -> 'AlternativeRecommendationService':
    from app.services.alternatives_service import AlternativeRecommendationService
    return AlternativeRecommendationService(
        place_enrichment_service,
        recommendation_engine,
        memory_engine,
        llm_service,
        scpm_repository=scpm_repo,
    )



def get_itinerary_modifier(
    trip_repo: Annotated[TripRepository, Depends(get_trip_repository)],
    llm_service: Annotated[LLMService, Depends(get_llm_service)],
) -> 'ItineraryModifier':
    from app.services.itinerary_modifier import ItineraryModifier
    return ItineraryModifier(trip_repo, llm_service)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    user_repository: Annotated[UserRepository, Depends(get_user_repository)],
) -> User:

    """
    Verifies the Firebase ID token on every protected request and resolves
    the Firestore profile document for that uid.

    If no profile doc exists yet (e.g. the client skipped the explicit
    `POST /profile/sync` call right after signup, or this is a Google-login
    user's very first authenticated request), it's lazily created here from
    the token's claims so no request ever 404s on a "missing profile".
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        logger.info("auth_missing_bearer_credentials")
        raise credentials_exception

    try:
        claims = await verify_firebase_token(credentials.credentials)
    except InvalidFirebaseTokenError as exc:
        logger.warning("auth_invalid_firebase_token")
        raise credentials_exception from exc

    from app.core.validators import normalize_and_validate_email, sanitize_fallback_full_name

    uid = claims["uid"]
    raw_email = claims.get("email", "")
    try:
        normalized_email = normalize_and_validate_email(raw_email) if raw_email else ""
    except ValueError:
        normalized_email = raw_email.strip().lower() if isinstance(raw_email, str) else ""
    email_verified = bool(claims.get("email_verified", False))

    user = await user_repository.get_by_id(uid)
    if user is None:
        user = await user_repository.create(
            uid=uid,
            email=normalized_email,
            full_name=sanitize_fallback_full_name(claims.get("name"), normalized_email),
            is_email_verified=email_verified,
        )
    elif user.is_email_verified != email_verified and hasattr(user_repository, "update_email_verified"):
        user = await user_repository.update_email_verified(uid, is_email_verified=email_verified)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]

from app.repositories.diary_repository import DiaryRepository
from app.repositories.route_repository import RouteRepository
from app.services.diary_service import DiaryService
from app.integrations.gemini_vision_service import GeminiVisionService, get_gemini_vision_service

def get_diary_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> DiaryRepository:
    return DiaryRepository(db)

def get_route_repository(db: Annotated[AsyncClient, Depends(get_db)]) -> RouteRepository:
    return RouteRepository(db)

def get_diary_service(
    diary_repo: Annotated[DiaryRepository, Depends(get_diary_repository)],
    trip_repo: Annotated[TripRepository, Depends(get_trip_repository)],
    llm_service: Annotated[LLMService, Depends(get_llm_service)],
    vision_service: Annotated[GeminiVisionService, Depends(get_gemini_vision_service)],
) -> DiaryService:
    return DiaryService(diary_repo, trip_repo, llm_service, vision_service)

