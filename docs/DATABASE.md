# Combined WS — Database Architecture (`docs/DATABASE.md`)

**Document Version:** 1.0.0  
**Last Updated:** 2026-11-29  
**Phase:** Phase 04 — MongoDB Collections, Document Schemas, Indexes and Persistent Storage  
**Related Docs:** [MONGODB_SCHEMA.md](file:///d:/Work/combined%20workspace/docs/MONGODB_SCHEMA.md), [MONGODB_INDEXES.md](file:///d:/Work/combined%20workspace/docs/MONGODB_INDEXES.md), [DECISIONS.md](file:///d:/Work/combined%20workspace/docs/DECISIONS.md)  

---

## 1. Primary Persistence Engine & Driver

Combined WS uses **MongoDB** as its sole primary operational, memory, full-text (`$search`), and vector similarity (`$vectorSearch`) database (`AGENTS.md` Sections 7 & 10; `ADR-001`).

- **Async Application Driver:** Official `pymongo.AsyncMongoClient` (`pymongo==4.20.2`), replacing deprecated `motor` (`EOL May 2026`).
- **Migrations & Admin Tooling:** `MongoClient` via [runner.py](file:///d:/Work/combined%20workspace/scripts/migrations/runner.py), [m0002_core_collections_and_indexes.py](file:///d:/Work/combined%20workspace/scripts/migrations/versions/m0002_core_collections_and_indexes.py), and [search_indexes.py](file:///d:/Work/combined%20workspace/scripts/indexes/search_indexes.py).
- **Explicitly Excluded:** PostgreSQL, `pgvector`, SQLAlchemy, Alembic, and separate standalone vector/graph databases.

---

## 2. Modeling Principles: Embedding vs. Referencing

1. **Bounded Embedding:** Small, strictly bounded metadata (e.g., `tags` max 32 strings, `ancestor_ids` depth ≤ 16, `providers_seen` max 4 providers, `purged_counts`) is embedded directly inside parent documents.
2. **Collection Referencing for Unbounded Entities:** `messages`, `ingestion_events`, `memory_versions`, `memory_sources`, `memory_embeddings`, `memory_relationships`, `sync_events`, and `audit_logs` live in dedicated referenced collections so no document grows unboundedly toward MongoDB's 16 MB BSON limit.
3. **Immutable Source Events vs. Versioned Knowledge:**
   - Raw captured turns (`messages`, `ingestion_events`) are stored separately from extracted knowledge (`memories`, `project_decisions`).
   - Extracted knowledge tracks immutable history in `memory_versions` and provenance links in `memory_sources`, subject to verifiable `deletion_requests` cascading purges.

---

## 3. Application-Level Tenant Isolation & Referential Integrity

Because MongoDB does not provide relational foreign-key constraints or PostgreSQL-style row-level security (RLS):

1. **Mandatory `TenantScope`:** Defined in [tenant_guard.py](file:///d:/Work/combined%20workspace/apps/api/app/db/tenant_guard.py) and enforced by [base.py](file:///d:/Work/combined%20workspace/apps/api/app/repositories/base.py). Every query injects `workspace_id`, enforces `allowed_project_ids` / `allowed_branch_ids` when restricted, and rejects viewer mutations.
2. **NoSQL Injection Prevention:** `reject_mongo_operators()` rejects any untrusted filter/update keys beginning with `$`.
3. **Cross-Tenant Reference Prevention:** [domain.py](file:///d:/Work/combined%20workspace/apps/api/app/repositories/domain.py) verifies parent/target existence **inside the caller's `TenantScope`** before inserting child records (`branches`, `conversations`, `messages`, `memory_sources`, `memory_relationships`, `provider_*_mappings`), blocking cross-tenant links and branch dependency cycles.
4. **Least-Privilege Separation:** Database access occurs exclusively server-side (`apps/api`, Celery workers, migration scripts); browsers and AI models never receive MongoDB URIs.

---

## 4. Concurrency, Idempotency & Transactions

- **Optimistic Concurrency Control:** `projects`, `branches`, `memories`, `memory_versions`, and `project_decisions` carry a monotonic `version: int`. Mutations via `_update_with_version()` match `{"_id": id, "workspace_id": wid, "version": expected_version}` with `$inc: {"version": 1}` and raise `ConcurrencyConflictError` on stale writes.
- **Idempotency Keys:** `ingestion_events`, `sync_jobs`, and `deletion_requests` enforce unique `(workspace_id, ..., idempotency_key)` indexes and idempotent lookup-or-insert behavior.
- **Multi-Document Transactions:** [transactions.py](file:///d:/Work/combined%20workspace/apps/api/app/db/transactions.py) wraps `async with client.start_session() as session, await session.start_transaction():` for atomic multi-collection writes (`memories` + `memory_versions` + `memory_sources`, conflict creation, and deletion cascades) on replica-set deployments (`mongodb/mongodb-atlas-local` or MongoDB Atlas).
- **Silent Overwrite Prevention:** `MemoryRepository.propose_decision_update()` checks for an `active` `project_decision` with the same `decision_key`; if found, the incoming proposal is saved as `conflicted` alongside a `conflicts` record while the existing `active` decision remains untouched.

---

## 5. Soft-Revocation-First Deletion & Demo Seed

- **Deletion Lifecycle:** `GovernanceRepository.execute_memory_deletion()` immediately marks the authoritative `memories` record `deleted` (and `memory_embeddings` `revoked`) so RAG post-index revalidation blocks retrieval instantaneously, then purges `memory_embeddings`, `memory_sources`, `memory_versions`, `memory_relationships`, and `memories`, recording a completed `deletion_requests` document and `audit_logs` entry.
- **Seed Data:** [seed_demo.py](file:///d:/Work/combined%20workspace/scripts/seed/seed_demo.py) idempotently seeds `ws_demo_org` and unified project `proj_sw_dev` (`Software Development`) spanning `br_arch` (ChatGPT), `br_backend` + `br_backend_auth` (Claude), and `br_frontend` (Gemini) with conversations, messages, memories, versions, sources, embeddings metadata, relationships, decisions, consent records, and audit logs.
