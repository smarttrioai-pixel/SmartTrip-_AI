# IEEE & Scopus Research Contribution Notes: SmartTrip AI

> **Title**: Cognitive Memory-Augmented Staged Planning with Verifiable Provider Grounding for Intelligent Tourism  
> **Domain**: Agentic AI Systems, Personalized Recommender Systems, Multimodal Travel Assistance

---

## 🔬 Key Architectural & Algorithmic Contributions

1. **SCIF (Smart Cognitive Intelligence Framework) Multi-Agent Pipeline**:
   - Coordinates `NavigationAgent`, `MemoryAgent`, `WeatherAgent`, `BudgetAgent`, `SafetyAgent`, and `PlaceAgent` (`SCIFOrchestrator`) ahead of LLM synthesis to isolate real-world constraints from generative text.
   - Integrates semantic preference retrieval (`MemoryEngine` + Hugging Face embeddings), online behavioral feature-weight updates (`AdaptiveLearningEngine`), and per-user **SCPM** (`LogisticRegression` classification with explicit cold-start thresholds in `/api/v1/personalization`).

2. **ReMAP + Staged Constrained Generation (`Stage A → B → C → D`)**:
   - Decouples multi-day trip structuring (**Stage A**, geographic cluster & disjoint candidate ID allocation) from per-day schedule synthesis (**Stage B**, concurrent checkpointed calls) and deterministic post-generation validation (**Stage C/D**).
   - Resolves LLM reasoning-token exhaustion (`finish_reason='length'`) and TPM ceilings (`HTTP 413`) without truncating multi-day itineraries or sacrificing personalization context, using operation-specific budgets and section-level day recovery.

3. **Zero-Fabrication Geospatial & Temporal Grounding (`DestinationIntelligence` + `PlaceConsistencyValidator` + `LiveContextEngine`)**:
   - Enforces strict verification provenance (`Google Places Verified` vs `Location Match · Geoapify` vs `Wikipedia/Knowledge Reference` vs `Unverified`), preventing preference scores from mutating factual place verification.
   - Separates urban sightseeing corridors from distant regional excursions (`> 30 km`), enforces duration-aware opening-hour feasibility across OSM and Google weekday schedules, guarantees cross-day restaurant diversity, fixes ambiguous landmark taxonomy tags, and synthesizes post-schedule day themes & finite cost provenance (`estimated | approximate | unavailable`).

4. **Isolated Multimodal Gemini Vision Explore**:
   - Restricts `gemini-2.5-flash` strictly to genuine image-grounded tasks (`AR Explore`, landmark Q&A with uploaded images, and Travel Diary photography), surfacing explicit uncertainty (`uncertain: true`) when confidence is low.

---

## 🧪 Verification Summary (Implemented Test Coverage)

- **Backend Regression Suite (`backend/tests/`)**: Covers 22 test modules including `test_scif_pipeline.py`, `test_scpm.py`, `test_llm_upgrade.py`, `test_token_budget_and_prompt_optimization.py`, `test_staged_itinerary_generation.py`, `test_cost_estimation.py`, `test_google_places_audit.py`, `test_destination_discovery_audit.py`, `test_itinerary_quality_audit.py`, `test_itinerary_quality_v2.py`, and `test_live_context.py` (`257 passed, 3 skipped` locally with mocked external APIs; live-API tests auto-skip when keys are unset).
- **Frontend Type Safety**: Verified with Next.js 14 / TypeScript `tsc --noEmit` (0 errors).
