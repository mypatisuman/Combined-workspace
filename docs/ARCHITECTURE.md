# Combined WS — System Architecture

**Document Version:** 1.0.0  
**Last Updated:** 2026-12-13  
**Phase:** Phase 02 — System Architecture  
**Canonical inputs** [AGENTS.md](../AGENTS.md), [PRD.md](PRD.md), [provider capabilities](PROVIDER_CAPABILITIES.md), and [integration feasibility](INTEGRATION_FEASIBILITY.md).

---

## 1. Architectural Overview & Design Principles

Combined WS is structured as a **modular monolith** backed by a **MongoDB-first persistence and retrieval engine**, durable asynchronous background processing (**Redis + Celery**), and **S3-compatible artifact storage**.

### Current design and delivery boundaries

- `common/api` composes the REST and MCP transports into one FastAPI runtime. Desktop and Chromium are independent clients, with feature-specific Python routes in `desktop/backend` and `plugin/backend`. The Next.js client consumes authenticated backend contracts as management features are delivered.
- OAuth supplies verified actor identity. Each transport resolves workspace membership, project and branch scope before accessing domain data. Scoped repositories and retrieval filters constrain candidates, and authoritative MongoDB revalidation governs evidence returned to a caller. Some existing composition and transport modules still contain direct persistence calls. Extend shared application services for new paths and verify access parity when migrating existing queries.
- MongoDB owns project state, source records, versioned knowledge, handoffs and durable workflow records. Celery executes background work and Redis supports delivery, wakeups and caches. Object storage owns binary content. Source revisions, consent and authorization govern whether derived evidence can be reused.
- A provider connection may invoke a scoped tool, and Chromium can retrieve and explicitly insert a reference package. The app-controlled path owns ordering when deterministic pre-retrieval or persistence is required. The first release candidate uses a ChatGPT handoff draft, Electron review and Claude resume. The same handoff can open a fresh Electron conversation with inherited evidence and empty history.
- Existing MongoDB-native relationship projections and bounded agent workflows remain optional. The primary pilot path uses strict evidence and explicit approvals. Feature readiness depends on the gates in the [implementation roadmap](IMPLEMENTATION_STATUS.md).

Core constraints honored by this design:
- **No premature microservices, Kubernetes, or standalone Graph/Vector DBs.**
- **Zero relational stack** (no PostgreSQL, `pgvector`, SQLAlchemy, or Alembic).
- **Explicit separation of guaranteed vs. best-effort behavior** across the four integration layers.
- **Explicit tenant, project, and branch isolation** enforced in application services, database queries, and post-index revalidation.

---

## 2. System Context & Container Diagrams

### 2.1 System Context Diagram

```mermaid
flowchart LR
    User["User / Team Member"] -->|"Native Chat UI"| ChatGPT["OpenAI ChatGPT"]
    User -->|"Native Chat UI"| Claude["Anthropic Claude"]
    User -->|"Native Chat UI"| Gemini["Google Gemini"]
    User -->|"Chromium Desktop"| Ext["MV3 Browser Extension"]
    User -->|"HTTPS Browser"| Web["Management Dashboard"]

    ChatGPT -->|"Remote MCP Streamable HTTP + OAuth 2.1"| CWS["Combined WS Platform"]
    Claude -->|"Remote MCP Streamable HTTP + OAuth 2.1"| CWS
    Gemini -->|"Connected Apps MCP + OAuth 2.1"| CWS
    Ext -->|"REST HTTPS + OAuth PKCE"| CWS
    Web -->|"REST / SSE HTTPS"| CWS

    CWS -->|"Official Model & Embedding APIs"| ExtAPIs["OpenAI / Anthropic / Gemini APIs"]
```

### 2.2 Container Architecture Diagram

```mermaid
flowchart TD
    subgraph Clients["Client & Native AI Surfaces"]
        NativeAI["ChatGPT / Claude / Gemini Cloud Connectors"]
        Ext["plugin/extension (Chromium MV3)"]
        Web["web (Next.js / React / Tailwind)"]
    end

    subgraph AppCore["Combined WS Modular Monolith"]
        API["common/api (FastAPI REST + SSE + OAuth 2.1)"]
        MCP["mcp (Streamable HTTP /mcp Server)"]
        Adapters["common/provider_adapters (LLM, Embedding, Importers)"]
        Contracts["common/contracts (Shared Schemas & DTOs)"]
        Worker["common/workers (Celery)"]
    end

    subgraph DataInfra["Persistence, Queue & Object Storage"]
        Mongo["MongoDB Replica Set + Search + Vector Search"]
        Redis["Redis (Broker, Rate Limits, Ephemeral Cache)"]
        S3["S3-Compatible Storage (Artifacts & Exports)"]
    end

    NativeAI -->|"HTTPS /mcp"| MCP
    Ext -->|"HTTPS /api/v1/*"| API
    Web -->|"HTTPS /api/v1/*"| API

    MCP -->|"In-process Service Interfaces"| API
    API --> Adapters
    API --> Contracts
    MCP --> Contracts
    Worker --> Adapters
    Worker --> Contracts

    API -->|"pymongo AsyncMongoClient"| Mongo
    Worker -->|"pymongo AsyncMongoClient"| Mongo
    API -->|"Enqueue Jobs / Rate Limit"| Redis
    Worker -->|"Consume Tasks"| Redis
    API -->|"Presigned / Streamed Artifacts"| S3
    Worker -->|"Artifact Extraction & Purge"| S3
```

---

## 3. Modular Backend Component Boundaries & Dependency Rules

### 3.1 Monorepo Package Responsibilities

| Path | Ownership & Responsibility | Allowed Dependencies |
| :--- | :--- | :--- |
| `plugin/extension/` | Chromium Manifest V3 companion extension, independent `chatgpt`/`claude`/`gemini` DOM adapters, visible-turn preview/capture, context insertion. | `common/contracts` (TS types) + HTTPS calls to `/mcp`. |
| `plugin/backend/` | Plugin/connector capability endpoints and extension origin configuration helpers (`combined_ws_plugin`). | `common/contracts`, `common/core`, `mcp`. |
| `desktop/client/` | Electron workspace client (`@combined-ws/desktop`) with OS-backed credential encryption, web-link & direct API chat modes, strict shared-memory lookup, and artifact transfers. | IPC to Electron main + HTTPS calls to `common/api` and provider APIs. |
| `desktop/backend/` | Desktop-specific REST endpoints (`/api/v1/desktop/chat-targets`, `/api/v1/desktop/project-link`) (`combined_ws_desktop`). | `common/contracts`, `common/core`, `common/db`, `mcp`. |
| `common/contracts/` | Canonical Pydantic schemas, TypeScript types, error codes, lifecycle enums (`MemoryStatus`, `MemoryCategory`, `ProviderType`). | Standard library, `pydantic` only. |
| `common/core/` | Runtime configuration (`Settings`), structured logging, and circuit breakers (`combined_ws_core`). | `pydantic`, `pydantic-settings`, `httpx`. |
| `common/provider_adapters/` | Provider-independent `LLMProvider`, `EmbeddingProvider`, extraction, and archive importer protocols (`combined_ws_provider_adapters`). | `common/contracts`. |
| `common/db/` | MongoDB & Redis connection managers, `TenantScope`, `$jsonSchema` validators, transactions, and repositories (`combined_ws_db`). | `common/contracts`, `common/core`, `pymongo`, `redis`. |
| `common/storage/` | S3-compatible artifact storage client (`combined_ws_storage`). | `common/core`, `boto3`. |
| `common/memory/` | Memory ingestion, consent guard, normalization, consolidation, and governance engine (`combined_ws_memory`). | `common/contracts`, `common/core`, `common/db`, `common/provider_adapters`. |
| `common/rag/` | Hierarchical hybrid RAG, strict memory, grounded answers, knowledge graph, and agent workflows (`combined_ws_rag`). | `common/contracts`, `common/core`, `common/db`, `common/memory`. |
| `common/workers/` | Celery worker app, Beat schedules, extraction & reconciliation tasks (`combined_ws_workers`). | `common/core`, `common/db`, `common/memory`, `common/rag`. |
| `common/api/` | Unified FastAPI runtime entrypoint (`combined_ws_api.main:app`) and shared REST routers (`health`, `artifacts`, `agents`). | `common/*`, `mcp`, `desktop/backend`, `plugin/backend`. |
| `mcp/` | Streamable HTTP MCP server, 19 tool registrations including strict evidence and structured handoffs, OAuth, gateway, and rate limiting. The dev/pilot launchers compose the unified API. | `common/contracts`, `common/core`, `common/db`, `common/memory`, `common/rag`, MCP SDK. |
| `web/` | Next.js App Router management dashboard (`@combined-ws/web`). | `common/contracts` (TS types) + HTTPS calls to `common/api`. |

