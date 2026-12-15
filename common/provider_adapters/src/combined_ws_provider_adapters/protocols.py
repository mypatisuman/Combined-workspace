"""Provider-independent LLM, embedding, extraction, and importer protocols."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from combined_ws_contracts.ingestion import (
    ContradictionAssessment,
    IngestionEventType,
    StructuredExtractionOutput,
)


@dataclass(frozen=True)
class LLMGenerateRequest:
    model: str
    system_prompt: str
    messages: list[dict[str, str]]
    max_tokens: int = 2048
    temperature: float = 0.2


@dataclass(frozen=True)
class LLMGenerateResponse:
    provider: str
    model: str
    content: str
    usage: dict[str, int]


class LLMProvider(Protocol):
    provider_id: Literal["openai", "anthropic", "gemini"]

    async def generate(self, request: LLMGenerateRequest) -> LLMGenerateResponse: ...

    async def stream(self, request: LLMGenerateRequest) -> AsyncIterator[str]: ...


class EmbeddingProvider(Protocol):
    provider_id: str
    model_id: str
    dimensions: int
    embedding_version: str

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]: ...


class MemoryExtractionAdapter(Protocol):
    """Provider-independent structured memory extraction interface."""

    async def extract(
        self,
        *,
        content: str,
        event_type: IngestionEventType,
        provider: str,
        branch_id: str | None,
        existing_memories: Sequence[dict[str, Any]],
    ) -> StructuredExtractionOutput: ...


class ContradictionDetectorAdapter(Protocol):
    """Provider-independent contradiction adjudication interface."""

    async def check_contradiction(
        self,
        *,
        existing_title: str,
        existing_content: str,
        candidate_title: str,
        candidate_content: str,
    ) -> ContradictionAssessment: ...


class ArchiveImporter(Protocol):
    provider_id: Literal["chatgpt", "claude", "gemini"]

    def parse_archive(self, raw_bytes: bytes) -> list[dict[str, Any]]: ...
