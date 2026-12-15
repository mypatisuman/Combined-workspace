"""Authoritative MongoDB post-index revalidation and temporal/ACL filtering."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from combined_ws_contracts.enums import MemoryScope, MemoryStatus
from combined_ws_contracts.models import utc_now
from combined_ws_contracts.rag import RetrievalRequest
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_rag.rag_engine.retrievers import RetrievalCandidate
from combined_ws_rag.rag_engine.scope_resolver import ResolvedRetrievalScope


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass
class ValidatedCandidate:
    candidate: RetrievalCandidate
    doc: dict[str, Any]
    source_refs: list[str]


class AuthoritativeRevalidator:
    """Revalidates search-index candidate IDs against authoritative MongoDB records."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db

    async def revalidate(
        self,
        scope: TenantScope,
        resolved: ResolvedRetrievalScope,
        request: RetrievalRequest,
        candidates: list[RetrievalCandidate],
        *,
        session: Any | None = None,
    ) -> tuple[list[ValidatedCandidate], int]:
        if not candidates:
            return [], 0

        cand_ids = list({c.memory_id for c in candidates})
        rows = (
            await self._db["memories"]
            .find(
                {
                    **scope.scoped_filter({"project_id": resolved.project_id}),
                    "_id": {"$in": cand_ids},
                    "branch_id": {"$in": [*resolved.prioritized_branch_ids, None]},
                },
                session=session,
            )
            .limit(len(cand_ids))
            .to_list(length=len(cand_ids))
        )
        auth_by_id = {row["_id"]: row for row in rows}

        as_of = _as_utc(request.as_of) or utc_now()
        allowed_statuses = {MemoryStatus.ACTIVE.value}
        if request.include_historical:
            allowed_statuses.add(MemoryStatus.SUPERSEDED.value)

        allowed_branches = set(resolved.prioritized_branch_ids)
        provider_filter = {p.value for p in request.source_providers} if request.source_providers else None
        category_filter = {c.value for c in request.categories} if request.categories else None

        validated: list[ValidatedCandidate] = []
        dropped = 0
        seen_ids: set[str] = set()

        for cand in candidates:
            if cand.memory_id in seen_ids:
                continue
            seen_ids.add(cand.memory_id)

            doc = auth_by_id.get(cand.memory_id)
            if doc is None:
                dropped += 1
                continue
            if cand.expected_version is not None and doc.get("version") != cand.expected_version:
                dropped += 1
                continue

            # Explicit tenant, status, and ACL revalidation
            if doc.get("workspace_id") != scope.workspace_id or doc.get("project_id") != resolved.project_id:
                dropped += 1
                continue
            if doc.get("approval_status") not in allowed_statuses:
                dropped += 1
                continue

            mem_scope = doc.get("scope")
            mem_branch = doc.get("branch_id")
            if mem_scope == MemoryScope.WORKSPACE.value and not resolved.include_workspace_scope:
                dropped += 1
                continue
            if mem_branch not in allowed_branches and (
                mem_branch is not None
                or mem_scope in {MemoryScope.BRANCH.value, MemoryScope.CONVERSATION.value}
            ):
                dropped += 1
                continue

            # Temporal validity check
            valid_from = _as_utc(doc.get("valid_from"))
            valid_to = _as_utc(doc.get("valid_to"))
            if valid_from is not None and valid_from > as_of:
                dropped += 1
                continue
            if valid_to is not None and valid_to <= as_of and not request.include_historical:
                dropped += 1
                continue

            if provider_filter and doc.get("source_provider") not in provider_filter:
                dropped += 1
                continue
            if category_filter and doc.get("category") not in category_filter:
                dropped += 1
                continue

            sources = (
                await self._db["memory_sources"]
                .find(
                    scope.scoped_filter({"project_id": resolved.project_id, "memory_id": cand.memory_id}),
                    session=session,
                )
                .limit(20)
                .to_list(length=20)
            )
            source_refs = [f"{s['provider']}:{s.get('conversation_id') or s['_id']}" for s in sources]
            validated.append(ValidatedCandidate(candidate=cand, doc=doc, source_refs=source_refs))

        return validated, dropped