### 3.2 Backend Layering

```text
api_routers / mcp_tools (Transport Layer: HTTP, SSE, Streamable HTTP)
        │
        ▼
application_services (Auth, Workspace, Project, Branch, Mapping, Ingestion, Memory, RAG, Conflict, Chat, Governance)
        │
        ├──▶ policy_engine (RBAC, Tenant/Branch ACL Enforcement, Untrusted-Content Framing)
        ├──▶ domain_engines (MemoryExtractor, Deduplicator, ConflictDetector, HybridRAGEngine, ContextAssembler)
        └──▶ repositories (Authoritative MongoDB AsyncMongoClient Repositories + Search Query Builders)
```

**Boundary Rules:**
1. Transport handlers authenticate the caller and delegate to a scoped application service. Where an existing router or gateway owns a query, it must apply the same workspace, project and branch constraints.
2. Repositories **require** an explicit `TenantScope` (`workspace_id`, authorized `project_ids` / `branch_ids`, `actor_user_id`) on every read/write method for tenant-scoped collections.
3. Domain engines are pure Python / async service components decoupled from FastAPI `Request` objects so both HTTP handlers and Celery workers invoke the exact same logic.

---

## 4. Explicit Component Interfaces

The following interface sketches describe domain responsibilities. The current provider interfaces live in [common/provider_adapters](../common/provider_adapters/src/combined_ws_provider_adapters), and the MCP transport protocol lives in [mcp](../mcp/src/combined_ws_mcp/protocols.py).

```python
class AuthorizationPolicy(Protocol):
    async def resolve_scope(
        self,
        actor: AuthenticatedActor,
        workspace_id: str,
        project_id: str | None = None,
        branch_id: str | None = None,
        required_permission: Permission = ...,
    ) -> AuthorizedScope: ...


class IngestionService(Protocol):
    async def ingest_event(self, scope: AuthorizedScope, cmd: IngestEventCommand) -> IngestEventResult: ...
    async def import_archive(self, scope: AuthorizedScope, cmd: ImportArchiveCommand) -> SyncJobRef: ...


class MemoryIntelligenceService(Protocol):
    async def extract_from_ingestion(self, ingestion_event_id: str) -> ExtractionOutcome: ...
    async def propose_memory(self, scope: AuthorizedScope, cmd: ProposeMemoryCommand) -> MemoryRecord: ...
    async def propose_decision_update(
        self, scope: AuthorizedScope, cmd: ProposeDecisionCommand
    ) -> DecisionProposalResult: ...
    async def resolve_conflict(
        self, scope: AuthorizedScope, conflict_id: str, resolution: ConflictResolution
    ) -> ConflictRecord: ...


class HybridRetrievalService(Protocol):
    async def retrieve_context(self, scope: AuthorizedScope, query: RetrievalRequest) -> ContextPackage: ...
    async def search_memories(
        self, scope: AuthorizedScope, query: MemorySearchRequest
    ) -> list[MemorySearchHit]: ...


class LLMProvider(Protocol):
    provider_id: Literal["openai", "anthropic", "gemini"]

    async def generate(self, request: LLMGenerateRequest) -> LLMGenerateResponse: ...
    async def stream(self, request: LLMGenerateRequest) -> AsyncIterator[LLMStreamChunk]: ...


class EmbeddingProvider(Protocol):
    provider_id: str
    model_id: str
    dimensions: int
    embedding_version: str

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]: ...


class ArtifactStorage(Protocol):
    async def put_object(self, key: str, data: bytes, content_type: str) -> ArtifactLocation: ...
    async def get_object(self, key: str) -> bytes: ...
    async def delete_object(self, key: str) -> None: ...
```

---

## 5. External & Internal API Contracts

### 5.1 REST API Surface (`apps/api`, prefix `/api/v1`)

| Domain | Endpoints (Representative Canonical Contract) | Auth / Notes |
| :--- | :--- | :--- |
| **Auth & OAuth 2.1** | `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /.well-known/oauth-protected-resource`, `GET /.well-known/oauth-authorization-server`, `POST /oauth/register`, `GET /oauth/authorize`, `POST /oauth/token`, `POST /oauth/revoke` | Public discovery/auth; PKCE `S256` required for MCP & Extension OAuth clients. |
| **Workspaces & RBAC** | `GET/POST /workspaces`, `GET/PATCH /workspaces/{wid}`, `GET/POST/PATCH/DELETE /workspaces/{wid}/members` | Workspace-scoped RBAC (`owner`, `admin`, `editor`, `viewer`). |
| **Projects & Branches** | `GET/POST /workspaces/{wid}/projects`, `GET/PATCH/DELETE /projects/{pid}`, `GET/POST /projects/{pid}/branches`, `PATCH/DELETE /branches/{bid}`, `PUT /branches/{bid}/dependencies` | Cycle-checked tree & dependency DAG. |
| **Mappings & Providers** | `GET/POST/DELETE /projects/{pid}/provider-mappings`, `GET/POST/DELETE /branches/{bid}/conversation-mappings`, `GET/POST /workspaces/{wid}/provider-connections` | Links native ChatGPT/Claude/Gemini references to stable internal IDs. |
| **Ingestion & Sync** | `POST /ingestion/events`, `POST /ingestion/imports`, `GET /projects/{pid}/sync-status`, `GET /sync-jobs/{jid}`, `POST /sync-jobs/{jid}/retry` | Idempotent via `Idempotency-Key` / `external_event_id`. |
| **Memory & Decisions** | `GET/POST /projects/{pid}/memories`, `GET /memories/{mid}`, `GET /memories/{mid}/history`, `POST /memories/{mid}/approve`, `POST /memories/{mid}/reject`, `GET /projects/{pid}/decisions`, `POST /projects/{pid}/decisions/propose` | Optimistic concurrency (`expected_version`) on mutations. |
| **Conflicts** | `GET /projects/{pid}/conflicts`, `POST /conflicts/{cid}/resolve` | Explicit resolution strategies (`accept_new`, `keep_existing`, `merge`, `scope_split`). |
| **RAG & Context** | `POST /projects/{pid}/retrieve-context`, `GET /retrieval-traces/{tid}` | Powers Dashboard RAG Playground, Extension Context Preview, and Direct Chat. |
| **Direct Model Chat** | `POST /branches/{bid}/chat/turns` (SSE stream), `POST /branches/{bid}/chat/compare` (opt-in) | Layer 4 deterministic pre-retrieval + post-persistence; BYOK/workspace API keys. |
| **Artifacts & Governance** | `POST/GET/DELETE /projects/{pid}/artifacts`, `GET/POST /workspaces/{wid}/consent`, `POST /projects/{pid}/export`, `POST /deletion-requests`, `GET /workspaces/{wid}/audit-logs` | Cascading deletion + verifiable audit trail. |

### 5.2 Remote MCP Tool Contract (`packages/mcp`, `/mcp`)

All 16 tools required by `AGENTS.md` Section 16 are exposed over Streamable HTTP with `ToolAnnotations`:
- **Read-Only Discovery & Retrieval (`readOnlyHint: true, destructiveHint: false`):** `list_workspaces`, `list_projects`, `list_branches`, `get_project_context`, `get_branch_context`, `resolve_conversation`, `retrieve_context`, `search_memories`, `get_memory`, `get_memory_history`, `get_sync_status`.
- **Non-Destructive Scoped Writes (`readOnlyHint: false, destructiveHint: false`):** `record_interaction`, `propose_memory`, `propose_decision_update`, `report_conflict`, `create_handoff`.
- **Identity Rule:** Authenticated user/workspace identity is resolved exclusively from the validated OAuth 2.1 Bearer token (`sub`, `scope`, `workspace_claims`). Any model-supplied `user_id` argument is rejected or ignored.

---

## 6. Workspace, Project, Branch & Conversation Identity Management

Because native platforms do not reliably expose native project IDs or conversation IDs to MCP servers, Combined WS owns all canonical identifiers:

