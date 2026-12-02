# LLM Provider package for SmartTrip AI.
# Primary text generation (itinerary, chat, diary, Q&A) uses GroqProvider.
# Google Gemini is dedicated strictly to Vision intelligence (app/integrations/gemini_vision_service.py).
from app.services.providers.base import BaseLLMProvider
from app.services.providers.groq_provider import GroqProvider

__all__ = ["BaseLLMProvider", "GroqProvider"]
