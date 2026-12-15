"""MongoDB connection manager using the official PyMongo AsyncMongoClient."""

from __future__ import annotations

import time
from typing import Any

from combined_ws_contracts import DependencyCheck, DependencyStatus
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.read_concern import ReadConcern
from pymongo.read_preferences import ReadPreference, SecondaryPreferred
from pymongo.write_concern import WriteConcern


class MongoClientManager:
    """Manages lifecycle and health checks for PyMongo AsyncMongoClient."""

    def __init__(
        self,
        uri: str,
        db_name: str,
        connect_timeout_ms: int = 5000,
        *,
        require_replica_set: bool = False,
        replica_keyword_reads: bool = False,
        replica_max_staleness_seconds: int = 120,
    ) -> None:
        self._uri = uri
        self._db_name = db_name
        self._connect_timeout_ms = connect_timeout_ms
        self._client: AsyncMongoClient[dict[str, Any]] | None = None
        self._require_replica_set = require_replica_set
        self._replica_reads = replica_keyword_reads
        self._max_staleness = replica_max_staleness_seconds

    def connect(self) -> AsyncMongoClient[dict[str, Any]]:
        if self._client is None:
            durability: dict[str, Any] = (
                {"w": "majority", "readConcernLevel": "majority"} if self._require_replica_set else {}
            )
            self._client = AsyncMongoClient(
                self._uri,
                connectTimeoutMS=self._connect_timeout_ms,
                serverSelectionTimeoutMS=self._connect_timeout_ms,
                **durability,
            )
        return self._client

    @property
    def database(self) -> AsyncDatabase[dict[str, Any]]:
        primary = self.connect().get_database(self._db_name, read_preference=ReadPreference.PRIMARY)
        if self._require_replica_set:
            return primary.with_options(
                read_concern=ReadConcern("majority"), write_concern=WriteConcern(w="majority")
            )
        return primary

    @property
    def keyword_database(self) -> AsyncDatabase[dict[str, Any]] | None:
        if not self._replica_reads:
            return None
        return self.database.with_options(
            read_preference=SecondaryPreferred(max_staleness=self._max_staleness),
            read_concern=ReadConcern("majority"),
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def check_readiness(self) -> DependencyCheck:
        start = time.perf_counter()
        try:
            result = await self.database.command({"hello": 1})
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            replica_ready = bool(result.get("setName") and result.get("isWritablePrimary"))
            if result.get("ok") == 1 and (not self._require_replica_set or replica_ready):
                return DependencyCheck(
                    name="mongodb",
                    status=DependencyStatus.HEALTHY,
                    latency_ms=latency_ms,
                    detail="replica-set primary reachable" if replica_ready else "MongoDB reachable",
                )
            return DependencyCheck(
                name="mongodb",
                status=DependencyStatus.DEGRADED,
                latency_ms=latency_ms,
                detail="A writable replica-set primary is required."
                if self._require_replica_set
                else "hello failed",
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return DependencyCheck(
                name="mongodb",
                status=DependencyStatus.UNAVAILABLE,
                latency_ms=latency_ms,
                detail=type(exc).__name__,
            )