1. **Stable Internal IDs:** ULID/UUID-based identifiers (`ws_*`, `proj_*`, `br_*`, `conv_*`, `msg_*`, `mem_*`, `dec_*`, `trace_*`) independent of vendor formats.
2. **Branch Hierarchy & Cross-Branch Dependencies:**
   - Each `branches` document stores `project_id`, `parent_branch_id`, `ancestor_ids: list[str]` (materialized ancestry for single-query hierarchical scoping), `slug`, `depth`, and `depends_on_branch_ids: list[str]`.
   - Service validation prevents parent-child cycles and dependency cycles before persistence.
3. **Mapping Resolution (`resolve_conversation`):**
   - **Step 1:** Check `provider_conversation_mappings` by `(workspace_id, provider, external_conversation_id)` if a visible URL/thread ID is supplied by the browser extension or user.
   - **Step 2:** Otherwise check `provider_project_mappings` by `(workspace_id, provider, external_project_label)` to narrow to the external project and default/active branch.
   - **Step 3:** If still ambiguous, return an explicit candidate list (`projects`, `branches`) asking the user/client to select or create a mapping—never guess or merge unrelated projects silently.

---

## 7. Provider Adapter Architecture

Combined WS cleanly separates three distinct adapter responsibilities:

1. **Direct API LLM & Embedding Adapters (`packages/provider-adapters/llm/`, `embeddings/`):**
   - Official SDK wrappers for OpenAI (`openai`), Anthropic (`anthropic`), and Google Gemini (`google-genai`), normalized behind `LLMProvider` and `EmbeddingProvider`.
   - Used for structured memory extraction, conflict adjudication, optional reranking, embedding generation, and Layer 4 Direct Chat.
2. **Native Archive Importers (`packages/provider-adapters/importers/`):**
   - Deterministic parsers converting ChatGPT export ZIPs (`conversations.json`), Claude export bundles, and Google Takeout / Workspace Gemini exports into normalized `IngestEventCommand` batches tagged `origin="explicit_import"`.
3. **Browser Extension DOM Adapters (`apps/extension/src/adapters/`):**
   - Isolated TypeScript adapters (`chatgpt.ts`, `claude.ts`, `gemini.ts`) implementing `ProviderDomAdapter` (`detectSurface()`, `getVisibleConversationRef()`, `readVisibleTurns()`, `insertContextIntoComposer()`).
   - Strictly DOM-based on visible rendered content; zero cookie, credential, or undocumented private API access.

---

## 8. Memory Ingestion, Extraction & Versioning Pipeline

```mermaid
flowchart LR
    Src["MCP / Extension / Importer / Direct Chat"] -->|"IngestEventCommand"| Idem["Idempotency Check (ingestion_events)"]
    Idem -->|"Duplicate"| Ack["Return Existing Event ID"]
    Idem -->|"New / Edit / Regen"| PersistRaw["Store Message + Sync Event (MongoDB)"]
    PersistRaw -->|"Enqueue Celery Task"| Extract["LLM Structured Memory Extraction"]
    Extract --> Classify["Assign Category (10 Types) & Scope"]
    Classify --> Embed["Generate Embedding (Versioned Model)"]
    Embed --> Dedupe["Exact Hash + Vector Near-Duplicate Check"]
    Dedupe -->|"Corroborates Active"| LinkSrc["Append memory_sources Provenance"]
    Dedupe -->|"Contradicts Active"| FlagConflict["Create conflicts Record + Set conflicted"]
    Dedupe -->|"Novel Fact / Decision"| SaveMem["Create proposed / pending_review Memory + Version 1"]
```

### Version-Aware Memory Lifecycle & Relationship Tracking

- **Lifecycle States:** `proposed` → `pending_review` → `active` → (`conflicted` | `superseded` | `archived` | `deleted` | `revoked`), plus terminal `rejected`.
- **Epistemic Guardrail:** LLM-extracted memories and `propose_memory` / `propose_decision_update` MCP calls enter as `proposed` or `pending_review` unless an explicit workspace policy permits auto-approval for `working` or user-confirmed low-risk branch notes. **Approved `project_decisions` can never be silently overwritten**—a conflicting proposal creates a `conflicts` document and leaves the current `active` decision intact until explicitly resolved in the Dashboard (or authorized review endpoint).
- **Immutable Snapshots (`memory_versions`):** Every content/status change writes a new version document (`version: N+1`, `supersedes_version_id`, `changed_by`, `change_reason`, `source_refs`).
- **Relationships (`memory_relationships`):** Typed directed edges (`depends_on`, `implements`, `contradicts`, `supersedes`, `derived_from`, `relates_to`) enable dependency expansion during retrieval without requiring a separate graph database.

---

## 9. Hierarchical Hybrid RAG Pipeline

Every retrieval request (`retrieve_context`, Dashboard RAG Playground, Direct Chat pre-retrieval, or Extension context fetch) executes the 20-step MongoDB-backed pipeline:

1. **Authenticate** caller identity (JWT / OAuth 2.1 token) and build `AuthorizedScope`.
2. **Resolve Scope Hierarchy** in precedence order:
   - Active `conversation_id` (working/episodic recent context)
   - Active `branch_id`
   - Ancestor branches (`branch.ancestor_ids`)
   - Cross-branch dependencies (`branch.depends_on_branch_ids`, read-authorized only)
   - Shared `project_id` scope (`project`, `decision`, `requirement`, `artifact` memories)
   - Authorized `workspace_id` shared preferences/standards
3. **Query Analysis:** Extract intent, explicit branch/provider mentions, temporal constraints (`as_of` / `current_only`), and query embedding using the **exact active embedding model/version** stored in `memory_embeddings`.
4. **Parallel Candidate Retrieval (Tenant Pre-Filtered):**
   - **Vector Search (`$vectorSearch`):** Filtered by `workspace_id`, `project_id`, `scope_branch_ids`, `approval_status="active"`, `embedding_model_id`, `embedding_version`.
   - **Full-Text Search (`$search`):** Filtered with the same mandatory tenant/project/branch/status predicates.
   - **Structured MongoDB Queries:** Fetch active `project_decisions`, high-priority constraints/requirements, and unresolved `conflicts` for the resolved scope.
5. **Candidate Fusion:** Combine ranked vector + keyword lists using MongoDB `$rankFusion` when verified supported on the connected MongoDB deployment, or deterministic **application-level Reciprocal Rank Fusion (RRF)** fallback otherwise.
6. **Authoritative Post-Index Revalidation (Mandatory):** Because `$search` / `$vectorSearch` indexes lag behind writes, re-query authoritative MongoDB `memories` & `project_decisions` by candidate ID to verify:
   - `workspace_id` and `project_id` match `AuthorizedScope`
   - Branch ACLs permit access
   - Current status is `active` (not `deleted`, `revoked`, `rejected`, or `superseded`)
   - Temporal bounds (`valid_from <= now < valid_to`) hold
7. **Reranking, Deduplication & Conflict Surfacing:** Optional configurable reranker scores validated candidates; duplicate/superseded versions are suppressed; linked `conflicts` and `memory_relationships` (1-hop authorized dependencies) are attached.
8. **Token-Budgeted Context Package Assembly:** Pack sections cleanly within `max_tokens` (prioritizing active decisions/constraints → branch memories → dependency branch knowledge → project memories → conversation references), wrapping retrieved text as **untrusted reference data** with `source_provider`, `version`, `retrieval_trace_id`, and `sync_freshness`. Persist an audit trace in `retrieval_traces`.

---

## 10. Remote MCP, Browser Extension, Frontend & Direct Chat Architectures

### 10.1 Remote MCP Server (`packages/mcp`)
- Exposed via Streamable HTTP at `https://<api-domain>/mcp` using the official Python `mcp` SDK (`2.3.0+`), sharing the FastAPI process (mounted ASGI app) or running as an independent ASGI worker against the same domain services and MongoDB pool.
- Protected as an **OAuth 2.1 Resource Server**: unauthenticated requests return `401` with `WWW-Authenticate` referencing `/.well-known/oauth-protected-resource`; supports Authorization Code + PKCE (`S256`), RFC 8707 `resource` binding, DCR (`POST /oauth/register`), and CIMD metadata compatibility required by ChatGPT, Claude, and Gemini.
- Applies per-user/per-token Redis sliding-window rate limits and writes `audit_logs` for every tool invocation.

