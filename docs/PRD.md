# Combined WS — Product Requirements Document (PRD)

**Document Version:** 1.0.0  
**Last Updated:** 2026-12-13  
**Phase:** Phase 01 — Product Requirements and Integration Feasibility  
**Status:** Phase 01 requirements baseline  

---

## 1. Executive Summary & Product Vision

**Combined WS (Combined Workspace)** is a vendor-independent, cross-platform AI project intelligence and persistent memory infrastructure connecting **OpenAI ChatGPT**, **Anthropic Claude**, and **Google Gemini** to a unified external persistent **MongoDB** database.

Users continue working in their preferred native AI chat surfaces (or an optional API-controlled Combined WS chat workspace) while maintaining shared, governed, branch-scoped project memory:

- **Cross-Platform Continuity:** Architectural decisions made in ChatGPT, backend implementation context developed in Claude, and frontend/UX specifications iterated in Gemini are captured with explicit consent, extracted into structured memories, versioned, and retrievable across all connected platforms.
- **Not a Chat Aggregator or Raw Transcript Dump:** Combined WS separates raw captured conversation logs (`conversations`, `messages`) from structured, lifecycle-governed knowledge (`memories`, `memory_versions`, `memory_sources`, `project_decisions`, `conflicts`, `memory_relationships`).
- **Hierarchical Isolation:** Context is organized into `Workspace → Project → Branch → Sub-branch → Conversation → Message`, preventing cross-tenant and cross-project contamination while allowing explicit, authorized cross-branch dependency retrieval.

---

## 2. Target Users & Personas

| Persona ID | Role | Primary Need | Primary Surface |
| :--- | :--- | :--- | :--- |
| **USR-01** | **Solo Polyglot Builder / Founder** | Uses ChatGPT for architecture/planning, Claude for backend coding, Gemini for UI/UX; loses hours re-explaining decisions across tools. | Native ChatGPT, Claude, Gemini + Browser Extension + Personal Workspace |
| **USR-02** | **Engineering Tech Lead / Architect** | Needs approved decisions, constraints, and requirements version-controlled so AI outputs never silently contradict or overwrite prior architecture. | Management Dashboard + Remote MCP + Org Workspace |
| **USR-03** | **Cross-Functional Product Team** | Multiple contributors work across different AI models on frontend, backend, data, and QA branches of the same project. | Organization Workspace + RBAC + Branch Explorer + Conflict Queue |
| **USR-04** | **Security / Governance Admin** | Requires strict tenant isolation, consent records, audit trails, no credential leakage, and verifiable data export/deletion. | Security/Privacy Console + Audit Logs + Deletion Controls |

---

## 3. Core Use Cases

The first acceptance pilot serves a small engineering team or agency that already switches assistants. Start with a synthetic project and a ChatGPT-to-Claude decision handoff, then qualify Gemini independently. Judge the flow on whether a teammate can find the current approved revision, inspect its source, resume an open task, and see a clear review state after revocation. This is the initial delivery priority. The full scope below continues to cover all three providers and each of the four integration layers.

- **UC-01 Cross-Platform Feature Implementation:** User maps ChatGPT (`architecture`), Claude (`backend`), and Gemini (`frontend`) threads to branches under external project `Software Development`. When asking Claude to implement an API endpoint, Claude retrieves approved architecture decisions from ChatGPT and UI contracts from Gemini via MCP or browser context insertion.
- **UC-02 Decision Evolution & Contradiction Prevention:** An approved database or API contract decision changes in Gemini. Combined WS detects the contradiction against the active `project_decision`, creates a `conflict` / `proposed` update rather than silently overwriting history, and surfaces the update after review so ChatGPT and Claude retrieve the latest active version.
- **UC-03 Explicit Cross-Platform Handoff:** User finishes an architecture spike in ChatGPT and calls `create_handoff` (or triggers handoff in the extension/dashboard) targeting the `backend` branch in Claude with a bounded context package and provenance references.
- **UC-04 Consent-Based Capture Where Native Hooks Are Absent:** Because native AI platforms lack automatic pre/post-response hooks, the user either explicitly invokes MCP tools (`retrieve_context`, `record_interaction`, `propose_memory`) or uses the Chromium Manifest V3 extension to capture visible turns and insert retrieved context on demand.
- **UC-05 API-Controlled Deterministic Workspace:** User requires guaranteed pre-response retrieval and post-response persistence without relying on probabilistic native MCP tool invocation; user switches between OpenAI, Anthropic, and Gemini APIs inside Combined WS using their own API credentials (or workspace-configured keys), clearly separated from consumer subscriptions.

