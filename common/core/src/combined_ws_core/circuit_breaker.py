"""Process-local async circuit breaker with a single half-open probe."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx

_Result = TypeVar("_Result")


class CircuitOpenError(RuntimeError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("A dependency circuit is temporarily open.")
        self.retry_after = retry_after


def transient_http_error(error: Exception) -> bool:
    if isinstance(error, (httpx.TransportError, TimeoutError)):
        return True
    return isinstance(error, httpx.HTTPStatusError) and (
        error.response.status_code in {408, 429} or error.response.status_code >= 500
    )


class CircuitBreaker:
    """Each instance serves one dependency in one asyncio event loop."""

    def __init__(
        self,
        failures: int = 5,
        cooldown: float = 30,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failures < 1 or cooldown <= 0:
            raise ValueError("Circuit breaker thresholds must be positive.")
        self._threshold = failures
        self._cooldown = cooldown
        self._clock = clock
        self._failures = 0
        self._open_until: float | None = None
        self._probe_running = False
        self._generation = 0

    def _trip(self) -> None:
        self._open_until = self._clock() + self._cooldown
        self._probe_running = False
        self._generation += 1

    async def call(
        self,
        operation: Callable[[], Awaitable[_Result]],
        is_failure: Callable[[Exception], bool],
    ) -> _Result:
        probing = self._open_until is not None
        if self._open_until is not None:
            remaining = self._open_until - self._clock()
            if remaining > 0 or self._probe_running:
                raise CircuitOpenError(max(1, math.ceil(remaining)))
            self._probe_running = True
        generation = self._generation
        try:
            result = await operation()
        except asyncio.CancelledError:
            if probing and self._generation == generation:
                self._probe_running = False
            raise
        except Exception as error:
            if self._generation == generation:
                if is_failure(error):
                    self._failures += 1
                    if probing or self._failures >= self._threshold:
                        self._trip()
                elif probing:
                    self._recover()
                else:
                    self._failures = 0
            raise
        if self._generation == generation:
            if probing:
                self._recover()
            else:
                self._failures = 0
        return result

    def _recover(self) -> None:
        self._failures = 0
        self._open_until = None
        self._probe_running = False
        self._generation += 1