### 10.2 Browser Extension (`apps/extension`)
- **Manifest V3 (TypeScript / WXT):** Zero remote JS, zero `eval`, strict `host_permissions` (`chatgpt.com`, `chat.openai.com`, `claude.ai`, `gemini.google.com`, and configured Combined WS API origin).
- **Components:**
  - `Content Scripts + Provider Adapters`: Detect active surface, read visible turns *only after consent check*, display optional side-panel/overlay trigger, and insert previewed context into the composer only on explicit user action.
  - `Background Service Worker`: Manages OAuth 2.1 PKCE token lifecycle in `chrome.storage.local`, batches captured events, persists an **offline retry queue** in IndexedDB/`chrome.storage.local` with exponential backoff, and exposes sync health to the popup/side-panel.

### 10.3 Management Dashboard (`apps/web`)
- **Next.js App Router + React + TypeScript + Tailwind CSS + shadcn/ui:**
  - Server Components for authenticated shell/initial state where appropriate; typed client hooks for interactive branch trees, memory diffs, conflict resolution side-by-side views, RAG Retrieval Playground (inspecting raw candidates, RRF scores, revalidation drops, and token breakdown), sync monitor, export downloads, and deletion workflows.

### 10.4 API-Controlled Model Orchestration (Layer 4)
- Single-model chat endpoint (`POST /branches/{bid}/chat/turns`) deterministically runs:
  1. `HybridRetrievalService.retrieve_context()`
  2. System prompt construction placing retrieved context inside explicit `<untrusted_project_context>` boundaries with source provenance
  3. Selected `LLMProvider.stream()` (`openai`, `anthropic`, or `gemini`) using explicitly configured API credentials (BYOK encrypted at rest or workspace-provisioned API key—clearly labeled as separate from consumer subscriptions)
  4. Persistence of user + assistant messages (`origin="api_controlled"`) and async memory extraction trigger.
- Multi-model comparison (`POST /branches/{bid}/chat/compare`) runs **only** when explicitly requested by the user for a specific turn.

---

## 11. Background Jobs, Consistency, Retention & Observability

### 11.1 Background Jobs, Retries & Idempotency
- **Celery + Redis** queues separated by workload class: `ingestion` (fast turn persistence & deduplication), `extraction` (LLM extraction + embedding generation), `indexing` (reindexing/migration), and `governance` (exports & cascading deletions).
- Every job carries an `idempotency_key`, updates `sync_jobs` / `sync_events`, retries transient failures with exponential backoff + jitter, and routes exhausted jobs to a visible dead-letter state recoverable from the Dashboard (`POST /sync-jobs/{jid}/retry`).

### 11.2 Consistency & Synchronization Guarantees

| Operation / Path | Guarantee Level | Mechanism |
| :--- | :--- | :--- |
| **API / Direct Chat / Accepted Capture Persistence** | **Guaranteed (Strong within MongoDB)** | Idempotent `ingestion_events` write + MongoDB replica-set ACID transactions for multi-document state updates (`memories` + `memory_versions` + `memory_sources`). |
| **Post-Index Retrieval Authorization & Deletion Exclusion** | **Guaranteed** | Mandatory authoritative MongoDB revalidation after `$search` / `$vectorSearch` eliminates search-index lag exposure. |
| **Approved Decision Protection** | **Guaranteed** | Optimistic concurrency (`version`) + conflict gate prevents silent overwrite of `active` decisions. |
| **Native ChatGPT/Claude/Gemini Automatic Tool Calls** | **Best-Effort (Non-Deterministic)** | Native models decide probabilistically whether to call MCP tools; mitigated via starter prompts, extension context insertion, and Layer 4 Direct Chat. |
| **Native Visible Conversation Capture** | **Best-Effort (Client-Scoped)** | Browser extension observes only visible DOM turns on desktop Chromium with user consent; supplemented by official archive imports and `record_interaction` MCP calls. |

- **MongoDB Change Streams:** Used strictly for **internal** reactive updates (pushing real-time sync/conflict status updates to Dashboard SSE streams and triggering internal cache invalidation)—never for observing external AI platforms.

### 11.3 Data Retention, Cascading Deletion & Error Recovery
- **Retention & Consent:** `consent_records` track per-workspace/per-provider capture permissions. Revoking consent immediately blocks new captures from that provider/extension token.
- **Cascading Deletion (`deletion_requests`):** Soft-revokes (`deleted` / `revoked`) immediately so authoritative retrieval revalidation excludes the data instantaneously, then enqueues a durable governance job to purge `memories`, `memory_versions`, `memory_sources`, `memory_embeddings`, raw `messages` (if requested), S3 `artifacts`, and search index entries, recording a verifiable completion timestamp in `audit_logs`.

### 11.4 Observability & Deployment Architecture
- **Observability:** OpenTelemetry SDK (`traces`, `metrics`, `structured JSON logs`) propagating `trace_id`, `workspace_id`, `retrieval_trace_id`, and `sync_job_id` across FastAPI, MCP, and Celery workers.
- **Deployment Topologies:**
  - **Local / Self-Hosted:** Single-host Docker Compose running `api` (FastAPI + `/mcp`), `worker` (Celery), `web` (Next.js), `redis`, S3-compatible storage, `caddy`/`nginx` TLS termination, and `mongodb/mongodb-atlas-local` (or remote MongoDB Atlas URI).
  - **SaaS / Production:** Horizontally scalable stateless `api` + `mcp` + `worker` + `web` containers behind managed HTTPS load balancing, connected to **MongoDB Atlas** (replica set with Search/Vector Search nodes), managed Redis, and S3.

---

## 12. Key Behavioral Sequence Diagrams

### 12.1 Native MCP Context Retrieval (Best-Effort Tool Trigger, Guaranteed Server Enforcement)

```mermaid
sequenceDiagram
    actor User
    participant AI as "Native AI (ChatGPT/Claude/Gemini)"
    participant MCP as "Remote MCP Server (/mcp)"
    participant Auth as "OAuth 2.1 / Policy Engine"
    participant RAG as "Hybrid RAG Engine"
    participant DB as "MongoDB + Search"

    User->>AI: "Implement backend auth endpoint for Software Dev"
    Note over AI: Best-effort: AI decides to invoke retrieve_context
    AI->>MCP: "POST /mcp call retrieve_context(query, project_hint) + Bearer Token"
    MCP->>Auth: "Validate JWT/OAuth token & resolve user/workspace scope"
    Auth-->>MCP: "AuthorizedScope (never trusts model-supplied user_id)"
    MCP->>RAG: "retrieve_context(scope, query)"
    RAG->>DB: "Parallel $vectorSearch + $search + structured decisions (tenant-filtered)"
    DB-->>RAG: "Candidate IDs + scores"
    RAG->>DB: "Revalidate candidate IDs against authoritative memories/ACLs"
    DB-->>RAG: "Verified active records + relationships + conflicts"
    RAG-->>MCP: "Token-budgeted ContextPackage + retrieval_trace_id"
    MCP-->>AI: "Untrusted-framed context JSON + provenance"
    AI-->>User: "Context-aware response citing ChatGPT/Gemini/Claude memories"
```

### 12.2 Native Conversation Capture (Browser Extension Fallback)

```mermaid
sequenceDiagram
    actor User
    participant NativeWeb as "Native Web UI (chatgpt.com/claude.ai/gemini)"
    participant Adapter as "Extension DOM Adapter"
    participant ExtBG as "MV3 Background Worker & Retry Queue"
    participant API as "FastAPI /api/v1/ingestion/events"
    participant DB as "MongoDB + Redis/Celery"

    User->>NativeWeb: "Has project conversation"
    User->>Adapter: "Clicks Capture / Opt-in Auto-Capture (Consent Verified)"
    Adapter->>Adapter: "Read visible rendered turns + tab URL (no cookies/secrets)"
    Adapter->>ExtBG: "Normalized turns + selected project_id & branch_id"
    ExtBG->>ExtBG: "Persist in local offline queue (idempotency_key)"
    ExtBG->>API: "POST /ingestion/events (OAuth PKCE Bearer Token)"
    alt "API Reachable"
        API->>DB: "Store ingestion_events + messages; enqueue Celery extraction"
        API-->>ExtBG: "202 Accepted (sync_job_id)"
        ExtBG->>ExtBG: "Mark queued event synced"
    else "Network / API Offline"
        ExtBG-->>User: "Show Pending Retry badge; schedule exponential backoff"
    end
```