---

## 4. Scope Definition: MVP vs. Full Production

### 4.1 MVP Scope (Phases 03–10 Core)
1. Email/OIDC authentication, personal & basic organization workspaces with RBAC (`owner`, `admin`, `editor`, `viewer`).
2. External `Project` and hierarchical `Branch` / `Sub-branch` CRUD with cross-branch dependency links.
3. Manual & assisted `provider_project_mappings` and `provider_conversation_mappings` across ChatGPT, Claude, and Gemini.
4. Idempotent conversation/message ingestion via MCP (`record_interaction`), browser extension capture, and supported exports/imports.
5. MongoDB-backed memory extraction (`proposed` → `pending_review` → `active`), exact/semantic deduplication, versioned `project_decisions`, and conflict flagging.
6. Hierarchical Hybrid RAG (`$vectorSearch` + `$search` + structured queries + `$rankFusion` or app-level RRF fallback) with mandatory tenant/branch revalidation and token-budgeted Context Package output.
7. Remote HTTPS MCP server (`OAuth 2.1` + PKCE/DCR/CIMD) exposing the 16 canonical tools.
8. Chromium Manifest V3 browser extension with independent ChatGPT, Claude, and Gemini adapters, consent controls, context preview/insertion, and offline retry queue.
9. Next.js Management Dashboard covering workspace/project/branch explorer, memory/decision/conflict review, sync monitor, RAG retrieval playground, export, and deletion.

### 4.2 Full-Production Scope (Phases 11–13 & Extended Governance)
1. Optional API-controlled multi-model chat interface (single-model switching + explicitly opt-in multi-model comparison) with clear API billing separation.
2. Advanced organization governance: SSO/SAML/OIDC enterprise directory integration, granular branch-level ACL overrides, configurable backup/retention schedules.
3. Automated embedding-model migration & blue/green vector index reindexing without downtime.
4. Document & binary artifact storage (S3-compatible) with extraction pipelines and artifact memory linking.
5. Full OpenTelemetry observability, CI/CD security gates, automated RAG evaluation benchmarks (precision/recall/groundedness/isolation), and hardened self-hosted + SaaS deployment manifests.

---

## 5. Functional Requirements

### 5.1 Workspace, Project, Branch & Conversation Management
- **FR-001 (Authentication & Accounts):** Support user registration, login, session management, OAuth 2.1/OIDC linkage, and token revocation. *(Scope: MVP)*
- **FR-002 (Personal & Organizational Workspaces):** Support personal workspaces (1 owner) and organizational workspaces with role-based membership (`workspace_members`, `roles`, `permissions`). *(Scope: MVP)*
- **FR-003 (External Project Management):** Users can create, configure, archive, and delete unified external projects independent of any AI vendor, with stable internal UUID/ULID identifiers. *(Scope: MVP)*
- **FR-004 (Hierarchical Branches & Sub-Branches):** Projects support hierarchical branches (`parent_branch_id`, materialized path/ancestors) and explicit cross-branch dependency declarations (`depends_on_branch_ids`). *(Scope: MVP)*
- **FR-005 (Provider-Independent Conversations & Messages):** Store logical `conversations` and bounded `messages` (stored as individual documents referenced by `conversation_id`, never unbounded arrays in one document) supporting multiple providers within the same branch. *(Scope: MVP)*

### 5.2 Provider Connections & External Mappings
- **FR-006 (Provider Connections):** Track user/workspace `provider_connections` (`chatgpt`, `claude`, `gemini`, plus direct API configs) with explicit capability metadata and connection health status. *(Scope: MVP)*
- **FR-007 (Native-to-External Project Mappings):** Map zero, one, or multiple native AI projects/custom workspaces (when user-identified) to a single Combined WS external project (`provider_project_mappings`). *(Scope: MVP)*
- **FR-008 (Native Conversation-to-Branch Mappings):** Map native conversation IDs or user-labeled threads to an external Combined WS branch (`provider_conversation_mappings`), supporting explicit manual selection when native IDs are unavailable. *(Scope: MVP)*
- **FR-009 (Supported Import Ingestion):** Support ingesting official platform exports (ChatGPT `conversations.json` export ZIP, Claude data export, Google Takeout / Workspace Gemini exports, or Markdown/JSON transcripts) with source provenance tagged as `explicit_import`. *(Scope: MVP)*

