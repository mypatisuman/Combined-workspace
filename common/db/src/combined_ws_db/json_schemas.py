"""MongoDB JSON Schema ($jsonSchema) validation definitions for Combined WS collections."""

from __future__ import annotations

from typing import Any

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    MemoryStatus,
    ProviderType,
    WorkspaceRole,
)


def _base_properties(extra: dict[str, Any], *, versioned: bool = False) -> dict[str, Any]:
    props: dict[str, Any] = {
        "_id": {"bsonType": "string"},
        "schema_version": {"bsonType": "int", "minimum": 1},
        "created_at": {"bsonType": "date"},
        "updated_at": {"bsonType": "date"},
    }
    if versioned:
        props["version"] = {"bsonType": "int", "minimum": 1}
    props.update(extra)
    return props


def _schema(required: list[str], properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["_id", "schema_version", "created_at", "updated_at", *required],
            "properties": properties,
        }
    }


PROVIDER_ENUM = [p.value for p in ProviderType]
MEMORY_CATEGORY_ENUM = [c.value for c in MemoryCategory]
MEMORY_SCOPE_ENUM = [s.value for s in MemoryScope]
MEMORY_STATUS_ENUM = [s.value for s in MemoryStatus]
ORIGIN_ENUM = [o.value for o in IngestionOrigin]
ROLE_ENUM = [r.value for r in WorkspaceRole]


