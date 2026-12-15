# Combined WS — Developer Setup Guide

**Last Updated:** 2026-11-29  
**Baseline Stack:** Python `3.13` (`uv`), Node `24` (`pnpm`), MongoDB (`mongodb/mongodb-atlas-local` or MongoDB Atlas), Redis `7`, SeaweedFS S3 (`Apache-2.0`).

---

## 1. Prerequisites

- **Python 3.13+** with [`uv`](https://docs.astral.sh/uv/) (`python -m uv` or `uv` on `PATH`)
- **Node.js 24+** with **pnpm**
- **Docker + Docker Compose** (required to boot local MongoDB Search/Vector Search, Redis, and SeaweedFS S3 containers)
- **mongosh** (optional for interactive DB inspection)

---

## 2. Environment & Secret Management Conventions

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. **Never commit `.env` or real credentials.** `.env` is ignored via `.gitignore`.
3. Replace all `replace-with-*` placeholder values before deploying to `staging` or `production`. `common/core/src/combined_ws_core/config.py` rejects placeholder secrets automatically when `APP_ENV` is `staging` or `production`.
4. Secrets are wrapped in Pydantic `SecretStr` at runtime so they are never accidentally serialized into logs or HTTP responses.

---

## 3. Install Workspace Dependencies

### Python Workspace
```bash
python -m uv sync --frozen
```

### TypeScript / Node Workspace
```bash
pnpm install --frozen-lockfile
```

---

## 4. Boot Local Infrastructure (Docker Compose)

The default stack uses the pinned Atlas Local image with `mongod` and `mongot`. Published development ports bind to loopback.

```bash
docker compose up -d --wait mongodb redis s3
```

Wait for healthy status (`docker compose ps`), then run MongoDB migrations:

```bash
python -m uv run python scripts/migrations/runner.py up
python -m uv run python scripts/migrations/runner.py status
```

To boot the entire stack (`mongodb`, `redis`, `s3`, `api`, `worker`, `web`):
```bash
docker compose up -d --build --wait
```

Use a separate Compose project and data volumes for validation. Set `COMBINED_WS_ENV_FILE` to a synthetic development configuration and pass it to Compose as `--env-file` for interpolation. Override `COMBINED_WS_MONGO_PORT`, `COMBINED_WS_REDIS_PORT`, `COMBINED_WS_S3_PORT`, `COMBINED_WS_S3_MASTER_PORT`, `COMBINED_WS_API_PORT`, and `COMBINED_WS_WEB_PORT` if their defaults are occupied.

The development stack runs `storage-init` before starting the API. It creates the configured artifact bucket when missing and reports permission errors. The regular API uses its configured bucket credentials and does not provision storage itself.

Use `docker compose exec -T worker celery -A combined_ws_workers.celery_app:celery_app inspect ping` to confirm that the worker can communicate over Redis. The production Python dependency set includes the documented `celery[redis]` extra. [Celery Redis transport](https://docs.celeryq.dev/en/main/getting-started/backends-and-brokers/redis.html)

---

## 5. Run Local Services Directly (Without Containerizing App Code)

```bash
# Terminal 1 — FastAPI API (+ mounted /mcp)
python -m uv run uvicorn combined_ws_api.main:app --reload --port 8000

# Terminal 2 — Celery Worker
python -m uv run celery -A combined_ws_workers.celery_app:celery_app worker --loglevel=info

# Terminal 3 — Next.js Dashboard
pnpm --filter @combined-ws/web dev
```

Verify health endpoints:
- Liveness: `GET http://localhost:8000/healthz`
- Dependency Readiness (MongoDB + Redis + S3): `GET http://localhost:8000/readyz`
- System Info: `GET http://localhost:8000/api/v1/system/info`
- Dashboard UI: `http://localhost:3000`

---

## 6. Linting, Typechecking & Builds

### Python Checks
```bash
python -m uv run ruff check .
python -m uv run mypy common/contracts/src common/core/src common/provider_adapters/src common/db/src common/storage/src common/memory/src common/rag/src common/workers/src common/api/src mcp/src desktop/backend/src plugin/backend/src scripts/migrations
```

### TypeScript / Frontend / Extension Checks
```bash
pnpm typecheck
pnpm lint
pnpm build
```
