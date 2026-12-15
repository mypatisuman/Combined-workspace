"""Hierarchical reranking and relationship dependency expansion."""

from __future__ import annotations

from typing import Any, Protocol

from combined_ws_contracts.enums import MemoryCategory, MemoryScope, MemoryStatus
from combined_ws_contracts.rag import RetrievedRelationshipItem
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_rag.rag_engine.revalidator import ValidatedCandidate
from combined_ws_rag.rag_engine.scope_resolver import ResolvedRetrievalScope


class Reranker(Protocol):
    def rerank(
        self,
        resolved: ResolvedRetrievalScope,
        candidates: list[ValidatedCandidate],
    ) -> list[ValidatedCandidate]: ...


class HierarchicalReranker:
    """Applies branch-hierarchy proximity and memory-category relevance boosts."""

    def rerank(
        self,
        resolved: ResolvedRetrievalScope,
        candidates: list[ValidatedCandidate],
    ) -> list[ValidatedCandidate]:
        def _score(item: ValidatedCandidate) -> float:
            base = item.candidate.score
            doc = item.doc
            branch_id = doc.get("branch_id")
            mem_scope = doc.get("scope")
            category = doc.get("category")

            scope_boost = 0.0
            if resolved.active_branch_id and branch_id == resolved.active_branch_id:
                scope_boost = 0.35
            elif branch_id in resolved.ancestor_branch_ids:
                scope_boost = 0.25
            elif branch_id in resolved.descendant_branch_ids:
                scope_boost = 0.27
            elif branch_id in resolved.dependency_branch_ids:
                scope_boost = 0.22
            elif mem_scope == MemoryScope.PROJECT.value:
                scope_boost = 0.20
            elif branch_id in resolved.other_branch_ids:
                scope_boost = 0.08

            cat_boost = (
                0.08 if category in {MemoryCategory.DECISION.value, MemoryCategory.PROCEDURAL.value} else 0.0
            )
            multi_channel_boost = 0.05 * max(0, len(item.candidate.channels) - 1)
            return round(base + scope_boost + cat_boost + multi_channel_boost, 6)

        for item in candidates:
            item.candidate.score = _score(item)

        return sorted(candidates, key=lambda c: c.candidate.score, reverse=True)


async def expand_relationships(
    db: AsyncDatabase[dict[str, Any]],
    scope: TenantScope,
    resolved: ResolvedRetrievalScope,
    validated_items: list[ValidatedCandidate],
    *,
    limit: int = 20,
    session: Any | None = None,
) -> list[RetrievedRelationshipItem]:
    """Expand 1-hop authorized memory relationships for top validated memories."""
    if not validated_items:
        return []

    top_ids = [item.doc["_id"] for item in validated_items[:10]]
    rel_rows = (
        await db["memory_relationships"]
        .find(
            {
                **scope.scoped_filter({"project_id": resolved.project_id}),
                "$or": [
                    {"source_memory_id": {"$in": top_ids}},
                    {"target_memory_id": {"$in": top_ids}},
                ],
            },
            session=session,
        )
        .limit(limit)
        .to_list(length=limit)
    )
    if not rel_rows:
        return []

    # Revalidate target/source titles from authoritative active memories
    linked_ids = list(
        {
            *(r["source_memory_id"] for r in rel_rows),
            *(r["target_memory_id"] for r in rel_rows),
        }
    )
    linked_mems = (
        await db["memories"]
        .find(
            {
                **scope.scoped_filter({"project_id": resolved.project_id}),
                "_id": {"$in": linked_ids},
                "approval_status": MemoryStatus.ACTIVE.value,
                "branch_id": {"$in": [*resolved.prioritized_branch_ids, None]},
            },
            session=session,
        )
        .limit(len(linked_ids))
        .to_list(length=len(linked_ids))
    )
    active_titles = {m["_id"]: m["title"] for m in linked_mems}

    results: list[RetrievedRelationshipItem] = []
    for r in rel_rows:
        src_id = r["source_memory_id"]
        tgt_id = r["target_memory_id"]
        if src_id not in active_titles or tgt_id not in active_titles:
            continue
        results.append(
            RetrievedRelationshipItem(
                relationship_id=r["_id"],
                source_memory_id=src_id,
                target_memory_id=tgt_id,
                relation_type=r["relation_type"],
                target_title=active_titles.get(tgt_id),
            )
        )
    return results
