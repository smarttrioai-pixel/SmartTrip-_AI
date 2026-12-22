from fastapi import APIRouter

from app.api.routes import (
    analytics,
    auth,
    chat,
    diary,
    explore,
    memory,
    navigation,
    personalization,
    places,
    profile,
    trips,
)
from app.core.config import get_settings

_settings = get_settings()

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(profile.router)
api_router.include_router(trips.router)
api_router.include_router(chat.router)
api_router.include_router(memory.router)
api_router.include_router(navigation.router)
api_router.include_router(places.router)
api_router.include_router(explore.router)
api_router.include_router(diary.router)
api_router.include_router(analytics.router)
api_router.include_router(personalization.router)

# Debug endpoints — only available in non-production environments
if _settings.ENVIRONMENT != "production":
    from app.api.routes import debug
    api_router.include_router(debug.router)