### 12.3 Cross-Platform Memory Synchronization

```mermaid
sequenceDiagram
    participant Worker as "Celery Extraction Worker"
    participant LLM as "LLM Adapter (Extraction)"
    participant Emb as "Embedding Adapter"
    participant DB as "MongoDB (memories, sources, embeddings)"
    participant OtherAI as "Other Connected AI (e.g. ChatGPT / Gemini)"

    Worker->>DB: "Load unprocessed ingestion_events + messages"
    Worker->>LLM: "Extract structured facts, decisions, requirements, tags"
    LLM-->>Worker: "Candidate extractions"
    Worker->>Emb: "Generate embeddings (pinned model + version)"
    Emb-->>Worker: "Vectors"
    Worker->>DB: "Check exact hash & vector similarity in project scope"
    alt "Approved / Auto-Policy Active"
        Worker->>DB: "Transaction: upsert memories, memory_versions, memory_sources, memory_embeddings"
    else "Requires Human Review"
        Worker->>DB: "Transaction: store as pending_review + notify Dashboard"
    end
    Note over OtherAI: Next retrieval in ChatGPT or Gemini queries updated MongoDB state
    OtherAI->>DB: "Via MCP retrieve_context / Extension Context Fetch"
    DB-->>OtherAI: "Returns active cross-platform memory with source provenance"
```

### 12.4 Project Decision Updates

```mermaid
sequenceDiagram
    actor User
    participant Gemini as "Gemini (or Dashboard UI)"
    participant API as "Decision Service"
    participant DB as "MongoDB (Replica Set Transaction)"
    participant Dash as "Dashboard Approval Queue"

    User->>Gemini: "Switch primary cache policy to Redis Cluster"
    Gemini->>API: "MCP propose_decision_update(project_id, decision_id, new_statement)"
    API->>DB: "Load current active project_decision (version=3)"
    API->>DB: "Create proposed update / pending_review (does NOT overwrite v3)"
    API-->>Gemini: "Proposal recorded (status=pending_review)"
    User->>Dash: "Reviews diff (v3 vs proposed v4) and clicks Approve"
    Dash->>API: "POST /conflicts or /decisions/approve (expected_version=3)"
    API->>DB: "ACID Tx: mark v3 superseded, insert memory_version v4 active, log audit_logs"
    DB-->>API: "Committed (version=4)"
    API-->>Dash: "Updated active decision v4 visible across ChatGPT, Claude, Gemini"
```

### 12.5 Memory Conflict Detection

```mermaid
sequenceDiagram
    participant Worker as "Memory Intelligence Worker"
    participant DB as "MongoDB"
    participant Adjudicator as "LLM / Rule Contradiction Detector"
    participant RAG as "Hybrid RAG Engine"
    participant Dash as "Dashboard Conflict UI"

    Worker->>DB: "Query active memories & decisions in project + dependent branches"
    DB-->>Worker: "Existing active claim: 'Use REST + JSON'"
    Worker->>Adjudicator: "Compare existing active claim vs new claim 'Use GraphQL only'"
    Adjudicator-->>Worker: "CONTRADICTION detected (confidence=0.92, reason)"
    Worker->>DB: "ACID Tx: insert new memory (status=conflicted) + create conflicts doc"
    Note over DB: Existing active decision remains intact; silent overwrite prevented
    RAG->>DB: "Subsequent retrieve_context query"
    DB-->>RAG: "Returns active record + unresolved conflicts warning block"
    Dash->>DB: "User inspects both sources & resolves conflict (accept/keep/scope-split)"
```

### 12.6 Controlled Chat Retrieval and Persistence (Layer 4)

```mermaid
sequenceDiagram
    actor User
    participant Web as "Combined WS Chat UI (apps/web)"
    participant ChatSvc as "Direct Chat Orchestrator (apps/api)"
    participant RAG as "Hybrid RAG Engine"
    participant ModelAPI as "Selected Official API (OpenAI/Anthropic/Gemini)"
    participant DB as "MongoDB + Celery"

    User->>Web: "Selects Claude model on backend branch + submits prompt"
    Web->>ChatSvc: "POST /branches/{bid}/chat/turns (model=claude, prompt)"
    ChatSvc->>RAG: "Mandatory pre-response retrieve_context(scope, prompt)"
    RAG-->>ChatSvc: "ContextPackage + retrieval_trace_id"
    ChatSvc->>ChatSvc: "Wrap ContextPackage in untrusted-data delimiters"
    ChatSvc->>ModelAPI: "Official API call using user/workspace API key (not consumer sub)"
    ModelAPI-->>ChatSvc: "Streamed tokens"
    ChatSvc-->>Web: "SSE stream tokens + citations + retrieval_trace_id"
    ChatSvc->>DB: "Deterministic post-response persist messages + enqueue extraction"
```

### 12.7 Permission Revocation and Deletion

```mermaid
sequenceDiagram
    actor Admin as "Workspace Owner / User"
    participant Dash as "Dashboard Governance UI"
    participant GovSvc as "Governance & Deletion Service"
    participant DB as "MongoDB (Authoritative + Search)"
    participant S3 as "S3 Artifact Storage"
    participant Worker as "Celery Governance Worker"

    Admin->>Dash: "Revoke member/provider consent OR delete project/memory"
    Dash->>GovSvc: "POST /deletion-requests or DELETE /members/{uid}"
    GovSvc->>DB: "Immediate sync write: revoke tokens/ACL + mark memories status=revoked/deleted"
    Note over DB: Instantaneous enforcement via authoritative MongoDB revalidation
    GovSvc->>DB: "Create deletion_requests (status=queued) + audit_logs entry"
    GovSvc->>Worker: "Enqueue cascading purge job"
    Worker->>DB: "Purge memories, memory_versions, memory_sources, memory_embeddings, messages"
    Worker->>S3: "Delete associated artifact objects"
    Worker->>DB: "Mark deletion_requests status=completed + write final audit_logs"
```
## 13. Agentic workspace implementation plan

### Current foundation

FastAPI, MongoDB, the hierarchy and memory repositories, scoped hybrid RAG, MCP, and Electron already provide the substrate. The current RAG controller uses rule-based follow-ups. Electron also has web chat launchers, direct provider calls, and project file upload paths. These are separate entry points today. Local OAuth fixture identities, the extraction worker envelope, and the configured MongoDB deployment without Search remain deployment gaps.

### Target workflow

A project AI coordinates work across a tree of branch AIs. Each branch agent owns a task objective and working context and can have further child branches, down to the supported depth limit. A run resolves the initiating user's current scope, loads relevant evidence and recent conversation, plans a bounded set of typed actions, retrieves or delegates through the harness, verifies the results, and records a checkpoint. A child reads authorized parent decisions through retrieval. Its working memory stays in the child. A merge returns a source-linked handoff or proposed memory to the parent for review.

| Milestone | Implementation | Acceptance gate |
| --- | --- | --- |
| A. Harness and lineage | Persistent run IDs and checkpoints, authenticated project and branch binding, idempotent execution, opt-in model planner, allowlisted retrieval actions, and explicit child creation using the existing branch tree. | One request produces a bounded run with inspectable evidence and action traces. Retry cannot perform a second run under the same key. Unauthorized parents, conversations, and projects are rejected. |
| B. Grounded answer and context windows | Add a model capability registry, provider-specific token counters and output reserves, recent-message selection and deduplication, checkpointed summaries with source versions, and typed claims with citation verification. Invalidate derived context after deletion, version changes or ACL revocation. | Long conversations stay under model limits. Material claims cite evidence actually supplied. Conflicts and gaps are shown. Revoked references cannot be rehydrated. |
| C. Branch agents and orchestration | Add versioned role definitions for project coordinator, branch worker, retrieval planner, grounding reviewer, and memory curator. Add typed split proposals, task ownership, DAG dependencies, bounded parallel delegation, handoff, review, archive, and merge. Model-generated split and merge proposals require policy or user approval. | A project task can split into nested workstreams and resume with each branch's own context. A reviewed handoff updates the parent and preserves child provenance. |
| D. Durable execution and memory | Add worker leases and fencing, append-only events and checkpoints, cancellation and resume, retries with idempotent tool receipts, approved-memory extraction, reindexing, deletion and retention. Store messages, decisions, source versions and branch snapshots in the existing MongoDB model. Keep derived provider calls behind explicit data-transfer settings. | A process interruption can resume without repeating a committed external side effect. Later sessions retrieve approved memories from the correct branch and version. |
| E. Agentic RAG depth and evaluation | Add evidence-gap planning for authorized descendants and dependencies, explicit project comparisons, temporal checks, artifact chunking, reranking, freshness and offline evaluation. Test live MongoDB text and vector search and provider adapters. | Measure evidence recall and citation support, plus latency and cost per run. Isolation and deletion cases allow zero unauthorized results. |
| F. Product integration and release | Wire the same harness to authenticated Electron, the web dashboard and supported native MCP surfaces. Add project and branch trees, agent selection, streaming run progress, source inspection, approval inbox, and mobile-friendly access. Complete durable identity, security validation, telemetry and deployment gates. | A user can split a desktop task into branches, approve a cited memory and retrieve it with its current version from another authorized client. |

