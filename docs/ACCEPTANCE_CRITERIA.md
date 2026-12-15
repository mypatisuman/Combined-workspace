# Combined WS — Measurable Acceptance Criteria

**Last Updated:** 2026-12-13  
**Parent Document:** [PRD.md](file:///d:/Work/combined%20workspace/docs/PRD.md)  
**Rule:** Every acceptance criterion requires observed automated test execution or verified runtime evidence before being marked **Passed**.

---

## 1. Phase 01 Acceptance Criteria

| AC ID | Target | Measurable Criterion | Verification Method |
| :--- | :--- | :--- | :--- |
| **AC-P01-01** | PRD Completeness | `docs/PRD.md` defines personas, use cases, pilot priority, MVP and production scope, functional and non-functional requirements, and acceptance traceability. | Review against AGENTS.md and the use cases. |
| **AC-P01-02** | Provider Matrix | `docs/PROVIDER_CAPABILITIES.md` classifies all 12 capability dimensions across ChatGPT, Claude, Gemini, and MV3 Extension strictly using `supported`, `conditional`, `unsupported`, or `unverified` with official doc references. | Cross-check against researched official docs. |
| **AC-P01-03** | Feasibility & Fallbacks | `docs/INTEGRATION_FEASIBILITY.md` includes a Go/No-Go assessment per integration layer and explicit fallbacks for every `conditional`/`unsupported` capability. | Cross-check against Phase 01 Tasks B & D. |
| **AC-P01-04** | MCP protocol proof | The current `mcp/` implementation demonstrates authenticated Streamable HTTP using synthetic data for tool discovery, reads and writes. The isolated pilot documents provider setup. | Existing automated MCP/OAuth tests over HTTP and a separate record for signed-in provider acceptance. |

---

## 2. Core Functional & Security Acceptance Criteria (Phases 02–13)

### 2.1 Workspaces, Projects, Branches & Mapping
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-001** | `FR-001`, `FR-002` | Authenticated user can create personal & org workspaces, invite members with roles, and receive HTTP `403` when accessing another workspace without membership. |
| **AC-002** | `FR-003`, `FR-004` | User can create external projects, nested branches/sub-branches (≥3 levels deep), and cross-branch dependencies; cycle creation in branch hierarchy or dependencies is rejected with `422`. |
| **AC-003** | `FR-005` | Storing 5,000 messages in a single logical conversation creates 5,000 bounded `messages` documents without growing any single document near the 16 MB BSON limit. |
| **AC-004** | `FR-006`..`FR-009` | Multiple native projects (e.g., 1 ChatGPT + 1 Claude + 1 Gemini mapping) map to 1 external project; multiple provider conversations map to 1 external branch; official export import creates `explicit_import` records with provenance preserved. |

### 2.2 Ingestion, Memory Intelligence & Versioning
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-005** | `FR-010`, `FR-011` | Re-submitting the identical `ingestion_events` idempotency key 3 times produces exactly 1 stored message and 0 duplicate memories; out-of-order and edited-message events preserve sequence/revision history. |
| **AC-006** | `FR-012`, `FR-013` | Extracted memories persist all mandatory metadata fields across all 10 categories with valid `memory_sources` links to origin messages and providers. |
| **AC-007** | `FR-014`..`FR-016` | Model-extracted facts enter as `proposed` or `pending_review` (never auto-`active` without configured approval policy); exact/semantic duplicates consolidate into `memory_sources` rather than spawning redundant active records. |
| **AC-008** | `FR-017`, `FR-018` | Submitting a contradicting decision against an `active` `project_decision` creates a `conflicts` document and preserves the prior active version intact (`memory_versions` count increments only upon explicit resolution). |

### 2.3 Hierarchical Hybrid RAG
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-009** | `FR-019`, `FR-020` | Hybrid retrieval combines `$vectorSearch`, `$search`, and structured queries via `$rankFusion` (or deterministic RRF fallback) across active branch, ancestor/dependency branches, and project scope, returning provenance from all connected providers. |
| **AC-010** | `FR-021`, `FR-022` | A memory soft-deleted or revoked in MongoDB is excluded from returned Context Packages even if still present in a lagging search index (verified via simulated index-lag test). |
| **AC-011** | `FR-023`, `FR-024`, `NFR-002` | Returned Context Package never exceeds caller `max_tokens` budget, attaches `retrieval_trace_id` + `sync_freshness`, rejects mismatched embedding model/dimensions, and achieves retrieval eval thresholds defined in Phase 12 (`docs/TESTING.md`). |

### 2.4 Remote MCP Server (`packages/mcp`)
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-012** | `MCP-001`, `MCP-002` | Unauthenticated `POST /mcp` returns HTTP `401` with `WWW-Authenticate` pointing to `/.well-known/oauth-protected-resource`; valid OAuth 2.1 bearer token succeeds over Streamable HTTP. |
| **AC-013** | `MCP-003`, `MCP-004` | All 16 tools pass JSON Schema validation tests; read tools advertise `readOnlyHint: true`; write tools advertise `readOnlyHint: false`; supplying a forged `user_id` parameter in tool args cannot access another user's workspace. |

### 2.5 Browser Extension & Synchronization
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-014** | `EXT-001`, `EXT-002` | Extension builds as Manifest V3 with zero `eval`/remote scripts and `host_permissions` restricted strictly to ChatGPT, Claude, Gemini, and Combined WS API origins; static audit confirms zero access to `document.cookie` or password fields. |
| **AC-015** | `EXT-003`..`EXT-005` | Capture is blocked until consent is recorded; context preview renders before manual insertion into the composer; events captured while API is offline persist locally and flush cleanly once API returns `200`. |

### 2.6 Management Dashboard & Multi-Model Workspace
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-016** | `FR-025`..`FR-027` | E2E Playwright tests verify login, workspace/project/branch creation, mapping setup, memory approval, conflict resolution, RAG playground trace display, export download, and deletion trigger. |
| **AC-017** | `FR-029`..`FR-031` | Direct API workspace retrieves branch/project context before invoking the single selected model (OpenAI/Anthropic/Gemini) and records the turn afterward; multi-model comparison runs only when explicitly toggled. |

### 2.7 Security, Privacy & Observability
| AC ID | Requirement(s) | Measurable Criterion |
| :--- | :--- | :--- |
| **AC-018** | `SEC-001`..`SEC-005` | Automated security suite passes 100% of cross-tenant isolation tests, NoSQL operator-injection fuzz cases (`$ne`, `$gt`, `$where`), prompt-injection delimiter tests, and cascading deletion checks across collections, embeddings, and artifacts. |
| **AC-019** | `NFR-001`, `NFR-004`, `NFR-005` | `docker compose up` (on Docker-equipped host) starts API, worker, dashboard, Redis, object storage, and MongoDB Search/Vector Search cleanly; failed sync jobs retry with backoff and appear in `sync_events` and OpenTelemetry traces. |
