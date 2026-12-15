"""Provider-independent ingestion event and structured memory extraction contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    MemoryStatus,
    ProviderType,
)


class IngestionEventType(StrEnum):
    USER_PROMPT = "user_prompt"
    ASSISTANT_RESPONSE = "assistant_response"
    APPROVED_DECISION = "approved_decision"
    REQUIREMENT = "requirement"
    TASK = "task"
    TECHNICAL_ARTIFACT = "technical_artifact"
    MANUAL_MEMORY = "manual_memory"
    IMPORTED_CONVERSATION = "imported_conversation"


class IngestionInput(BaseModel):
    """Normalized provider-independent ingestion payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    branch_id: str | None = None
    conversation_id: str | None = None
    provider: ProviderType
    origin: IngestionOrigin
    event_type: IngestionEventType
    idempotency_key: str = Field(min_length=8, max_length=256)
    content: str = Field(min_length=1, max_length=100_000)
    title: str | None = Field(default=None, max_length=240)
    role: Literal["user", "assistant", "system", "tool"] | None = None
    model_name: str | None = None
    external_conversation_id: str | None = None
    external_message_id: str | None = None
    sequence_num: int = Field(default=0, ge=0)
    revision: int = Field(default=1, ge=1)
    decision_key: str | None = Field(default=None, max_length=120)
    tags: list[str] = Field(default_factory=list, max_length=32)
    user_confirmed: bool = False
    occurred_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExtractedMemoryCandidate(BaseModel):
    """Validated structured memory candidate produced by an extraction adapter."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=20_000)
    category: MemoryCategory
    scope: MemoryScope
    confidence: float = Field(ge=0.0, le=1.0)
    tags: list[str] = Field(default_factory=list, max_length=32)
    is_decision: bool = False
    decision_key: str | None = Field(default=None, max_length=120)
    rationale: str = ""
    assistant_suggested: bool = True


class ExtractedRelationshipCandidate(BaseModel):
    """Validated directed relationship candidate between extracted or existing memories."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target_memory_id: str = Field(min_length=1)
    relation_type: Literal[
        "depends_on",
        "implements",
        "contradicts",
        "supersedes",
        "derived_from",
        "relates_to",
    ]


class StructuredExtractionOutput(BaseModel):
    """Top-level JSON-validated output required from LLM extraction adapters."""

    model_config = ConfigDict(extra="forbid")

    memories: list[ExtractedMemoryCandidate] = Field(default_factory=list, max_length=25)
    relationships: list[ExtractedRelationshipCandidate] = Field(default_factory=list, max_length=25)


class ContradictionAssessment(BaseModel):
    """Structured contradiction assessment between an existing record and a candidate."""

    model_config = ConfigDict(extra="forbid")

    is_contradiction: bool
    severity: Literal["low", "medium", "high"] = "medium"
    reason: str = ""


class IngestionResult(BaseModel):
    """Result of accepting and normalizing an ingestion event."""

    ingestion_event_id: str
    deduplicated: bool
    message_id: str | None = None
    sync_job_id: str | None = None
    redacted_secrets_count: int = 0
    processing_status: Literal["accepted", "processing", "completed", "failed"]


class ExtractionSummary(BaseModel):
    """Outcome summary after extracting, consolidating, and indexing an ingestion event."""

    ingestion_event_id: str
    created_memory_ids: list[str] = Field(default_factory=list)
    consolidated_memory_ids: list[str] = Field(default_factory=list)
    conflict_ids: list[str] = Field(default_factory=list)
    created_relationship_ids: list[str] = Field(default_factory=list)
    embedding_statuses: dict[str, Literal["indexed", "failed", "pending"]] = Field(default_factory=dict)
    final_statuses: dict[str, MemoryStatus] = Field(default_factory=dict)
