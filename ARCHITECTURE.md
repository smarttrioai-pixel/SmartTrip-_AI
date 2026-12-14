# SmartTrip AI: System Architecture & Technical Specifications

> **System Paradigm**: SCIF (Smart Cognitive Intelligence Framework) + ReMAP (Reasoning-enhanced Multi-turn Agent with Personalized Adaptation Framework) + Staged Generation & Quality Validation

---

## High-Level System Architecture

```text
+-----------------------------------------------------------------------------+
|                           Next.js 14 Frontend                               |
|  Home | Trip Planner | Saved Trips | Chat | MapLibre Nav | AR Explore       |
|  Tour Guide | Travel Diary | Memory & SCPM Insights | Analytics | Profile   |
+-----------------------------------------------------------------------------+
                                      | HTTPS / Firebase ID Token (/api/v1)
+-----------------------------------------------------------------------------+
|                             FastAPI Backend                                 |
|  /trips  /places  /chat  /diary  /explore  /navigation  /memory             |
|  /personalization  /profile  /analytics  /debug                             |
+-----------------------------------------------------------------------------+
                                      |
+-----------------------------------------------------------------------------+
|                SCIF + ReMAP + Staged Planning Pipeline                      |
|  Stage 1: SCIFOrchestrator (Nav, Memory, Weather, Budget, Safety, Places)   |
|  Stage A: Trip Structure (cluster & disjoint candidate allocation)          |
|  Stage B: Concurrent Daily Generation (per-day checkpoints & split retry)   |
|  Stage C: Hydration + Excursion Guard + Restaurant Diversity + Hours + Theme  |
|  Stage D: Cost Estimation + Scoring + Explainability + Risk + Persistence   |
+-----------------------------------------------------------------------------+
            |                          |                          |
+----------------------+   +-----------------------+   +----------------------+
| GroqCloud (Text LLM) |   | Google Gemini         |   | Grounding & Storage  |
| - gpt-oss-120b       |   | (Vision ONLY)         |   | - Firestore / HF     |
| - gpt-oss-20b        |   | - gemini-2.5-flash    |   | - Google Places New  |
| - qwen3.8-27b (fb)   |   |                       |   | - Geoapify / OSRM    |
|                      |   |                       |   | - Open-Meteo (opt.)  |
+----------------------+   +-----------------------+   +----------------------+
```

---

## 1. Staged Itinerary Generation Pipeline (`Stage A → B → C → D`)

