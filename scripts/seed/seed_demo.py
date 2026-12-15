"""Idempotent Phase 04 seed script for Combined WS.

Seeds one unified external project ("Software Development") with hierarchical
branches (architecture, backend, backend/auth, frontend), conversations across
ChatGPT, Claude, and Gemini, extracted memories, versioned decisions, sources,
embeddings metadata, relationships, consent records, and audit logs.
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from typing import Any

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    MemoryStatus,
    ProviderType,
    WorkspaceRole,
)
from combined_ws_contracts.models import (
    AuditLogDoc,
    BranchDoc,
    ConsentRecordDoc,
    ConversationDoc,
    IngestionEventDoc,
    MemoryDoc,
    MemoryEmbeddingDoc,
    MemoryRelationshipDoc,
    MemorySourceDoc,
    MemoryVersionDoc,
    MessageDoc,
    ProjectDecisionDoc,
    ProjectDoc,
    ProviderConnectionDoc,
    ProviderConversationMappingDoc,
    ProviderProjectMappingDoc,
    UserDoc,
    WorkspaceDoc,
    WorkspaceMemberDoc,
)
from pymongo import MongoClient
from pymongo.database import Database


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _upsert(db: Database[dict[str, Any]], collection: str, doc: dict[str, Any]) -> None:
    db[collection].update_one({"_id": doc["_id"]}, {"$setOnInsert": doc}, upsert=True)


def seed_demo(db: Database[dict[str, Any]]) -> dict[str, int]:
    """Populate idempotent demo project spanning ChatGPT, Claude, and Gemini."""
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)

    users = [
        UserDoc(
            _id="usr_alice",
            email="alice@example.com",
            display_name="Alice Architect",
            is_active=True,
            created_at=now,
            updated_at=now,
        ),
        UserDoc(
            _id="usr_bob",
            email="bob@example.com",
            display_name="Bob Backend",
            is_active=True,
            created_at=now,
            updated_at=now,
        ),
    ]
    for u in users:
        _upsert(db, "users", u.model_dump(by_alias=True))

    ws = WorkspaceDoc(
        _id="ws_demo_org",
        name="Combined WS Engineering",
        slug="combined-ws-eng",
        kind="organization",
        owner_user_id="usr_alice",
        created_at=now,
        updated_at=now,
    )
    _upsert(db, "workspaces", ws.model_dump(by_alias=True))

    members = [
        WorkspaceMemberDoc(
            _id="wm_alice",
            workspace_id=ws.id,
            user_id="usr_alice",
            role=WorkspaceRole.OWNER,
            status="active",
            created_at=now,
            updated_at=now,
        ),
        WorkspaceMemberDoc(
            _id="wm_bob",
            workspace_id=ws.id,
            user_id="usr_bob",
            role=WorkspaceRole.EDITOR,
            status="active",
            created_at=now,
            updated_at=now,
        ),
    ]
    for m in members:
        _upsert(db, "workspace_members", m.model_dump(by_alias=True))

    project = ProjectDoc(
        _id="proj_sw_dev",
        workspace_id=ws.id,
        name="Software Development",
        slug="software-development",
        description="Unified project bridging ChatGPT architecture, Claude backend, and Gemini frontend.",
        created_at=now,
        updated_at=now,
    )
    _upsert(db, "projects", project.model_dump(by_alias=True))

    branches = [
        BranchDoc(
            _id="br_arch",
            workspace_id=ws.id,
            project_id=project.id,
            name="Architecture",
            slug="architecture",
            parent_branch_id=None,
            ancestor_ids=[],
            depth=0,
            depends_on_branch_ids=[],
            primary_provider=ProviderType.CHATGPT,
            created_at=now,
            updated_at=now,
        ),
        BranchDoc(
            _id="br_backend",
            workspace_id=ws.id,
            project_id=project.id,
            name="Backend",
            slug="backend",
            parent_branch_id=None,
            ancestor_ids=[],
            depth=0,
            depends_on_branch_ids=["br_arch"],
            primary_provider=ProviderType.CLAUDE,
            created_at=now,
            updated_at=now,
        ),
        BranchDoc(
            _id="br_backend_auth",
            workspace_id=ws.id,
            project_id=project.id,
            name="Backend Auth",
            slug="backend-auth",
            parent_branch_id="br_backend",
            ancestor_ids=["br_backend"],
            depth=1,
            depends_on_branch_ids=["br_arch"],
            primary_provider=ProviderType.CLAUDE,
            created_at=now,
            updated_at=now,
        ),
        BranchDoc(
            _id="br_frontend",
            workspace_id=ws.id,
            project_id=project.id,
            name="Frontend UX",
            slug="frontend",
            parent_branch_id=None,
            ancestor_ids=[],
            depth=0,
            depends_on_branch_ids=["br_arch"],
            primary_provider=ProviderType.GEMINI,
            created_at=now,
            updated_at=now,
        ),
    ]
    for br in branches:
        _upsert(db, "branches", br.model_dump(by_alias=True))

    connections = [
        ProviderConnectionDoc(
            _id=f"pconn_{prov.value}",
            workspace_id=ws.id,
            user_id="usr_alice",
            provider=prov,
            connection_mode="mcp_oauth",
            status="connected",
            created_at=now,
            updated_at=now,
        )
        for prov in (ProviderType.CHATGPT, ProviderType.CLAUDE, ProviderType.GEMINI)
    ]
    for conn in connections:
        _upsert(db, "provider_connections", conn.model_dump(by_alias=True))

    proj_mappings = [
        ProviderProjectMappingDoc(
            _id="ppm_chatgpt",
            workspace_id=ws.id,
            project_id=project.id,
            provider=ProviderType.CHATGPT,
            external_project_ref="chatgpt-proj-arch-01",
            external_project_label="SW Dev Architecture",
            default_branch_id="br_arch",
            created_at=now,
            updated_at=now,
        ),
        ProviderProjectMappingDoc(
            _id="ppm_claude",
            workspace_id=ws.id,
            project_id=project.id,
            provider=ProviderType.CLAUDE,
            external_project_ref="claude-proj-backend-01",
            external_project_label="SW Dev Backend",
            default_branch_id="br_backend",
            created_at=now,
            updated_at=now,
        ),
        ProviderProjectMappingDoc(
            _id="ppm_gemini",
            workspace_id=ws.id,
            project_id=project.id,
            provider=ProviderType.GEMINI,
            external_project_ref="gemini-gem-frontend-01",
            external_project_label="SW Dev Frontend UX",
            default_branch_id="br_frontend",
            created_at=now,
            updated_at=now,
        ),
    ]
    for pm in proj_mappings:
        _upsert(db, "provider_project_mappings", pm.model_dump(by_alias=True))

    conversations = [
        ConversationDoc(
            _id="conv_chatgpt_arch",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_arch",
            title="Database & Modular Monolith Architecture",
            providers_seen=[ProviderType.CHATGPT],
            origin=IngestionOrigin.NATIVE_OBSERVED,
            message_count=2,
            last_message_at=now,
            created_at=now,
            updated_at=now,
        ),
        ConversationDoc(
            _id="conv_claude_backend",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_backend_auth",
            title="OAuth 2.1 PKCE Resource Server Implementation",
            providers_seen=[ProviderType.CLAUDE],
            origin=IngestionOrigin.NATIVE_OBSERVED,
            message_count=2,
            last_message_at=now,
            created_at=now,
            updated_at=now,
        ),
        ConversationDoc(
            _id="conv_gemini_frontend",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_frontend",
            title="Context Preview & Conflict Resolution UI",
            providers_seen=[ProviderType.GEMINI],
            origin=IngestionOrigin.NATIVE_OBSERVED,
            message_count=2,
            last_message_at=now,
            created_at=now,
            updated_at=now,
        ),
    ]
    for conv in conversations:
        _upsert(db, "conversations", conv.model_dump(by_alias=True))

    conv_mappings = [
        ProviderConversationMappingDoc(
            _id="pcm_chatgpt",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_arch",
            conversation_id="conv_chatgpt_arch",
            provider=ProviderType.CHATGPT,
            external_conversation_id="c-chatgpt-demo-001",
            external_url="https://chatgpt.com/c/c-chatgpt-demo-001",
            created_at=now,
            updated_at=now,
        ),
        ProviderConversationMappingDoc(
            _id="pcm_claude",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_backend_auth",
            conversation_id="conv_claude_backend",
            provider=ProviderType.CLAUDE,
            external_conversation_id="claude-demo-002",
            external_url="https://claude.ai/chat/claude-demo-002",
            created_at=now,
            updated_at=now,
        ),
        ProviderConversationMappingDoc(
            _id="pcm_gemini",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_frontend",
            conversation_id="conv_gemini_frontend",
            provider=ProviderType.GEMINI,
            external_conversation_id="gemini-demo-003",
            external_url="https://gemini.google.com/app/gemini-demo-003",
            created_at=now,
            updated_at=now,
        ),
    ]
    for cm in conv_mappings:
        _upsert(db, "provider_conversation_mappings", cm.model_dump(by_alias=True))

    raw_messages = [
        (
            "msg_cg_1",
            "br_arch",
            "conv_chatgpt_arch",
            0,
            "user",
            ProviderType.CHATGPT,
            "Confirm primary persistence and API shape.",
        ),
        (
            "msg_cg_2",
            "br_arch",
            "conv_chatgpt_arch",
            1,
            "assistant",
            ProviderType.CHATGPT,
            "Approved decision: Use MongoDB as primary store with FastAPI modular monolith.",
        ),
        (
            "msg_cl_1",
            "br_backend_auth",
            "conv_claude_backend",
            0,
            "user",
            ProviderType.CLAUDE,
            "Implement OAuth 2.1 Resource Server for /mcp.",
        ),
        (
            "msg_cl_2",
            "br_backend_auth",
            "conv_claude_backend",
            1,
            "assistant",
            ProviderType.CLAUDE,
            "Enforce PKCE S256 and resolve identity solely from verified Bearer JWT claims.",
        ),
        (
            "msg_gm_1",
            "br_frontend",
            "conv_gemini_frontend",
            0,
            "user",
            ProviderType.GEMINI,
            "How should context packages appear in the UI?",
        ),
        (
            "msg_gm_2",
            "br_frontend",
            "conv_gemini_frontend",
            1,
            "assistant",
            ProviderType.GEMINI,
            "Render source provider badges, memory versions, and explicit conflict warning banners.",
        ),
    ]
    for mid, bid, cid, seq, role, prov, text in raw_messages:
        msg = MessageDoc(
            _id=mid,
            workspace_id=ws.id,
            project_id=project.id,
            branch_id=bid,
            conversation_id=cid,
            sequence_num=seq,
            revision=1,
            role=role,  # type: ignore[arg-type]
            provider=prov,
            origin=IngestionOrigin.NATIVE_OBSERVED,
            content=text,
            content_hash=_sha256(text),
            created_at=now,
            updated_at=now,
        )
        _upsert(db, "messages", msg.model_dump(by_alias=True))

        ing = IngestionEventDoc(
            _id=f"ing_{mid}",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id=bid,
            conversation_id=cid,
            provider=prov,
            origin=IngestionOrigin.NATIVE_OBSERVED,
            idempotency_key=f"seed:{prov.value}:{mid}",
            payload_hash=_sha256(text),
            processing_status="completed",
            created_at=now,
            updated_at=now,
        )
        _upsert(db, "ingestion_events", ing.model_dump(by_alias=True))

    c_arch = "Use MongoDB (Search + Vector Search) as the unified primary store and FastAPI modular monolith."
    c_oauth = "Enforce PKCE S256 and resolve actor identity exclusively from verified OAuth Bearer claims."
    c_ux = (
        "Display source provider badges, memory versions, and explicit conflict banners in context previews."
    )
    memories = [
        MemoryDoc(
            _id="mem_arch_mongo",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_arch",
            conversation_id="conv_chatgpt_arch",
            category=MemoryCategory.DECISION,
            scope=MemoryScope.PROJECT,
            title="Primary Persistence: MongoDB + FastAPI Modular Monolith",
            content=c_arch,
            content_hash=_sha256(c_arch),
            source_provider=ProviderType.CHATGPT,
            version=1,
            approval_status=MemoryStatus.ACTIVE,
            confidence=0.98,
            tags=["architecture", "mongodb", "fastapi"],
            valid_from=now,
            embedding_model_id="text-embedding-3-small",
            embedding_version="v1",
            created_at=now,
            updated_at=now,
        ),
        MemoryDoc(
            _id="mem_backend_oauth",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_backend_auth",
            conversation_id="conv_claude_backend",
            category=MemoryCategory.BRANCH,
            scope=MemoryScope.BRANCH,
            title="MCP OAuth 2.1 Identity Enforcement",
            content=c_oauth,
            content_hash=_sha256(c_oauth),
            source_provider=ProviderType.CLAUDE,
            version=1,
            approval_status=MemoryStatus.ACTIVE,
            confidence=0.96,
            tags=["auth", "mcp", "security"],
            valid_from=now,
            embedding_model_id="text-embedding-3-small",
            embedding_version="v1",
            created_at=now,
            updated_at=now,
        ),
        MemoryDoc(
            _id="mem_frontend_badges",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id="br_frontend",
            conversation_id="conv_gemini_frontend",
            category=MemoryCategory.BRANCH,
            scope=MemoryScope.BRANCH,
            title="UI Provenance Badges & Conflict Banners",
            content=c_ux,
            content_hash=_sha256(c_ux),
            source_provider=ProviderType.GEMINI,
            version=1,
            approval_status=MemoryStatus.ACTIVE,
            confidence=0.95,
            tags=["ui", "ux", "provenance"],
            valid_from=now,
            embedding_model_id="text-embedding-3-small",
            embedding_version="v1",
            created_at=now,
            updated_at=now,
        ),
    ]
    for mem in memories:
        _upsert(db, "memories", mem.model_dump(by_alias=True))
        mv = MemoryVersionDoc(
            _id=f"memv_{mem.id}_1",
            workspace_id=ws.id,
            project_id=project.id,
            memory_id=mem.id,
            version=1,
            content=mem.content,
            approval_status=mem.approval_status,
            changed_by_user_id="usr_alice",
            change_reason="Initial seed approval",
            created_at=now,
            updated_at=now,
        )
        _upsert(db, "memory_versions", mv.model_dump(by_alias=True))

        ms = MemorySourceDoc(
            _id=f"mems_{mem.id}_1",
            workspace_id=ws.id,
            project_id=project.id,
            memory_id=mem.id,
            memory_version=1,
            provider=mem.source_provider,
            origin=IngestionOrigin.NATIVE_OBSERVED,
            conversation_id=mem.conversation_id,
            excerpt=mem.content,
            created_at=now,
            updated_at=now,
        )
        _upsert(db, "memory_sources", ms.model_dump(by_alias=True))

        emb = MemoryEmbeddingDoc(
            _id=f"emb_{mem.id}_1",
            workspace_id=ws.id,
            project_id=project.id,
            branch_id=mem.branch_id,
            memory_id=mem.id,
            memory_version=1,
            approval_status=mem.approval_status,
            embedding_provider="openai",
            embedding_model_id="text-embedding-3-small",
            embedding_dimensions=4,
            embedding_version="v1",
            source_content_hash=mem.content_hash,
            vector=[0.1, 0.2, 0.3, 0.4],
            indexing_status="pending",
            created_at=now,
            updated_at=now,
        )
        _upsert(db, "memory_embeddings", emb.model_dump(by_alias=True))

    rel = MemoryRelationshipDoc(
        _id="rel_backend_implements_arch",
        workspace_id=ws.id,
        project_id=project.id,
        source_memory_id="mem_backend_oauth",
        target_memory_id="mem_arch_mongo",
        relation_type="depends_on",
        created_by_user_id="usr_alice",
        created_at=now,
        updated_at=now,
    )
    _upsert(db, "memory_relationships", rel.model_dump(by_alias=True))

    decision = ProjectDecisionDoc(
        _id="dec_primary_db",
        workspace_id=ws.id,
        project_id=project.id,
        branch_id="br_arch",
        decision_key="primary-database",
        title="Primary Persistent Store",
        statement="Use MongoDB Atlas / Atlas Local with Search and Vector Search as sole primary database.",
        rationale="Unified document + hybrid search + versioned knowledge governance.",
        source_provider=ProviderType.CHATGPT,
        version=1,
        status=MemoryStatus.ACTIVE,
        approved_by_user_id="usr_alice",
        created_at=now,
        updated_at=now,
    )
    _upsert(db, "project_decisions", decision.model_dump(by_alias=True))

    for prov in (ProviderType.CHATGPT, ProviderType.CLAUDE, ProviderType.GEMINI):
        cns = ConsentRecordDoc(
            _id=f"cns_alice_{prov.value}",
            workspace_id=ws.id,
            user_id="usr_alice",
            provider=prov,
            capture_mode="manual_extension",
            granted=True,
            granted_at=now,
            created_at=now,
            updated_at=now,
        )
        _upsert(db, "consent_records", cns.model_dump(by_alias=True))

    audit = AuditLogDoc(
        _id="aud_seed_001",
        workspace_id=ws.id,
        actor_user_id="usr_alice",
        action="seed.initialize",
        resource_type="project",
        resource_id=project.id,
        outcome="allow",
        metadata={"providers": ["chatgpt", "claude", "gemini"]},
        created_at=now,
        updated_at=now,
    )
    _upsert(db, "audit_logs", audit.model_dump(by_alias=True))

    return {
        "users": len(users),
        "workspaces": 1,
        "projects": 1,
        "branches": len(branches),
        "conversations": len(conversations),
        "messages": len(raw_messages),
        "memories": len(memories),
        "decisions": 1,
    }


def main() -> None:
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017/?directConnection=true")
    db_name = os.getenv("MONGODB_DB_NAME", "combined_ws")
    client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=5000)
    try:
        counts = seed_demo(client[db_name])
        print(f"Seeded demo project cleanly: {counts}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
