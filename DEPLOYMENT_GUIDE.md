# SmartTrip AI: Deployment & Production Guide

This guide covers configuring and deploying SmartTrip AI locally, via Docker, on **Render** (FastAPI Backend), and on **Vercel** (Next.js 14 Frontend).

---

## 1. Environment Variables

### Backend (`backend/.env` or Render Environment Variables)

```env
APP_NAME=SmartTrip AI 2.0
ENVIRONMENT=production
DEBUG=False

# Firebase Authentication & Firestore
FIREBASE_PROJECT_ID=your-firebase-project-id
FIREBASE_SERVICE_ACCOUNT_JSON={"type":"service_account",...}

# GroqCloud — Primary Text Intelligence
LLM_PROVIDER=groq
GROQ_API_KEY=gsk_your_groq_api_key
GROQ_ITINERARY_MODEL=openai/gpt-oss-120b
GROQ_CHAT_MODEL=openai/gpt-oss-20b
GROQ_FALLBACK_MODEL=qwen/qwen3.8-27b

# GroqCloud TPM & Operation-Specific Output Token Budgets
GROQ_ITINERARY_TPM_LIMIT=8000
GROQ_CHAT_TPM_LIMIT=8000
GROQ_FALLBACK_TPM_LIMIT=6000
GROQ_TPM_SAFETY_RATIO=0.85
GROQ_ITINERARY_MAX_TOKENS=3200
GROQ_STRUCTURE_MAX_TOKENS=1800
GROQ_DAILY_MAX_TOKENS=2400
GROQ_RESTAURANT_MAX_TOKENS=1000
GROQ_DESCRIPTION_MAX_TOKENS=800
GROQ_ASSEMBLY_MAX_TOKENS=1600
GROQ_CHAT_MAX_TOKENS=1200
TRIP_GENERATION_TIMEOUT_SECONDS=110.0

# Google Gemini — Vision Intelligence ONLY
GEMINI_API_KEY=AIza_your_gemini_api_key
GEMINI_VISION_MODEL=gemini-2.5-flash

# Place Discovery & Verification (Google Places API New + Geoapify fallback)
PLACE_PROVIDER=google
GOOGLE_PLACES_API_KEY=AIza_your_google_places_key
GEOAPIFY_API_KEY=your_geoapify_key
ENABLE_GEOAPIFY_FALLBACK=true

# Hugging Face Embeddings (MemoryEngine similarity search)
HF_API_TOKEN=hf_your_token
HF_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2

# CORS
ALLOWED_ORIGINS=https://your-frontend.vercel.app
```

> **Important Render Upgrade Note**: If an earlier deployment manually set `GROQ_STRUCTURE_MAX_TOKENS=900` or `GROQ_DAILY_MAX_TOKENS=1400`, update or remove those overrides so Stage A uses `1800` and Stage B uses `2400` (giving `openai/gpt-oss-120b` enough completion headroom alongside `reasoning_effort="low"`).

**Model Routing Summary:**
- **Itinerary (`trip_structure`, `daily_itinerary`), Modification & Alternatives**: `GROQ_ITINERARY_MODEL` (`openai/gpt-oss-120b`)
- **Travel Chatbot, Diary Text & Text Q&A**: `GROQ_CHAT_MODEL` (`openai/gpt-oss-20b`)
- **TPM-Guarded Fallback (transient/429/413/truncation)**: `GROQ_FALLBACK_MODEL` (`qwen/qwen3.8-27b`)
- **Vision (Landmark Recognition, Image Q&A, Diary Photos)**: `GEMINI_VISION_MODEL` (`gemini-2.5-flash`)

### Frontend (`frontend/.env.local` or Vercel Environment Variables)
- `NEXT_PUBLIC_API_BASE_URL=https://<your-render-backend>.onrender.com/api/v1`
- `NEXT_PUBLIC_FIREBASE_*` keys from your Firebase Web App config.

---

## 2. Backend Deployment on Render

- Blueprint file: [`render.yaml`](./render.yaml)
- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Required Render secrets & checks:
  1. `FIREBASE_PROJECT_ID` and `FIREBASE_SERVICE_ACCOUNT_JSON`
  2. `GROQ_API_KEY` (and keep `GROQ_STRUCTURE_MAX_TOKENS >= 1800`, `GROQ_DAILY_MAX_TOKENS >= 2400`)
  3. `GEMINI_API_KEY`
  4. `GOOGLE_PLACES_API_KEY` — ensure **Places API (New)** (`places.googleapis.com`) is enabled in Google Cloud Console and key IP/API restrictions permit Render server calls (verify post-deploy via `GET /api/v1/places/diagnostics`).
  5. `GEOAPIFY_API_KEY`
  6. `HF_API_TOKEN`
  7. `ALLOWED_ORIGINS` (set to your deployed Vercel frontend URL)

---

## 3. Frontend Deployment on Vercel

- Root directory: `frontend`
- Framework Preset: Next.js
- Build Command: `npm run build`
- Note: `apiClient.ts` uses `REQUEST_TIMEOUT_MS = 120_000` (120s, matching backend `TRIP_GENERATION_TIMEOUT_SECONDS=110.0`) with no duplicate automatic retries on `POST /trips/generate`.

---

## 4. Docker & Docker Compose

```bash
docker-compose up --build -d
```
Backend runs at `http://localhost:8000`, Frontend at `http://localhost:3000`.
