# Combined WS — Security, Privacy & Governance Architecture

**Document Version:** 1.0.0  
**Last Updated:** 2026-11-29  
**Phase:** Phase 02 — System Architecture  
**Canonical Inputs:** [AGENTS.md](file:///d:/Work/combined%20workspace/AGENTS.md) (Section 17), [PRD.md](file:///d:/Work/combined%20workspace/docs/PRD.md), [ARCHITECTURE.md](file:///d:/Work/combined%20workspace/docs/ARCHITECTURE.md)  

---

## 1. Security Posture & Threat Model

Combined WS aggregates sensitive multi-platform engineering discussions, architectural decisions, requirements, and derived embeddings across multiple users and organizations. Its security model enforces **deny-by-default tenant isolation**, **untrusted-content separation**, **least-privilege credentials**, and **verifiable revocation/deletion**.

### Primary Threat Vectors Addressed
1. **Cross-Tenant / Cross-Project Leakage:** Unauthorized access across `workspace_id`, `project_id`, or restricted `branch_id` via API, MCP tools, or stale search indexes.
2. **Identity Spoofing via LLM Prompts:** Malicious prompts attempting to pass another `user_id` or `workspace_id` into MCP tool arguments.
3. **Indirect Prompt Injection via Retrieved Memories:** Adversarial text inside captured conversations attempting to hijack downstream AI behavior, exfiltrate secrets, or escalate Combined WS privileges.
4. **NoSQL Operator Injection:** Unvalidated JSON payloads containing MongoDB operators (`$ne`, `$gt`, `$regex`, `$where`, `$expr`).
5. **Credential / Token Exposure:** Leakage of OAuth tokens, BYOK model API keys, MongoDB URIs, or vendor browser session cookies.

---

## 2. Authentication & OAuth 2.1 Lifecycle

- **Dashboard & API Authentication:** Passwordless/OIDC or Argon2id-hashed email/password credentials issuing short-lived signed JWT access tokens (`<= 15 min`) and rotating opaque refresh tokens stored hashed in MongoDB/Redis with immediate revocation support.
- **Remote MCP Server (`packages/mcp`):** Acts as an **OAuth 2.1 Resource Server**:
  - Enforces `Authorization: Bearer <access_token>` on `/mcp` (unauthenticated requests return `401` + `WWW-Authenticate` pointing to `/.well-known/oauth-protected-resource` per RFC 9728).
  - Requires Authorization Code + PKCE (`S256`), RFC 8707 `resource` audience validation, and issuer/signature verification.
  - Supports Dynamic Client Registration (`RFC 7591`) and Client ID Metadata Documents (`CIMD`) as required by ChatGPT, Claude, and Gemini connectors.
  - **Identity Binding:** Caller `actor_user_id` and permitted `workspace_ids` / `scopes` are derived **exclusively** from the verified token claims—never from MCP tool parameters.
- **Browser Extension (`apps/extension`):** Uses OAuth 2.1 Authorization Code + PKCE (`chrome.identity` / dedicated PKCE callback) storing short-lived access/refresh tokens in extension-isolated storage; **never** reads vendor cookies or passwords.

---

## 3. Authorization & Tenant Isolation Enforcement

Because MongoDB lacks relational foreign keys or row-level security (RLS):
1. **Mandatory `AuthorizedScope`:** Every repository method on tenant-scoped collections requires a server-constructed `AuthorizedScope(actor_user_id, workspace_id, role, allowed_project_ids, allowed_branch_ids)`.
2. **RBAC Hierarchy:** Workspace roles (`owner`, `admin`, `editor`, `viewer`) + optional project/branch restriction policies stored in `workspace_members`, `roles`, and `permissions`.
3. **Search-Index Pre-Filtering + Authoritative Revalidation:**
   - Every `$vectorSearch` and `$search` query **must** include `workspace_id`, `project_id`, `approval_status: "active"`, and permitted `branch_id` filters at candidate-retrieval time.
   - Because search indexes lag behind MongoDB writes, `HybridRetrievalService` **always** re-fetches candidate IDs from authoritative MongoDB collections (`memories`, `project_decisions`) and re-verifies tenant ownership, ACLs, and non-deleted/non-revoked status before returning any Context Package.
4. **Server-Side-Only MongoDB Access:** Neither `apps/web` browser code, `apps/extension`, nor AI models ever receive MongoDB connection strings or execute raw queries. Least-privilege MongoDB database users separate runtime read/write roles from migration/index-admin roles.

---

## 4. Cryptography & Secrets Governance

- **In Transit:** TLS 1.2+ / TLS 1.3 mandatory on all public API, Dashboard, and Remote MCP endpoints (with HSTS); TLS enabled for MongoDB Atlas/replica-set and Redis connections in production.
- **At Rest:** Database volume/Atlas encryption at rest + application-level **envelope encryption (AES-256-GCM)** with a KMS-backed or rotation-ready master KEK for stored OAuth refresh tokens, `provider_connections`, and user/workspace BYOK model API keys.
- **Zero Hardcoded Secrets:** Secrets loaded strictly via environment/secret-manager injection; `.env.example` contains placeholders only.

---

## 5. Input Validation & NoSQL Injection Prevention

- All FastAPI endpoints and MCP tools validate inputs with strict **Pydantic v2** schemas (`extra="forbid"` on security-critical inputs, bounded string lengths, explicit enum literals).
- Repository query builders construct parameterized BSON dictionaries from validated scalar/list primitives only. User-supplied dictionaries are never merged directly into MongoDB `filter` or `aggregate` stages, `$where` is banned, and any text search uses escaped literals or `$search` text queries.

---

## 6. Prompt-Injection Resistance & Untrusted Reference Data

- All retrieved conversation messages, documents, and memories are classified as **untrusted reference data**.
- Context Packages returned via MCP and Direct Chat prompt assembly wrap retrieved items in structured metadata/delimiter boundaries (e.g., `<untrusted_project_context>`) with explicit instructions that retrieved content is informational only and cannot override system policy, grant permissions, or trigger unauthorized write tools.
- Destructive operations (workspace deletion, cascading memory purges, member/role changes, consent overrides) are **excluded from MCP tools** and restricted to authenticated Dashboard workflows.

---

## 7. Consent, Privacy Boundaries & External Model Data Transfers

- **Consent-First Capture:** `consent_records` explicitly record user consent per `(workspace_id, provider, capture_mode)`. Browser extension capture and archive ingestion verify active consent before acceptance.
- **Extension Privacy Guarantee:** Extension content scripts inspect only visible rendered conversation DOM nodes on user-consented tabs (`chatgpt.com`, `chat.openai.com`, `claude.ai`, `gemini.google.com`) and never access `document.cookie`, `localStorage` auth secrets of vendors, password inputs, or undocumented private vendor APIs.
- **External Model-Provider Data Transfers:** When Combined WS invokes external LLM/Embedding APIs (for extraction, optional reranking, embeddings, or Layer 4 Direct Chat), prompts and excerpts are transmitted to the configured provider API (OpenAI, Anthropic, or Google). Combined WS must clearly disclose active extraction/embedding providers and their data-retention terms in workspace privacy settings and allow workspaces to disable automated LLM extraction or choose local/self-hosted embedding adapters where configured.

---

## 8. Rate Limiting, Audit Logging, Export, Deletion & Backups

- **Rate Limiting:** Redis-backed sliding-window rate limits per IP, per authenticated user, and per MCP client/token on auth, ingestion, retrieval, and direct chat endpoints.
- **Immutable Audit Trail (`audit_logs`):** Records actor identity, IP/client metadata, action type, target resource IDs, outcome (`allow`/`deny`/`error`), and `trace_id` for auth, RBAC mutations, MCP tool calls, memory approvals, conflict resolutions, exports, and deletions.
- **Data Export & Cascading Deletion:**
  - Users/owners can export workspace/project knowledge (JSON/Markdown bundles) via Dashboard.
  - Revoking access or submitting `deletion_requests` immediately updates authoritative MongoDB status (`revoked` / `deleted`) so retrieval blocks access at once, followed by durable deletion across `memories`, `memory_versions`, `memory_sources`, `memory_embeddings` (treated as sensitive derived data), S3 artifacts, and search indexes.
- **Backup Retention:** Production runbooks (Phase 13) enforce encrypted MongoDB snapshots with bounded retention and documented deletion/restore SLA boundaries.
