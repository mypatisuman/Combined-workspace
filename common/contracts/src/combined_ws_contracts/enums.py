"""Canonical domain enumerations shared across Combined WS."""

from enum import StrEnum


class ProviderType(StrEnum):
    CHATGPT = "chatgpt"
    CLAUDE = "claude"
    GEMINI = "gemini"
    OTHER = "other"


class WorkspaceRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


class MemoryCategory(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"
    PROJECT = "project"
    BRANCH = "branch"
    DECISION = "decision"
    WORKING = "working"
    ARTIFACT = "artifact"
    PREFERENCE = "preference"
    RELATIONSHIP = "relationship"


class MemoryScope(StrEnum):
    WORKSPACE = "workspace"
    PROJECT = "project"
    BRANCH = "branch"
    CONVERSATION = "conversation"


class MemoryStatus(StrEnum):
    PROPOSED = "proposed"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    CONFLICTED = "conflicted"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"
    ARCHIVED = "archived"
    DELETED = "deleted"
    REVOKED = "revoked"


class IngestionOrigin(StrEnum):
    NATIVE_OBSERVED = "native_observed"
    EXPLICIT_IMPORT = "explicit_import"
    API_CONTROLLED = "api_controlled"
    MANUAL_SUBMISSION = "manual_submission"


class DependencyStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
