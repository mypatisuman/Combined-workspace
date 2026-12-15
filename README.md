# Combined WS (Combined Workspace)

Vendor-independent, cross-platform AI project intelligence and persistent memory infrastructure connecting **OpenAI ChatGPT**, **Anthropic Claude**, and **Google Gemini** to a unified external **MongoDB** knowledge store.

## Monorepo Layout

- `plugin/` — Browser extension (`plugin/extension/`, Chromium MV3) and plugin capability endpoints (`plugin/backend/`)
- `desktop/` — Electron desktop client (`desktop/client/`) and desktop-specific backend endpoints (`desktop/backend/`)
- `common/` — Shared platform packages used across plugin, desktop, web, and MCP server:
  - `common/api/` — Unified FastAPI modular monolith entrypoint and shared REST routers
  - `common/core/` — Configuration, logging, and circuit breakers
  - `common/db/` — MongoDB & Redis clients, tenant isolation guards, JSON schemas, transactions, and repositories
  - `common/storage/` — S3/SeaweedFS artifact storage client
  - `common/workers/` — Celery background workers and Beat schedules
  - `common/memory/` — Memory ingestion, consent, consolidation, and governance engine
  - `common/rag/` — Hierarchical hybrid RAG, strict memory, knowledge graph, and agent workflows
  - `common/contracts/` — Shared Python Pydantic & TypeScript contracts
  - `common/provider_adapters/` — Provider-independent LLM, embedding & importer protocols
- `mcp/` — MCP tool schemas, Streamable HTTP SDK server builder, OAuth 2.1 authorization server/middleware, MCP gateway, rate limiting, and pilot/dev launchers
- `web/` — Next.js management dashboard
- `infrastructure/` — MongoDB, Redis, SeaweedFS S3, Caddy, and Docker deployment configs
- `scripts/` — Versioned MongoDB migration framework (`schema_migrations`), search index setup, and demo seeding
- `docs/` — Canonical engineering architecture, PRD, ADRs, and status tracking

## Quick Start

See [Developer Setup Guide](docs/DEV_SETUP.md) for prerequisites, environment setup, Docker Compose stack startup, MongoDB migrations, linting, and automated tests.
## Desktop workspace

From the repository root, run `pnpm install` and then `pnpm desktop`. Click ChatGPT, Claude, or Gemini in the sidebar and choose **Use web account** or **Use API key**.

- In web mode, sign in through the official website in your default browser. Link a chat URL to the selected branch to reopen it from the sidebar.
- In API mode, enter a provider key and an accessible model ID, then choose **Verify and save key**. Combined WS checks model access and encrypts the credential with Electron's OS-backed storage for reuse on this device. API conversations retain their context for the current desktop session and use the provider's billing and limits.

Projects, chat links, drafts, and attached folder paths are saved locally. Under **Project files → Manage files**, enter a Combined WS access token. On first use, Combined WS allocates the workspace and database project IDs automatically. Existing file links are reused. Use an editor or owner token with `mcp:write` for uploads. The local API, a MongoDB replica set, and a configured S3-compatible bucket must be running. Uploads support files up to 20 MiB and create a proposed artifact memory with a source reference. UTF-8 text files include a bounded preview. PDF, Office and image contents are stored as files and require extraction or OCR before their contents can be searched.

The desktop client reports the health of the local API at `http://127.0.0.1:8000/healthz` when that server is running.