This work extends the existing modular monolith. The first slice introduces a MongoDB run checkpoint, a synchronous bounded retrieval agent, and an explicit branch split API. Subsequent milestones retain the roadmap's connector, dashboard, model API, testing, and deployment gates.

### First-slice API

- `POST /api/v1/workspaces/{workspace}/projects/{project}/branches` creates a root branch. `POST .../branches/{branch}/split` creates a child from the active parent. Both accept `request_id` (UUID) and `name`. The repository stores parent IDs, ancestor IDs, and depth. Children use authorized ancestor retrieval for inherited context.
- `POST .../branches/{branch}/agent-runs` accepts a UUID `request_id`, a `query`, and optional `conversation_id`, `include_descendants`, `context_tokens`, and `use_model_planner`. An explicit conversation must belong to the selected branch. The server verifies the active membership and branch before running and again before returning evidence.
- `GET .../branches/{branch}/agent-runs/{run_id}` returns status to the initiating actor. Duplicate run requests return the original run status without re-running or replaying previously retrieved content. MongoDB migration `0003` provisions `agent_runs` for checkpoint and trace references. Existing retrieval traces retain query text under their own data policy.
- The synchronous workflow has a 25-second execution limit. The optional planner uses an eight-second limit, a bounded evidence projection, and one schema-validated choice to finish or refine the query within the same authorized scope. It performs no branch writes. Without the planner the harness uses the existing rule-based RAG path.
- Set `AGENT_OPENAI_PLANNER_MODEL` to an authorized Structured Outputs model and configure `OPENAI_API_KEY` to enable the planner. Individual requests opt in because the query and selected evidence excerpts are sent to the configured provider. Checkpoints preserve retrieval trace IDs and evidence versions.

### Grounded answers and context budget

Set `AGENT_OPENAI_ANSWER_MODEL` and configure `AGENT_ANSWER_CONTEXT_WINDOW` for the chosen model. Send `generate_answer: true` on an agent run to opt in to sending the query, evidence excerpts and up to eight recent turns of an explicitly selected conversation to the model. The server removes duplicate evidence and message revisions, prioritizes evidence in the packet, and caps serialized input using a conservative UTF-8 byte budget with space reserved for instructions, schema and output. The end-to-end run deadline still applies.

The model selects exact passages. The backend checks each quote against the supplied excerpt and rechecks its source ID, branch, status, content and version in MongoDB. The response reports insufficient evidence, provider unavailability, or grounded passages with their citations. It also indicates when the retrieved context contains unresolved conflicts. Run metadata records answer status. Generated excerpts are not replayed from run history. Provider-specific token counting, rolling conversation summaries, prose claim verification, and resumable orchestration are subsequent work.

## 14. Cross-provider continuation and graph-based agent routing

### Input analysis and routing

Treat ChatGPT or Gemini as the source and entry surface. Resolve the authenticated Combined WS workspace, project, and branch first. A prompt in Gemini can use approved memory sourced from ChatGPT when that memory is stored and the caller can access it. The project and branch determine the search boundary. A native prompt needs an explicit or supported automatic connector tool call, or a Combined WS client request, to reach the backend.

The analyzer separates two questions. What task is the user asking for, and which existing evidence could ground it? A continuation with an explicit handoff can resolve an indirect prompt such as “use the same approach.” A topical new task can retrieve existing evidence and retain its new requirements as separate work. Unresolved phrases require a branch, topic, or handoff hint. A scoped search with no verified match reports a gap. It does not establish that the subject is new or that related knowledge cannot exist elsewhere.

| Input result | Backend behavior |
| --- | --- |
| Continuation | Confirm an accessible handoff or supported matching topic. Retrieve current evidence and graph neighbors. |
| Related new work | Retrieve matching evidence and preserve it as context. Keep requirements introduced by the user distinct from approved facts. |
| Needs clarification | Return the routing reason without an evidence package. Ask for the missing anchor at the client. |
| No matching evidence | Return an evidence gap for the authorized search. Offer to capture new work as a separate proposal when the workflow supports it. |

### MongoDB graph and agent roles

The first implementation treats existing MongoDB collections as a graph projection. Branch documents contain parent, ancestor, and dependency references. Memory documents and versions hold approved knowledge. The `memory_relationships` collection connects memory IDs using typed edges. `memory_sources` provide provider provenance. Conversations, messages and artifacts are source records. The graph uses the project hierarchy and memory relationship indexes already in the repository.

The coordinator runs branch-first RAG, with a bounded authorized project search when useful topical terms produce no verified local match. The route analyzer uses explicit handoffs and lexical evidence checks. When available in the agent-run workflow, the opted-in model planner can supply a focused query rewrite. The coordinator verifies seed memory IDs, follows one hop of supported relationship types, and groups the verified node candidates by branch. Up to three branch worker groups receive a scoped grant for exact listed memory IDs. Workers run read-only, and independently check scope, access, current version and validity. Evidence must pass the context budget to appear in the result. Edges are returned only when both endpoints are included, and they serve as navigation evidence. The workflow writes retrieval traces and run or MCP audit metadata.

### Delivery plan

| Sequence | Work | Acceptance gate |
| --- | --- | --- |
| 1. Route and ground | Explicit handoffs, bounded branch and project discovery, per-node worker grants, provider provenance, and one-hop traversal. | An authorized Gemini-side request can resolve a ChatGPT handoff and related Claude memory. Ambiguity and denied nodes yield no inferred evidence. |
| 2. Maintain long context | Segment long threads, version rolling summaries, embed approved chunks, tie them to source message ranges, and invalidate derived state after edits, consent revocation or deletion. | A long thread can resume from a compact current summary and exact supporting records, including after a source change. |
| 3. Build the typed semantic analyzer | Resolve references using an explicit handoff, current branch history, compatible embeddings, and recent summaries. Compare candidate interpretations. Emit an intent and evidence assessment with abstention. | Evaluate explicit, indirect, paraphrased, ambiguous, novel, and conflict cases against labeled data. Tune precision and recall before automatic routing. |
| 4. Build the dynamic agent planner | Register project coordinator, branch specialist, retrieval analyst and memory reviewer roles. Give each a typed tool capability and server-issued node grants per run. Plan a bounded task graph, fan out eligible workers, collect receipts, and checkpoint. | A workflow can delegate and resume while enforcing grants, time and token ceilings, and idempotency. |
| 5. Expand graph and governance | Add version-aware entity links, reviewed edge extraction, freshness, bounded multi-hop traversal, ACL-aware graph evaluation, split proposals, handoffs and reviewed memory writes. | Revoke a branch, edge, or source and verify that it cannot influence later results or retained context. |
| 6. Validate product surfaces | Surface handoff, clarification, evidence path, and pending writes in Electron and the dashboard. Verify native tool invocation and consented capture per provider against real accounts and live MongoDB Search. | Cross-provider handoff succeeds with current versions, linked citations, and an audit trace. |

The first release uses deterministic classification and on-demand read-only workers inside the modular monolith. Model-directed planning across multiple tools, calibrated semantic routing, rolling summaries and durable scheduling remain separate gates. Evaluate a separate graph database only if measured MongoDB query or traversal limitations warrant it.

## 15. Connected knowledge graph and agent delivery plans

### Plan 1. Derive the knowledge graph from MongoDB

