# SmartTrip AI: Deployment & Production Guide

This guide covers deploying SmartTrip AI locally with Docker, on **Render** (Backend), and on **Vercel** (Frontend).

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

# Google Gemini — Vision Intelligence ONLY
GEMINI_API_KEY=AIza_your_gemini_api_key
GEMINI_VISION_MODEL=gemini-2.5-flash

# Place Verification (Google Places API New + Geoapify fallback)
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

**Model Routing Summary:**
- **Itinerary / Modification / Alternatives**: `GROQ_ITINERARY_MODEL` (`openai/gpt-oss-120b`)
- **Travel Chatbot / Diary Text / Text Q&A**: `GROQ_CHAT_MODEL` (`openai/gpt-oss-20b`)
- **Retryable Rate-Limit / 5xx Fallback**: `GROQ_FALLBACK_MODEL` (`qwen/qwen3.8-27b`)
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
- Required Render secrets:
  1. `FIREBASE_PROJECT_ID` and `FIREBASE_SERVICE_ACCOUNT_JSON`
  2. `GROQ_API_KEY`
  3. `GEMINI_API_KEY`
  4. `GOOGLE_PLACES_API_KEY` (ensure **Places API (New)** is enabled in Google Cloud Console)
  5. `GEOAPIFY_API_KEY`
  6. `HF_API_TOKEN`
  7. `ALLOWED_ORIGINS` (set to your deployed Vercel frontend URL)

---

## 3. Frontend Deployment on Vercel

- Root directory: `frontend`
- Framework Preset: Next.js
- Build Command: `npm run build`
- Set `NEXT_PUBLIC_API_BASE_URL` pointing to your Render `/api/v1` base URL.

---

## 4. Docker & Docker Compose

```bash
docker-compose up --build -d
```
Backend runs at `http://localhost:8000`, Frontend at `http://localhost:3000`.
