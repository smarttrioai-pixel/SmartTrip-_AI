# SmartTrip AI

> **Subtitle**: A Cognitive Memory-Augmented Multimodal Travel Assistant for Personalized Intelligent Tourism
> **Target Standards**: IEEE Conference Publication, Scopus Journal Extension, Production Deployment

SmartTrip AI is a memory-augmented multimodal travel platform powered by the **SCIF** (Smart Cognitive Intelligence Framework), **ReMAP** (Reasoning-enhanced Multi-turn Agent with Personalized Adaptation Framework), **GroqCloud** for fast text intelligence, and **Google Gemini Vision** for multimodal image understanding.

---

## 🧠 LLM & Vision Architecture

| Workload | Provider | Model ID | Env Variable |
| :--- | :--- | :--- | :--- |
| **Itinerary Generation, Modifications & Alternatives** | GroqCloud | `openai/gpt-oss-120b` | `GROQ_ITINERARY_MODEL` |
| **Travel Chatbot, Quick Q&A & Diary Stories** | GroqCloud | `openai/gpt-oss-20b` | `GROQ_CHAT_MODEL` |
| **Reasoning Fallback (429 / 5xx transient failures)** | GroqCloud | `qwen/qwen3.8-27b` | `GROQ_FALLBACK_MODEL` |
| **Vision Intelligence (Landmark ID, AR Explore, Image Q&A, Diary Photos)** | Google Gemini | `gemini-2.5-flash` | `GEMINI_VISION_MODEL` |
| **Memory Embeddings** | Hugging Face | `sentence-transformers/all-MiniLM-L6-v2` | `HF_EMBEDDING_MODEL` |

**Key Design Guarantees:**
- **GroqCloud** handles all text-only AI reasoning via `GroqProvider` + `LLMService` with structured JSON outputs, retry/exponential backoff + jitter, `Retry-After` handling, token tracking, and automatic fallback to `qwen/qwen3.8-27b` only on retryable/rate-limit errors (never on `401`/`403` auth failures).
- **Google Gemini** is isolated strictly to image-based vision workflows (`GeminiVisionService` + `app/core/gemini.py`) and always sends actual uploaded image bytes (communicating uncertainty when confidence is low).
- **No fabricated places**: All generated itinerary slots and alternatives are verified against real geographic data (**Google Places API (New)** with **Geoapify** fallback) and real forecasts (**Open-Meteo**).

---

## 🌟 Key Features

- **SCIF Cognitive Framework**:
  - `SCIFOrchestrator` running `NavigationAgent`, `MemoryAgent`, `WeatherAgent`, `BudgetAgent`, and `SafetyAgent` concurrently.
  - `UserProfileEngine`: Persistent user preferences in Firestore.
  - `MemoryEngine`: Semantic similarity embeddings + behavioral feature-weight promotion + SCPM personalization.
  - `LiveContextEngine`: Open-Meteo batch weather forecasts and Geoapify opening-hours validation.
  - `RecommendationEngine`, `ExplainabilityEngine`, `AdaptiveLearningEngine`, and `RiskAssessmentEngine`.
- **ReMAP Framework (`ReMAPEngine`)**:
  - Combines User Query + Retrieved Memories + Cognitive Context + Travel Constraints + Agent Outputs.
  - Multi-turn intent classification (`travel_tips`, `general_question`, `travel_recommendation`, `itinerary_creation`, `itinerary_modification`, `activity_replacement`, `budget_modification`, `date_modification`, `preference_update`).
- **Gemini Vision AR Explore Mode**:
  - Live camera capture or photo upload for landmark identification, confidence/uncertainty reporting, Wikipedia enrichment, and image-grounded Q&A.
- **Interactive Itinerary & Alternatives Panel**:
  - Chronological activity sorting, natural-language modifications, real verified alternatives, travel-time recalculation, and adaptive feedback tracking.
- **Travel Diary & Analytics**:
  - Gemini Vision photo descriptions + Groq `openai/gpt-oss-20b` diary/trip story generation + PDF/CSV export.

---

## 🚀 Quick Start

### 1. Backend Setup (FastAPI)

```bash
cd backend
cp .env.example .env   # Fill in GROQ_API_KEY, GEMINI_API_KEY, FIREBASE_*, GOOGLE_PLACES_API_KEY, etc.
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
Swagger UI Documentation (non-production): `http://localhost:8000/docs`

### 2. Frontend Setup (Next.js 14)

```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:3000` in your browser.

---

## 🧪 Running Tests

```bash
cd backend
python -m pytest tests -v -p no:langsmith
```

---

## 📖 Documentation Directory

- [`ARCHITECTURE.md`](./ARCHITECTURE.md) - SCIF, ReMAP, and dual Groq/Gemini provider architecture.
- [`API_DOCUMENTATION.md`](./API_DOCUMENTATION.md) - API endpoints & Pydantic schemas.
- [`DEPLOYMENT_GUIDE.md`](./DEPLOYMENT_GUIDE.md) - Docker, Render, Vercel & environment variable guide.
- [`IEEE_RESEARCH_NOTES.md`](./IEEE_RESEARCH_NOTES.md) - Research notes & methodology.
- [`PROJECT_STATUS_REPORT.md`](./PROJECT_STATUS_REPORT.md) - System audit and completed features.
