# Combined WS — Remote MCP Server Contract (`docs/MCP_CONTRACT.md`)

**Document Version:** 1.0.0  
**Last Updated:** 2026-12-02  
**Phase:** Phase 07 — Remote MCP Server  
**Code Modules:** [packages/mcp/](file:///d:/Work/combined%20workspace/packages/mcp/src/combined_ws_mcp/server.py), [oauth.py](file:///d:/Work/combined%20workspace/apps/api/app/services/auth/oauth.py), [service.py](file:///d:/Work/combined%20workspace/apps/api/app/services/mcp_gateway/service.py)  

---

## 1. Transport, Discovery & OAuth 2.1 Specification

- **Transport:** Official MCP **Streamable HTTP** (`POST`/`GET`/`DELETE /mcp`) built on `mcp>=2.3.0`.
- **OAuth 2.1 Resource Server (`McpAuthMiddleware`):**
  - Unauthenticated requests to `/mcp` receive `401 Unauthorized` with `WWW-Authenticate: Bearer realm="combined-ws-mcp", resource_metadata="<issuer>/.well-known/oauth-protected-resource"`.
  - Discovery endpoints:
    - `GET /.well-known/oauth-protected-resource` (RFC 9728)
    - `GET /.well-known/oauth-authorization-server` (RFC 8414)
  - Authorization flows:
    - Dynamic Client Registration (`POST /oauth/register`, RFC 7591) + CIMD HTTPS `client_id` compatibility
    - PKCE (`S256` mandatory) via `GET/POST /oauth/authorize` and `POST /oauth/token`
    - RFC 8707 `resource` audience binding (`aud = <issuer>/mcp`)
    - Rotating refresh tokens & immediate JTI revocation (`POST /oauth/revoke`)
- **Identity Rule:** Caller identity is bound solely from verified JWT `sub`, `client_id`, `scope`, and `jti` claims via `current_mcp_caller` ContextVar; unknown/forged `user_id` parameters are rejected by `ConfigDict(extra="forbid")`.

---

## 2. MCP Tool Surface

| Tool Name | Annotations | Required Scope / Role | Purpose |
| :--- | :--- | :--- | :--- |
| `list_workspaces` | `readOnlyHint=true` | `mcp:read` | List active workspaces for authenticated user |
| `list_projects` | `readOnlyHint=true` | `mcp:read`, member | List active projects respecting `allowed_project_ids` |
| `list_branches` | `readOnlyHint=true` | `mcp:read`, member | List active branch hierarchy & dependencies |
| `get_project_context` | `readOnlyHint=true` | `mcp:read`, member | Project-wide hybrid RAG ContextPackage |
| `get_branch_context` | `readOnlyHint=true` | `mcp:read`, member | Branch-scoped hybrid RAG ContextPackage + dependencies |
| `resolve_conversation` | `readOnlyHint=true` | `mcp:read`, member | Map native conversation/project hint to internal branch |
| `retrieve_context` | `readOnlyHint=true` | `mcp:read`, member | Full 20-step hierarchical hybrid RAG retrieval |
| `search_memories` | `readOnlyHint=true` | `mcp:read`, member | Ranked revalidated memory search hits |
| `get_memory` | `readOnlyHint=true` | `mcp:read`, member | Fetch single non-deleted memory + provenance sources |
| `get_memory_history` | `readOnlyHint=true` | `mcp:read`, member | Fetch immutable `memory_versions` snapshots |
| `get_sync_status` | `readOnlyHint=true` | `mcp:read`, member | Inspect `sync_jobs` counts & status |
| `record_interaction` | `readOnlyHint=false` | `mcp:write`, editor+ | Consent-checked, redacted, idempotent event ingestion |
| `propose_memory` | `readOnlyHint=false` | `mcp:write`, editor+ | Propose memory (always enters as `proposed`) |
| `propose_decision_update` | `readOnlyHint=false` | `mcp:write`, editor+ | Propose decision; opens `conflicts` instead of overwriting |
| `report_conflict` | `readOnlyHint=false` | `mcp:write`, editor+ | Flag contradiction for Dashboard resolution |
| `create_handoff` | `readOnlyHint=false` | `mcp:write`, editor+ | Transfer bounded branch context across providers |
| `save_workflow_handoff` | `readOnlyHint=false` | `mcp:write`, editor+ | Save a durable draft with work notes and versioned evidence references |
| `resume_workflow_handoff` | `readOnlyHint=true` | `mcp:read` | Resolve an authorized ready handoff and recheck its evidence |

Destructive deletions, role assignments, and approval overrides remain restricted to the authenticated Management Dashboard.

---

## 3. Running Locally Behind `ngrok` (HTTPS Tunnel)

Public connector consent is available for a configured private account. Without that configuration, public authorization returns HTTP 503. The local demo form accepts fixture identities and is restricted to local development and tests. See the [provider integration plan](PROVIDER_INTEGRATION_PLAN.md) for setup.

1. Configure `.env`:
   - Set `OAUTH_ISSUER_URL=https://<your-static-domain>.ngrok-free.app`
   - Set `MCP_PUBLIC_DOMAIN=<your-static-domain>.ngrok-free.app`
2. Start FastAPI on port `8000` (`uvicorn app.main:app --port 8000`).
3. Start `ngrok http --domain=<your-static-domain>.ngrok-free.app 8000`.
4. Connect MCP Inspector (`npx @modelcontextprotocol/inspector`), ChatGPT Developer Mode, Claude Custom Connectors, or Gemini Connected Apps to `https://<your-static-domain>.ngrok-free.app/mcp`.
