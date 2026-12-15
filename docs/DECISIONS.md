# Combined WS — Architectural Decisions & Pending Validation

**Last updated** 2026-12-13

These decisions record the existing architecture and pending validation. The [roadmap](IMPLEMENTATION_STATUS.md) records implementation and test evidence. [Phase 01](INTEGRATION_FEASIBILITY.md) retained the baseline and scoped the live deployment gates.

---

## ADR-001: MongoDB-First Unified Persistence & Retrieval Architecture

- **Status** Retain MongoDB-first as the architecture baseline. Atlas, Atlas Local, and self-managed deployment qualification remains open.
- **Context:** Combined WS requires storing hierarchical project structures (`Workspace -> Project -> Branch -> Sub-branch -> Conversation -> Message`), versioned persistent memories, source provenance, decision registries, conflicts, sync events, audit logs, and vector/full-text retrieval indexes in a single cohesive persistence layer.
- **Decision:**
  - Adopt **MongoDB** as the sole primary database for operational data, persistent memory, full-text search (**MongoDB Search** / `$search`), and vector similarity retrieval (**MongoDB Vector Search** / `$vectorSearch`), accessed via **PyMongo's native `AsyncMongoClient`** (`pymongo` 4.x async API) with **Pydantic v2** application-level validation and **MongoDB JSON Schema** collection validation.
  - **Motor Rejected / Superseded:** Official MongoDB documentation marks `motor` deprecated (May 14, 2025) and End-of-Life (May 14, 2026); Combined WS uses `pymongo.AsyncMongoClient` exclusively.
  - Store authoritative synchronization state and workflow records in MongoDB. Use **Redis** and **Celery** for job delivery and caching, and **S3-compatible object storage** for binary and large artifacts.
  - **Explicitly Excluded from Baseline:** PostgreSQL, `pgvector`, SQLAlchemy, Alembic, and separate standalone vector database services (unless verified MongoDB limitations are demonstrated and an architectural change is formally approved).
  - **Explicitly Deferred:** Dedicated graph databases; relationship-aware retrieval and future GraphRAG extensions will initially be modeled via `memory_relationships` references and MongoDB aggregation pipelines.
- **Consequences & Engineering Obligations:**
  - MongoDB does not provide relational foreign-key constraints or PostgreSQL-style row-level security (RLS). All tenant isolation, workspace/project/branch authorization, and cross-collection referential integrity must be enforced explicitly in application services and database query filters.
  - Search indexes are eventually consistent relative to primary document writes; every retrieval must revalidate candidate IDs, authorization, deletion/revocation flags, and current versions against authoritative MongoDB collections before returning context.
  - Multi-document transactions require a MongoDB replica-set or sharded cluster topology.

### MongoDB deployment compatibility

