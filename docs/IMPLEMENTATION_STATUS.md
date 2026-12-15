# Combined WS — Implementation Status & Development Roadmap

**Last updated** 2026-12-13  
**Governance status** Phases 00–03 complete for the scoped requirements, architecture, and local development baseline. Phase 04 database deployment qualification is in progress. Signed-in provider qualification remains a Phase 08 acceptance gate.  
**Repository baseline** Existing implementation spans multiple phases. The current roadmap below records each phase's evidence and remaining gate. Earlier completion labels, paths, tool counts, and test results are retained as historical records.

### Initialization inventory

- The workspace already contains the full master instructions in `AGENTS.md`. The active layout is `common/` for FastAPI, persistence, retrieval and workers, `mcp/` for the connector, `desktop/` for Electron and desktop endpoints, `plugin/` for Chromium and plugin endpoints, and `web/` for Next.js. Migration, indexing, seed, CI and Compose files are present.
- Existing code includes scoped MongoDB repositories, migrations `0001–0012`, consent-aware memory ingestion, hierarchical retrieval, an optional graph-assisted flow, strict evidence retrieval, OAuth/MCP, and versioned handoffs with an empty Electron child-chat flow.
- The Web home provides health and system information. The Electron and Chromium clients have pilot workflows. Live signed-in ChatGPT, Claude, and Gemini acceptance, live MongoDB Search and Vector Search qualification, and production deployment remain open.
- This review ran the existing Python suite (**56 passed**) and Electron and Chromium package suites (**2 passed each**, including the Chromium build). These results cover repository regression behavior. Earlier local MongoDB and HTTPS test-client checks are recorded below. No new provider, search-topology, or deployment acceptance tests were run.
- This directory has no Git metadata discoverable by Git. The inventory is based on the working files and recorded verification. No dependencies were installed and no application code or infrastructure was changed.

### Phase 01 results