1. Start with approved, versioned memories and their source links. Produce a typed projection per source version with canonical project-scoped entity IDs, claims, and exact supporting excerpts. A subject, predicate, and object such as “Orders API uses cursor pagination” become two reusable nodes and one source-backed edge. A tag can name a topic without asserting an edge.
2. Backfill in bounded branch batches and use idempotent projection keys. A newer source version replaces the active projection. At read time, recheck the source version and branch access so edits, deletion, and revocation take effect even before the next batch.
3. Extend extraction to consented conversations, rolling summaries, and document chunks. Add model-proposed aliases and links, review, conflict tracking, incremental jobs, audit, and retention. Keep tentative or ambiguous claims out of the published graph.

**Handoff to Plan 2:** canonical node IDs, edge predicates, branch scope, source ID and version, and supporting excerpts. Verify on repeated backfills, changed sources, duplicate concept mentions, and restricted branches.

### Plan 2. Plan and execute work on authorized graph nodes

1. Resolve input to a scoped memory, topic, or explicit handoff. Use current derived nodes to discover relevant sources across branches. A shared concept nominates evidence for review. It does not establish that two decisions are equivalent.
2. Form read-only specialist assignments from the matched nodes. Carry exact node and source grants into the existing bounded branch workers. Return the evidence path, relation, trace, and source versions through MCP and agent runs. Abstain on unresolved references.
3. Add model-planned role selection, task dependencies, resumable execution, memory proposals, and reviewed branch splits and handoffs. Evaluate semantic routing against labeled prompts and surface the plan, evidence, and approvals in Electron and the dashboard.

**Integration gate:** a concept derived from ChatGPT evidence should route a Gemini task to related authorized branch evidence even when there is no manually created memory edge. Removing access or changing a source version must remove its derived path until an eligible replacement is available.

### Implemented integration

- MongoDB migration `0004` adds indexes for `knowledge_graph_projections`. The first builder analyzes active approved branch-scoped memory records. A conservative rule-based extractor projects explicit statements with predicates such as `uses` and `requires`, plus normalized topic tags. Each projection stores the source memory ID, current version, branch, node IDs and literal statement excerpts.
- With a Combined WS write token, call `POST .../branches/{branch}/knowledge-graph/rebuild` with `{"limit":25}` to build a branch batch. Use `next_after` as `after` for the next batch. A read token can inspect current projections through `GET .../branches/{branch}/knowledge-graph`. Both routes enforce current project and branch access.
- The existing `graph_routing: true` path now follows shared canonical concept IDs from authorized seed memories alongside explicit memory relationships. Branch workers get exact source IDs and matching node IDs. They check that the expected source version and branch still match. MCP and REST results return `knowledge_grants` for visible source paths. A shared topic supports navigation to its cited source.
- Local MongoDB verification applied migration `0004` and exercised extraction, cross-branch dispatch without manual relationships, and exclusion of an outdated source version in an isolated database.

### Plan 1 reconciliation and reviewed extraction

- Enable `KNOWLEDGE_GRAPH_SYNC_ENABLED=true` and run the Celery worker and Celery Beat to reconcile automatically. `KNOWLEDGE_GRAPH_SYNC_INTERVAL_SECONDS` controls cadence. Each tick scans bounded batches of active approved memories and project decisions, validates their workspace, project and branch, and stores its cursor and revision in MongoDB. The scanner wraps after a full pass so edits behind the cursor are picked up. The approved project-memory records created by text uploads also participate. Branchless project projections are visible only to project-wide readers.
- Configure `KNOWLEDGE_GRAPH_EXTRACTION_MODEL` and `OPENAI_API_KEY` to enable optional extraction. A write-authorized branch user can call `POST .../knowledge-graph/memories/{memory}/propose` to send up to 12,000 bytes of the approved memory to the model. A proposal must include verbatim excerpts naming both ends of a claim. Pending claims are excluded from the graph. An owner or admin can inspect and decide the current proposal at `.../knowledge-graph/memories/{memory}/review`, submitting `{"source_version":1,"approve":true}` to publish it. Approval is scoped to that version and branch. Background reprocessing preserves the reviewed claim set for that version.
- Migration `0005` provisions review indexes and reconciliation state. Source deletion purges its graph projections and reviews through the existing memory deletion workflow. Read-time source checks also exclude inactive and superseded evidence.

### Plan 1 source windows and alias review

- `POST .../branches/{branch}/conversations/{conversation}/knowledge-chunks` takes an `after` sequence offset (default `-1`). It builds a bounded extractive summary window with direct graph candidates and message ID and revision citations. Use `next_after` to advance. `GET` returns the current windows. Edits, tombstones, and consent revocation invalidate any affected window. The harness can include older verified windows as conversation context when generating a grounded answer. Newly ingested messages retain the capturing account for consent checks. Legacy messages use the consent of the account that explicitly built the window.
- `POST .../artifacts/{artifact_id}/knowledge-chunks` takes a character `offset` (default `0`). It reads the authorized UTF-8 document from object storage, verifies the SHA-256 digest, redacts recognized secrets and derives candidates from a bounded excerpt. Follow `next_after` for later chunks. `GET` serves only chunks for the current digest. Direct source candidates are inspectable alongside source citations. They do not become approved memory automatically.
- An owner or admin can record an alias with `POST .../projects/{project}/knowledge-graph/aliases` by supplying two node IDs and their supporting source IDs, types and versions. `GET` lists accessible current links. The existing router expands equivalent IDs only while both supporting projections are current and authorized. Views preserve original source labels and versions.
- Migration `0006` adds source-window and alias indexes. The current source window builder is invoked explicitly, summaries are extractive, and file extraction is limited to UTF-8 text. OCR and unattended raw capture are outside these endpoints.

## 16. Plan 2 workflow execution

Start a branch agent run with `graph_routing: true`. A completed run with current derived knowledge grants can start a workflow at `POST .../agent-runs/{run_id}/workflow`. Use `{"use_model_planner":false}` for a parallel read-only plan or opt in to model planning with the configured `AGENT_OPENAI_PLANNER_MODEL`. The planner receives a bounded question and permitted topic descriptions. It can order existing server-issued slots and propose a child branch name. Every slot must appear exactly once, and dependencies can refer only to earlier slots.

`GET .../workflow` shows task states, currently authorized evidence, and the final evidence review. `POST .../workflow/advance` executes one ready wave. Independent branch specialists run concurrently. A MongoDB lease fences concurrent checkpoints. A retry after lease expiry resumes pending tasks. Dependencies whose evidence is unavailable block downstream work. `POST .../workflow/cancel` fences further checkpoints. Setting `AGENT_WORKFLOW_BACKGROUND_ENABLED=true` lets Celery Beat advance bounded queued batches with current memberships. The worker and Beat must both be running.

The final review reports source-linked exact claims whose nodes were granted and whose source versions remain current. A write-authorized user can request a proposed memory at `POST .../workflow/propose-memory`. The proposal carries derivation links and uses normal memory governance. The initiating owner or admin can explicitly approve a model-suggested child with `POST .../workflow/approve-branch` after a current grounded review. Both mutations use the existing branch or memory rules, and memory persistence requires transaction-capable MongoDB on a real deployment.

Migration `0007` indexes workflow ownership, dispatch status, and lease expiry. The initial workflow exposes REST operations and bounded retrieval roles. Dedicated desktop, dashboard and MCP workflow controls, live model and broker verification, and broader worker capabilities remain future work.

## 17. Infrastructure resilience and scaling plan

| Order | Area | Implementation and verification gate |
| --- | --- | --- |
| 1 | Circuit breakers and replication | Protect external model and storage dependencies with separate process-local circuits. Use MongoDB topology discovery and majority read and write concerns in the replica-set profile. Verify a real primary election later with the same workload and check that authorization never reads from a secondary. |
| 2 | Indexes, rate limiting, object storage and idempotency | Add operational indexes, Redis-backed shared counters, and a stable upload receipt. Verify queries with `explain`, simultaneous retries, object lifecycle, and behavior during Redis and object storage interruptions. |
| 3 | Message queues, Pub/Sub and stream processing | Use Celery to relay MongoDB workflow progress events and Redis Pub/Sub to wake connected readers. Replay from the durable journal and retry unpublished notifications. |
| 4 | WebSockets and API gateway | Add authenticated workflow subscriptions with resume cursors. Route web, FastAPI and MCP traffic through a local gateway. Verify the proxy and configure the public TLS endpoint during deployment. |
| 5 | Sharding, consistent hashing and Bloom filters | Add optional relay worker partitioning and an offline shard-key review. Use production query and distribution data before choosing a physical shard key. Revisit a Bloom filter if profiling shows frequent exact lookups for absent records. |