### 5.3 Conversation Ingestion & Persistent Memory Management
- **FR-010 (Idempotent Event Ingestion):** Every captured turn or message enters `ingestion_events` with a stable idempotency key (`provider`, `external_event_id` or content-turn hash), supporting out-of-order arrival, message edits, regenerated responses, and branch forks. *(Scope: MVP)*
- **FR-011 (Provenance Separation):** Distinguish `native_observed` (extension/connector), `explicit_import`, `api_controlled`, and `manual_submission` origins; never mark unobserved native conversations as synchronized. *(Scope: MVP)*
- **FR-012 (Ten Memory Categories):** Support `episodic`, `semantic`, `procedural`, `project`, `branch`, `decision`, `working`, `artifact`, `preference`, and `relationship` memories. *(Scope: MVP)*
- **FR-013 (Mandatory Memory Metadata):** Each `memories` document stores `memory_id`, `workspace_id`, `project_id`, optional `branch_id`/`conversation_id`, `category`, `scope` (`workspace|project|branch|conversation`), `content`, `source_provider`, `source_refs`, `created_at`, `updated_at`, `version`, `valid_from`/`valid_to`, `approval_status`, `confidence`, `tags`, `related_memory_ids`, `access_policy`, and `embedding_metadata`. *(Scope: MVP)*

### 5.4 Memory Extraction, Versioning & Conflict Resolution
- **FR-014 (Structured Memory Extraction):** Extract candidate memories, decisions, requirements, tasks, and relationships asynchronously via Celery workers using provider-independent LLM adapters. *(Scope: MVP)*
- **FR-015 (Epistemic & Lifecycle Governance):** Enforce lifecycle states (`proposed`, `pending_review`, `active`, `conflicted`, `superseded`, `rejected`, `archived`, `deleted`, `revoked`). Model-generated extractions enter as `proposed` or `pending_review`; approved facts/decisions are never silently overwritten. *(Scope: MVP)*
- **FR-016 (Duplicate Detection & Consolidation):** Detect exact hash duplicates and semantic near-duplicates via vector similarity + LLM/rule adjudication; link corroborating sources in `memory_sources` rather than creating duplicate active memories. *(Scope: MVP)*
- **FR-017 (Versioned Project Decisions):** Maintain `project_decisions` with immutable `memory_versions` snapshots, rationale, supersession chains (`supersedes_version_id`), and approval attribution. *(Scope: MVP)*
- **FR-018 (Contradiction Detection & Conflict Resolution):** Detect conflicting claims/decisions within project or dependent-branch scopes, create `conflicts` records, block silent promotion, and provide dashboard/API resolution workflows (accept new & supersede old, keep existing & reject new, merge/scope-split). *(Scope: MVP)*

### 5.5 Hierarchical & Hybrid RAG Retrieval
- **FR-019 (Hierarchical Scope Resolution):** Resolve authorized scopes in precedence order: active conversation → active branch → parent/ancestor branches → explicitly linked dependency branches → project shared scope → workspace shared scope. *(Scope: MVP)*
- **FR-020 (Hybrid MongoDB Retrieval):** Execute semantic vector search (`$vectorSearch`), full-text keyword search (`$search`), and structured metadata/decision queries combined via `$rankFusion` (when verified supported on target MongoDB deployment) or deterministic application-level Reciprocal Rank Fusion (RRF) fallback. *(Scope: MVP)*
- **FR-021 (Temporal & Version Filtering):** Filter out `rejected`, `archived`, `deleted`, `revoked`, and `superseded` items by default (unless historical lookup is explicitly requested) and honor `valid_from`/`valid_to` bounds. *(Scope: MVP)*
- **FR-022 (Authoritative Post-Index Revalidation):** Revalidate every search-index candidate ID against authoritative MongoDB `memories` / `project_decisions` records for tenant/project/branch ACLs, deletion status, and latest version before assembly. *(Scope: MVP)*
- **FR-023 (Token-Budgeted Context Package & Grounding):** Assemble a structured Context Package (Section 13 of `AGENTS.md`) respecting configurable token budgets, including `retrieval_trace_id`, `sync_freshness`, `conflicts`, `uncertainties`, and explicit distinction between missing knowledge and confirmed negative facts. *(Scope: MVP)*
- **FR-024 (Configurable Reranking & Embedding Safety):** Support pluggable rerankers and enforce strict embedding model/dimension/version matching (`memory_embeddings`) with zero cross-model vector mixing and safe reindexing jobs. *(Scope: MVP for model matching; Full Prod for zero-downtime migration)*

