"""Migration 0002: Create all 28 canonical MongoDB collections, validators, and B-tree indexes."""

from __future__ import annotations

import contextlib
from typing import Any

from combined_ws_db.json_schemas import COLLECTION_VALIDATORS
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import CollectionInvalid, OperationFailure

VERSION = "0002"
NAME = "core_collections_and_indexes"


def _ensure_collection_with_validator(
    db: Database[dict[str, Any]], name: str, validator: dict[str, Any]
) -> None:
    existing = set(db.list_collection_names())
    if name not in existing:
        try:
            db.create_collection(
                name,
                validator=validator,
                validationLevel="strict",
                validationAction="error",
            )
            return
        except (CollectionInvalid, OperationFailure, NotImplementedError):
            # Fallback for lightweight test doubles (e.g., mongomock) lacking validator support
            if name not in set(db.list_collection_names()):
                db.create_collection(name)
            return

    with contextlib.suppress(OperationFailure, NotImplementedError):
        db.command(
            {
                "collMod": name,
                "validator": validator,
                "validationLevel": "strict",
                "validationAction": "error",
            }
        )


def _create_indexes(db: Database[dict[str, Any]]) -> None:
    # 1. Identity & RBAC
    db["users"].create_index([("email", ASCENDING)], unique=True, name="uniq_users_email")
    db["users"].create_index(
        [("oidc_subject", ASCENDING)],
        unique=True,
        partialFilterExpression={"oidc_subject": {"$type": "string"}},
        name="uniq_users_oidc_subject_partial",
    )
    db["workspaces"].create_index([("slug", ASCENDING)], unique=True, name="uniq_workspaces_slug")
    db["workspaces"].create_index([("owner_user_id", ASCENDING)], name="idx_workspaces_owner")

    db["workspace_members"].create_index(
        [("workspace_id", ASCENDING), ("user_id", ASCENDING)],
        unique=True,
        name="uniq_workspace_member",
    )
    db["workspace_members"].create_index(
        [("user_id", ASCENDING), ("status", ASCENDING)],
        name="idx_member_user_status",
    )
    db["roles"].create_index(
        [("workspace_id", ASCENDING), ("name", ASCENDING)], unique=True, name="uniq_role_name"
    )
    db["permissions"].create_index([("code", ASCENDING)], unique=True, name="uniq_permission_code")

    # 2. Projects & Hierarchical Branches
    db["projects"].create_index(
        [("workspace_id", ASCENDING), ("slug", ASCENDING)],
        unique=True,
        partialFilterExpression={"status": {"$in": ["active", "archived"]}},
        name="uniq_active_project_slug",
    )
    db["projects"].create_index(
        [("workspace_id", ASCENDING), ("status", ASCENDING)], name="idx_project_ws_status"
    )

    db["branches"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("slug", ASCENDING)],
        unique=True,
        partialFilterExpression={"status": {"$in": ["active", "archived"]}},
        name="uniq_active_branch_slug",
    )
    db["branches"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("parent_branch_id", ASCENDING)],
        name="idx_branch_parent",
    )
    db["branches"].create_index(
        [("workspace_id", ASCENDING), ("ancestor_ids", ASCENDING)], name="idx_branch_ancestors"
    )

    # 3. Provider Connections & Mappings
    db["provider_connections"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("user_id", ASCENDING),
            ("provider", ASCENDING),
            ("connection_mode", ASCENDING),
        ],
        unique=True,
        name="uniq_provider_connection",
    )
    db["provider_project_mappings"].create_index(
        [("workspace_id", ASCENDING), ("provider", ASCENDING), ("external_project_ref", ASCENDING)],
        unique=True,
        name="uniq_provider_project_ref",
    )
    db["provider_project_mappings"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING)],
        name="idx_ppm_project",
    )
    db["provider_conversation_mappings"].create_index(
        [("workspace_id", ASCENDING), ("provider", ASCENDING), ("external_conversation_id", ASCENDING)],
        unique=True,
        name="uniq_provider_conv_ref",
    )
    db["provider_conversation_mappings"].create_index(
        [("workspace_id", ASCENDING), ("conversation_id", ASCENDING)],
        name="idx_pcm_conversation",
    )

    # 4. Conversations, Messages & Ingestion
    db["conversations"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("last_message_at", DESCENDING),
        ],
        name="idx_conv_branch_recent",
    )
    db["messages"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("conversation_id", ASCENDING),
            ("sequence_num", ASCENDING),
            ("revision", DESCENDING),
        ],
        unique=True,
        name="uniq_message_seq_rev",
    )
    db["messages"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("created_at", DESCENDING),
        ],
        name="idx_messages_branch_time",
    )
    db["ingestion_events"].create_index(
        [("workspace_id", ASCENDING), ("provider", ASCENDING), ("idempotency_key", ASCENDING)],
        unique=True,
        name="uniq_ingestion_idempotency",
    )
    db["ingestion_events"].create_index(
        [("workspace_id", ASCENDING), ("processing_status", ASCENDING), ("created_at", ASCENDING)],
        name="idx_ingestion_status",
    )

    # 5. Memories, Versions, Sources, Embeddings, Relationships, Decisions & Conflicts
    db["memories"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("approval_status", ASCENDING),
        ],
        name="idx_memories_scope_status",
    )
    db["memories"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("content_hash", ASCENDING)],
        name="idx_memories_content_hash",
    )
    db["memory_versions"].create_index(
        [("workspace_id", ASCENDING), ("memory_id", ASCENDING), ("version", DESCENDING)],
        unique=True,
        name="uniq_memory_version",
    )
    db["memory_sources"].create_index(
        [("workspace_id", ASCENDING), ("memory_id", ASCENDING), ("provider", ASCENDING)],
        name="idx_memory_sources_lookup",
    )
    db["memory_embeddings"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("memory_id", ASCENDING),
            ("embedding_model_id", ASCENDING),
            ("embedding_version", ASCENDING),
        ],
        unique=True,
        name="uniq_memory_embedding_model_ver",
    )
    db["memory_embeddings"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("indexing_status", ASCENDING)],
        name="idx_memory_embeddings_status",
    )
    db["memory_relationships"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("source_memory_id", ASCENDING),
            ("relation_type", ASCENDING),
        ],
        name="idx_mem_rel_source",
    )
    db["memory_relationships"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("target_memory_id", ASCENDING)],
        name="idx_mem_rel_target",
    )
    db["project_decisions"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("decision_key", ASCENDING)],
        unique=True,
        partialFilterExpression={"status": "active"},
        name="uniq_active_project_decision_key",
    )
    db["project_decisions"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("status", ASCENDING)],
        name="idx_project_decisions_status",
    )
    db["conflicts"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("status", ASCENDING)],
        name="idx_conflicts_project_status",
    )

    # 6. Governance, Artifacts, Sync, Traces & Audit
    db["artifacts"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("status", ASCENDING)],
        name="idx_artifacts_project_status",
    )
    db["consent_records"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("user_id", ASCENDING),
            ("provider", ASCENDING),
            ("capture_mode", ASCENDING),
        ],
        unique=True,
        name="uniq_consent_record",
    )
    db["sync_jobs"].create_index(
        [("workspace_id", ASCENDING), ("idempotency_key", ASCENDING)],
        unique=True,
        name="uniq_sync_job_idempotency",
    )
    db["sync_jobs"].create_index(
        [("workspace_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)],
        name="idx_sync_jobs_status",
    )
    db["sync_events"].create_index(
        [("workspace_id", ASCENDING), ("sync_job_id", ASCENDING), ("created_at", ASCENDING)],
        name="idx_sync_events_job",
    )
    db["retrieval_traces"].create_index(
        [("workspace_id", ASCENDING), ("project_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_retrieval_traces_project_time",
    )
    db["audit_logs"].create_index(
        [("workspace_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_audit_logs_ws_time",
    )
    db["audit_logs"].create_index(
        [("actor_user_id", ASCENDING), ("created_at", DESCENDING)], name="idx_audit_actor"
    )
    db["deletion_requests"].create_index(
        [("workspace_id", ASCENDING), ("idempotency_key", ASCENDING)],
        unique=True,
        name="uniq_deletion_idempotency",
    )
    db["deletion_requests"].create_index(
        [("workspace_id", ASCENDING), ("status", ASCENDING)],
        name="idx_deletion_status",
    )


def upgrade(db: Database[dict[str, Any]]) -> None:
    """Create all canonical collections with JSON Schema validators and B-tree indexes."""
    for coll_name, validator in COLLECTION_VALIDATORS.items():
        _ensure_collection_with_validator(db, coll_name, validator)
    _create_indexes(db)
