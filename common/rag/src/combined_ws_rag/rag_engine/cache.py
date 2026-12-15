"""Best-effort Redis storage for embeddings and versioned candidate metadata."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from typing import Any, Protocol

from pydantic import BaseModel, Field, FiniteFloat, ValidationError
from redis.exceptions import RedisError

from combined_ws_rag.rag_engine.retrievers import RetrievalCandidate, RetrievalChannel
from combined_ws_rag.rag_engine.revalidator import ValidatedCandidate


class CacheBackend(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, *, ex: int) -> Any: ...


class _CachedCandidate(BaseModel):
    memory_id: str
    memory_version: int = Field(ge=1)
    score: FiniteFloat
    channels: list[RetrievalChannel]


class _CandidateList(BaseModel):
    candidates: list[_CachedCandidate] = Field(max_length=300)


class _Embedding(BaseModel):
    vector: list[FiniteFloat] = Field(max_length=8192)


class RetrievalCache:
    def __init__(
        self, backend: CacheBackend, secret: str, namespace: str, embedding_ttl: int, candidate_ttl: int
    ):
        self._backend = backend
        self._secret = secret.encode()
        self._namespace = namespace
        self._embedding_ttl = embedding_ttl
        self._candidate_ttl = candidate_ttl

    def key(self, kind: str, identity: list[Any]) -> str:
        serialized = json.dumps([self._namespace, kind, identity], ensure_ascii=False, sort_keys=True)
        return f"cws:rag:v1:{kind}:{self._sign(serialized)}"

    def _sign(self, value: str) -> str:
        return hmac.new(self._secret, value.encode(), hashlib.sha256).hexdigest()

    async def _read(self, key: str) -> str | None:
        try:
            async with asyncio.timeout(0.15):
                value = await self._backend.get(key)
        except (TimeoutError, RedisError, OSError):
            return None
        if not value or len(value) > 400_000:
            return None
        signature, _, payload = value.partition(":")
        return (
            payload
            if hmac.compare_digest(signature.encode(), self._sign(f"{key}:{payload}").encode())
            else None
        )

    async def _write(self, key: str, payload: str, ttl: int) -> None:
        try:
            async with asyncio.timeout(0.15):
                await self._backend.set(key, f"{self._sign(f'{key}:{payload}')}:{payload}", ex=ttl)
        except (TimeoutError, RedisError, OSError):
            return

    async def get_embedding(self, key: str, dimensions: int) -> list[float] | None:
        payload = await self._read(key)
        if payload is None:
            return None
        try:
            vector = _Embedding.model_validate_json(payload).vector
        except ValidationError:
            return None
        return vector if len(vector) == dimensions else None

    async def put_embedding(self, key: str, vector: list[float]) -> None:
        try:
            payload = _Embedding(vector=vector).model_dump_json()
        except ValidationError:
            return
        await self._write(key, payload, self._embedding_ttl)

    async def get_candidates(self, key: str) -> list[RetrievalCandidate] | None:
        payload = await self._read(key)
        if payload is None:
            return None
        try:
            entries = _CandidateList.model_validate_json(payload).candidates
        except ValidationError:
            return None
        return [
            RetrievalCandidate(
                item.memory_id,
                item.score,
                set(item.channels),
                expected_version=item.memory_version,
            )
            for item in entries
        ] or None

    async def put_candidates(self, key: str, items: list[ValidatedCandidate]) -> None:
        try:
            payload = _CandidateList(
                candidates=[
                    _CachedCandidate(
                        memory_id=item.candidate.memory_id,
                        memory_version=item.doc["version"],
                        score=item.candidate.score,
                        channels=sorted(item.candidate.channels),
                    )
                    for item in items
                ]
            ).model_dump_json()
        except ValidationError:
            return
        await self._write(key, payload, self._candidate_ttl)
