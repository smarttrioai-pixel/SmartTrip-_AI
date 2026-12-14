# SmartTrip AI

> **Subtitle**: A Cognitive Memory-Augmented Multimodal Travel Assistant for Personalized Intelligent Tourism  
> **Architecture**: SCIF (Smart Cognitive Intelligence Framework) + ReMAP (Reasoning-enhanced Multi-turn Agent with Personalized Adaptation Framework) + Staged GroqCloud & Google Gemini Vision Pipeline

SmartTrip AI is a production-ready, memory-augmented multimodal travel planning platform built with **FastAPI**, **Next.js 14**, **Firebase Authentication & Firestore**, **GroqCloud** (text reasoning, staged itinerary synthesis, conversational editing, and diary stories), and **Google Gemini Vision** (image-grounded landmark recognition, AR Explore, and photo descriptions).

---

## 🧠 LLM, Vision & Embeddings Architecture

| Workload | Provider | Model ID | Env Variable |
| :--- | :--- | :--- | :--- |
| **Staged Itinerary Structure (`trip_structure`) & Per-Day Planning (`daily_itinerary`), Modifications & Alternatives** | GroqCloud | `openai/gpt-oss-120b` | `GROQ_ITINERARY_MODEL` |
| **Travel Chatbot, Quick Q&A & Travel Diary Stories** | GroqCloud | `openai/gpt-oss-20b` | `GROQ_CHAT_MODEL` |
| **Reasoning Fallback (retryable / 429 / 413 / exhausted truncation within TPM budget)** | GroqCloud | `qwen/qwen3.8-27b` | `GROQ_FALLBACK_MODEL` |
| **Vision Intelligence (Landmark ID, AR Explore, Image Q&A, Diary Photos)** | Google Gemini | `gemini-2.5-flash` | `GEMINI_VISION_MODEL` |
| **Semantic Memory Embeddings** | Hugging Face | `sentence-transformers/all-MiniLM-L6-v2` | `HF_EMBEDDING_MODEL` |

**Core Reliability & Grounding Guarantees:**
- **Staged 4-Stage Itinerary Pipeline (`Stage A → B → C → D`)**: Replaces brittle single-shot generation with Stage A cluster/day allocation (`TRIP_STRUCTURE_JSON_SCHEMA`, `1800` max completion tokens), Stage B concurrent per-day generation (`Semaphore(2)`, `DAILY_ITINERARY_JSON_SCHEMA`, `2400` max completion tokens, per-day checkpoints & morning/afternoon split recovery), Stage C quality/verification enforcement, and Stage D atomic Firestore persistence (partial trips are never saved).
- **Operation-Specific Token Budgets & Truncation Recovery**: Distinguishes model `context_window`, `model_max_output_tokens`, and Groq `on_demand` `tpm_limit` (`8000` on GPT-OSS, `6000` on Qwen). Uses `reasoning_effort="low"` on GPT-OSS models so internal reasoning never crowds out JSON output, dynamically expands `max_tokens` inside safe TPM headroom on `finish_reason='length'`, compresses prompts on HTTP `413`, and verifies Qwen TPM fit before fallback.
- **No Fabricated Places or Costs**: All attractions and dining venues are grounded through **Google Places API (New)** (primary, badge: `Google Places Verified`) with **Geoapify** fallback (`Location Match · Geoapify`). Costs are sanitized through `cost_estimator.py` with explicit provenance (`cost_estimate_status`: `estimated | approximate | unavailable`).

---

## 🌟 Key Features

- **SCIF Cognitive Pipeline (`SCIFOrchestrator` + Cognitive Engines)**:
  - Runs `NavigationAgent`, `MemoryAgent`, `WeatherAgent`, `BudgetAgent`, `SafetyAgent`, and `PlaceAgent` (`PlaceEnrichmentService`).
  - `UserProfileEngine`: Persistent user preferences in Firestore.
  - `MemoryEngine` & **SCPM**: Semantic embeddings + behavioral feature-weight promotion + per-user `LogisticRegression` personalization (`SCPM` via `/api/v1/personalization`).
  - `RecommendationEngine`, `ExplainabilityEngine`, `AdaptiveLearningEngine`, and `RiskAssessmentEngine`.
