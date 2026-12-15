# Combined WS — Persistent Memory Engine (`docs/MEMORY_ENGINE.md`)

**Document Version:** 1.0.0  
**Last Updated:** 2026-11-29  
**Phase:** Phase 05 — Memory Ingestion and Intelligence Engine  
**Code Modules:** [packages/contracts/ingestion.py](file:///d:/Work/combined%20workspace/packages/contracts/src/combined_ws_contracts/ingestion.py), [packages/provider-adapters/extractors.py](file:///d:/Work/combined%20workspace/packages/provider-adapters/src/combined_ws_provider_adapters/extractors.py), [apps/api/app/services/memory_engine/](file:///d:/Work/combined%20workspace/apps/api/app/services/memory_engine/__init__.py)  

---

## 1. Purpose & Design Guarantees

The Persistent Memory Engine converts authorized, provider-independent conversation turns, imported archives, technical artifacts, tasks, requirements, and manual memory submissions into governed, provenance-backed knowledge stored in MongoDB.

Key architectural invariants:
1. **Separation of Raw Events & Extracted Knowledge:** Original turns live in `ingestion_events` and `messages`; extracted knowledge lives in `memories`, `memory_versions`, `memory_sources`, `memory_embeddings`, `memory_relationships`, `project_decisions`, and `conflicts`.
2. **Epistemic Safety:** Assistant-generated suggestions **never** auto-promote to `active` (`_determine_initial_status()` assigns `proposed` or `pending_review`).
3. **Silent Overwrite Prevention:** Contradictions against active memories or `project_decisions` create `conflicts` and `conflicted` candidates without mutating active knowledge.
4. **Full Source Provenance:** Every created or consolidated memory maintains `memory_sources` links referencing `provider`, `origin`, `conversation_id`, `message_id`, and `ingestion_event_id`.

---

## 2. Provider-Independent Ingestion Schema

`IngestionInput` ([ingestion.py](file:///d:/Work/combined%20workspace/packages/contracts/src/combined_ws_contracts/ingestion.py)) normalizes eight event types across `chatgpt`, `claude`, `gemini`, and `other`:
- `user_prompt`
- `assistant_response`
- `approved_decision`
- `requirement`
- `task`
- `technical_artifact`
- `manual_memory`
- `imported_conversation`

Each event carries `origin` (`native_observed`, `explicit_import`, `api_controlled`, `manual_submission`), `idempotency_key`, `sequence_num`, and `revision` (supporting edited messages without double-counting `conversation.message_count`).

---

## 3. 16-Step Ingestion & Consolidation Pipeline

### Stage A — Ingestion (`MemoryIngestionService`)
1. **Input Validation:** Strict Pydantic v2 `extra="forbid"` + `reject_mongo_operators()` NoSQL guard.
2. **Permission & Consent Checks:** `TenantScope` write-role/project/branch verification + `ConsentGuard` checking active `consent_records` (`granted=True, revoked_at=None`).
3. **Content Normalization:** Unicode NFKC + line-ending normalization (`normalize_content()`).
4. **Sensitive-Data Handling:** Redacts API keys (`sk-`, `sk-ant-`, `AIza`, `AKIA`), Bearer tokens, and private key blocks (`redact_sensitive_content()`) prior to persistence and extraction.
5. **Idempotent Event Persistence:** `ConversationRepository.record_ingestion_idempotent()` deduplicates repeated `(workspace_id, provider, idempotency_key)` submissions; persists message revisions (`messages`) and creates a queued extraction `sync_jobs` + `sync_events` pair.

### Stage B — Extraction & Consolidation (`MemoryConsolidationEngine`)
6. **Structured Memory Extraction:** `LLMStructuredMemoryExtractor` calls any `LLMProvider` and validates JSON strictly against `StructuredExtractionOutput` (malformed output raises `ExtractionValidationError`).
7. **Memory Classification:** Classifies candidates across all 10 `MemoryCategory` types (`episodic`, `semantic`, `procedural`, `project`, `branch`, `decision`, `working`, `artifact`, `preference`, `relationship`).
8. **Scope Assignment:** Resolves `workspace`, `project`, `branch`, or `conversation` scope within verified project/branch boundaries.
9. **Exact & Semantic Duplicate Detection:** Matches canonical `content_hash` and cosine similarity (`>= 0.92`) within matching `(embedding_model_id, embedding_version)` spaces; duplicates consolidate into `memory_sources` rather than spawning redundant active records.
10. **Contradiction Detection:** Checks `decision_key` collisions against active `project_decisions` and invokes `ContradictionDetectorAdapter` against active memories, creating `conflicts` and `contradicts` relationships.
11. **Version Management:** Writes initial `MemoryVersionDoc` (`version=1`) and increments monotonic versions on every content/status mutation.
12. **Relationship Extraction:** Validates target `memory_id` exists in the same workspace/project before storing `MemoryRelationshipDoc` edges.
13. **Confidence & Approval State:** Persists confidence (`0.0–1.0`) and forces `proposed` / `pending_review` unless explicitly user-confirmed via authorized manual/decision submission.
14. **Embedding Generation:** Generates vectors via `EmbeddingProvider` tagged with provider, model, dimensions, version, and `source_content_hash`.
15. **Index Updates:** Marks `indexing_status="indexed"` (or `"failed"` gracefully if embedding fails) and notifies `IndexUpdater`.

### Stage C — Governance, Retries & Dead-Letter (`MemoryGovernanceService` & `ExtractionJobProcessor`)
16. **Retry & Dead-Letter Handling:** `ExtractionJobProcessor` tracks attempts on `sync_jobs`, schedules exponential backoff via `compute_retry_countdown()`, routes exhausted jobs (`attempt_count >= max_attempts`) to `dead_letter`, and supports recovery via `requeue_dead_letter_job()`.
- **Explicit Governance Workflows:** `submit_for_review()`, `approve_memory()`, `reject_memory()`, `supersede_memory()`, `resolve_conflict()` (`accept_new`, `keep_existing`, `merge`, `scope_split`), and `delete_memory()` (cascading deletion + `audit_logs`), all guarded by optimistic concurrency (`expected_version`).