The first pilot targets an engineering team or agency and uses a source-backed ChatGPT-to-Claude handoff, with Gemini qualified separately. Reviewed current official provider, MCP, Chrome, and MongoDB documentation. Updated the PRD, capability matrix, acceptance criteria and integration feasibility. The existing Python regression suite passed 56 tests, including local OAuth and Streamable HTTP MCP behavior. Phase 01 passes the requirements and local protocol gates. [Phase 01 evidence and conditions](INTEGRATION_FEASIBILITY.md#evidence-and-next-gates)

Before live provider acceptance, identify eligible test accounts, a stable HTTPS endpoint, and an isolated workspace with synthetic data. Before MongoDB qualification, select candidate Atlas and self-managed topologies, supported local search infrastructure, and an embedding model and dimensions. Agree on the minimum acceptable feature profile and retrieval behavior when search capability is limited. These are inputs and later test requirements. Access to all environments is unnecessary to start requirements and feasibility work. See [MongoDB decision and open validation](DECISIONS.md#mongodb-deployment-compatibility).

---

## 1. Historical Phase Summaries

- **Phase 00 (Initialization):** Completed `AGENTS.md`, initial `docs/IMPLEMENTATION_STATUS.md`, and `docs/DECISIONS.md`.
- **Phase 01 (Product Requirements & Integration Feasibility):** Completed full PRD, measurable acceptance criteria, researched capability matrix across ChatGPT / Claude / Gemini / MCP / Chrome MV3, explicit fallback architecture, and an isolated minimal Remote MCP POC (`poc/mcp_server/`) verified locally over Streamable HTTP via Pytest (`2 passed`). Live vendor cloud integrations remain **Unverified** pending vendor accounts and public HTTPS hosting.
- **Phase 02 (Complete System Architecture):** Completed formal modular monolith architecture, component boundaries & typed interfaces, REST & MCP contracts, 20-step hierarchical hybrid RAG & memory extraction pipelines, 7 behavioral sequence diagrams, guaranteed vs. best-effort consistency matrix, security/privacy/deletion threat model (`docs/SECURITY.md`), and `ADR-002`/`ADR-006`–`ADR-009` in `docs/DECISIONS.md`.
- **Phase 03 (Repository & Development Infrastructure):** Initialized full Python (`uv.lock`) + JS/TS (`pnpm-lock.yaml`) monorepo with `apps/api`, `apps/web`, `apps/extension`, `packages/contracts`, `packages/mcp`, `packages/provider-adapters`, `infrastructure/`, `scripts/migrations/`, `.github/workflows/ci.yml`, `docker-compose.yml` (`mongodb/mongodb-atlas-local`, `redis`, `chrislusf/seaweedfs` S3), `docs/DEV_SETUP.md`, and `README.md`. Verified `ruff`, `mypy`, `pytest` (5/5), `pnpm typecheck`, `pnpm lint`, `pnpm test` (3/3), and `next build`. Live container boot (`docker compose up`) and live MongoDB/Redis/S3 connections remain **Unverified** pending Docker Desktop or Atlas URI.
- **Phase 04 (MongoDB Collections, Document Schemas, Indexes & Persistent Storage):** Implemented all 28 collections (`m0002_core_collections_and_indexes.py`), Pydantic v2 models, `$jsonSchema` validators, Search/Vector Search `SearchIndexModel` specs (`scripts/indexes/search_indexes.py`), `TenantScope` & `BaseTenantRepository` + domain repositories (`HierarchyRepository`, `ConversationRepository`, `MemoryRepository`, `GovernanceRepository`), `mongo_transaction`, cross-platform seed (`scripts/seed/seed_demo.py`), and `docs/DATABASE.md`, `docs/MONGODB_SCHEMA.md`, `docs/MONGODB_INDEXES.md`. Verified `ruff`, `mypy` (36 files), and `pytest` (`11 passed` using `mongomock` + doubles). Live `mongot` index creation and replica-set transactions remain **Unverified** pending Docker/Atlas.
- **Phase 05 (Memory Ingestion & Intelligence Engine):** Implemented `IngestionInput` & structured extraction contracts, `LLMStructuredMemoryExtractor` & `LLMContradictionDetector`, `ConsentGuard`, `normalize_content` / `redact_sensitive_content`, `MemoryIngestionService` (idempotency + message edit revisions), `MemoryConsolidationEngine` (exact/semantic deduplication, epistemic guardrails, contradiction detection, relationship extraction, embeddings), `MemoryGovernanceService` (submit/approve/reject/supersede/resolve-conflict/delete), `ExtractionJobProcessor` (retries + `dead_letter` + requeue), Celery task envelope, and `docs/MEMORY_ENGINE.md`. Verified `ruff`, `mypy` (47 files), and `pytest` (`15 passed` using `mongomock` + fake LLM/embedding adapters). Live external LLM/embedding APIs and live Celery/Redis/MongoDB execution remain **Unverified**.
- **Phase 06 (MongoDB Hierarchical Hybrid RAG Engine):** Implemented `RetrievalRequest` / `ContextPackage` contracts, `HierarchicalScopeResolver`, `MongoHybridRetriever` (`$vectorSearch`, `$search`, `$rankFusion` builders + RRF fallback), `AuthoritativeRevalidator`, `HierarchicalReranker` + `expand_relationships`, `ContextPackageAssembler`, `HierarchicalHybridRAGEngine` + `retrieval_traces`, and `docs/RAG_ENGINE.md`. Verified `ruff`, `mypy` (55 files), and `pytest` (`19 passed` using `mongomock` + deterministic embedder). Live `mongot` execution remains **Unverified** pending Docker/Atlas.
- **Phase 07 (Remote MCP Server):** Implemented `packages/mcp` (`protocols.py`, `server.py`) exposing all 16 canonical MCP tools with strict Pydantic (`extra="forbid"`) schemas over Streamable HTTP (`/mcp`), `OAuth2Service` + `/oauth/*` & `/.well-known/oauth-*` endpoints (PKCE `S256`, RFC 7591 DCR, CIMD HTTPS client IDs, RFC 8707 `aud` binding, PyJWT HS256 tokens, refresh rotation & revocation), `McpAuthMiddleware` (`401` + `WWW-Authenticate` `resource_metadata`, `ContextVar` caller identity), `MCPGatewayService` (`mcp:read`/`mcp:write` scopes, workspace RBAC, rate limiting, `audit_logs`), `MCP_PUBLIC_DOMAIN`/`MCP_ALLOWED_HOSTS` (`ngrok` tunnel host allowlist), and `docs/MCP_CONTRACT.md`. Verified `ruff`, `mypy` (63 files), and `pytest` (`21 passed`, including full Uvicorn Streamable HTTP tests for all 16 tools and security controls). Live `mongot`, `ngrok`, and vendor platform handshakes remain **Unverified**.

---

## 2. Sequential Development Roadmap

The first agentic backend slice adds authenticated branch run and split endpoints, bounded model-assisted retrieval, and MongoDB run checkpoints. See the [agentic workspace plan](ARCHITECTURE.md#13-agentic-workspace-implementation-plan) for the API, release gates, and remaining orchestration and product work.

Local MongoDB verification covered migrations through `0003` and a root → child → agent-run flow with checkpoint readback in an isolated database. The local server still reports `SearchNotEnabled`. The model planner was exercised through a test adapter.

Grounded answer generation now has an opt-in extractive mode with a bounded evidence and conversation packet, exact-quote verification, and version checks after model selection. Verification uses a test model adapter. Rolling conversation summaries and model-specific token counting remain pending.

Opt-in graph routing is available on MCP context retrieval and agent runs. It distinguishes continuations, related work, unresolved references and no verified match. The first slice dispatches read-only workers to exact authorized memory nodes, traverses one hop of MongoDB relationship records, and returns paths with visible endpoints. The current checkout's tests cover cross-provider fixtures, project discovery, branch grants and run trace persistence. Live provider, semantic routing and dynamic orchestration verification remain pending. See the [graph-based routing plan](ARCHITECTURE.md#14-cross-provider-continuation-and-graph-based-agent-routing).

The connected knowledge graph and agent plans now have an integrated first slice. Approved branch memories produce source-versioned graph projections. MCP and REST graph routing can follow shared derived concepts using scoped grants. Migration `0004` and the end-to-end flow passed local MongoDB checks. See the [connected plans](ARCHITECTURE.md#15-connected-knowledge-graph-and-agent-delivery-plans).

Plan 1 includes restartable reconciliation for approved memories and decisions, opt-in claim proposal review, source-linked conversation windows, direct extraction from authorized UTF-8 document chunks, and reviewed node aliases. Source version, consent and digest checks keep stale derived content out of reads. The source-window API is explicit, and raw candidates remain separate from approved memory. Live external model calls, object storage and periodic broker deployment remain unverified.

Plan 2 now includes persistent branch-specialist task graphs, dependency planning, concurrent ready waves, lease recovery, cancellation, reviewed evidence, explicit branch approvals and proposed memories through REST. The worker supports optional background dispatch. See [workflow execution](ARCHITECTURE.md#16-plan-2-workflow-execution) for API and deployment gates.

Migration `0007` was applied to local development MongoDB. An isolated live MongoDB check verified queued dispatch, durable branch results, grounded review and stale-source exclusion. Model planning and the write-approval flows were exercised in local API tests. Live provider, broker and transaction-backed proposal deployment remain unverified.

Optional Redis caching now covers query embeddings and application-fused candidate metadata. The engine revalidates candidate scope and version in MongoDB and falls back to normal retrieval when the cache fails. See the [retrieval caching plan](RAG_ENGINE.md#6-retrieval-caching-implementation-plan) for configuration, TTLs and cache boundaries.

Cache hit, permission change, version refresh, deletion and outage behavior were verified with test adapters. The configured Redis service was unreachable during the live check.

Infrastructure work adds process-local dependency circuit breakers, a MongoDB replica-set profile and primary refresh of stale replica candidates, optional Redis shared rate limits, artifact upload idempotency, and migration `0008`. Offline tests cover recovery probes, stale replica results, shared rate counters, and upload retries. As requested, live deployment, migration and failover tests are deferred. See the [infrastructure plan](ARCHITECTURE.md#17-infrastructure-resilience-and-scaling-plan).

The next infrastructure slice adds a bounded MongoDB workflow journal, retryable Celery notification relay, optional Redis Pub/Sub, authenticated REST and WebSocket replay, and migration `0009`. Optional relay pools use rendezvous hashing. The repository includes a local Caddy profile, a Celery Beat profile, and an offline shard-key preflight. Offline verification passed 24 Pytest tests, Ruff, and targeted mypy. Deployed gateway routing, replica elections, physical sharding, and applying migrations `0008` and `0009` to the application database remain deferred. Bloom filtering remains conditional on workload measurements. See the [offline implementation and live acceptance gates](ARCHITECTURE.md#workflow-events-and-local-gateway).

Live loopback verification used a temporary Redis 7.0.15 process and a disposable database on the local MongoDB standalone. Migrations `0008` and `0009`, FastAPI Redis and MongoDB readiness, signed cache entries and TTLs, shared rate limits, Celery task delivery and results, Redis Pub/Sub, and authenticated WebSocket replay passed. A Redis pause left an event pending in MongoDB, and the relay published and acknowledged it after recovery. The supplied Azure Redis hostname returned `NXDOMAIN` from the workstation and public resolvers. Managed Redis connectivity and TLS authentication remain unverified, and the workspace configuration still points to the existing local Redis URL.

The Electron app in `apps/desktop` stores projects, branch selections, provider tabs, drafts, and attached folder paths locally. It supports opening linked provider web chats, optional direct provider API chat, and authorized file transfers through the local API.

Desktop chat continuations now create an authorized child branch and empty MongoDB conversation through the local API. The chat can access saved parent memory through RAG. Electron displays an empty transcript, retrieves memory per prompt in API mode, and offers manual preview and copy for provider web mode. The 25-test suite passed. A smoke test on an isolated local MongoDB database verified child creation, retries, empty history and inherited retrieval. A hidden Electron smoke test verified transcript windowing and chat interaction using provider and IPC test doubles. See [new chat instances](ARCHITECTURE.md#18-new-chat-instances).

The New chat instance dialog now discovers eligible shared workspaces, projects, and branches by name and reuses saved mappings. The 26-test suite covers desktop discovery authentication and scope filtering. An Electron smoke test with an IPC test double verified automatic name matching, continuation from a saved parent, and explicit branch setup for an empty shared project.

New chat instances now default to a name based on the active parent, and Electron's main process supplies the project's saved shared-memory credential. The credential is managed separately and uses protected desktop storage where available. Two Node tests cover project isolation, persistence and session fallback. A Windows Electron smoke test verified protected storage, credential reuse after restart, parent-based names and expired-token recovery against a simulated local API.

### Current roadmap and verification gates

Phase order follows the master instructions. Existing implementation remains available while its outstanding phase gates are verified.

| Phase | Area | Evidence in this workspace | Remaining acceptance |
| --- | --- | --- | --- |
| 00 | Repository governance | Initialization review complete. Master instructions, roadmap, and decisions are in place. | Phase 01 may begin on request. |
| 01 | Product requirements and integration feasibility | Complete. PRD, capability matrix, feasibility and acceptance criteria reviewed. Current local MCP evidence is recorded. | Provider and search runtime qualification follow their respective phase gates. |
| 02 | System architecture | Complete. Reviewed feature-first ownership, trust boundaries, the 12-package dependency graph, integration handoff behavior and 19 unique MCP tool registrations. | Implementation and release gates apply to later phases. |
| 03 | Repository and development infrastructure | Complete for local development. Frozen Linux image builds, pinned Atlas Local, isolated loopback ports, bucket initialization and web readiness checks. Live Compose readiness verified MongoDB, Redis and S3. The web responded and the Celery worker returned pong after the Redis dependency fix. | Production deployment remains a separate Phase 13 gate. |
| 04 | MongoDB storage, schemas and indexes | Atlas Local acceptance passed for the exercised local paths. Migrations `0001–0012` applied and replayed cleanly, checksums verified, and the three search indexes were ready and queryable. Live scoped text and vector queries, schema rejection, and multi-collection transaction commit and rollback passed. A separate restore matched migration, memory and message counts and a sampled memory. | Qualify the selected managed Atlas and supported self-managed targets with their own migrations, indexes, authorization, transactions and restore. Neither target is configured for this workspace. |
| 05 | Memory ingestion and intelligence | Existing consent, source lineage, extraction, consolidation, governance, and worker retry paths. | Verify live extraction credentials and processing, rolling summary lifecycle, and recovery from edits, replay and revocation. |
| 06 | MongoDB hierarchical hybrid RAG | Existing hybrid pipeline builders, keyword fallback, app-level RRF, authoritative candidate revalidation, strict evidence and optional graph routing. | Qualify live Search and Vector Search, embedding/index compatibility, tenant prefilters, and measured retrieval quality and latency. |
| 07 | Remote MCP server | Existing Streamable HTTP tools, OAuth, rate limits and audits. Local and isolated HTTPS test-client checks are recorded. | Verify the selected deployment, lifecycle of tokens and registrations, and supported client behavior against the Phase 01 scope. |
| 08 | ChatGPT, Claude and Gemini integrations | Existing pilot, OAuth adapter routes, and ChatGPT-to-Claude handoff tools and local tests. | Verify signed-in native clients on eligible accounts and document supported scopes and fallback workflows for each provider. |
| 09 | Browser extension and synchronization | Existing Chromium build, visible-turn preview/capture, evidence retrieval and insertion, and backend sync primitives. | Verify live provider DOM behavior, stable mapping and revision tracking, offline replay and user-visible recovery. |
| 10 | Management dashboard | Partial web health surface and backend project and memory APIs. Electron includes targeted handoff review. | Deliver authenticated project, branch, memory, provenance, consent, conflict and sync management in the dashboard. |
| 11 | API-controlled multi-model workspace | Partial Electron web links and session-based API chat, with strict lookup and empty child-chat workflows. | Verify durable authorized transcripts, model switching in the same logical chat, sign-in, and packaged desktop delivery. |
| 12 | Security, testing and RAG evaluation | Existing automated suites, provenance and access regression cases, and selected infrastructure smoke tests. | Complete security and governance acceptance, retrieval and isolation evaluation, and staging workload tests. |
| 13 | Production deployment | Release phase not started. Infrastructure profiles and local pilot provide rehearsal inputs. | Verify hardened hosting, TLS, monitoring, backup/restore, rollback and release smoke tests. |

---

## 3. Canonical Persistent Documentation Tracker

### 2026-12-13 implementation and verification record

- **Phase 01** reviewed current official provider, MCP, browser, and MongoDB sources. Updated `docs/PRD.md`, `docs/PROVIDER_CAPABILITIES.md`, `docs/INTEGRATION_FEASIBILITY.md`, `docs/ACCEPTANCE_CRITERIA.md`, and `docs/KNOWN_LIMITATIONS.md`. The Python protocol tests ran locally with synthetic data.
- **Phase 02** updated `docs/ARCHITECTURE.md`, checked the 12 declared Python package dependencies for cycles, and verified 19 unique MCP tool registrations from source. The design review recorded existing transport queries that still need shared-policy parity when those paths change.
- **Phase 03** modified `docker-compose.yml`, `web/eslint.config.mjs`, `common/workers/pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `docs/DEV_SETUP.md`, and `infrastructure/mongodb/README.md`. Added `.dockerignore`, `scripts/storage/init_bucket.py`, and `tests/test_development_storage.py`. The dependency lock now includes the worker's Redis transport requirement. The uv resolver moved `packaging` to 26.3 to match the locked Kombu Redis extra.
- **Phase 04** modified `scripts/indexes/search_indexes.py`, `scripts/indexes/README.md`, and `docs/DECISIONS.md`. Added `tests/test_search_index_setup.py`. The provisioning script checks vector dimensions and reports readiness, stale builds, failures, and timeouts. Its local database checks use synthetic data. `docs/IMPLEMENTATION_STATUS.md` tracks the scope and current results.
- **Commands and results** Ran Pytest (**60 passed**), Ruff, mypy (**104 source files**), installed TypeScript compilers and web ESLint, and two tests each for Electron and Chromium. Docker Compose built Linux images from lockfiles, returned HTTP success for readiness and the dashboard, and obtained a live Celery pong. An isolated Atlas Local database passed migration, index, query, validation and transaction checks. Existing application databases were outside the test scope.
- **Remaining access** The workspace has no configured managed Atlas target, supported self-managed search endpoint, public MCP hostname, or usable OpenAI, Anthropic or Gemini API credentials. Signed-in native connector acceptance and production deployment require separate eligible accounts and environments. Phases 05–13 have prior implementation evidence as listed above, with their current acceptance gates still open.

| Document | Status | Owner Phase |
| :--- | :--- | :--- |
| `AGENTS.md` | Created | Phase 00 |
| `docs/IMPLEMENTATION_STATUS.md` | Updated | Phase 00 / 01+ |
| `docs/DECISIONS.md` | Updated | Phase 00 / 01+ |
| `docs/PRD.md` | Created | Phase 01 |
| `docs/PROVIDER_CAPABILITIES.md` | Created | Phase 01 |
| `docs/INTEGRATION_FEASIBILITY.md` | Created | Phase 01 |
| `docs/ACCEPTANCE_CRITERIA.md` | Created | Phase 01 |
| `docs/KNOWN_LIMITATIONS.md` | Created | Phase 01 |
| `docs/ARCHITECTURE.md` | Created | Phase 02 |
| `docs/SECURITY.md` | Created | Phase 02 |
| `docs/DATABASE.md` | Created | Phase 04 |
| `docs/MONGODB_SCHEMA.md` | Created | Phase 04 |
| `docs/MONGODB_INDEXES.md` | Created | Phase 04 |
| `docs/MEMORY_ENGINE.md` | Created | Phase 05 |
| `docs/RAG_ENGINE.md` | Created | Phase 06 |
| `docs/MCP_CONTRACT.md` | Created | Phase 07 |
| `docs/SYNCHRONIZATION.md` | Not Created | Phase 09 |
| `docs/EXTENSION.md` | Not Created | Phase 09 |
| `docs/FRONTEND.md` | Not Created | Phase 10 |
| `docs/TESTING.md` | Not Created | Phase 12 |
| `docs/DEPLOYMENT.md` | Not Created | Phase 13 |

---

## 4. Environment Inspection, Prerequisites & Constraints

### Observed Host Environment (2026-11-29)

- **Operating System:** Windows
- **Workspace Path:** `d:\Work\combined workspace`
- **Git Repository:** Not initialized (`.git` absent)
- **Available Runtimes Observed:**
  - `git` (`C:\Program Files\Git\cmd\git.exe`)
  - `python` (`C:\Python313\python.exe` — Python 3.13.5)
  - `node` (`C:\Program Files\Volta\node.exe` — v24.3.0)
  - `npm` (`C:\Program Files\Volta\npm.exe`)
  - `pnpm` (`12.23.0` installed via Volta; functional with `BypassSandbox: true` / user shell)
  - `uv` (`0.8.19` via `python -m uv`) with root `.venv` and `uv.lock`
  - Isolated Phase 01 POC venv (`poc\mcp_server\.venv`, `mcp==2.3.0`, `httpx==0.29.0`, `pytest==9.2.0`)
- **Missing / Uninstalled Local Infrastructure Tools Observed on `PATH`:**
  - `docker` — Not found
  - `docker-compose` — Not found
  - `mongosh` — Not found

### Prerequisites Required Before Infrastructure & Live Integration Phases

1. **Container & Local Database Runtime (Required by Phase 03/04):**
   - Docker Desktop / Docker Engine + Docker Compose (or verified remote MongoDB Atlas + Redis + S3 dev endpoints).
   - `mongosh` or equivalent MongoDB administration tooling for verifying replica sets, schema validation, and search indexes.
2. **External Provider Accounts & Developer Credentials (Required for Phase 07/08/11 live verification):**
   - OpenAI / ChatGPT developer & API credentials.
   - Anthropic / Claude developer & API credentials.
   - Google Gemini developer & API credentials (+ Google Connected Console registration).
   - OAuth 2.1 / OpenID Connect authorization server configuration.
3. **Public HTTPS Tunnel / Domain (Required for Phase 07–08 remote MCP testing):**
   - Public HTTPS URL (port `443`) for live ChatGPT, Claude, and Gemini connector handshakes.

## 5. Remaining product work and delivery plan

The December 10 audit and subsequent implementation notes below preserve the original delivery history. The [current roadmap](#current-roadmap-and-verification-gates) governs phase order and acceptance.

Audit date **2026-12-10**. This section tracks remaining work against the existing [product acceptance criteria](ACCEPTANCE_CRITERIA.md). It uses the MongoDB-first modular monolith and the existing MCP, REST, Electron, Next.js, and Celery boundaries. Public HTTPS preflight applies to the isolated connector pilot. Real account and provider acceptance is a separate test.

### Gap inventory

| Area | Present in the repository | Remaining work |
| --- | --- | --- |
| Identity and permissions | OAuth pilot with password consent and PKCE, token scopes, active workspace membership, some branch-scoped routes, OS-backed desktop token storage. | Centralize authorization across discovery, mappings, sync status, memory details and history, retrieval, writes, handoffs, workflow replay, and workers. Several MCP paths currently construct a scope without the member's branch restrictions. Align project discovery with project document IDs. Add persistent account, workspace and invitation management, restart-safe OAuth registration and revocation, supported client verification, and desktop sign-in and renewal. |
| Mandatory shared-memory grounding | Hierarchical retrieval, opt-in graph routing, and a grounded answer service that verifies selected quotes. A linked desktop chat retrieves memory before sending to its provider and can still send with no matching memory. | A shared REST/MCP execution path that checks authorization, retrieves and verifies evidence, and returns current cited facts or an explicit empty, ambiguous, or unavailable result. Strict mode renders verified passages directly and stops generation when evidence is missing. Review source-level consent and revision validation across channels, structured-decision relevance and validity, conflicts, and token accounting. |
| Ingestion and rolling memory | Consent checks, redaction, ingestion event and sync job records, extraction and consolidation services, and explicit source-linked conversation windows. The Celery extraction task currently returns a dispatch receipt. | Wire the worker to the processor. Use atomic acceptance or a recoverable transaction/outbox, fenced job leases, duplicate-safe writes, due-date retries, dead-letter recovery and sync monitoring. Build automatically maintained, versioned branch and conversation summaries with current decisions and open work. Rebuild or invalidate summaries and derived data when an input changes or access is revoked. |
| Semantic retrieval and graph workflows | MongoDB Search and Vector Search pipeline builders, keyword fallback, result fusion, source-versioned graph projections, scoped swarm workers, workflow checkpoints and events. | Verify real MongoDB search deployment and adapter credentials, index readiness, scope filtering and embedding compatibility. Evaluate indirect references, ranking, abstention, and multilingual or paraphrased queries. Make handoffs durable and scoped to versioned source evidence. Surface runs, retries, citations and proposed branch approvals. Expand graph routing only where evaluation demonstrates a gain. |
| Native web integrations | OAuth and MCP discovery, reads, refresh and revocation exercised over HTTPS with a test client. MCP can resolve existing mappings. | Verify private live ChatGPT, Claude and Gemini connections with eligible accounts and a stable HTTPS issuer. Provide supported project and conversation linking, remapping, and explicit capture/import. Record tool selection, confirmation, revocation, account eligibility and fallbacks for each provider. |
| Browser extension | Manifest, supported-host helper and adapter interface. | Create a loadable Chromium build. Add authentication, provider-specific visible-turn adapters, consent and capture preview, project or branch mapping, context preview and explicit insertion, offline recovery, sync status and captured-message revision handling. |
| Electron and API chat | Provider web links, direct provider API calls, session transcripts, branch memory discovery and continuation, local folder association and artifact operations. The plus-button creates local branch entries. | Connect the regular project and branch flows to the same server hierarchy. Persist authorized API turns under one logical conversation shared across selected providers, with paginated reload and model switching. Add connection onboarding, user-selected folder ingestion, a supported backend URL, safe desktop upgrades, and an installer. Keep API credentials and costs visible. Support optional comparison and streaming after the controlled send path is complete. |
| Management dashboard and governance | Web health and system information. Backend primitives for memory lifecycle, versions, conflicts, artifacts, and scoped retrieval. | Build authenticated workspace/project/branch and provider mapping screens. Add conversation and memory explorers, source and trace inspection, decision registry, requirements and task tracking, governance approval, conflict resolution, artifact management, sync recovery, and consent controls. Add export and deletion covering source records, derived data and object storage. Extend file extraction and OCR according to supported artifact formats. |
| Release operations | Dev Compose and gateway profiles, migrations, cache, circuit breakers, read replica configuration, workflow outbox, Pub/Sub and WebSocket replay. Isolated local tests cover part of the stack. | Add executable suite steps to CI and live staging tests. Verify replica elections, transactions and scoped reads, search index freshness, object storage, broker and gateway recovery, migrations, backup and restore, least-privilege credentials and TLS. Check the configured bucket and asynchronous dependencies in readiness, and reconcile files orphaned by interrupted uploads. Add metrics, problem-specific alerts and OpenTelemetry. Assess physical sharding and Bloom filtering with workload measurements. |

Key implementation references are the [MCP gateway](../apps/api/app/services/mcp_gateway/service.py), [extraction task](../apps/api/app/worker/memory_tasks.py), [evidence validation](../apps/api/app/services/rag_engine/revalidator.py), [desktop send path](../apps/desktop/renderer.js), [web home](../apps/web/src/app/page.tsx), and [CI workflow](../.github/workflows/ci.yml).

### Memory-first behavior to implement

The application resolves the authenticated user, project and branch from an explicit selection or verified handoff. It searches authorized current records using hybrid retrieval and optional bounded graph expansion. It checks the winning evidence against source revision, version, consent, validity and access on the authoritative store before returning it. The result contains the active scope, evidence IDs and versions, source references, freshness, conflicts and a retrieval trace. The backend distinguishes ambiguous scope, insufficient evidence, temporarily unavailable retrieval and supported answers.

In strict mode the Combined WS client displays backend-rendered quoted evidence without calling a generation model. An embedding model may rank candidates. A separate optional synthesis mode can use a model to draft prose from validated evidence, with unsupported claims removed or flagged and generated suggestions recorded as proposals. Native ChatGPT, Claude and Gemini control tool invocation and final prose. Combined WS enforces the policy inside its tool and offers explicit connector invocation or an app-controlled interface for requests that require a guarantee. [ChatGPT tool selection](https://developers.openai.com/plugins/plan/tools) · [Claude connector controls](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp) · [Gemini custom apps](https://support.google.com/gemini/answer/17209137?hl=en).

### Implementation order and acceptance gates

| Order | Build | Acceptance gate |
| --- | --- | --- |
| 1. Access and verification baseline | Add one shared scope policy for REST, MCP, workers and derived evidence. Correct discovery and relationship filters. Agree on verified client registration modes and implement durable token rotation, revocation and audit. Add current Python and desktop suites to CI. Run provider compatibility smoke tests in the existing isolated pilot while using synthetic data. | A restricted user cannot discover, read, mutate or replay excluded objects by ID. Permission and token revocation survive reconnect and process restart. CI runs actual tests. |
| 2. Shared strict retrieval | Add the common evidence and abstention service. Expose a read-only continuation tool over MCP and the corresponding authenticated REST operation. Route a minimal desktop strict flow through it. Rank structured decisions for relevance, revalidate source versions and consent, and return conflicts and distinct failure states. Start with seeded evidence. | An unseen fact from the selected scope returns with provenance. A revoked source, irrelevant active decision, ambiguous branch, or retrieval outage cannot produce a supported answer. A model-call spy verifies that no generation call occurs in strict mode. |
| 3. Durable capture, rolling memory and handoff | Connect authorized ingestion to real extraction and reconciliation. Add deterministic event identity, transactional persistence or recoverable outbox, retry fencing, queue observability and reprocessing. Version summaries and handoffs using exact evidence. Make provider enrollments, native mappings and explicit import/capture available through normal user flows. | A captured turn progresses through review and retrieval. Replays, concurrent workers, edits, regeneration, out-of-order messages and process restart preserve the correct current version. Revocation removes affected derived evidence from answers even while search indexes catch up. |
| 4. Search, connector and extension acceptance | Verify a supported staged MongoDB Search and Vector Search deployment, embedding jobs, tenant filters, index freshness and search fallback. Add consented visible capture and explicit context insertion to Chromium. Test actual ChatGPT, Claude and Gemini accounts with stable account-owned HTTPS. | Save a unique approved decision from one provider and retrieve it with version and source from the other two using an indirect follow-up. Test in both directions, include similarly named branches and near misses, and record any provider or account limitation. Offline extension events recover without duplicate writes. Compare retrieval quality and latency to the [existing targets](PRD.md#6-non-functional-requirements). |
| 5. Management and desktop release | Deliver approval, provenance, history, search, consent, conflict, sync recovery and privacy workflows. Unify desktop hierarchy and chat persistence, finalize sign-in and backend setup, then build the installer and upgrade path. Add optional synthesis and comparison as clearly controlled experiences. | A new user can install and sign in, link providers by name, approve or revoke knowledge, switch models in the same conversation and create an empty child chat with inherited evidence. Restart and upgrade preserve authorized work. Export and deletion exercise both originals and derived data. |
| 6. Production readiness | Qualify the selected deployments, configure signed desktop distribution and supported extension delivery, set data retention and provider transfer policies, document runbooks, and exercise failover, backups, rollback and restore. | Pass staging browser and desktop acceptance, workload and retrieval evaluations, audit review, disaster recovery, provider onboarding and the independent production smoke test. Scale database and worker partitions using measured load. |

Stages 1 and 2 are the next implementation milestone. An isolated pilot can continue before those stages close. Live provider accounts, a stable HTTPS endpoint and supported search infrastructure are required for provider and semantic-search acceptance. Release metrics should measure unsupported-answer rate, citation correctness, missed handoffs, sync freshness, and tail latency. Establish additional targets from evaluation fixtures and staging measurements.

### Audit verification

The current Python suite passed 34 tests. Both Electron credential-storage tests passed. Ruff and workspace TypeScript type checks passed. The CI-equivalent mypy check failed at `apps/api/app/api/routers/oauth.py:71` with one `no-any-return` error. The current Python workspace dependency lock has no Pytest entry, and CI currently skips both test suites. Add locked test dependencies and execute the tests in stage 1. The audit used repository inspection and local checks. Public provider sign-ins, staged Search and Vector Search, and production operations remain acceptance gates.

### Implementation progress

- The MCP gateway now applies project and branch scope to discovery, direct memory reads, history, conversation resolution, writes, handoffs, and sync status. Staging and production have Mongo-backed OAuth state and migration `0011`. The isolated pilot retains its explicit OAuth configuration. Account onboarding and live vendor-client acceptance remain pending.
- `answer_from_memory` exposes the same strict evidence service over MCP and REST. It defaults on for linked desktop branches in Combined WS chat mode. The service checks active branch scope, evidence relevance, current versions, linked message revisions, capture consent, and unresolved conflicts. Electron displays the cited extracts without a generation call. An explicit provider-chat mode retains synthesis. A pinned approved memory ID and version can anchor a handoff. Automatic handoff routing and a calibrated semantic relevance gate remain work in progress.
- Migration `0010` and the opt-in extraction worker wire persisted jobs to a configured OpenAI extraction adapter. Runtime processing requires matching embedding configuration, Redis/Celery and transaction-capable MongoDB. Automatic rolling summaries and live external adapter verification remain pending.
- The Chromium companion now builds and offers an explicit visible-turn preview and capture, named scope selection, strict evidence retrieval, and insertion into an empty composer. It requests access to the configured server and keeps its bearer token in extension session storage. Copy its displayed origin into `MCP_ALLOWED_EXTENSION_ORIGINS` and restart the API. Capture needs existing server-side consent and a user-supplied sequence number and revision. Stable native mappings, managed consent, offline replay, and live provider DOM verification remain pending.
- CI now includes locked Python test dependencies and commands for Python, desktop credential, and Chromium tests. Upgrade and migration validation, production operations, the full dashboard and installer remain open.

### Workflow handoff pilot

- MongoDB migration `0012` adds a validated handoff collection and source/destination discovery indexes. The shared service saves retry-safe drafts, records revisions, and checks source and destination branch access. A handoff has independent review state. Marking it ready leaves the underlying memories and decisions at their existing approval states.
- ChatGPT can call `save_workflow_handoff` to write a structured draft, and Claude can call `resume_workflow_handoff` after the user marks it ready in Electron. Resume prioritizes a selected handoff or destination conversation mapping, then checks the active branch and matching task. Ambiguity returns choices. Missing or changed evidence withholds the old work notes and can return newly verified references for review.
- Electron supports draft review, revision, archiving and an empty child chat attached to a handoff. Chromium supports an explicit ready-handoff preview and revalidates before inserting into the active empty composer. Existing project credentials are reused. Account onboarding, automatic summaries, and real provider account acceptance are still open. See [workflow handoff pilot steps](PROVIDER_INTEGRATION_PLAN.md#workflow-handoff-pilot).
