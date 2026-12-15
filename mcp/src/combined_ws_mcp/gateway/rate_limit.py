"""Rate limiter for Remote MCP tool invocations (Redis-backed with in-memory fallback)."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections import defaultdict, deque
from typing import Protocol

from redis.exceptions import RedisError

_FIXED_WINDOW = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""


class RateLimitBackend(Protocol):
    async def eval(self, script: str, keys: int, key: str, ttl: int) -> int: ...


class RateLimitExceededError(Exception):
    """Raised when an MCP client or actor exceeds allowed call rate."""


class MCPRateLimiter:
    """Sliding-window in-process / Redis-compatible rate limiter."""

    def __init__(
        self,
        *,
        max_requests: int = 120,
        window_seconds: int = 60,
        backend: RateLimitBackend | None = None,
        namespace: str = "mcp",
    ) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._backend = backend
        self._namespace = namespace

    async def acheck(self, key: str) -> None:
        if self._backend is not None:
            digest = hashlib.sha256(f"{self._namespace}\0{key}".encode()).hexdigest()
            try:
                async with asyncio.timeout(0.15):
                    count = await self._backend.eval(
                        _FIXED_WINDOW,
                        1,
                        f"cws:rate:v1:{digest}",
                        self._window_seconds,
                    )
            except (RedisError, OSError, TimeoutError):
                self.check(key)
                return
            if count > self._max_requests:
                self._reject()
            return
        self.check(key)

    def check(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        bucket = self._windows[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            self._reject()
        bucket.append(now)

    def _reject(self) -> None:
        raise RateLimitExceededError(
            f"Rate limit exceeded ({self._max_requests} requests / {self._window_seconds}s)."
        )
