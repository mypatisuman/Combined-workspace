"""Redis asynchronous connection manager and readiness probe."""

from __future__ import annotations

import inspect
import time

import redis.asyncio as redis_async
from combined_ws_contracts import DependencyCheck, DependencyStatus


class RedisClientManager:
    """Manages async Redis connections for caching, rate limiting, and health probes."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._client: redis_async.Redis | None = None

    def connect(self) -> redis_async.Redis:
        if self._client is None:
            self._client = redis_async.from_url(
                self._url,
                socket_connect_timeout=3,
                socket_timeout=3,
                decode_responses=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def check_readiness(self) -> DependencyCheck:
        start = time.perf_counter()
        try:
            ping_result = self.connect().ping()
            ok = await ping_result if inspect.isawaitable(ping_result) else bool(ping_result)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return DependencyCheck(
                name="redis",
                status=DependencyStatus.HEALTHY if ok else DependencyStatus.DEGRADED,
                latency_ms=latency_ms,
                detail="PING ok" if ok else "PING returned falsy",
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return DependencyCheck(
                name="redis",
                status=DependencyStatus.UNAVAILABLE,
                latency_ms=latency_ms,
                detail=str(exc),
            )
