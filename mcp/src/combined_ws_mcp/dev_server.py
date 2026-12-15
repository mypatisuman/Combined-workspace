"""Local development launcher for Combined WS API + Remote MCP Server.

Usage:
    # Real MongoDB / Atlas (uses MONGODB_URI from .env):
    .venv/Scripts/python.exe -m combined_ws_mcp.dev_server

    # Explicit in-memory mongomock demo mode (no local MongoDB required yet):
    .venv/Scripts/python.exe -m combined_ws_mcp.dev_server --mock-db --print-dev-token
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
for rel in (
    "common/api/src",
    "common/core/src",
    "common/db/src",
    "common/storage/src",
    "common/memory/src",
    "common/rag/src",
    "common/workers/src",
    "common/contracts/src",
    "common/provider_adapters/src",
    "mcp/src",
    "desktop/backend/src",
    "plugin/backend/src",
    "scripts/migrations",
    "scripts/seed",
):
    candidate = str(REPO_ROOT / rel)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

import mongomock  # noqa: E402
import uvicorn  # noqa: E402
from combined_ws_api.main import create_app  # noqa: E402
from combined_ws_core.config import get_settings  # noqa: E402
from runner import MongoMigrationRunner  # noqa: E402
from seed_demo import seed_demo  # type: ignore[import-not-found]  # noqa: E402

from combined_ws_mcp.auth import OAuth2Service, compute_pkce_s256_challenge  # noqa: E402


class _MockAsyncCursor:
    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    def sort(self, *args: Any, **kwargs: Any) -> _MockAsyncCursor:
        self._cursor = self._cursor.sort(*args, **kwargs)
        return self

    def skip(self, value: int) -> _MockAsyncCursor:
        self._cursor = self._cursor.skip(value)
        return self

    def limit(self, value: int) -> _MockAsyncCursor:
        self._cursor = self._cursor.limit(value)
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        items = list(self._cursor)
        return items[:length] if length is not None else items


class _MockAsyncCollection:
    def __init__(self, coll: Any) -> None:
        self._coll = coll

    async def find_one(
        self, filter_doc: dict[str, Any], projection: dict[str, Any] | None = None, session: Any = None
    ) -> dict[str, Any] | None:
        doc: dict[str, Any] | None = self._coll.find_one(filter_doc, projection)
        return doc

    def find(
        self, filter_doc: dict[str, Any], projection: dict[str, Any] | None = None, session: Any = None
    ) -> _MockAsyncCursor:
        return _MockAsyncCursor(self._coll.find(filter_doc, projection))

    async def insert_one(self, doc: dict[str, Any], session: Any = None) -> Any:
        return self._coll.insert_one(doc)

    async def update_one(
        self,
        filter_doc: dict[str, Any],
        update_doc: dict[str, Any],
        upsert: bool = False,
        session: Any = None,
    ) -> Any:
        return self._coll.update_one(filter_doc, update_doc, upsert=upsert)

    async def count_documents(self, filter_doc: dict[str, Any], session: Any = None) -> int:
        return int(self._coll.count_documents(filter_doc))

    async def aggregate(self, pipeline: list[dict[str, Any]], session: Any = None) -> _MockAsyncCursor:
        return _MockAsyncCursor(self._coll.aggregate(pipeline))


class _MockAsyncDb:
    def __init__(self, sync_db: Any) -> None:
        self._sync_db = sync_db

    def __getitem__(self, name: str) -> _MockAsyncCollection:
        return _MockAsyncCollection(self._sync_db[name])


def build_dev_app(*, mock_db: bool, print_dev_token: bool, user_id: str) -> Any:
    """Construct the FastAPI app for local testing with optional seeded mongomock DB."""
    settings = get_settings()
    if not mock_db and not print_dev_token:
        return create_app(settings=settings)
    oauth = OAuth2Service(
        issuer_url=settings.oauth_issuer_url,
        signing_secret=settings.app_secret_key.get_secret_value(),
    )

    if mock_db:
        if settings.app_env not in {"development", "test"}:
            raise RuntimeError("--mock-db is strictly limited to APP_ENV=development or test.")
        client: mongomock.MongoClient[dict[str, Any]] = mongomock.MongoClient()
        sync_db = client[settings.mongodb_db_name]
        MongoMigrationRunner(sync_db).apply_pending()
        counts = seed_demo(sync_db)
        print(f"[combined-ws] Seeded in-memory mongomock DB '{settings.mongodb_db_name}': {counts}")
        app = create_app(settings=settings, db_override=_MockAsyncDb(sync_db), oauth_service=oauth)
    else:
        app = create_app(settings=settings, oauth_service=oauth)

    if print_dev_token:
        if settings.app_env not in {"development", "test"}:
            raise RuntimeError("--print-dev-token is strictly limited to APP_ENV=development or test.")
        rec = oauth.register_client(
            client_name="MCP Inspector Local Dev",
            redirect_uris=["http://localhost:6274/oauth/callback", "http://127.0.0.1:6274/oauth/callback"],
            scope="mcp:read mcp:write",
        )
        verifier = secrets.token_urlsafe(32)
        code = oauth.create_authorization_code(
            client_id=rec.client_id,
            user_id=user_id,
            redirect_uri=rec.redirect_uris[0],
            code_challenge=compute_pkce_s256_challenge(verifier),
            code_challenge_method="S256",
            scope="mcp:read mcp:write",
            resource=oauth.mcp_resource_url,
        )
        tokens = oauth.exchange_authorization_code(
            code=code,
            client_id=rec.client_id,
            redirect_uri=rec.redirect_uris[0],
            code_verifier=verifier,
            resource=oauth.mcp_resource_url,
        )
        print(f"[combined-ws] Dev user: {user_id}")
        print(f"[combined-ws] MCP URL: {settings.oauth_issuer_url.rstrip('/')}/mcp")
        print(f"[combined-ws] Dev Bearer Token (15m TTL): {tokens['access_token']}")

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Combined WS FastAPI + Remote MCP server locally.")
    parser.add_argument("--host", default=os.getenv("API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("API_PORT", "8000")))
    parser.add_argument(
        "--mock-db",
        action="store_true",
        help="Use seeded in-memory mongomock DB when local MongoDB/Atlas is not running yet.",
    )
    parser.add_argument(
        "--print-dev-token",
        action="store_true",
        help="Mint and print a dev OAuth2 access token for MCP Inspector Bearer testing.",
    )
    parser.add_argument("--user-id", default="usr_alice", help="Seeded user ID for dev token.")
    args = parser.parse_args()

    app = build_dev_app(mock_db=args.mock_db, print_dev_token=args.print_dev_token, user_id=args.user_id)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
