# SmartTrip AI: API Documentation

> **FastAPI Base Path**: `/api/v1`  
> **Authentication**: Firebase ID Token (`Authorization: Bearer <token>`)

---

## Model Routing Overview

- **Staged Itinerary Planning (`trip_structure`, `daily_itinerary`), Modification & Alternatives**: GroqCloud `openai/gpt-oss-120b` (budget-guarded fallback `qwen/qwen3.8-27b`)
- **Chatbot, Text Q&A & Travel Diary Stories**: GroqCloud `openai/gpt-oss-20b` (fallback `qwen/qwen3.8-27b`)
- **Vision (Landmark Recognition, Image Q&A, Diary Photo Analysis)**: Google Gemini `gemini-2.5-flash`

---

## Endpoints Summary

### 1. Trips Router (`/api/v1/trips`)
- `POST /generate`: Generate a complete personalized trip via **SCIF + ReMAP + Staged Groq (`Stage A → B → C → D`)**, verified with Google Places API (New) / Geoapify and optional Open-Meteo weather.
  - Request accepts `destination`, `start_date`, `end_date`, `budget`, `currency`, `travel_style`, `interests`, `transport`, plus optional `starting_location`, `num_travelers`, `accommodation_preference`, `food_preference`.
  - Response (`TripResponse`) enforces finite numeric `estimated_total_cost` alongside:
    - `cost_estimate_status`: `"estimated" | "approximate" | "unavailable"`
    - `cost_estimate_note`: descriptive fallback/unavailability explanation when applicable
    - `cognitive_trace`: SCIF agent outputs, pipeline stages, Places coverage/provider diagnostics, and token diagnostics (`token_diagnostics`)
  - Per-activity (`Activity`) includes:
    - `category` (`sights | culture | nature | adventure | shopping | meal`) + `display_category` (`Heritage & History`, `Museums`, `Beaches & Coastal`, `Religious & Spiritual`, `Nature & Wildlife`, `Viewpoints & Photography`, `Adventure`, `Shopping`, `Food & Dining`)
    - `verification`: `{ provider, provider_place_id, location_verified, identity_verified, tourism_relevance_verified, operational_status_verified, verification_method, verification_confidence, verification_badge, last_verified_at }`
    - `place_enrichment`: verified metadata, `/api/v1/places/photo?ref=...` proxy URL, `photo_attributions`, `rating`, `user_ratings_total`, `opening_hours`, `phone_number`, `price_range`, `website`, `google_maps_url`, `tourism_tier`, `tourism_score`.
- `GET /`: List user trips (`?saved_only=true|false`) with safe legacy snapshot cost sanitization.
- `GET /{trip_id}`: Fetch a single trip.
- `PATCH /{trip_id}/save`: Mark trip saved/unsaved (`{ "is_saved": true }`) and trigger `AdaptiveLearningEngine` memory updates.
- `DELETE /{trip_id}`: Delete a trip.
- `POST /{trip_id}/modify`: Natural-language itinerary modification (`{ "user_message": "..." }`).
- `GET /{trip_id}/activities/{activity_id}/alternatives?day_number=1`: Fetch verified alternative places.
- `POST /{trip_id}/activities/{activity_id}/alternatives`: Accepts `{ "activity_id": "...", "day_number": 1 }`.
- `POST /{trip_id}/activities/{activity_id}/replace`: Replace activity with chosen `place_id`, recalculate travel times, and record feedback.
- `POST /{trip_id}/activities/{activity_id}/move`: Move activity to new day/time and validate schedule.
- `DELETE /{trip_id}/activities/{activity_id}?day_number=1`: Remove activity.
- `POST /{trip_id}/activities/reorder`: Reorder activities within a day.

### 2. Places Router (`/api/v1/places`)
- `POST /enrich`: Batch place enrichment (up to 40 places per trip view) using Google Places API (New) primary + Geoapify fallback.
- `GET /photo?ref=...&max_width=800`: Server-side proxy streaming Google Places photo bytes without exposing `GOOGLE_PLACES_API_KEY` to clients.
- `GET /diagnostics`: Safe runtime provider diagnostics (API availability, failure reasons, query counts; zero secrets exposed).

### 3. AI Chat Router (`/api/v1/chat`)
- `POST /messages`: Multi-turn travel assistant powered by `ReMAPEngine` + Groq `openai/gpt-oss-20b` (`{ "chat_id": "optional", "message": "...", "trip_id": "optional" }`).
- `GET /{chat_id}/messages`: Fetch conversation history.
- `GET /`: List user conversations.

### 4. Personalization / SCPM Router (`/api/v1/personalization`)
- `POST /train`: Train or retrain per-user `LogisticRegression` SCPM preference model (`≥10` total feedback records, `≥3` positive, `≥3` negative).
- `GET /model-status`: Inspect active SCPM status, accuracy, F1, and cold-start counts.
- `GET /explanation`: Inspect positive/negative learned SCPM feature weights.

### 5. Explore & AR Router (`/api/v1/explore`)
- `POST /analyze-landmark`: Multimodal landmark recognition via **Gemini Vision** (`{ "image_b64": "...", "prompt_hint": "..." }`). Requires actual image data and sets `uncertain: true` when confidence is low.
- `GET /landmark-info?name=...`: Wikipedia summary and thumbnail.
- `POST /qa`: Ask a question (`{ "landmark_name": "...", "question": "...", "image_b64": "optional" }`). Routes to **Gemini Vision** when `image_b64` is supplied, or **Groq** `openai/gpt-oss-20b` for text Q&A.

### 6. Travel Diary Router (`/api/v1/diary`)
- `GET /{trip_id}/entries` & `POST /{trip_id}/entries`: List or create daily diary entries.
- `POST /{trip_id}/entries/{id}/note`, `/expense`, `/place`: Record user notes, expenses, and places visited.
- `POST /{trip_id}/entries/{id}/photo`: Analyze uploaded photo with **Gemini Vision**.
- `POST /{trip_id}/entries/{id}/generate`: Generate daily AI travel journal story via **Groq** `openai/gpt-oss-20b`.
- `POST /{trip_id}/story/generate` & `GET /{trip_id}/story`: Generate/fetch trip summary narrative.
- `GET /{trip_id}/export-pdf`: Export diary as downloadable PDF.

### 7. Navigation, Profile, Memory, Analytics & Debug
- `/api/v1/navigation`: Geocoding & OSRM route geometry.
- `/api/v1/profile`: User profile & travel preferences sync.
- `/api/v1/memory`: Memory insights & activity like/dislike feedback (`POST /feedback`).
- `/api/v1/analytics`: Dashboard statistics & CSV export (`/export-csv`).
- `/api/v1/debug/cognitive-context`: Inspect cognitive trace/diagnostics cleanly without secrets.
