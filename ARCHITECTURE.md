# SmartTrip AI: System Architecture & Technical Specifications

> **System Paradigm**: SCIF (Smart Cognitive Intelligence Framework) + ReMAP (Reasoning-enhanced Multi-turn Agent with Personalized Adaptation Framework)

---

## High-Level System Architecture

SmartTrip AI decouples presentation, cognitive orchestration, external verification, and AI providers:

```
+-----------------------------------------------------------------------+
|                         Next.js 14 Frontend                           |
|  Dashboard | Planner | MapLibre Nav | AR Explore | Diary | Analytics  |
+-----------------------------------------------------------------------+
                                   | HTTP / REST API
+-----------------------------------------------------------------------+
|                           FastAPI Router                              |
|  /profile  /trips  /chat  /memory  /navigation  /explore  /diary ...  |
+-----------------------------------------------------------------------+
                                   |
+-----------------------------------------------------------------------+
|                    SCIF + ReMAP Cognitive Layer                       |
| SCIFOrchestrator (Nav, Memory, Weather, Budget, Safety Agents)        |
| ReMAPEngine | ContextEngine | Recommendation | Explain | Adapt | Risk |
+-----------------------------------------------------------------------+
          |                        |                        |
+-------------------+   +---------------------+   +---------------------+
| GroqCloud (Text)  |   | Google Gemini       |   | External Grounding  |
| - gpt-oss-120b    |   | (Vision ONLY)       |   | & Persistence       |
| - gpt-oss-20b     |   | - gemini-2.5-flash  |   | - Firestore / HF    |
| - qwen3.8-27b fb  |   |                     |   | - Google Places/Geo |
|                   |   |                     |   | - Open-Meteo / OSRM |
+-------------------+   +---------------------+   +---------------------+
```

---

## Model Routing Architecture

| Role | Provider | Model |
| :--- | :--- | :--- |
| **Itinerary Planning, Modification & Alternatives** | GroqCloud | `openai/gpt-oss-120b` |
| **Travel Chatbot, Text Q&A & Diary Stories** | GroqCloud | `openai/gpt-oss-20b` |
| **Fallback Reasoning Model (429 / 5xx transient)** | GroqCloud | `qwen/qwen3.8-27b` |
| **Image Understanding (AR Explore, Landmark ID, Image Q&A, Diary Photos)** | Google Gemini | `gemini-2.5-flash` |

---

## SCIF + ReMAP Pipeline

1. **SCIFOrchestrator** runs `NavigationAgent`, `MemoryAgent`, `BudgetAgent`, `SafetyAgent`, and `WeatherAgent` concurrently to assemble `CognitivePlanningContext`.
2. **ReMAPEngine** combines User Query + Retrieved Memories + Cognitive Context + Travel Constraints + Agent Outputs into personalized prompts and classifies multi-turn chat intents.
3. **LLMService + GroqProvider** executes structured JSON outputs (`openai/gpt-oss-120b`) or multi-turn chat (`openai/gpt-oss-20b`) with exponential backoff + jitter and automatic fallback to `qwen/qwen3.8-27b` on transient/rate-limit errors.
4. **PlaceEnrichmentService** grounds slots against **Google Places API (New)** with **Geoapify** fallback, followed by `LiveContextEngine` (SCIF Pass 2), `RecommendationEngine`, `ExplainabilityEngine`, and `RiskAssessmentEngine`.
5. **GeminiVisionService** runs isolated multimodal image tasks with actual uploaded image bytes and explicit low-confidence uncertainty reporting.