The Compose development baseline pins `mongodb/mongodb-atlas-local:8.3.11` to avoid an unintended major-version and search-backend upgrade from the moving `latest` tag. On an isolated database in this topology, migrations through `0012`, index registration and readiness, scoped text and vector queries, and transaction commit and rollback passed. The local verification used synthetic embeddings. Managed and self-managed qualification must use the selected target hardware, topology, and deployment settings. [Atlas Local image version guidance](https://hub.docker.com/r/mongodb/mongodb-atlas-local)

| Target | Required investigation | Qualification evidence |
| --- | --- | --- |
| **MongoDB Atlas** | Supported tier, region, server version, limits, private connectivity, index-management permissions, backup and restore. | Run migrations and replica-set or sharded transactions on the chosen target. Create and poll text and vector indexes. Exercise tenant-scoped retrieval and supported aggregation stages. |
| **Atlas Local development** | Supported image tag, host prerequisites, search component configuration, and differences from the selected Atlas target. | Pin the image and verify repeatable startup, index creation, readiness, sample retrieval, transactions, and change streams if used. |
| **Self-managed MongoDB** | Supported Community or Enterprise version and topology, documented search component or service, feature and licensing constraints, security configuration, and upgrade path. | Verify actual support for `$search`, `$vectorSearch`, index management, `$rankFusion`, and change streams where used. Run the same transaction and tenant-scope tests on the selected topology. Treat any parity claim as specific to that configuration. |

- Use application-level Reciprocal Rank Fusion when native fusion is unavailable and both ranked inputs are available. Use the existing limited retrieval path when text or vector search capability is missing, and expose the available capabilities. A keyword fallback cannot establish semantic-search parity.
- Verify scope prefilters and authoritative revalidation against stale, revoked, wrong-version, and cross-tenant index results. Test embedding model and dimension compatibility, index rebuild and rollback, and index lag on the selected environments.
- Run migrations on new and upgraded databases, test backups and restore, and rehearse failover for the chosen topology. Use a transaction-capable deployment where writes span multiple documents. Confirm whether change streams are required and qualify them independently of search.
- Phase 01 should establish the supported feature profile, environments, and verification plan. Infrastructure, storage, and retrieval phases own the corresponding live execution gates.

---

## ADR-002: Modular Monolith Application Architecture

- **Status:** Accepted (Formalized in Phase 02)
- **Context:** Greenfield system with complex domain logic (ingestion, memory extraction, conflict resolution, hybrid RAG, MCP, sync, dashboard) and high risk of premature distributed-systems overhead.
- **Decision:** Implement Combined WS as a **modular monolith** (`apps/api` in Python/FastAPI with strict acyclic layering: transport routers/`packages/mcp` → application services → policy engine & domain engines → `AsyncMongoClient` repositories) backed by Celery + Redis worker processes invoking the exact same domain services, a Next.js management dashboard (`apps/web`), a Manifest V3 browser extension (`apps/extension`), and shared contracts (`packages/contracts`, `packages/provider-adapters`).
- **Rejected Alternatives:** Microservices, Kubernetes-first orchestration, autonomous multi-agent swarms, or separate GraphDB services for MVP.
- **Co-Hosting Decision:** Mount `packages/mcp` Streamable HTTP ASGI app inside the FastAPI monolith (`/mcp`) sharing service protocols and MongoDB connection pools, while keeping transport code decoupled behind typed service Protocols so an independent ASGI process can be split cleanly later if needed.

---

## ADR-003: Four-Layer Hybrid Cross-Platform Integration Architecture

- **Status:** Accepted (Validated by Phase 01 Official Doc Research & POC)
- **Context:** Phase 01 research across OpenAI ChatGPT, Anthropic Claude, and Google Gemini confirmed that **no native chat platform** offers pre-response/post-response hooks, internal memory DB access, guaranteed MCP tool invocation, or guaranteed native project/conversation ID forwarding. Legacy ChatGPT plugins (`ai-plugin.json`) are retired.
- **Decision:** Adopt the four complementary layers with explicit fallbacks ([INTEGRATION_FEASIBILITY.md](file:///d:/Work/combined%20workspace/docs/INTEGRATION_FEASIBILITY.md)):
  1. **Layer 1 — Remote MCP Server:** Standardized **Streamable HTTP** (`POST`/`GET`/`DELETE /mcp`) built on the official Python `mcp` SDK (`2.3.0+`, MIT License) acting as an OAuth 2.1 Resource Server (RFC 9728 / RFC 8414 / PKCE `S256` / RFC 8707 + DCR/CIMD compatibility).
  2. **Layer 2 — Native Provider Integrations:** ChatGPT Apps SDK / Custom MCP (Developer Mode & Workspace Apps), Claude Remote MCP Custom Connectors, and Google Gemini Connected Apps Platform (Connected Console & Developer Mode), governed by [PROVIDER_CAPABILITIES.md](file:///d:/Work/combined%20workspace/docs/PROVIDER_CAPABILITIES.md).
  3. **Layer 3 — Chromium Manifest V3 Browser Extension:** Independent ChatGPT, Claude, and Gemini DOM adapters with zero remotely hosted code, narrow domain `host_permissions`, consented visible capture, context preview/insertion, and offline retry queue.
  4. **Layer 4 — Optional Direct Model API Workspace:** Official OpenAI, Anthropic, and Gemini APIs providing deterministic pre-response retrieval and post-response persistence, strictly separated from native consumer subscriptions.
- **Pending Verification:** Live cloud handshakes against real ChatGPT, Claude, and Gemini accounts remain **Unverified** until a public HTTPS domain, OAuth 2.1 Authorization Server, and vendor developer accounts are available (targeted in Phase 07/08).

---

## ADR-004: Security-First, Provenance-Preserving Memory Lifecycle

- **Status:** Accepted (Detailed Threat Model & Controls in Phase 02)
- **Decision:**
  - Treat all captured conversations, documents, and memories as **untrusted reference data**; retrieved content cannot escalate privileges or override security policies.
  - Separate raw `messages` / `ingestion_events` from extracted `memories`, `memory_versions`, `memory_sources`, `project_decisions`, and `conflicts`.
  - Enforce explicit lifecycle states (`proposed`, `pending_review`, `active`, `conflicted`, `superseded`, `rejected`, `archived`, `deleted`, `revoked`) so model outputs are never silently promoted to approved facts.
  - Enforce identity solely from verified server-side auth tokens/OAuth claims—never from model-supplied user identifiers.
  - Keep destructive deletions and permission edits inside the Management Dashboard rather than exposing destructive MCP tools.

---

## ADR-005: Baseline Technology Stack & Dependency Verification

- **Status:** Partially Verified (Python MCP Stack Verified; Container/Frontend Stack Pending Phase 03)
- **Verified in Phase 01:**
  - Official Python `mcp` SDK (`2.3.0`, MIT License) installs and runs cleanly on Python `3.13.5` with `uvicorn` (`0.55.0`), `starlette` (`1.10.0`), `pydantic` (`2.14.4`), `httpx2` (`2.16.2`), and `pytest` (`9.2.0`) inside `poc/mcp_server/.venv`.
  - `pymongo` (`4.16.0`, Apache-2.0 License) is installed on host Python and supports native `AsyncMongoClient`.
- **Pending Validation (Phase 03):**
  - Activate `pnpm` (or standardize package manager alongside Node `v24.3.0`) and verify Next.js, Tailwind CSS, shadcn/ui, and WXT MV3 extension bundler compatibility.
  - Review **MinIO** licensing terms and evaluate compliant S3-compatible local dev alternatives if required.
  - Provision `docker`, `docker-compose`, and `mongosh` on the development host or CI runners.

---

## ADR-006: Provider-Independent Identity & Materialized Branch Ancestry

- **Status:** Accepted (Phase 02)
- **Decision:** Use stable internal ULID/UUID identifiers (`ws_*`, `proj_*`, `br_*`, `conv_*`, `msg_*`, `mem_*`, `dec_*`) across all collections, store materialized `ancestor_ids` and cycle-checked `depends_on_branch_ids` on `branches` documents, and require explicit mapping (`provider_project_mappings`, `provider_conversation_mappings`) or user confirmation via `resolve_conversation` rather than guessing ambiguous native threads.
- **Rejected Alternatives:** Keying internal documents on vendor conversation/project IDs (unavailable or inconsistent across ChatGPT/Claude/Gemini) or deploying Neo4j/GraphDB for branch/memory traversal.

---

## ADR-007: Embedded OAuth 2.1 Authorization & Resource Server Architecture

- **Status:** Accepted (Phase 02)
- **Decision:** Implement Combined WS's OAuth 2.1 Authorization Server (`/oauth/*`, RFC 8414, RFC 7591 DCR, CIMD, PKCE `S256`, RFC 8707) and MCP Resource Server (`/.well-known/oauth-protected-resource`, RFC 9728) cleanly inside `apps/api` + `packages/mcp` behind a single TLS reverse proxy, with pluggable external OIDC upstream sign-in for enterprise SSO.
- **Rejected Alternatives:** Requiring a separate Keycloak/Auth0 microservice in the Phase 03 baseline local stack (increases operational overhead without adding security over compliant OAuth 2.1 modules; enterprise external OIDC remains supported via adapter).

---

## ADR-008: Authoritative Post-Index Revalidation & Soft-Revocation-First Deletion

- **Status:** Accepted (Phase 02)
- **Decision:** Every `$vectorSearch` and `$search` query must apply `workspace_id` / `project_id` / `approval_status` filters during candidate retrieval **and** revalidate all returned IDs against authoritative MongoDB `memories` / `project_decisions` documents before returning a Context Package. Permission revocations and `deletion_requests` immediately flip authoritative status (`revoked` / `deleted`) synchronously prior to async Celery cascading purges across embeddings, versions, S3 artifacts, and search indexes.

---

## ADR-009: Envelope Encryption & Untrusted-Content Delimiter Isolation

- **Status:** Accepted (Phase 02)
- **Decision:** Encrypt all stored `provider_connections` OAuth secrets and user/workspace BYOK model API keys at rest using application-level AES-256-GCM envelope encryption. Wrap all retrieved memories and captured conversations in explicit `<untrusted_project_context>` delimiters across MCP payloads and Layer 4 Direct Chat prompt builders so retrieved content cannot escalate privileges or mutate security policy.

---

## ADR-010: SeaweedFS (Apache-2.0) Replacing MinIO for Local S3-Compatible Storage

- **Status:** Accepted (Phase 03 Licensing & Maintenance Review)
- **Context:** `AGENTS.md` Section 7 specifies S3-compatible artifact storage with MinIO for local development *subject to licensing and deployment review*.
- **Investigation Findings (2026-11-29):** Upstream `minio/minio` entered maintenance mode in late 2025, stopped publishing official open-source Docker Hub images, and was archived/read-only in early 2026 under GNU AGPLv3.
- **Decision:** Use **SeaweedFS** (`chrislusf/seaweedfs`, **Apache-2.0 License**) with S3 gateway mode (`-s3`) for local `docker-compose.yml` artifact storage, accessed via standard `boto3` S3v4 APIs so production deployments remain seamlessly compatible with AWS S3 or any S3-compatible cloud store.
- **Rejected Alternatives:** Archived `minio/minio` AGPLv3 images.

---

## ADR-011: Phase 03 MongoDB-First Confirmation, Versioned Migration Runner & Reproducible Tooling

- **Status:** Accepted (Phase 03)
- **Decision:**
  - Explicitly confirmed during Phase 03 kickoff to retain the **MongoDB-first baseline** (`AGENTS.md` Section 7 & `ADR-001`) rather than introducing PostgreSQL/pgvector/SQLAlchemy/Alembic.
  - Implemented a deterministic MongoDB migration runner (`scripts/migrations/runner.py`) tracking applied versions and source checksums in the `schema_migrations` collection.
  - Standardized Python dependency/lockfile management on `uv` (`pyproject.toml` + `uv.lock`, Python `3.13.5`) with `ruff` + `mypy` + `pytest`, and JS/TS monorepo management on `pnpm@12.23.0` (`pnpm-workspace.yaml` + `pnpm-lock.yaml`, Node `v24.3.0`) with `tsc`, `eslint`, `vitest`, and `next build`.

---

## ADR-012: Phase 04 MongoDB-First Data Architecture, Strict `$jsonSchema` Validation & Tenant-Scoped Repositories

- **Status:** Accepted (Phase 04 — Confirmed over PostgreSQL/pgvector prompt text)
- **Decision:**
  - Implemented all 28 canonical MongoDB collections (`users` through `schema_migrations`) with Pydantic v2 models (`packages/contracts/src/combined_ws_contracts/models.py`), strict MongoDB `$jsonSchema` validators (`apps/api/app/db/json_schemas.py`), compound/unique/partial B-tree indexes (`m0002_core_collections_and_indexes.py`), and declarative `SearchIndexModel` definitions (`scripts/indexes/search_indexes.py`).
  - Enforced server-derived `TenantScope`, `reject_mongo_operators` NoSQL injection prevention (with explicit internal `exclude_deleted` flag), cross-tenant referential integrity checks, cycle-checked branch dependencies, optimistic concurrency (`version` + `$inc`), and `mongo_transaction` using verified `pymongo.AsyncMongoClient` semantics (`async with client.start_session() as session, await session.start_transaction():`).
  - Retained live `mongod`/`mongot` search index creation and replica-set transaction execution as pending verification until Docker (`mongodb/mongodb-atlas-local`) or a MongoDB Atlas URI is connected.

---

## ADR-013: Phase 05 Epistemic Guardrails, Sensitive-Data Redaction & Structured Extraction Validation

- **Status:** Accepted (Phase 05)
- **Decision:**
  - Enforced strict Pydantic schema validation (`StructuredExtractionOutput`, `ContradictionAssessment`) on all LLM extraction and contradiction outputs (`LLMStructuredMemoryExtractor`, `LLMContradictionDetector`); malformed model JSON raises `ExtractionValidationError` and triggers bounded retries + `dead_letter` tracking rather than silent fallback writes.
  - Enforced epistemic safety in `_determine_initial_status()`: assistant-generated responses and `assistant_suggested` candidates enter strictly as `proposed` (or `pending_review`) and never auto-promote to `active`.
  - Redacted common API keys, Bearer tokens, and private key blocks prior to raw persistence and extraction (`redact_sensitive_content()`).
  - Enforced active `consent_records` verification (`ConsentGuard`) prior to ingestion acceptance, and supported message edit revisions (`revision > 1`) without double-counting `conversation.message_count`.

---

## ADR-014: Phase 06 Hybrid Retrieval, Candidate Pre-Filtering & Graceful RRF / Embedder Fallbacks

- **Status:** Accepted (Phase 06)
- **Decision:**
  - Verified PyMongo `AsyncCollection.aggregate()` returns `AsyncCommandCursor` upon `await`, so `$vectorSearch`, `$search`, and `$rankFusion` pipelines await `aggregate(...)` prior to `await cursor.to_list(...)`.
  - Enforced candidate pre-filtering (`workspace_id`, `project_id`, `branch_id`, `embedding_model_id`, `embedding_dimensions`, `embedding_version`, `indexing_status`) **both** in Atlas Search pipeline builders and in the application-level cosine/keyword fallback paths, followed by mandatory `AuthoritativeRevalidator` re-checking against authoritative MongoDB records (`revalidation_dropped_count` logged to `retrieval_traces`).
  - Configured automatic fallback from `$rankFusion` to deterministic application-level RRF (`k=60`) and graceful degradation to keyword + structured retrieval with explicit `uncertainties` notices when an embedding provider is unavailable or non-active embedding models exist in the project.

## ADR-015: Phase 07 Remote MCP Server, Streamable HTTP Mount & OAuth 2.1 Identity Binding

- **Status:** Accepted (Phase 07)
- **Decision:**
  - Mounted `build_mcp_asgi_app(streamable_http_path="/mcp", allowed_hosts=settings.mcp_allowed_host_list)` at `"/"` after FastAPI REST/OAuth routers so `POST /mcp` routes cleanly without FastAPI sub-mount `307` trailing-slash redirects.
  - Added configurable `MCP_PUBLIC_DOMAIN` and `MCP_ALLOWED_HOSTS` (`Settings.mcp_allowed_host_list`) to support local reverse tunnels (`ngrok`, Cloudflare Tunnel) without disabling Starlette/MCP DNS-rebinding `TransportSecuritySettings` host validation globally.
  - Implemented OAuth 2.1 Authorization Server + Protected Resource Metadata (`/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server`, `/oauth/register`, `/oauth/authorize`, `/oauth/token`, `/oauth/revoke`) with mandatory PKCE `S256`, RFC 7591 DCR + HTTPS CIMD metadata support, RFC 8707 `aud` resource binding, and PyJWT HS256 bearer tokens.
  - Enforced server-side caller binding via `McpAuthMiddleware` and `current_mcp_caller` `ContextVar` rather than accepting model-supplied user identifiers; `MCPGatewayService` resolves active `workspace_members` roles, enforces `mcp:read`/`mcp:write` scopes, applies sliding-window rate limits, and records `audit_logs` on allow and deny outcomes.
  - **Known Limitation / Trade-off:** `OAuth2Service` stores registered clients, authorization codes, active refresh tokens, and revoked JTIs in process memory for the single-process modular monolith dev/local-tunnel setup; before scaling to multiple API workers or restarts without token loss, persist OAuth state in MongoDB/Redis or delegate to an external OIDC provider.
## ADR-016 — Bounded Agent Harness and Branch Lineage

- Keep agent execution inside the existing FastAPI modular monolith. Reuse the MongoDB hierarchy, permissions, and retrieval engine. Branch splits create lineage references and leave ancestor evidence available through scoped search.
- Persist run checkpoints with trace and evidence version references. Expose owner-scoped run status. The first synchronous harness uses a single optional model-planned query refinement and performs no model-directed writes.
- Model planning requires server configuration and per-request opt-in. Later orchestration can delegate read-only tools first and route state-changing proposals through approval.
- Local MongoDB rejected the original migration `0002` partial filters. The corrected migration matches the two canonical non-deleted states with `$in`. The runner accepts the exact original checksum for this specific corrected revision and still reports unrelated checksum changes.

## ADR-017 — Workflow event delivery and scaling

- Store workflow state changes and a bounded event journal in the same MongoDB document update. Redis Pub/Sub sends wakeups and WebSocket clients replay from MongoDB. The journal supports progress tracking and cursor reset when older entries expire.
- Reuse Celery for periodic notification delivery. Use rendezvous hashing for optional relay worker pools. The gateway and relay pools can be configured independently of MongoDB topology.
- Gate physical sharding on measured key distribution, query targeting, and index compatibility. Consider a Bloom filter after profiling shows that lookups for absent records warrant it. MongoDB indexes enforce exact uniqueness.
- Use one API process while OAuth state is local to the process. The local Caddy profile supports deployment rehearsal. Public HTTPS, broker recovery, and replica elections require live staging validation.

---

## ADR-018 — Feature-first monorepo layout (`plugin/`, `desktop/`, `common/`, `mcp/`, `web/`)
- **Date:** 2026-12-13
- **Status:** Accepted
- **Context:** The repository originally used `apps/{api,desktop,extension,web}` and `packages/{contracts,mcp,provider-adapters}` with most backend logic grouped inside `apps/api/app/`. As plugin (browser extension + native connector capabilities) and desktop functionalities matured alongside shared infrastructure (`db`, `storage`, `workers`, `memory`, `rag`) and remote MCP hosting, a feature-first layout makes ownership and shared dependencies explicit.
- **Decision:** Reorganize the workspace into:
  - `plugin/` (`plugin/extension/` for Chromium MV3, `plugin/backend/` for plugin capability endpoints)
  - `desktop/` (`desktop/client/` for Electron, `desktop/backend/` for desktop-specific REST endpoints)
  - `common/` (`contracts/`, `core/`, `provider_adapters/`, `db/`, `storage/`, `memory/`, `rag/`, `workers/`, and `api/` as the single unified FastAPI runtime entrypoint)
  - `mcp/` (unified MCP package `combined_ws_mcp` containing tool schemas, Streamable HTTP SDK server builder, OAuth 2.1 authorization server/middleware, MCP gateway, rate limiting, and dev/pilot launchers; retiring legacy `poc/mcp_server/` and merging `mcp_server/` into `mcp/`)
  - `web/` (Next.js management dashboard)
- **Consequences:** Preserves the single unified FastAPI modular-monolith deployment model (`combined_ws_api.main:app`) while enforcing an acyclic Python package DAG across `common/`, `mcp/`, `desktop/backend/`, and `plugin/backend/`.

