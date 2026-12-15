"""Return current project evidence using a deterministic, read-only answer path."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from combined_ws_contracts.agents import StrictMemoryInput, StrictMemoryPassage, StrictMemoryResult
from combined_ws_contracts.enums import IngestionOrigin, ProviderType
from combined_ws_contracts.models import utc_now
from combined_ws_contracts.rag import RetrievalRequest
from combined_ws_db.errors import ReferentialIntegrityError
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_memory.consent import ConsentGuard, ConsentRequiredError
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from combined_ws_rag.rag_engine import HierarchicalHybridRAGEngine
from combined_ws_rag.rag_engine.relevance import evidence_match, evidence_terms
from combined_ws_rag.rag_engine.scope_resolver import HierarchicalScopeResolver

MAX_PASSAGES = 6


def _current(row: dict[str, Any]) -> bool:
    def as_utc(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    now = utc_now()
    start, end = row.get("valid_from"), row.get("valid_to")
    return (start is None or as_utc(start) <= now) and (end is None or as_utc(end) > now)


class StrictMemoryService:
    def __init__(self, db: AsyncDatabase[dict[str, Any]], retrieval: HierarchicalHybridRAGEngine) -> None:
        self._db = db
        self._retrieval = retrieval
        self._resolver = HierarchicalScopeResolver(db)
        self._consent = ConsentGuard(db)

    async def answer(
        self,
        scope: TenantScope,
        project: str,
        branch: str,
        body: StrictMemoryInput,
        *,
        pinned_evidence: list[tuple[str, str, int]] | None = None,
    ) -> StrictMemoryResult:
        scope.assert_project_allowed(project)
        scope.assert_branch_allowed(branch)
        try:
            async with asyncio.timeout(12):
                return await self._answer(scope, project, branch, body, pinned_evidence)
        except (TimeoutError, PyMongoError):
            return StrictMemoryResult(
                status="unavailable",
                workspace_id=scope.workspace_id,
                project_id=project,
                branch_id=branch,
                detail="Shared memory is temporarily unavailable. Try again shortly.",
            )

    async def _answer(
        self,
        scope: TenantScope,
        project: str,
        branch: str,
        body: StrictMemoryInput,
        pinned_evidence: list[tuple[str, str, int]] | None,
    ) -> StrictMemoryResult:
        result = StrictMemoryResult(
            status="insufficient_evidence",
            workspace_id=scope.workspace_id,
            project_id=project,
            branch_id=branch,
            detail="No current, authorized project evidence supports this request.",
        )
        identity = scope.scoped_filter({"project_id": project})
        if not await self._db["workspaces"].find_one(
            {"_id": scope.workspace_id, "is_archived": {"$ne": True}}
        ):
            raise ReferentialIntegrityError("Active workspace not found.")
        if not await self._db["projects"].find_one(
            {"_id": project, "workspace_id": scope.workspace_id, "status": "active"}
        ):
            raise ReferentialIntegrityError("Active project not found.")
        if not await self._db["branches"].find_one({**identity, "_id": branch, "status": "active"}):
            raise ReferentialIntegrityError("Active branch not found in this project.")

        terms = evidence_terms(body.query)
        if not terms and not body.handoff_memory_id and pinned_evidence is None:
            result.status, result.detail = "needs_clarification", "Name the topic or select a saved handoff."
            return result
        request = RetrievalRequest(
            project_id=project,
            branch_id=branch,
            query=body.query,
            top_k=24,
            max_tokens=4500,
            include_workspace_scope=False,
            evidence_only=True,
            agentic=True,
        )
        resolved = await self._resolver.resolve(scope, request)
        uncertainties: list[str] = []
        if pinned_evidence is None:
            package = await self._retrieval.retrieve_context(scope, request)
            result.retrieval_trace_id = package.retrieval_trace_id
            uncertainties = package.uncertainties
            candidates = [
                ("decision", item.decision_id, item.version) for item in package.approved_decisions
            ] + [
                ("memory", item.memory_id, item.version)
                for item in [
                    *package.relevant_memories,
                    *package.related_branch_knowledge,
                    *package.requirements,
                    *package.constraints,
                ]
            ]
        else:
            candidates = pinned_evidence.copy()
        if body.handoff_memory_id and body.handoff_memory_version is not None:
            anchor = ("memory", body.handoff_memory_id, body.handoff_memory_version)
            candidates.insert(0, anchor)
        else:
            anchor = None

        active_branches = (
            await self._db["branches"]
            .find(
                {**identity, "_id": {"$in": list(resolved.prioritized_branch_ids)}, "status": "active"},
                {"_id": 1},
            )
            .to_list(length=len(resolved.prioritized_branch_ids))
        )
        branch_ids = {row["_id"] for row in active_branches}
        if branch not in branch_ids:
            raise ReferentialIntegrityError("Active branch not found in this project.")
        ranked: list[tuple[int, StrictMemoryPassage]] = []
        for candidate in dict.fromkeys(candidates):
            kind, item_id, version = candidate
            is_memory = kind == "memory"
            row = await self._db["memories" if is_memory else "project_decisions"].find_one(
                {
                    **identity,
                    "_id": item_id,
                    "version": version,
                    "branch_id": {"$in": [None, *sorted(branch_ids)]},
                    "approval_status" if is_memory else "status": "active",
                }
            )
            if not row or not _current(row) or row.get("scope") == "workspace":
                continue
            content = row["content" if is_memory else "statement"]
            if pinned_evidence is not None:
                score = 1
            else:
                score = evidence_match(terms, row["title"], content) if terms else int(candidate == anchor)
            if not score:
                continue
            sources = await self._memory_sources(scope, identity, row, branch_ids) if is_memory else []
            if (is_memory and not sources) or (not is_memory and not row.get("approved_by_user_id")):
                continue
            passage = StrictMemoryPassage(
                source_type="memory" if is_memory else "decision",
                source_id=item_id,
                version=version,
                branch_id=row.get("branch_id"),
                provider=row["source_provider"],
                quote=content[:1000],
                source_refs=sources,
            )
            ranked.append((score, passage))

        if not ranked:
            if any("timed out" in item.lower() for item in uncertainties):
                result.status, result.detail = (
                    "unavailable",
                    "A shared memory search timed out. Try again shortly.",
                )
            return result
        ranked.sort(key=lambda pair: -pair[0])
        chosen = [passage for _, passage in ranked[:MAX_PASSAGES]]
        for passage in chosen:
            conflict = await self._db["conflicts"].find_one(
                {
                    **identity,
                    "branch_id": {"$in": [None, *sorted(branch_ids)]},
                    "status": "open",
                    "$or": [
                        {
                            "existing_entity_type": "project_decision"
                            if passage.source_type == "decision"
                            else "memory",
                            "existing_entity_id": passage.source_id,
                        },
                        {"candidate_memory_id": passage.source_id},
                    ],
                }
            )
            if conflict:
                result.status, result.detail = (
                    "conflict",
                    "Relevant project evidence has an unresolved conflict.",
                )
                return result
        result.status, result.detail = "grounded", "Retrieved current shared-memory evidence."
        result.passages = chosen
        return result

    async def _memory_sources(
        self,
        scope: TenantScope,
        identity: dict[str, Any],
        memory: dict[str, Any],
        branches: set[str],
    ) -> list[str]:
        if memory.get("scope") in {"branch", "conversation"} and memory.get("branch_id") not in branches:
            return []
        memory_filter = {**identity, "memory_id": memory["_id"]}
        # Review may increment the version without changing the original approved text.
        source_versions = (
            await self._db["memory_versions"]
            .find(
                {**memory_filter, "content": memory["content"], "version": {"$lt": memory["version"]}},
                {"version": 1},
            )
            .sort("version", -1)
            .limit(20)
            .to_list(20)
        )
        versions = [memory["version"], *(row["version"] for row in source_versions)]
        sources = (
            await self._db["memory_sources"]
            .find(
                {
                    **memory_filter,
                    "memory_version": {"$in": versions},
                }
            )
            .sort("memory_version", -1)
            .limit(20)
            .to_list(20)
        )
        verified = []
        for source in sources:
            if await self._source_current(scope, identity, source, memory, branches):
                verified.append(source["_id"])
        return verified

    async def _source_current(
        self,
        scope: TenantScope,
        identity: dict[str, Any],
        source: dict[str, Any],
        memory: dict[str, Any],
        branches: set[str],
    ) -> bool:
        message_id = source.get("message_id")
        event_id = source.get("ingestion_event_id")
        provider = source.get("provider")
        if not message_id:
            return (
                source.get("origin") == IngestionOrigin.MANUAL_SUBMISSION.value
                and not event_id
                and not source.get("conversation_id")
                and bool(source.get("excerpt"))
                and memory["content"].startswith(source["excerpt"])
                and memory.get("category") not in {"working", "artifact"}
                and not await self._db["memory_relationships"].find_one(
                    {
                        **identity,
                        "source_memory_id": memory["_id"],
                        "relation_type": "derived_from",
                    }
                )
            )
        message = await self._db["messages"].find_one({**identity, "_id": message_id})
        if (
            not message
            or message.get("is_deleted")
            or message.get("branch_id") not in branches
            or message.get("provider") != provider
            or message.get("origin") != source.get("origin")
            or message.get("conversation_id") != source.get("conversation_id")
        ):
            return False
        if not await self._db["conversations"].find_one(
            {
                **identity,
                "_id": message["conversation_id"],
                "branch_id": message["branch_id"],
                "status": "active",
            }
        ):
            return False
        latest = (
            await self._db["messages"]
            .find(
                {
                    **identity,
                    "branch_id": message["branch_id"],
                    "conversation_id": message["conversation_id"],
                    "sequence_num": message["sequence_num"],
                },
                {"_id": 1},
            )
            .sort("revision", -1)
            .limit(1)
            .to_list(1)
        )
        if not latest or latest[0]["_id"] != message_id:
            return False
        capture_user = message.get("captured_by_user_id")
        if event_id:
            event = await self._db["ingestion_events"].find_one(
                {
                    **identity,
                    "_id": event_id,
                    "message_id": message_id,
                    "provider": provider,
                    "processing_status": {"$ne": "failed"},
                }
            )
            if not event or not capture_user or event.get("actor_user_id") != capture_user:
                return False
        try:
            origin = IngestionOrigin(source["origin"])
            if not capture_user or not isinstance(provider, str):
                return False
            await self._consent.assert_consent(
                replace(scope, actor_user_id=capture_user),
                provider=ProviderType(provider),
                origin=origin,
            )
        except (ConsentRequiredError, ValueError):
            return False
        return True
