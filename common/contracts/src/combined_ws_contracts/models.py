"""Canonical MongoDB document schemas (Pydantic v2) for all 28 Combined WS collections."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    MemoryStatus,
    ProviderType,
    WorkspaceRole,
)


def new_id(prefix: str) -> str:
    """Generate a stable provider-independent prefixed UUID identifier."""
    return f"{prefix}_{uuid4().hex}"


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class MongoDocumentModel(BaseModel):
    """Base Pydantic model mapped to MongoDB documents using string `_id`."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="forbid",
        str_strip_whitespace=True,
    )

    id: str = Field(alias="_id")
    schema_version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class UserDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("usr"), alias="_id")
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=120)
    password_hash: str | None = None
    oidc_subject: str | None = None
    is_active: bool = True


class WorkspaceDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("ws"), alias="_id")
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=80)
    kind: Literal["personal", "organization"] = "personal"
    owner_user_id: str
    is_archived: bool = False


class WorkspaceMemberDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("wm"), alias="_id")
    workspace_id: str
    user_id: str
    role: WorkspaceRole = WorkspaceRole.VIEWER
    allowed_project_ids: list[str] | None = None
    allowed_branch_ids: list[str] | None = None
    status: Literal["active", "invited", "revoked"] = "active"


class RoleDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("role"), alias="_id")
    workspace_id: str | None = None
    name: str
    permissions: list[str] = Field(default_factory=list)
    is_system: bool = False


class PermissionDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("perm"), alias="_id")
    code: str
    resource: str
    action: str
    description: str


class ProjectDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("proj"), alias="_id")
    workspace_id: str
    name: str = Field(min_length=1, max_length=160)
    slug: str = Field(min_length=2, max_length=80)
    description: str = ""
    version: int = Field(default=1, ge=1)
    status: Literal["active", "archived", "deleted"] = "active"


class BranchDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("br"), alias="_id")
    workspace_id: str
    project_id: str
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=1, max_length=80)
    parent_branch_id: str | None = None
    ancestor_ids: list[str] = Field(default_factory=list)
    depth: int = Field(default=0, ge=0, le=16)
    depends_on_branch_ids: list[str] = Field(default_factory=list)
    primary_provider: ProviderType | None = None
    chat_instance_id: str | None = None
    handoff_id: str | None = None
    version: int = Field(default=1, ge=1)
    status: Literal["active", "archived", "deleted"] = "active"


class ProviderConnectionDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("pconn"), alias="_id")
    workspace_id: str
    user_id: str
    provider: ProviderType
    connection_mode: Literal["mcp_oauth", "browser_extension", "direct_api"]
    encrypted_credentials_ref: str | None = None
    status: Literal["connected", "expired", "revoked"] = "connected"


class ProviderProjectMappingDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("ppm"), alias="_id")
    workspace_id: str
    project_id: str
    provider: ProviderType
    external_project_ref: str
    external_project_label: str
    default_branch_id: str | None = None


class ProviderConversationMappingDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("pcm"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str
    conversation_id: str
    provider: ProviderType
    external_conversation_id: str
    external_url: str | None = None


class ConversationDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("conv"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str
    title: str = "Untitled Conversation"
    providers_seen: list[ProviderType] = Field(default_factory=list)
    origin: IngestionOrigin = IngestionOrigin.NATIVE_OBSERVED
    message_count: int = Field(default=0, ge=0)
    last_message_at: datetime | None = None
    status: Literal["active", "archived", "deleted"] = "active"


class MessageDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("msg"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str
    conversation_id: str
    sequence_num: int = Field(ge=0)
    revision: int = Field(default=1, ge=1)
    role: Literal["user", "assistant", "system", "tool"]
    provider: ProviderType
    model_name: str | None = None
    origin: IngestionOrigin
    content: str = Field(min_length=1)
    content_hash: str
    external_message_id: str | None = None
    is_deleted: bool = False
    captured_by_user_id: str | None = None


class IngestionEventDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("ing"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    conversation_id: str | None = None
    provider: ProviderType
    origin: IngestionOrigin
    actor_user_id: str | None = None
    request_hash: str | None = None
    idempotency_key: str = Field(min_length=8, max_length=256)
    external_event_id: str | None = None
    payload_hash: str
    normalized_content: str | None = None
    event_type: str | None = None
    title: str | None = None
    decision_key: str | None = None
    tags: list[str] = Field(default_factory=list)
    user_confirmed: bool = False
    message_id: str | None = None
    redacted_secrets_count: int = Field(default=0, ge=0)
    processing_status: Literal["accepted", "processing", "completed", "failed"] = "accepted"
    error_detail: str | None = None


class MemoryDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("mem"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    conversation_id: str | None = None
    category: MemoryCategory
    scope: MemoryScope
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1)
    content_hash: str
    source_provider: ProviderType
    version: int = Field(default=1, ge=1)
    approval_status: MemoryStatus = MemoryStatus.PROPOSED
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    tags: list[str] = Field(default_factory=list, max_length=32)
    valid_from: datetime = Field(default_factory=utc_now)
    valid_to: datetime | None = None
    superseded_by_memory_id: str | None = None
    embedding_model_id: str | None = None
    embedding_version: str | None = None


class MemoryVersionDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("memv"), alias="_id")
    workspace_id: str
    project_id: str
    memory_id: str
    version: int = Field(ge=1)
    content: str
    approval_status: MemoryStatus
    changed_by_user_id: str
    change_reason: str = ""
    supersedes_version_id: str | None = None


class MemorySourceDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("mems"), alias="_id")
    workspace_id: str
    project_id: str
    memory_id: str
    memory_version: int = Field(ge=1)
    provider: ProviderType
    origin: IngestionOrigin
    conversation_id: str | None = None
    message_id: str | None = None
    ingestion_event_id: str | None = None
    excerpt: str = ""


class MemoryEmbeddingDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("emb"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    memory_id: str
    memory_version: int = Field(ge=1)
    approval_status: MemoryStatus
    embedding_provider: str
    embedding_model_id: str
    embedding_dimensions: int = Field(ge=1)
    embedding_version: str
    source_content_hash: str
    vector: list[float] = Field(min_length=1)
    indexed_at: datetime | None = None
    indexing_status: Literal["pending", "indexed", "failed", "revoked"] = "pending"


class MemoryRelationshipDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("rel"), alias="_id")
    workspace_id: str
    project_id: str
    source_memory_id: str
    target_memory_id: str
    relation_type: Literal[
        "depends_on",
        "implements",
        "contradicts",
        "supersedes",
        "derived_from",
        "relates_to",
    ]
    created_by_user_id: str


class ProjectDecisionDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("dec"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    decision_key: str = Field(min_length=2, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    statement: str = Field(min_length=1)
    rationale: str = ""
    source_provider: ProviderType
    version: int = Field(default=1, ge=1)
    status: MemoryStatus = MemoryStatus.PROPOSED
    approved_by_user_id: str | None = None
    supersedes_decision_id: str | None = None


class ConflictDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("conf"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    existing_entity_type: Literal["memory", "project_decision"]
    existing_entity_id: str
    candidate_memory_id: str
    reason: str
    severity: Literal["low", "medium", "high"] = "medium"
    status: Literal["open", "resolved", "dismissed"] = "open"
    resolution_strategy: Literal["accept_new", "keep_existing", "merge", "scope_split"] | None = None
    resolved_by_user_id: str | None = None
    resolved_at: datetime | None = None


class ArtifactDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("art"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    filename: str
    content_type: str
    byte_size: int = Field(ge=0)
    sha256: str
    s3_key: str
    uploaded_by_user_id: str
    status: Literal["active", "deleted"] = "active"
    memory_id: str | None = None


class ConsentRecordDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("cns"), alias="_id")
    workspace_id: str
    user_id: str
    provider: ProviderType
    capture_mode: Literal["manual_extension", "auto_extension", "mcp_write", "archive_import"]
    granted: bool = True
    granted_at: datetime = Field(default_factory=utc_now)
    revoked_at: datetime | None = None


class SyncJobDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("sjob"), alias="_id")
    workspace_id: str
    project_id: str | None = None
    branch_id: str | None = None
    ingestion_event_id: str | None = None
    job_type: Literal["ingestion", "extraction", "reindex", "export", "deletion"]
    idempotency_key: str
    status: Literal["queued", "running", "completed", "failed", "dead_letter"] = "queued"
    attempt_count: int = Field(default=0, ge=0)
    max_attempts: int = Field(default=5, ge=1)
    last_error: str | None = None
    next_attempt_at: datetime | None = None
    lease_id: str | None = None
    lease_until: datetime | None = None


class SyncEventDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("sevt"), alias="_id")
    workspace_id: str
    sync_job_id: str
    event_type: str
    status: Literal["ok", "retrying", "failed"]
    detail: str = ""


class RetrievalTraceDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("trace"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str | None = None
    actor_user_id: str
    query_text: str
    candidate_count: int = Field(default=0, ge=0)
    returned_memory_ids: list[str] = Field(default_factory=list, max_length=200)
    revalidation_dropped_count: int = Field(default=0, ge=0)
    token_count: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    embedding_cache_hit: bool = False
    candidate_cache_hit: bool = False
    candidate_cache_refreshed: bool = False
    follow_up_actions: list[Literal["normalize_query", "search_dependencies"]] = Field(default_factory=list)


class AuditLogDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("aud"), alias="_id")
    workspace_id: str | None = None
    actor_user_id: str
    action: str
    resource_type: str
    resource_id: str
    outcome: Literal["allow", "deny", "error"]
    metadata: dict[str, Any] = Field(default_factory=dict)


class DeletionRequestDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("del"), alias="_id")
    workspace_id: str
    requested_by_user_id: str
    target_type: Literal["memory", "conversation", "branch", "project", "workspace"]
    target_id: str
    idempotency_key: str
    status: Literal["queued", "soft_revoked", "purging", "completed", "failed"] = "queued"
    purged_counts: dict[str, int] = Field(default_factory=dict)
    completed_at: datetime | None = None
