"""MongoDB multi-document transaction boundary helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from pymongo import AsyncMongoClient


@asynccontextmanager
async def mongo_transaction(
    client: AsyncMongoClient[dict[str, Any]] | None,
) -> AsyncIterator[Any | None]:
    """Open an ACID MongoDB replica-set transaction when an AsyncMongoClient is provided.

    Yields an AsyncClientSession inside an active transaction, committing on clean
    exit and aborting on any exception. Yields None if `client` is None (unit-test
    single-DB mode without replica-set session support).
    """
    if client is None:
        yield None
        return

    async with client.start_session() as session, await session.start_transaction():
        yield session