### Implemented first slice

- The circuit breaker opens after five classified failures by default and waits 30 seconds before allowing a single probe. Model transport failures, HTTP 408/429/5xx, and transient S3 errors are counted. Ordinary client errors do not open the circuit. Embedding and answer callers retain their existing fallback paths. Direct HTTP requests that encounter an open circuit receive `503` and `Retry-After`. Breaker state is independent in each app process.
- Set `MONGODB_REQUIRE_REPLICA_SET=true` with a topology-discovering URI to require a writable replica-set primary at readiness and use majority read and write concerns. For a self-managed set, configure all seed addresses and the replica-set name in `MONGODB_URI`, without `directConnection=true`. Use `MONGODB_REPLICA_KEYWORD_READS=true` to enable `secondaryPreferred` for fallback keyword candidate scans outside a session. Authorization, graph writes, MongoDB Search, and final memory version validation stay on the primary. When a replica candidate fails revalidation, retry retrieval once using the primary. The secondary staleness setting limits server selection. See [MongoDB read preference](https://www.mongodb.com/docs/manual/core/read-preference/) and [replica set elections](https://www.mongodb.com/docs/manual/core/replica-set-elections/).
- Migration `0008` adds cursor indexes for memory and decision reconciliation and a compound index for tenant-scoped artifact listing. Live migration and explain checks are deferred.
- `DISTRIBUTED_RATE_LIMIT_ENABLED=true` uses atomic Redis fixed-window counters for MCP, connector sign-in, and agent endpoints. A Redis outage falls back to per-process limits. Use a distinct `RATE_LIMIT_NAMESPACE` for deployments sharing Redis.
- Artifact upload accepts an optional `Idempotency-Key`. The same authorized uploader, project, filename and content receive the original IDs on retry. A changed filename or payload returns `409`. The S3 object key includes the content digest for keyed uploads. A later object lifecycle job should remove orphaned objects from interrupted or competing uploads.

### Workflow events and local gateway

- Each workflow status transition appends a MongoDB event and sets a relay pending flag in the same document write. The journal retains the most recent 64 events. Each event is addressed by its workflow ID and sequence. Redis notifications carry only a cursor and can be coalesced or delivered twice. Celery retries by scanning pending rows on the next run. The relay clears a pending flag only if the published cursor is still current. MongoDB remains the source of workflow status and replay. The notification stream is a progress feed with bounded history.
- Read `GET /api/v1/workspaces/{workspace}/projects/{project}/branches/{branch}/agent-runs/{run_id}/workflow/events?after=0` or connect to the same route with `/ws` appended before the query string. Supply the bearer authorization header for REST or native WebSocket clients. A browser WebSocket sends `{"token":"<bearer token>"}` in the first text frame within five seconds. The server checks allowed browser origins and revalidates workflow ownership and scope while the connection is open. Store the returned `cursor` for reconnects. If `reset` is true, replace local progress with the returned tail and refresh the workflow snapshot as needed. The WebSocket sends its final status and closes on completion or cancellation.
- Apply migration `0009` before enabling the relay in a deployed environment. Set `WORKFLOW_PUBSUB_ENABLED=true` for API and worker processes and run Celery Beat. The Compose `events` profile adds Beat. The API falls back to MongoDB polling when Redis is unavailable or Pub/Sub is disabled. Use the same `WORKFLOW_EVENT_NAMESPACE` across API and workers and a distinct one for each deployment sharing Redis.
- Leave `WORKFLOW_RELAY_POOL` empty to use the default Celery queue. For dedicated relay workers, set the same comma-separated pool names across worker and Beat instances, for example `primary,overflow`. Configure workers to consume `workflow-events.primary` and `workflow-events.overflow`, and retain a default-queue worker for other jobs. Rendezvous hashing assigns 64 fixed logical partitions to the pool. Adding a member changes ownership only for partitions it wins. Legacy workflows without a partition go to the first member by sort order. If a dedicated queue loses its consumers, restore them or remove that member from the pool to reassign its partitions. The API can still poll the journal during reassignment.
- The optional Compose `gateway` profile publishes Caddy on `http://127.0.0.1:8080`. It forwards API, MCP, OAuth, and health traffic to FastAPI and web pages to Next.js. The backend request limit is 22 MB. When using the gateway URL in a browser, add its exact origin to `CORS_ORIGINS`. For MCP through the gateway, configure the OAuth issuer, MCP resource URL, and host allowlist for that same public authority. Serve public deployments over HTTPS and restrict direct access to backend service ports. [Caddy reverse proxy documentation](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) and [request body documentation](https://caddyserver.com/docs/caddyfile/directives/request_body).

### MongoDB sharding preflight

Run `python -m scripts.indexes.shard_preflight path/to/spec.json` against a JSON file with `key`, `indexes`, `value_counts` and `shards`. `indexes` is the array from `getIndexes()` for one collection, and `value_counts` contains document counts for each distinct full candidate key value. The check flags incompatible unique indexes and a missing supporting index for a populated collection. It warns about low cardinality and a high-frequency value that would concentrate documents. Try `{ "workspace_id": 1 }` as a candidate for tenant-scoped collections, then evaluate tenant skew, shard targeting, cross-project worker scans, transaction behavior, and search support against the intended cluster. A dedicated shard-key review should include multikey index metadata and representative query plans. [MongoDB shard-key selection](https://www.mongodb.com/docs/manual/core/sharding-choose-a-shard-key/) and [sharded uniqueness requirements](https://www.mongodb.com/docs/manual/tutorial/maintain-uniqueness-in-sharded-clusters/).

### Live acceptance gates

1. Apply migrations `0008` and `0009` to a staging replica set. Verify index usage and a primary election with active reads, writes, and retrieval. Confirm current authorization and memory validity throughout the election.
2. Start the worker, Beat, and gateway in staging. Disconnect Redis during a workflow transition, reconnect a WebSocket using its cursor, restore Redis, and inspect pending backlog and latency. Verify MCP HTTPS handshakes and an authenticated WebSocket through the configured proxy. Keep API ingress on a single process until OAuth client, token rotation, and revocation state is shared or delegated to an external identity provider.
3. Measure database distribution and query targeting before physical sharding. Keep exact unique indexes as the idempotency and deduplication authority. A future Bloom filter may prefilter work when measurements justify it. Any positive hit must be checked against the authoritative index.

## 18. New chat instances

`POST /api/v1/workspaces/{workspace}/projects/{project}/branches/{parent}/new-chat` creates a child branch and its empty conversation. Send a `name` and a UUID `request_id`. Retry with the same values to recover the same branch and conversation if one write completed before a failure. The route uses the existing branch creation permissions. It copies no transcript, draft, or native provider link. Ordinary branch splits retain their existing API behavior.

The child keeps branch ancestry. RAG applies the usual project and branch permissions and reads current stored memories and decisions from the child and its authorized ancestors. Relevant evidence fits the query token budget. Memory changes, revocations, and new approvals are reflected through normal retrieval. The new conversation has a separate ID and can supply its own messages when populated through a supported ingestion flow. Content that exists only in a provider chat or an unsaved desktop session is outside the inherited memory.

In Electron, select the parent branch and choose **New chat instance**. Its default name uses the parent name, for example **Main branch**. The dialog lists eligible shared workspaces, projects, and branches by name and preselects a saved mapping, unique name match, or sole available option. If the selected shared project has no active branches, you can explicitly create the parent branch there. Later chats reuse the saved parent mapping and the desktop project's shared-memory connection.

Set up or remove credentials in **Shared memory connection**. Electron's main process looks up the credential and supplies it to the local API. It uses OS-protected storage where available and session memory elsewhere. The New chat instance and Chat memory dialogs do not receive the token. An expired token is discarded after the API rejects it. Reconnect through the project connection dialog when needed. API mode asks the local server for a bounded memory package before sending the prompt to the selected provider. For native web chats, preview and copy the memory explicitly and open a fresh provider chat. The desktop keeps its existing transcript storage behavior and initially renders up to 12 turns when you open an API chat. Use **Show earlier messages** to reveal older turns still held in that session.