### 5.6 Remote MCP Server (`packages/mcp`)
- **MCP-001 (Transport & Protocol Compliance):** Implement Remote MCP over **Streamable HTTP** (`POST`/`GET`/`DELETE /mcp`) per official MCP specification and Python `mcp` SDK, with optional SSE backward-compatibility only if required by a verified client. *(Scope: MVP)*
- **MCP-002 (OAuth 2.1 Authorization):** Act as an OAuth 2.1 Resource Server with RFC 9728 Protected Resource Metadata (`/.well-known/oauth-protected-resource`), RFC 8414 Authorization Server Metadata discovery, PKCE (`S256`), RFC 8707 resource indicators, and DCR / CIMD compatibility for ChatGPT, Claude, and Gemini. *(Scope: MVP)*
- **MCP-003 (Canonical 16-Tool Surface):** Expose strictly schema-validated tools: `list_workspaces`, `list_projects`, `list_branches`, `get_project_context`, `get_branch_context`, `resolve_conversation`, `retrieve_context`, `search_memories`, `get_memory`, `get_memory_history`, `record_interaction`, `propose_memory`, `propose_decision_update`, `report_conflict`, `create_handoff`, and `get_sync_status`. *(Scope: MVP)*
- **MCP-004 (Safety Annotations & Tool Governance):** Annotate read tools with `readOnlyHint: true` and state-changing tools with explicit write/approval hints (`readOnlyHint: false`, `destructiveHint` where appropriate) per MCP spec; prohibit model-supplied `user_id` spoofing and unrestricted DB queries; keep destructive deletions and permission edits in the dashboard only. *(Scope: MVP)*

### 5.7 Browser Extension (`apps/extension`)
- **EXT-001 (Manifest V3 Architecture):** Chromium Manifest V3 TypeScript extension (WXT or equivalent maintained bundler) with **zero remotely hosted code**, scoped `host_permissions` strictly limited to ChatGPT (`chatgpt.com`, `chat.openai.com`), Claude (`claude.ai`), and Gemini (`gemini.google.com`) domains plus configured Combined WS API origin. *(Scope: MVP)*
- **EXT-002 (Independent Provider Adapters):** Separate adapter modules for ChatGPT, Claude, and Gemini DOM/UI interaction; never read browser cookies, passwords, session tokens, hidden system prompts, or undocumented private backend endpoints. *(Scope: MVP)*
- **EXT-003 (Consent-First Capture & Mapping):** Require explicit user consent (`consent_records`) before capturing visible conversation turns; allow selecting workspace, project, and branch, and identifying/mapping active conversation URL/ID where visible. *(Scope: MVP)*
- **EXT-004 (Context Retrieval, Preview & Explicit Insertion):** Fetch a Context Package from Combined WS, render a human-inspectable preview (including source providers, versions, and conflicts), and insert formatted context into the native composer only upon explicit user action. *(Scope: MVP)*
- **EXT-005 (Offline Recovery & Retry Queue):** Persist unsynced captured events in local extension storage (`chrome.storage.local` / IndexedDB) with exponential backoff retry and visible sync status badges. *(Scope: MVP)*

### 5.8 Management Dashboard (`apps/web`)
- **FR-025 (Core Governance UI):** Next.js + React + TypeScript + Tailwind + shadcn/ui dashboard supporting authentication/onboarding, workspace & RBAC management, project & hierarchical branch explorer, and provider connection/mapping management. *(Scope: MVP)*
- **FR-026 (Knowledge & Conflict Workflows):** Unified conversation viewer, persistent memory explorer/search, versioned decision registry, source provenance inspector, conflict resolution queue, and approval workflow for `proposed` / `pending_review` memories. *(Scope: MVP)*
- **FR-027 (Monitoring, RAG Playground & Privacy Controls):** Real-time sync job/event status and failure recovery UI, RAG retrieval playground with full Context Package & `retrieval_trace` inspection, privacy/consent controls, JSON/Markdown data export, and verifiable deletion workflows. *(Scope: MVP)*
- **FR-028 (Artifact & Document Management):** Upload, tag, version, and index project artifacts stored in S3-compatible object storage with extracted artifact memories. *(Scope: Full Prod)*