- **Destination Intelligence & Quality Guards**:
  - Multi-category Google Places API (New) retrieval + Wikipedia landmark discovery + `TourismRelevanceEngine` (filtering commercial/civic noise and small unrated POIs).
  - Geographic clustering isolating **distant excursions (> 30 km)** from city sightseeing corridors (never squeezing long mountain/cave drives into packed city afternoons).
  - **Cross-day restaurant diversity**: Enforces distinct verified dining venues across Breakfast/Lunch/Dinner across multi-day trips, avoiding repeated hotel restaurants.
  - **Duration-aware Opening-Hour Validation (`LiveContextEngine`)**: Validates arrival *and* full visit duration against OSM and Google weekday schedules (`Mo-Su 09:00-16:30`, `"Wednesday: 9:00 AM – 4:30 PM"`), rescheduling or replacing conflicting stops.
  - **Accurate Categories & Grounded Descriptions (`PlaceConsistencyValidator`)**: Fixes ambiguous landmark tags (e.g. war memorials inside parks → `culture` / `Heritage & History`), exposes `display_category` (`Heritage & History`, `Museums`, `Beaches & Coastal`, `Religious & Spiritual`, `Nature & Wildlife`, `Viewpoints & Photography`, `Adventure`, `Shopping`, `Food & Dining`), generates metadata-grounded descriptions, and synthesizes accurate post-scheduling day titles.
- **ReMAP Multi-Turn Reasoning (`ReMAPEngine`)**:
  - Combines query, retrieved memories, cognitive context, SCIF constraints, and geo clusters for planning & chat intent routing (`travel_tips`, `activity_replacement`, `budget_modification`, `date_modification`, `preference_update`, `itinerary_modification`, `itinerary_creation`, `travel_recommendation`, `general_question`).
- **Multimodal AR Explore, Navigation, Diary & Analytics (Next.js 14)**:
  - Interactive planner, natural-language modifications, verified alternatives side panel, MapLibre navigation (`/navigation`), Gemini Vision AR Explore (`/explore`) & tour guide (`/tour-guide`), Travel Diary with photo descriptions + PDF export (`/diary`), SCPM insights (`/memory`), and analytics CSV export (`/analytics`).

---

## 🚀 Quick Start

### 1. Backend Setup (FastAPI)

```bash
cd backend
cp .env.example .env   # Configure FIREBASE_*, GROQ_API_KEY, GEMINI_API_KEY, GOOGLE_PLACES_API_KEY, etc.
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Swagger UI (non-production): `http://localhost:8000/docs`

### 2. Frontend Setup (Next.js 14)

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000` in your browser.

---

## 🧪 Running Verification & Tests

```bash
# Backend unit & regression suite (mocked external providers; live tests auto-skip if API keys unset)
cd backend
python -u -m pytest --ignore=tests/test_integrations.py --ignore=tests/test_api_routes.py -p no:langsmith

# Frontend TypeScript check
cd ../frontend
npx tsc --noEmit
```

---

## 📖 Documentation Directory

- [`ARCHITECTURE.md`](./ARCHITECTURE.md) — Staged generation (`Stage A–D`), SCIF, ReMAP, token budgets, Destination Intelligence, and Quality Guards.
- [`API_DOCUMENTATION.md`](./API_DOCUMENTATION.md) — FastAPI v1 routes, verification & cost metadata schemas.
- [`DEPLOYMENT_GUIDE.md`](./DEPLOYMENT_GUIDE.md) — Environment variables, Docker, Render (Backend), and Vercel (Frontend).
- [`PROJECT_STATUS_REPORT.md`](./PROJECT_STATUS_REPORT.md) — Audited module inventory, implemented features, and verification status.
- [`IEEE_RESEARCH_NOTES.md`](./IEEE_RESEARCH_NOTES.md) — Research formulation & technical contributions of SCIF, ReMAP, SCPM, and grounded generation.
