"""Opt-in OpenAI adapter for the otherwise provider-independent retrieval engine."""

from collections.abc import Sequence

import httpx
from combined_ws_core.circuit_breaker import CircuitBreaker, transient_http_error
from pydantic import BaseModel


class _EmbeddingRow(BaseModel):
    index: int
    embedding: list[float]


class _EmbeddingResponse(BaseModel):
    data: list[_EmbeddingRow]


class OpenAIQueryEmbedder:
    provider_id = "openai"
    model_id = "text-embedding-3-small"
    dimensions = 1536

    def __init__(self, api_key: str, embedding_version: str, breaker: CircuitBreaker | None = None) -> None:
        self._api_key = api_key
        self.embedding_version = embedding_version
        self._breaker = breaker

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []

        async def send() -> httpx.Response:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.post(
                    "https://api.openai.com/v1/embeddings",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={
                        "model": self.model_id,
                        "dimensions": self.dimensions,
                        "input": list(texts),
                    },
                )
            return response.raise_for_status()

        response = await self._breaker.call(send, transient_http_error) if self._breaker else await send()
        rows = sorted(
            _EmbeddingResponse.model_validate_json(response.content).data, key=lambda row: row.index
        )
        if [row.index for row in rows] != list(range(len(texts))) or any(
            len(row.embedding) != self.dimensions for row in rows
        ):
            raise ValueError("Unexpected embedding response dimensions or indexes.")
        return [row.embedding for row in rows]