### 5.9 Optional Controlled Multi-Model Chat
- **FR-029 (Direct Model API Workspace):** Optional Combined WS chat UI integrating official OpenAI, Anthropic, and Google Gemini SDKs/APIs with deterministic pre-response RAG retrieval and post-response interaction/memory persistence. *(Scope: Full Prod — Phase 11)*
- **FR-030 (Single-Model Switching & Opt-In Comparison):** Support switching models mid-branch while preserving shared branch/project memory; never invoke all three models automatically unless the user explicitly enables side-by-side comparison mode. *(Scope: Full Prod — Phase 11)*
- **FR-031 (API Credential & Billing Separation):** Clearly separate native consumer subscriptions (ChatGPT Plus/Pro, Claude Pro/Max, Gemini Advanced) from API keys/usage billing in UI, storage (encrypted BYOK or metered workspace keys), and docs. *(Scope: Full Prod — Phase 11)*

### 5.10 Privacy, Security, Access Control & Data Lifecycle
- **SEC-001 (Tenant & Branch Isolation):** Enforce `workspace_id` and `project_id` (+ branch ACLs) on every API route, MCP tool, Celery task, and MongoDB/Search query; server-side MongoDB access only. *(Scope: MVP)*
- **SEC-002 (Untrusted Content Defense / Prompt-Injection Resistance):** Wrap retrieved memories/conversations in explicit untrusted-data delimiters/schemas; retrieved content must never execute code, escalate permissions, or mutate policies. *(Scope: MVP)*
- **SEC-003 (Input Validation & NoSQL Injection Prevention):** Validate all payloads via strict Pydantic v2 models; prohibit raw unvalidated user dicts inside MongoDB filter/aggregation operators (`$where`, `$regex` injection, operator injection). *(Scope: MVP)*
- **SEC-004 (Secrets & Credential Security):** Encrypt OAuth tokens and API keys at rest (envelope/KMS or authenticated symmetric encryption); never hardcode secrets or expose DB credentials to browsers/models. *(Scope: MVP)*
- **SEC-005 (Audit Logging, Export & Cascading Deletion):** Log auth events, MCP invocations, memory approvals, conflict resolutions, exports, and deletions in `audit_logs`. Deletion/revocation requests (`deletion_requests`) must cascade across `memories`, `memory_versions`, `memory_embeddings`, search indexes, and S3 artifacts with verifiable completion status. *(Scope: MVP for audit/export/deletion; Full Prod for automated retention policies)*

---

## 6. Non-Functional Requirements

- **NFR-001 (Availability & Durability):** Zero silent data loss on accepted ingestion events; durable Celery + Redis retry queues with dead-letter recovery (`sync_jobs`, `sync_events`).
- **NFR-002 (Retrieval Latency):** Context retrieval (`retrieve_context`) p95 ≤ 1.5s for projects up to 10,000 active memories (excluding external LLM rerank if enabled), measurable via `retrieval_traces`.
- **NFR-003 (Concurrency & Document Bounds):** Respect MongoDB 16 MB BSON document limit via referenced collections and bounded metadata arrays; support optimistic concurrency (`version` / `etag`) on memory and decision updates.
- **NFR-004 (Observability):** Structured JSON logging with correlation/trace IDs (`retrieval_trace_id`, `sync_job_id`) and OpenTelemetry instrumentation hooks across API, MCP, and workers.
- **NFR-005 (Portability):** Self-hostable via Docker Compose (with verified MongoDB Search/Vector Search local image or Atlas connection) and SaaS-capable without code forks.
- **NFR-006 (Testability & Quality Gates):** Automated Pytest (unit, integration, security, RAG eval), Vitest (web/extension unit), and Playwright (dashboard/extension E2E) suites; zero mock-passing reported as production verification.

---

## 7. Traceability to Acceptance Criteria

Every requirement ID defined in this PRD maps to objective, testable verification criteria in [ACCEPTANCE_CRITERIA.md](file:///d:/Work/combined%20workspace/docs/ACCEPTANCE_CRITERIA.md).