COLLECTION_VALIDATORS: dict[str, dict[str, Any]] = {
    "users": _schema(
        ["email", "display_name", "is_active"],
        _base_properties(
            {
                "email": {"bsonType": "string"},
                "display_name": {"bsonType": "string"},
                "is_active": {"bsonType": "bool"},
            }
        ),
    ),
    "workspaces": _schema(
        ["name", "slug", "kind", "owner_user_id", "is_archived"],
        _base_properties(
            {
                "name": {"bsonType": "string"},
                "slug": {"bsonType": "string"},
                "kind": {"enum": ["personal", "organization"]},
                "owner_user_id": {"bsonType": "string"},
                "is_archived": {"bsonType": "bool"},
            }
        ),
    ),
    "workspace_members": _schema(
        ["workspace_id", "user_id", "role", "status"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "user_id": {"bsonType": "string"},
                "role": {"enum": ROLE_ENUM},
                "status": {"enum": ["active", "invited", "revoked"]},
            }
        ),
    ),
    "roles": _schema(
        ["name", "permissions", "is_system"],
        _base_properties(
            {
                "name": {"bsonType": "string"},
                "permissions": {"bsonType": "array"},
                "is_system": {"bsonType": "bool"},
            }
        ),
    ),
    "permissions": _schema(
        ["code", "resource", "action", "description"],
        _base_properties(
            {
                "code": {"bsonType": "string"},
                "resource": {"bsonType": "string"},
                "action": {"bsonType": "string"},
                "description": {"bsonType": "string"},
            }
        ),
    ),
    "projects": _schema(
        ["workspace_id", "name", "slug", "version", "status"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "name": {"bsonType": "string"},
                "slug": {"bsonType": "string"},
                "status": {"enum": ["active", "archived", "deleted"]},
            },
            versioned=True,
        ),
    ),
    "branches": _schema(
        [
            "workspace_id",
            "project_id",
            "name",
            "slug",
            "ancestor_ids",
            "depth",
            "depends_on_branch_ids",
            "version",
            "status",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "name": {"bsonType": "string"},
                "slug": {"bsonType": "string"},
                "ancestor_ids": {"bsonType": "array"},
                "depth": {"bsonType": "int", "minimum": 0},
                "handoff_id": {"bsonType": ["string", "null"]},
                "depends_on_branch_ids": {"bsonType": "array"},
                "status": {"enum": ["active", "archived", "deleted"]},
            },
            versioned=True,
        ),
    ),
    "handoffs": _schema(
        [
            "workspace_id", "project_id", "source_branch_id", "destination_branch_id",
            "creator_user_id", "last_request_key", "payload", "state", "revision", "evidence", "history",
        ],
        _base_properties({
            "workspace_id": {"bsonType": "string"},
            "project_id": {"bsonType": "string"},
            "source_branch_id": {"bsonType": "string"},
            "destination_branch_id": {"bsonType": "string"},
            "creator_user_id": {"bsonType": "string"},
            "last_request_key": {"bsonType": "string"},
            "state": {"enum": ["draft", "ready", "archived"]},
            "revision": {"bsonType": "int", "minimum": 1},
            "payload": {"bsonType": "object"},
            "evidence": {"bsonType": "array", "maxItems": 6},
            "history": {"bsonType": "array", "maxItems": 25},
        }),
    ),
    "provider_connections": _schema(
        ["workspace_id", "user_id", "provider", "connection_mode", "status"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "user_id": {"bsonType": "string"},
                "provider": {"enum": PROVIDER_ENUM},
                "connection_mode": {"enum": ["mcp_oauth", "browser_extension", "direct_api"]},
                "status": {"enum": ["connected", "expired", "revoked"]},
            }
        ),
    ),
    "provider_project_mappings": _schema(
        ["workspace_id", "project_id", "provider", "external_project_ref", "external_project_label"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "provider": {"enum": PROVIDER_ENUM},
                "external_project_ref": {"bsonType": "string"},
                "external_project_label": {"bsonType": "string"},
            }
        ),
    ),
    "provider_conversation_mappings": _schema(
        [
            "workspace_id",
            "project_id",
            "branch_id",
            "conversation_id",
            "provider",
            "external_conversation_id",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "branch_id": {"bsonType": "string"},
                "conversation_id": {"bsonType": "string"},
                "provider": {"enum": PROVIDER_ENUM},
                "external_conversation_id": {"bsonType": "string"},
            }
        ),
    ),
    "conversations": _schema(
        ["workspace_id", "project_id", "branch_id", "title", "origin", "message_count", "status"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "branch_id": {"bsonType": "string"},
                "title": {"bsonType": "string"},
                "origin": {"enum": ORIGIN_ENUM},
                "message_count": {"bsonType": "int", "minimum": 0},
                "status": {"enum": ["active", "archived", "deleted"]},
            }
        ),
    ),
    "messages": _schema(
        [
            "workspace_id",
            "project_id",
            "branch_id",
            "conversation_id",
            "sequence_num",
            "revision",
            "role",
            "provider",
            "origin",
            "content",
            "content_hash",
            "is_deleted",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "branch_id": {"bsonType": "string"},
                "conversation_id": {"bsonType": "string"},
                "sequence_num": {"bsonType": "int", "minimum": 0},
                "revision": {"bsonType": "int", "minimum": 1},
                "role": {"enum": ["user", "assistant", "system", "tool"]},
                "provider": {"enum": PROVIDER_ENUM},
                "origin": {"enum": ORIGIN_ENUM},
                "content": {"bsonType": "string"},
                "content_hash": {"bsonType": "string"},
                "is_deleted": {"bsonType": "bool"},
            }
        ),
    ),
    "ingestion_events": _schema(
        [
            "workspace_id",
            "project_id",
            "provider",
            "origin",
            "idempotency_key",
            "payload_hash",
            "processing_status",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "provider": {"enum": PROVIDER_ENUM},
                "origin": {"enum": ORIGIN_ENUM},
                "idempotency_key": {"bsonType": "string"},
                "payload_hash": {"bsonType": "string"},
                "processing_status": {"enum": ["accepted", "processing", "completed", "failed"]},
            }
        ),
    ),
    "memories": _schema(
        [
            "workspace_id",
            "project_id",
            "category",
            "scope",
            "title",
            "content",
            "content_hash",
            "source_provider",
            "version",
            "approval_status",
            "valid_from",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "category": {"enum": MEMORY_CATEGORY_ENUM},
                "scope": {"enum": MEMORY_SCOPE_ENUM},
                "title": {"bsonType": "string"},
                "content": {"bsonType": "string"},
                "content_hash": {"bsonType": "string"},
                "source_provider": {"enum": PROVIDER_ENUM},
                "approval_status": {"enum": MEMORY_STATUS_ENUM},
                "valid_from": {"bsonType": "date"},
            },
            versioned=True,
        ),
    ),
    "memory_versions": _schema(
        [
            "workspace_id",
            "project_id",
            "memory_id",
            "version",
            "content",
            "approval_status",
            "changed_by_user_id",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "memory_id": {"bsonType": "string"},
                "content": {"bsonType": "string"},
                "approval_status": {"enum": MEMORY_STATUS_ENUM},
                "changed_by_user_id": {"bsonType": "string"},
            },
            versioned=True,
        ),
    ),
    "memory_sources": _schema(
        ["workspace_id", "project_id", "memory_id", "memory_version", "provider", "origin"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "memory_id": {"bsonType": "string"},
                "memory_version": {"bsonType": "int", "minimum": 1},
                "provider": {"enum": PROVIDER_ENUM},
                "origin": {"enum": ORIGIN_ENUM},
            }
        ),
    ),
    "memory_embeddings": _schema(
        [
            "workspace_id",
            "project_id",
            "memory_id",
            "memory_version",
            "approval_status",
            "embedding_provider",
            "embedding_model_id",
            "embedding_dimensions",
            "embedding_version",
            "source_content_hash",
            "vector",
            "indexing_status",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "memory_id": {"bsonType": "string"},
                "memory_version": {"bsonType": "int", "minimum": 1},
                "approval_status": {"enum": MEMORY_STATUS_ENUM},
                "embedding_provider": {"bsonType": "string"},
                "embedding_model_id": {"bsonType": "string"},
                "embedding_dimensions": {"bsonType": "int", "minimum": 1},
                "embedding_version": {"bsonType": "string"},
                "source_content_hash": {"bsonType": "string"},
                "vector": {"bsonType": "array"},
                "indexing_status": {"enum": ["pending", "indexed", "failed", "revoked"]},
            }
        ),
    ),
    "memory_relationships": _schema(
        [
            "workspace_id",
            "project_id",
            "source_memory_id",
            "target_memory_id",
            "relation_type",
            "created_by_user_id",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "source_memory_id": {"bsonType": "string"},
                "target_memory_id": {"bsonType": "string"},
                "relation_type": {
                    "enum": [
                        "depends_on",
                        "implements",
                        "contradicts",
                        "supersedes",
                        "derived_from",
                        "relates_to",
                    ]
                },
                "created_by_user_id": {"bsonType": "string"},
            }
        ),
    ),
    "project_decisions": _schema(
        [
            "workspace_id",
            "project_id",
            "decision_key",
            "title",
            "statement",
            "source_provider",
            "version",
            "status",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "decision_key": {"bsonType": "string"},
                "title": {"bsonType": "string"},
                "statement": {"bsonType": "string"},
                "source_provider": {"enum": PROVIDER_ENUM},
                "status": {"enum": MEMORY_STATUS_ENUM},
            },
            versioned=True,
        ),
    ),
    "conflicts": _schema(
        [
            "workspace_id",
            "project_id",
            "existing_entity_type",
            "existing_entity_id",
            "candidate_memory_id",
            "reason",
            "severity",
            "status",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "existing_entity_type": {"enum": ["memory", "project_decision"]},
                "existing_entity_id": {"bsonType": "string"},
                "candidate_memory_id": {"bsonType": "string"},
                "reason": {"bsonType": "string"},
                "severity": {"enum": ["low", "medium", "high"]},
                "status": {"enum": ["open", "resolved", "dismissed"]},
            }
        ),
    ),
    "artifacts": _schema(
        [
            "workspace_id",
            "project_id",
            "filename",
            "content_type",
            "byte_size",
            "sha256",
            "s3_key",
            "uploaded_by_user_id",
            "status",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "filename": {"bsonType": "string"},
                "content_type": {"bsonType": "string"},
                "byte_size": {"bsonType": "int", "minimum": 0},
                "sha256": {"bsonType": "string"},
                "s3_key": {"bsonType": "string"},
                "uploaded_by_user_id": {"bsonType": "string"},
                "status": {"enum": ["active", "deleted"]},
            }
        ),
    ),
    "consent_records": _schema(
        ["workspace_id", "user_id", "provider", "capture_mode", "granted", "granted_at"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "user_id": {"bsonType": "string"},
                "provider": {"enum": PROVIDER_ENUM},
                "capture_mode": {
                    "enum": ["manual_extension", "auto_extension", "mcp_write", "archive_import"]
                },
                "granted": {"bsonType": "bool"},
                "granted_at": {"bsonType": "date"},
            }
        ),
    ),
    "sync_jobs": _schema(
        ["workspace_id", "job_type", "idempotency_key", "status", "attempt_count", "max_attempts"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "job_type": {"enum": ["ingestion", "extraction", "reindex", "export", "deletion"]},
                "idempotency_key": {"bsonType": "string"},
                "status": {"enum": ["queued", "running", "completed", "failed", "dead_letter"]},
                "attempt_count": {"bsonType": "int", "minimum": 0},
                "max_attempts": {"bsonType": "int", "minimum": 1},
            }
        ),
    ),
    "sync_events": _schema(
        ["workspace_id", "sync_job_id", "event_type", "status"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "sync_job_id": {"bsonType": "string"},
                "event_type": {"bsonType": "string"},
                "status": {"enum": ["ok", "retrying", "failed"]},
            }
        ),
    ),
    "retrieval_traces": _schema(
        [
            "workspace_id",
            "project_id",
            "actor_user_id",
            "query_text",
            "candidate_count",
            "returned_memory_ids",
            "revalidation_dropped_count",
            "token_count",
        ],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "project_id": {"bsonType": "string"},
                "actor_user_id": {"bsonType": "string"},
                "query_text": {"bsonType": "string"},
                "candidate_count": {"bsonType": "int", "minimum": 0},
                "returned_memory_ids": {"bsonType": "array"},
                "revalidation_dropped_count": {"bsonType": "int", "minimum": 0},
                "token_count": {"bsonType": "int", "minimum": 0},
            }
        ),
    ),
    "audit_logs": _schema(
        ["actor_user_id", "action", "resource_type", "resource_id", "outcome"],
        _base_properties(
            {
                "actor_user_id": {"bsonType": "string"},
                "action": {"bsonType": "string"},
                "resource_type": {"bsonType": "string"},
                "resource_id": {"bsonType": "string"},
                "outcome": {"enum": ["allow", "deny", "error"]},
            }
        ),
    ),
    "deletion_requests": _schema(
        ["workspace_id", "requested_by_user_id", "target_type", "target_id", "idempotency_key", "status"],
        _base_properties(
            {
                "workspace_id": {"bsonType": "string"},
                "requested_by_user_id": {"bsonType": "string"},
                "target_type": {"enum": ["memory", "conversation", "branch", "project", "workspace"]},
                "target_id": {"bsonType": "string"},
                "idempotency_key": {"bsonType": "string"},
                "status": {"enum": ["queued", "soft_revoked", "purging", "completed", "failed"]},
            }
        ),
    ),
}

ALL_COLLECTIONS: tuple[str, ...] = (*COLLECTION_VALIDATORS.keys(), "schema_migrations")
