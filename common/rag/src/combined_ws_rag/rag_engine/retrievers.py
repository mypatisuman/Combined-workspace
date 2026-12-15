"""MongoDB Vector Search, Full-Text Search, $rankFusion, and RRF fallback retrievers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from combined_ws_contracts.enums import MemoryStatus
from combined_ws_contracts.rag import RetrievalRequest, SyncFreshnessInfo
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_memory.normalizer import cosine_similarity
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import AutoReconnect, OperationFailure

from combined_ws_rag.rag_engine.relevance import evidence_terms
from combined_ws_rag.rag_engine.scope_resolver import ResolvedRetrievalScope, extract_query_terms

RetrievalChannel = Literal["vector", "keyword", "structured", "relationship"]


@dataclass
class RetrievalCandidate:
    memory_id: str
    score: float
    channels: set[RetrievalChannel] = field(default_factory=set)
    raw_doc: dict[str, Any] | None = None
    expected_version: int | None = None


def build_vector_search_stage(
    *,
    workspace_id: str,
    project_id: str,
    query_vector: list[float],
    embedding_model_id: str,
    embedding_version: str,
    limit: int,
    num_candidates: int | None = None,
    branch_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Build a tenant-filtered MongoDB `$vectorSearch` aggregation stage."""
    pre_filter: dict[str, Any] = {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "approval_status": MemoryStatus.ACTIVE.value,
        "embedding_model_id": embedding_model_id,
        "embedding_version": embedding_version,
        "indexing_status": "indexed",
    }
    if branch_ids is not None:
        pre_filter["branch_id"] = {"$in": list(branch_ids)}

    return {
        "$vectorSearch": {
            "index": "memories_vector_idx",
            "path": "vector",
            "queryVector": query_vector,
            "numCandidates": num_candidates or max(limit * 10, 50),
            "limit": limit,
            "filter": pre_filter,
        }
    }