Implemented in [`PlanningEngine`](file:///backend/app/cognitive/planning_engine.py), [`ReMAPEngine`](file:///backend/app/cognitive/remap_engine.py), and [`ContextBuilder`](file:///backend/app/services/context_builder.py):

1. **SCIF Stage 1 (`SCIFOrchestrator`)**:
   - Concurrently resolves destination geometry (`NavigationAgent`), persistent memory & SCPM weights (`MemoryAgent`), optional batch weather (`WeatherAgent` → Open-Meteo with HTTP 429 cooldown so failures never block generation), budget tiers (`BudgetAgent`), safety advisories (`SafetyAgent`), and pre-LLM verified place pools (`PlaceAgent` → `PlaceEnrichmentService.retrieve_destination_candidates()`).
   - Destination Intelligence scores candidates via `TourismRelevanceEngine`, deduplicates near-identical POIs, filters noise/snack kiosks, fetches multi-query dining pools (up to 30 venues), and clusters attractions via `cluster_attractions_geographically()` into urban corridors and dedicated distant excursion clusters (`> 30 km`).
2. **Stage A — Trip Structure (`operation="trip_structure"`)**:
   - Uses compact `A1..An` / `R1..Rn` candidate aliases (`build_candidate_alias_map`) and `TRIP_STRUCTURE_JSON_SCHEMA` to allocate disjoint attractions, themes, and meal focus per day without lengthy descriptions.
   - `ReMAPEngine.validate_and_complete_trip_structure()` guarantees balanced, non-overlapping day allocations and keeps distant excursions (`is_excursion=True`) out of packed city days.
3. **Stage B — Concurrent Per-Day Generation (`operation="daily_itinerary"`)**:
   - Generates each day individually behind `asyncio.Semaphore(2)` using `DAILY_ITINERARY_JSON_SCHEMA` and excludes attractions and restaurants used on prior days.
   - **Checkpointed Recovery**: Preserves already-validated days. If a single day hits `finish_reason='length'` or invalid output, only that day retries once with expanded headroom and concise scope (`concise_retry=True`); if truncation persists, that day divides into `morning` (`08:00–14:00`) + `afternoon` (`14:00–21:30`) sections.
4. **Stage C — Direct Hydration & Quality Validation**:
   - Matched `candidate_id` slots hydrate directly from Stage 1's pool (`_build_enrichment_from_pre_cand`) without redundant Places API calls, preserving strict `VerificationInfo` provenance (`Google Places Verified` vs `Location Match · Geoapify`), `/api/v1/places/photo?ref=...` URLs, opening hours, and coordinates.
   - Sequential quality guards run deterministically:
     - `_resolve_distant_excursions()`: Removes distant excursions (`> 30 km`) crammed onto packed city days.
     - `_enforce_restaurant_diversity()`: Eliminates repeated restaurants and hotel-lobby clones across multi-day meals; marks `restaurant_reused_limited_pool=True` only if total destination options are smaller than meal count.
     - `_enforce_opening_hours_schedule()`: Validates `start_time + visit_duration <= close_hour` via `evaluate_visit_window()` (supporting both OSM and Google weekday formats) and reschedules earlier or swaps closed stops.
     - `_validate_and_space_day_schedule()`: Optimizes intra-day nearest-neighbor routes and computes realistic road travel times (`estimate_travel_minutes()`).
     - `PlaceConsistencyValidator`: Corrects landmark categories (e.g., memorials inside parks → `culture`), assigns `display_category` (`Heritage & History`, `Museums`, `Beaches & Coastal`, `Religious & Spiritual`, `Nature & Wildlife`, `Viewpoints & Photography`, `Adventure`, `Shopping`, `Food & Dining`), and upgrades generic descriptions via `build_grounded_activity_description()`.
     - `_synthesize_day_title()`: Computes final day titles *after* final scheduling and category resolution.
5. **Stage D — Cost Estimation, SCIF Pass 2, Scoring & Atomic Persistence**:
   - `calculate_trip_cost_estimate()` (`cost_estimator.py`) ensures `estimated_total_cost` is always a finite non-negative `float` with explicit `cost_estimate_status` (`estimated | approximate | unavailable`).
   - `RecommendationEngine`, `ExplainabilityEngine`, `RiskAssessmentEngine`, and `TripPlannerService` validate complete days and strict `TripResponse` schemas **before** writing to Firestore.

---

## 2. Token Budget & Provider Architecture

Implemented in [`token_budget.py`](file:///backend/app/core/token_budget.py), [`LLMService`](file:///backend/app/services/llm_service.py), and [`GroqProvider`](file:///backend/app/services/providers/groq_provider.py):

- **Separated Model Limits**: Tracks `context_window` (`131,072` GPT-OSS / `32,768` Qwen), `model_max_output_tokens`, and Groq `on_demand` `tpm_limit` (`8000` GPT-OSS 120B/20B, `6000` Qwen 3.8 27B) independently.
- **Operation-Specific Output Budgets**:
  - `trip_structure`: `1800` (`GROQ_STRUCTURE_MAX_TOKENS`)
  - `daily_itinerary`: `2400` (`GROQ_DAILY_MAX_TOKENS`)
  - `restaurant_selection`: `1000` (`GROQ_RESTAURANT_MAX_TOKENS`)
  - `activity_description`: `800` (`GROQ_DESCRIPTION_MAX_TOKENS`)
  - `itinerary_assembly`: `1600` (`GROQ_ASSEMBLY_MAX_TOKENS`)
  - `chat`: `1200` (`GROQ_CHAT_MAX_TOKENS`)
  - `diary`: `1600`, `repair`: `1500`
- **GPT-OSS Reasoning Efficiency**: `GroqProvider` sends `reasoning_effort="low"` for `gpt-oss` models (auto-stripped on 400/422 if unsupported) so internal reasoning does not exhaust structured JSON completion budgets.
- **Non-Identical Recovery & Pre-Fallback Guard**:
  - `finish_reason='length'` is handled separately from transient network errors via `compute_truncation_recovery_max_tokens()`, never repeating identical truncated budgets.
  - HTTP `413` invokes `prompt_compressor` (`compact` / `minimal`) before retrying.
  - Before invoking `qwen/qwen3.8-27b`, `can_fallback_fit_budget()` checks both Qwen's context window and `6000` TPM ceiling (`5100` safe budget) and aborts cleanly if headroom is insufficient.
  - Logs structured `LLM_STAGE_DIAGNOSTICS` (`stage_name`, `model`, `estimated_input_tokens`, `max_output_tokens`, `finish_reason`, `actual_output_tokens`, `retry_reason`, `fallback_model`, `json_validation_result`) with zero secrets exposed.
