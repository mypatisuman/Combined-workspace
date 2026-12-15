"""Revision-aware conversation summaries and direct graph extraction from source chunks."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from combined_ws_contracts.enums import IngestionOrigin, ProviderType
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_memory.consent import ConsentGuard, ConsentRequiredError
from combined_ws_memory.normalizer import redact_sensitive_content
from pydantic import BaseModel, Field
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_rag.knowledge_graph import KnowledgeClaim, KnowledgeNode, _identity, derive_projection


class MessageCitation(BaseModel):
    message_id: str
    sequence: int
    revision: int
    provider: ProviderType
    origin: IngestionOrigin
    consent_user_id: str | None = Field(default=None, exclude=True)
    excerpt: str


class KnowledgeChunk(BaseModel):
    chunk_id: str
    source_id: str
    start_at: int
    next_after: int | None = None
    source_digest: str | None = None
    summary: list[MessageCitation] = Field(default_factory=list)
    nodes: list[KnowledgeNode] = Field(default_factory=list)
    claims: list[KnowledgeClaim] = Field(default_factory=list)


class KnowledgeChunks:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db
        self._consent = ConsentGuard(db)

    async def _allowed(self, scope: TenantScope, citation: MessageCitation) -> bool:
        scope = replace(scope, allowed_project_ids=None)
        if citation.consent_user_id:
            scope = replace(scope, actor_user_id=citation.consent_user_id)
        try:
            await self._consent.assert_consent(scope, provider=citation.provider, origin=citation.origin)
        except ConsentRequiredError:
            return False
        return True

    async def build_conversation(
        self,
        scope: TenantScope,
        project: str,
        branch: str,
        conversation: str,
        after: int,
    ) -> KnowledgeChunk:
        identity = scope.scoped_filter({"project_id": project, "branch_id": branch})
        rows = (
            await self._db["messages"]
            .find(
                {
                    **identity,
                    "conversation_id": conversation,
                    "sequence_num": {"$gt": after},
                }
            )
            .sort([("sequence_num", 1), ("revision", -1)])
            .limit(21)
            .to_list(length=21)
        )
        latest: dict[int, dict[str, Any]] = {}
        for row in rows[:20]:
            latest.setdefault(row["sequence_num"], row)
        summary = []
        for row in latest.values():
            if row.get("is_deleted") or row["role"] not in {"user", "assistant"}:
                continue
            citation = MessageCitation(
                message_id=row["_id"],
                sequence=row["sequence_num"],
                revision=row["revision"],
                provider=row["provider"],
                origin=row["origin"],
                excerpt=row["content"][:450],
                consent_user_id=row.get("captured_by_user_id"),
            )
            if await self._allowed(scope, citation):
                summary.append(citation)
        chunk_id = _identity(scope.workspace_id, project, conversation, scope.actor_user_id, str(after))
        chunk = KnowledgeChunk(
            chunk_id=chunk_id,
            source_id=conversation,
            start_at=after,
            summary=summary,
            next_after=rows[19]["sequence_num"] if len(rows) > 20 else None,
        )
        self._derive(chunk, identity, "\n".join(citation.excerpt for citation in summary))
        await self._save(chunk, identity, "conversation", scope.actor_user_id)
        return chunk

    async def conversation_windows(
        self,
        scope: TenantScope,
        project: str,
        branch: str,
        conversation: str,
        limit: int,
    ) -> list[KnowledgeChunk]:
        identity = scope.scoped_filter({"project_id": project, "branch_id": branch})
        rows = (
            await self._db["knowledge_source_chunks"]
            .find(
                {
                    **identity,
                    "kind": "conversation",
                    "source_id": conversation,
                }
            )
            .sort("start_at", -1)
            .limit(limit)
            .to_list(length=limit)
        )
        result = []
        for row in rows:
            chunk = KnowledgeChunk.model_validate(row)
            capture_scope = replace(scope, actor_user_id=row["authorized_by"])
            eligible = []
            for citation in chunk.summary:
                current = (
                    await self._db["messages"]
                    .find(
                        {
                            **identity,
                            "conversation_id": conversation,
                            "sequence_num": citation.sequence,
                        }
                    )
                    .sort("revision", -1)
                    .limit(1)
                    .to_list(length=1)
                )
                if (
                    current
                    and not current[0].get("is_deleted")
                    and current[0]["_id"] == citation.message_id
                    and current[0]["revision"] == citation.revision
                    and current[0]["content"].startswith(citation.excerpt)
                    and await self._allowed(
                        capture_scope,
                        citation.model_copy(
                            update={"consent_user_id": current[0].get("captured_by_user_id")}
                        ),
                    )
                ):
                    eligible.append(citation)
            if len(eligible) == len(chunk.summary) and eligible:
                result.append(chunk)
        return result

    async def build_document(
        self,
        scope: TenantScope,
        project: str,
        document: dict[str, Any],
        text: str,
        offset: int,
    ) -> KnowledgeChunk:
        identity = scope.scoped_filter({"project_id": project, "branch_id": None})
        end = min(offset + 4000, len(text))
        # Prefer a line boundary so adjacent chunks do not split a complete line.
        if end < len(text):
            newline = text.rfind("\n", offset + 2000, end)
            if newline != -1:
                end = newline + 1
        chunk = KnowledgeChunk(
            chunk_id=_identity(scope.workspace_id, project, document["_id"], str(offset)),
            source_id=document["_id"],
            start_at=offset,
            next_after=end if end < len(text) else None,
            source_digest=document["sha256"],
        )
        redacted, _ = redact_sensitive_content(text[offset:end])
        if offset and text[offset - 1] != "\n":
            redacted = redacted.split("\n", 1)[1] if "\n" in redacted else ""
        # A trailing fragment cannot establish a claim by itself.
        if end < len(text) and not redacted.endswith(("\n", ".")):
            redacted = redacted.rsplit("\n", 1)[0] if "\n" in redacted else ""
        self._derive(chunk, identity, redacted)
        await self._save(chunk, identity, "artifact", scope.actor_user_id)
        return chunk

    async def document_windows(
        self,
        scope: TenantScope,
        project: str,
        document: dict[str, Any],
        limit: int,
    ) -> list[KnowledgeChunk]:
        rows = (
            await self._db["knowledge_source_chunks"]
            .find(
                scope.scoped_filter(
                    {
                        "project_id": project,
                        "branch_id": None,
                        "kind": "artifact",
                        "source_id": document["_id"],
                        "source_digest": document["sha256"],
                    }
                )
            )
            .sort("start_at", 1)
            .limit(limit)
            .to_list(length=limit)
        )
        return [KnowledgeChunk.model_validate(row) for row in rows]

    @staticmethod
    def _derive(chunk: KnowledgeChunk, identity: dict[str, Any], text: str) -> None:
        projection = derive_projection(
            {
                **identity,
                "_id": chunk.chunk_id,
                "content": text,
                "version": 1,
            }
        )
        chunk.nodes, chunk.claims = projection.nodes, projection.claims

    async def _save(
        self,
        chunk: KnowledgeChunk,
        identity: dict[str, Any],
        kind: str,
        actor: str,
    ) -> None:
        await self._db["knowledge_source_chunks"].update_one(
            {"_id": chunk.chunk_id},
            {"$set": {**identity, **chunk.model_dump(), "kind": kind, "authorized_by": actor}},
            upsert=True,
        )