def build_text_search_stage(
    *,
    workspace_id: str,
    project_id: str,
    query_text: str,
    limit: int,
    branch_ids: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """Build tenant-filtered MongoDB `$search` stages targeting `memories_text_idx`."""
    branch_filter = []
    if branch_ids is not None:
        options: list[dict[str, Any]] = [{"equals": {"path": "branch_id", "value": None}}]
        if branch_ids:
            options.append({"in": {"path": "branch_id", "value": list(branch_ids)}})
        branch_filter.append({"compound": {"should": options, "minimumShouldMatch": 1}})
    return [
        {
            "$search": {
                "index": "memories_text_idx",
                "compound": {
                    "filter": [
                        {"equals": {"path": "workspace_id", "value": workspace_id}},
                        {"equals": {"path": "project_id", "value": project_id}},
                        {"equals": {"path": "approval_status", "value": MemoryStatus.ACTIVE.value}},
                        *branch_filter,
                    ],
                    "must": [
                        {
                            "text": {
                                "query": query_text,
                                "path": ["title", "content", "tags"],
                            }
                        }
                    ],
                },
            }
        },
        {"$limit": limit},
    ]


def build_rank_fusion_pipeline(
    *,
    workspace_id: str,
    project_id: str,
    query_text: str,
    query_vector: list[float],
    embedding_model_id: str,
    embedding_version: str,
    limit: int,
    vector_weight: float = 0.6,
    text_weight: float = 0.4,
) -> list[dict[str, Any]]:
    """Build a MongoDB `$rankFusion` hybrid pipeline combining vector and text sub-pipelines."""
    return [
        {
            "$rankFusion": {
                "input": {
                    "pipelines": {
                        "vectorPipeline": [
                            build_vector_search_stage(
                                workspace_id=workspace_id,
                                project_id=project_id,
                                query_vector=query_vector,
                                embedding_model_id=embedding_model_id,
                                embedding_version=embedding_version,
                                limit=limit,
                            )
                        ],
                        "textPipeline": build_text_search_stage(
                            workspace_id=workspace_id,
                            project_id=project_id,
                            query_text=query_text,
                            limit=limit,
                        ),
                    }
                },
                "combination": {
                    "weights": {
                        "vectorPipeline": vector_weight,
                        "textPipeline": text_weight,
                    }
                },
            }
        },
        {"$limit": limit},
    ]


def reciprocal_rank_fusion(
    ranked_lists: dict[RetrievalChannel, list[RetrievalCandidate]],
    *,
    weights: dict[RetrievalChannel, float] | None = None,
    k: int = 60,
) -> list[RetrievalCandidate]:
    """Deterministic application-level Reciprocal Rank Fusion fallback."""
    effective_weights: dict[RetrievalChannel, float] = weights or {
        "vector": 0.6,
        "keyword": 0.4,
        "structured": 0.3,
        "relationship": 0.25,
    }
    fused: dict[str, RetrievalCandidate] = {}
    for channel, candidates in ranked_lists.items():
        w = effective_weights.get(channel, 1.0)
        for rank_idx, cand in enumerate(candidates, start=1):
            rrf_delta = w / (k + rank_idx)
            existing = fused.get(cand.memory_id)
            if existing is None:
                fused[cand.memory_id] = RetrievalCandidate(
                    memory_id=cand.memory_id,
                    score=rrf_delta,
                    channels=set(cand.channels) | {channel},
                    raw_doc=cand.raw_doc,
                    expected_version=cand.expected_version,
                )
            else:
                existing.score += rrf_delta
                existing.channels.update(cand.channels)
                existing.channels.add(channel)
                if existing.raw_doc is None and cand.raw_doc is not None:
                    existing.raw_doc = cand.raw_doc
                if cand.expected_version is not None:
                    existing.expected_version = cand.expected_version

    return sorted(fused.values(), key=lambda c: c.score, reverse=True)


class MongoHybridRetriever:
    """Executes tenant-filtered vector, keyword, and structured retrieval against MongoDB."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        *,
        supports_atlas_search: bool = False,
        keyword_db: AsyncDatabase[dict[str, Any]] | None = None,
    ) -> None:
        self._db = db
        self._supports_atlas_search = supports_atlas_search
        self._keyword_db = keyword_db

    async def vector_search(
        self,
        scope: TenantScope,
        resolved: ResolvedRetrievalScope,
        *,
        query_vector: list[float],
        embedding_model_id: str,
        embedding_dimensions: int,
        embedding_version: str,
        limit: int,
        session: Any | None = None,
    ) -> list[RetrievalCandidate]:
        """Search compatible vectors only; never mix different embedding models/dimensions."""
        if self._supports_atlas_search and resolved.prioritized_branch_ids:
            try:
                pipeline = [
                    build_vector_search_stage(
                        workspace_id=scope.workspace_id,
                        project_id=resolved.project_id,
                        query_vector=query_vector,
                        embedding_model_id=embedding_model_id,
                        embedding_version=embedding_version,
                        limit=limit,
                        branch_ids=resolved.prioritized_branch_ids,
                    ),
                    {"$project": {"memory_id": 1, "score": {"$meta": "vectorSearchScore"}}},
                ]
                cursor = await self._db["memory_embeddings"].aggregate(pipeline, session=session)
                rows = await cursor.to_list(length=limit)
                indexed_hits = [
                    RetrievalCandidate(
                        memory_id=row["memory_id"],
                        score=float(row.get("score", 0.0)),
                        channels={"vector"},
                    )
                    for row in rows
                ]
            except (OperationFailure, NotImplementedError, AttributeError):
                indexed_hits = []
        else:
            indexed_hits = []

        # Deterministic application-level cosine scan restricted to compatible vector space & branch scope
        emb_filter: dict[str, Any] = {
            **scope.scoped_filter(
                {
                    "project_id": resolved.project_id,
                    "embedding_model_id": embedding_model_id,
                    "embedding_dimensions": embedding_dimensions,
                    "embedding_version": embedding_version,
                }
            ),
            "indexing_status": {"$ne": "revoked"},
        }
        emb_filter["branch_id"] = None if indexed_hits else {"$in": [*resolved.prioritized_branch_ids, None]}
        docs = (
            await self._db["memory_embeddings"]
            .find(emb_filter, session=session)
            .limit(500)
            .to_list(length=500)
        )
        scored: list[RetrievalCandidate] = []
        for doc in docs:
            sim = cosine_similarity(query_vector, doc.get("vector", []))
            if sim > 0.0:
                scored.append(
                    RetrievalCandidate(
                        memory_id=doc["memory_id"],
                        score=sim,
                        channels={"vector"},
                    )
                )
        scored.sort(key=lambda c: c.score, reverse=True)
        if indexed_hits:
            # Scores from MongoDB and application cosine similarity use different scales.
            # Interleave ranked channels so project-wide vectors compete with branch vectors.
            combined: list[RetrievalCandidate] = []
            for index in range(max(len(indexed_hits), len(scored))):
                combined.extend(indexed_hits[index : index + 1])
                combined.extend(scored[index : index + 1])
            return combined[:limit]
        return scored[:limit]

    async def keyword_search(
        self,
        scope: TenantScope,
        resolved: ResolvedRetrievalScope,
        request: RetrievalRequest,
        *,
        limit: int,
        session: Any | None = None,
        allow_replica: bool = True,
    ) -> list[RetrievalCandidate]:
        if self._supports_atlas_search and not request.include_historical:
            try:
                pipeline = [
                    *build_text_search_stage(
                        workspace_id=scope.workspace_id,
                        project_id=resolved.project_id,
                        query_text=request.query,
                        limit=limit,
                        branch_ids=resolved.prioritized_branch_ids,
                    ),
                    {"$project": {"_id": 1, "score": {"$meta": "searchScore"}}},
                ]
                cursor = await self._db["memories"].aggregate(pipeline, session=session)
                rows = await cursor.to_list(length=limit)
                return [
                    RetrievalCandidate(
                        memory_id=row["_id"],
                        score=float(row.get("score", 0.0)),
                        channels={"keyword"},
                    )
                    for row in rows
                ]
            except (OperationFailure, NotImplementedError, AttributeError):
                pass

        # Fallback keyword matcher scoped strictly to authorized workspace/project
        allowed_statuses = [MemoryStatus.ACTIVE.value]
        if request.include_historical:
            allowed_statuses.append(MemoryStatus.SUPERSEDED.value)

        mem_filter: dict[str, Any] = {
            **scope.scoped_filter({"project_id": resolved.project_id}),
            "approval_status": {"$in": allowed_statuses},
        }
        mem_filter["branch_id"] = {"$in": [*resolved.prioritized_branch_ids, None]}
        replica = (
            self._keyword_db
            if allow_replica and session is None and not request.include_historical and request.as_of is None
            else None
        )
        if replica is not None:
            try:
                docs = await replica["memories"].find(mem_filter).limit(500).to_list(length=500)
            except (AutoReconnect, OperationFailure):
                replica = None
        if replica is None:
            docs = await self._db["memories"].find(mem_filter, session=session).limit(500).to_list(length=500)
        token_set = evidence_terms if request.evidence_only else lambda text: set(extract_query_terms(text))
        terms = token_set(request.query) if request.evidence_only else set(resolved.query_terms)
        scored: list[RetrievalCandidate] = []
        for doc in docs:
            haystack = " ".join(
                [
                    str(doc.get("title", "")),
                    str(doc.get("content", "")),
                    " ".join(doc.get("tags", [])),
                ]
            )
            doc_terms = token_set(haystack)
            overlap = len(terms & doc_terms) if terms else 0
            if overlap > 0:
                score = overlap / max(len(terms), 1)
                scored.append(
                    RetrievalCandidate(
                        memory_id=doc["_id"],
                        score=score,
                        channels={"keyword"},
                        raw_doc=doc,
                        expected_version=doc["version"] if replica is not None else None,
                    )
                )
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:limit]

    async def fetch_structured_context(
        self,
        scope: TenantScope,
        resolved: ResolvedRetrievalScope,
        request: RetrievalRequest,
        *,
        session: Any | None = None,
    ) -> dict[str, Any]:
        """Fetch structured decisions, open conflicts, conversation messages, and sync freshness."""
        decision_statuses = [MemoryStatus.ACTIVE.value]
        if request.include_historical:
            decision_statuses.append(MemoryStatus.SUPERSEDED.value)
        scoped_branch_filter = {"branch_id": {"$in": [*resolved.prioritized_branch_ids, None]}}

        decisions = (
            await self._db["project_decisions"]
            .find(
                {
                    **scope.scoped_filter({"project_id": resolved.project_id}),
                    "status": {"$in": decision_statuses},
                    **scoped_branch_filter,
                },
                session=session,
            )
            .limit(100)
            .to_list(length=100)
        )

        conflicts = (
            await self._db["conflicts"]
            .find(
                {
                    **scope.scoped_filter({"project_id": resolved.project_id, "status": "open"}),
                    **scoped_branch_filter,
                },
                session=session,
            )
            .limit(50)
            .to_list(length=50)
        )

        # Fetch negative/rejected memories to distinguish confirmed negatives from missing info
        rejected_memories = (
            await self._db["memories"]
            .find(
                {
                    **scope.scoped_filter(
                        {
                            "project_id": resolved.project_id,
                            "approval_status": MemoryStatus.REJECTED.value,
                        }
                    ),
                    **scoped_branch_filter,
                },
                session=session,
            )
            .limit(50)
            .to_list(length=50)
        )

        messages: list[dict[str, Any]] = []
        if request.evidence_only:
            pass
        elif resolved.active_conversation_id is not None:
            messages = (
                await self._db["messages"]
                .find(
                    {
                        **scope.scoped_filter(
                            {
                                "project_id": resolved.project_id,
                                "conversation_id": resolved.active_conversation_id,
                                "is_deleted": False,
                            }
                        ),
                        "branch_id": (
                            resolved.active_branch_id or {"$in": list(resolved.prioritized_branch_ids)}
                        ),
                    },
                    session=session,
                )
                .limit(20)
                .to_list(length=20)
            )
        elif resolved.active_branch_id is not None:
            messages = (
                await self._db["messages"]
                .find(
                    scope.scoped_filter(
                        {
                            "project_id": resolved.project_id,
                            "branch_id": resolved.active_branch_id,
                            "is_deleted": False,
                        }
                    ),
                    session=session,
                )
                .limit(10)
                .to_list(length=10)
            )

        # Sync freshness telemetry
        ing_docs = (
            await self._db["ingestion_events"]
            .find(scope.scoped_filter({"project_id": resolved.project_id}), session=session)
            .limit(200)
            .to_list(length=200)
        )
        latest_ing: datetime | None = None
        for doc in ing_docs:
            dt = doc.get("created_at")
            if isinstance(dt, datetime) and (latest_ing is None or dt > latest_ing):
                latest_ing = dt

        jobs = (
            await self._db["sync_jobs"]
            .find(scope.scoped_filter({"project_id": resolved.project_id}), session=session)
            .limit(200)
            .to_list(length=200)
        )
        pending_jobs = sum(1 for j in jobs if j.get("status") in {"queued", "running"})
        failed_jobs = sum(1 for j in jobs if j.get("status") in {"failed", "dead_letter"})
        if failed_jobs > 0:
            freshness: Literal["fresh", "syncing", "degraded", "empty"] = "degraded"
        elif pending_jobs > 0:
            freshness = "syncing"
        elif latest_ing is not None or decisions:
            freshness = "fresh"
        else:
            freshness = "empty"

        return {
            "decisions": decisions,
            "conflicts": conflicts,
            "rejected_memories": rejected_memories,
            "messages": messages,
            "sync_freshness": SyncFreshnessInfo(
                latest_ingestion_at=latest_ing,
                pending_sync_jobs=pending_jobs,
                failed_sync_jobs=failed_jobs,
                freshness_status=freshness,
            ),
        }
