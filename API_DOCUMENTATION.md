# SmartTrip AI: API Documentation

> **FastAPI Base Path**: `/api/v1`
> **Authentication**: Firebase ID Token (`Authorization: Bearer <token>`)

---

## Model Routing Overview

- **Itinerary Planning, Modification & Alternatives**: GroqCloud `openai/gpt-oss-120b` (fallback `qwen/qwen3.8-27b`)
- **Chatbot, Text Q&A & Travel Diary Stories**: GroqCloud `openai/gpt-oss-20b` (fallback `qwen/qwen3.8-27b`)
- **Vision (Landmark Recognition, Image Q&A, Diary Photo Analysis)**: Google Gemini `gemini-2.5-flash`

---

## Endpoints Summary

### 1. Trips Router (`/api/v1/trips`)
- `POST /generate`: Generate a personalized SCIF + ReMAP itinerary via Groq `openai/gpt-oss-120b`, verified with Google Places / Geoapify and Open-Meteo weather.
  - Supports `destination`, `start_date`, `end_date`, `budget`, `currency`, `travel_style`, `interests`, `transport`, plus optional `starting_location`, `num_travelers`, `accommodation_preference`, `food_preference`.
- `GET /`: List user trips (`?saved_only=true|false`).
- `GET /{trip_id}`: Fetch a single trip.
- `PATCH /{trip_id}/save`: Mark trip saved/unsaved (`{ "is_saved": true }`).
- `DELETE /{trip_id}`: Delete a trip.
- `POST /{trip_id}/modify`: Natural-language itinerary modification (`{ "user_message": "..." }`).
- `GET /{trip_id}/activities/{activity_id}/alternatives?day_number=1`: Fetch 3 verified alternative places.
- `POST /{trip_id}/activities/{activity_id}/alternatives`: Same as GET, accepts `{ "activity_id": "...", "day_number": 1 }`.
- `POST /{trip_id}/activities/{activity_id}/replace`: Replace activity with chosen `place_id` + recalculate travel times + record feedback.
- `POST /{trip_id}/activities/{activity_id}/move`: Move activity to new day/time and validate schedule.
- `DELETE /{trip_id}/activities/{activity_id}?day_number=1`: Remove activity.
- `POST /{trip_id}/activities/reorder`: Reorder activities within a day.

### 2. AI Chat Router (`/api/v1/chat`)
- `POST /messages`: Multi-turn travel assistant powered by ReMAP + Groq `openai/gpt-oss-20b` (`{ "chat_id": "optional", "message": "...", "trip_id": "optional" }`). Returns `{ "chat_id", "reply", "action" }`.
- `GET /{chat_id}/messages`: Fetch chat history.
- `GET /`: List user conversations.

### 3. Explore & AR Router (`/api/v1/explore`)
- `POST /analyze-landmark`: Multimodal landmark recognition via **Gemini Vision** (`{ "image_b64": "...", "prompt_hint": "..." }`). Requires actual image data; reports `uncertain: true` when confidence is low.
- `GET /landmark-info?name=...`: Wikipedia summary and thumbnail.
- `POST /qa`: Ask a question (`{ "landmark_name": "...", "question": "...", "image_b64": "optional" }`). Routes to **Gemini Vision** when `image_b64` is provided, or **Groq** `openai/gpt-oss-20b` for text-only Q&A.

### 4. Travel Diary Router (`/api/v1/diary`)
- `GET /{trip_id}/entries` & `POST /{trip_id}/entries`: List or initialize daily diary entries.
- `POST /{trip_id}/entries/{id}/note`, `/expense`, `/place`: Record notes, expenses, and places visited.
- `POST /{trip_id}/entries/{id}/photo`: Upload/analyze photo using **Gemini Vision**.
- `POST /{trip_id}/entries/{id}/generate`: Generate daily AI journal story via **Groq** `openai/gpt-oss-20b`.
- `POST /{trip_id}/story/generate` & `GET /{trip_id}/story`: Generate/read end-of-trip summary story.
- `GET /{trip_id}/export-pdf`: Export diary as downloadable PDF.

### 5. Navigation, Places, Profile, Memory & Analytics
- `/api/v1/navigation`: Geocoding & OSRM routing.
- `/api/v1/places`: Enriched place search.
- `/api/v1/profile`: User profile & preferences sync.
- `/api/v1/memory`: Memory insights & feedback recording.
- `/api/v1/analytics`: Dashboard metrics & CSV export.
