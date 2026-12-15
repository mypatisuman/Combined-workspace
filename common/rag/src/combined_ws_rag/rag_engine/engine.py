"""Main orchestrator for Combined WS Hierarchical Hybrid RAG."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import replace
from typing import Any, Literal

from combined_ws_contracts.models import RetrievalTraceDoc, new_id
from combined_ws_contracts.rag import ContextPackage, FollowUpAction, RetrievalRequest, RetrievedMemoryItem
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_provider_adapters import EmbeddingProvider
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure

from combined_ws_rag.rag_engine.assembler import ContextPackageAssembler
from combined_ws_rag.rag_engine.cache import RetrievalCache
from combined_ws_rag.rag_engine.reranker import (
    HierarchicalReranker,
    Reranker,
    expand_relationships,
)
from combined_ws_rag.rag_engine.retrievers import (
    MongoHybridRetriever,
    RetrievalCandidate,
    RetrievalChannel,
    build_rank_fusion_pipeline,
    reciprocal_rank_fusion,
)
from combined_ws_rag.rag_engine.revalidator import AuthoritativeRevalidator
from combined_ws_rag.rag_engine.scope_resolver import (
    HierarchicalScopeResolver,
    ResolvedRetrievalScope,
    extract_query_terms,
)


class HierarchicalHybridRAGEngine:
    """20-step MongoDB-backed hierarchical hybrid RAG engine with trace persistence."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        *,
        embedding_provider: EmbeddingProvider | None = None,
        retriever: MongoHybridRetriever | None = None,
        reranker: Reranker | None = None,
        use_native_rank_fusion: bool = False,
        cache: RetrievalCache | None = None,
    ) -> None:
        self._db = db
        self._embedder = embedding_provider
        self._scope_resolver = HierarchicalScopeResolver(db)
        self._retriever = retriever or MongoHybridRetriever(db)
        self._revalidator = AuthoritativeRevalidator(db)
        self._reranker: Reranker = reranker or HierarchicalReranker()
        self._assembler = ContextPackageAssembler()
        self._use_native_rank_fusion = use_native_rank_fusion
        self._cache = cache

    async def retrieve_context(
        self,
        scope: TenantScope,
        request: RetrievalRequest,
        *,
        session: Any | None = None,
    ) -> ContextPackage:
        start = time.perf_counter()
        trace_id = new_id("trace")
        uncertainties: list[str] = []

        # 1. Resolve authorized workspace, project, branch, dependency & conversation scopes
        resolved = await self._scope_resolver.resolve(scope, request, session=session)
        cache = self._cache if session is None else None

        # 2. Generate query vector safely (compatible embedding space only)
        query_vector: list[float] | None = None
        embedding_cache_hit = False
        embedding_space: list[Any] | None = None
        if self._embedder is not None:
            embedding_space = [
                self._embedder.provider_id,
                self._embedder.model_id,
                self._embedder.embedding_version,
                self._embedder.dimensions,
            ]
            embedding_key = (
                cache.key("embedding", [scope.workspace_id, request.query, embedding_space])
                if cache
                else None
            )
            try:
                if cache and embedding_key:
                    query_vector = await cache.get_embedding(embedding_key, self._embedder.dimensions)
                if query_vector is not None:
                    embedding_cache_hit = True
                else:
                    vecs = await self._embedder.embed_texts([request.query])
                    if vecs and len(vecs[0]) == self._embedder.dimensions:
                        query_vector = vecs[0]
                        if cache and embedding_key:
                            await cache.put_embedding(embedding_key, query_vector)
                    else:
                        uncertainties.append(
                            "Embedding dimension mismatch on query vector; "
                            "falling back to keyword + structured retrieval."
                        )
            except Exception:
                uncertainties.append("Embedding provider unavailable; semantic vector retrieval skipped.")

            # Check if project stores vectors from a different incompatible model/version
            if query_vector is not None and request.require_exact_embedding_space:
                other_model_doc = await self._db["memory_embeddings"].find_one(
                    {
                        **scope.scoped_filter({"project_id": resolved.project_id}),
                        "embedding_model_id": {"$ne": self._embedder.model_id},
                        "indexing_status": {"$ne": "revoked"},
                    },
                    session=session,
                )
                if other_model_doc is not None:
                    uncertainties.append(
                        f"Project contains embeddings from non-active model "
                        f"'{other_model_doc.get('embedding_model_id')}'; "
                        "excluded to prevent vector-space mixing."
                    )
        else:
            uncertainties.append("No embedding provider configured; using keyword and structured retrieval.")

        # 3. Candidate retrieval & fusion
        candidate_limit = max(request.top_k * 3, 20)
        fusion_mode: Literal["mongodb_rank_fusion", "application_rrf"] = "application_rrf"
        fused_candidates: list[RetrievalCandidate] = []
        candidate_cache_hit = False
        candidate_cache_refreshed = False
        candidate_key = None
        if (
            cache
            and not self._use_native_rank_fusion
            and not request.include_historical
            and request.as_of is None
            and (self._embedder is None or query_vector is not None)
        ):
            candidate_key = cache.key(
                "candidates",
                [
                    scope.workspace_id,
                    scope.actor_user_id,
                    scope.role.value,
                    sorted(scope.allowed_project_ids) if scope.allowed_project_ids is not None else None,
                    sorted(scope.allowed_branch_ids) if scope.allowed_branch_ids is not None else None,
                    resolved.prioritized_branch_ids,
                    candidate_limit,
                    embedding_space,
                    request.model_dump(mode="json"),
                ],
            )

        if (
            self._use_native_rank_fusion
            and query_vector is not None
            and self._embedder is not None
            and resolved.include_workspace_scope
            and not resolved.prioritized_branch_ids
            and scope.allowed_branch_ids is None
        ):
            try:
                pipeline = build_rank_fusion_pipeline(
                    workspace_id=scope.workspace_id,
                    project_id=resolved.project_id,
                    query_text=request.query,
                    query_vector=query_vector,
                    embedding_model_id=self._embedder.model_id,
                    embedding_version=self._embedder.embedding_version,
                    limit=candidate_limit,
                )
                cursor = await self._db["memories"].aggregate(pipeline, session=session)
                rows = await cursor.to_list(length=candidate_limit)
                fused_candidates = [
                    RetrievalCandidate(
                        memory_id=r.get("memory_id") or r["_id"],
                        score=float(r.get("score", 0.0)),
                        channels={"vector", "keyword"},
                    )
                    for r in rows
                ]
                fusion_mode = "mongodb_rank_fusion"
            except (OperationFailure, NotImplementedError, AttributeError):
                fusion_mode = "application_rrf"

        if fusion_mode == "application_rrf":
            cached = await cache.get_candidates(candidate_key) if cache and candidate_key else None
            if cached:
                fused_candidates = cached
                candidate_cache_hit = True
            else:
                fused_candidates = await self._application_candidates(
                    scope,
                    resolved,
                    request,
                    query_vector,
                    candidate_limit,
                    session,
                )

        # Fetch structured project/branch decisions, conflicts, and freshness
        structured_context = await self._retriever.fetch_structured_context(
            scope, resolved, request, session=session
        )

        # 4. Mandatory authoritative MongoDB post-index revalidation (tenant, ACL, status, temporal)
        validated, dropped_count = await self._revalidator.revalidate(
            scope, resolved, request, fused_candidates, session=session
        )
        if dropped_count and any(item.expected_version is not None for item in fused_candidates):
            candidate_cache_refreshed = candidate_cache_hit
            fused_candidates = await self._application_candidates(
                scope,
                resolved,
                request,
                query_vector,
                candidate_limit,
                session,
                primary_only=True,
            )
            validated, fresh_dropped = await self._revalidator.revalidate(
                scope,
                resolved,
                request,
                fused_candidates,
                session=session,
            )
            dropped_count += fresh_dropped
        if cache and candidate_key and ((validated and not candidate_cache_hit) or candidate_cache_refreshed):
            await cache.put_candidates(candidate_key, validated)
        follow_up_actions: list[FollowUpAction] = []
        if request.agentic and not validated:
            split_query = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", request.query)
            normalized = " ".join(re.findall(r"[^\W_]+", split_query.lower()))
            terms = extract_query_terms(normalized)
            if terms and terms != resolved.query_terms:
                follow_up_actions.append("normalize_query")
                try:
                    async with asyncio.timeout(2):
                        follow_up = await self._retriever.keyword_search(
                            scope,
                            replace(resolved, query_terms=terms),
                            request.model_copy(update={"query": normalized[:10000]}),
                            limit=candidate_limit,
                            session=session,
                        )
                        validated, follow_up_dropped = await self._revalidator.revalidate(
                            scope, resolved, request, follow_up, session=session
                        )
                        dropped_count += follow_up_dropped
                        fused_candidates.extend(follow_up)
                except TimeoutError:
                    uncertainties.append("The scoped keyword follow-up timed out.")

        if (
            request.agentic
            and validated
            and resolved.dependency_branch_ids
            and not any(item.doc.get("branch_id") in resolved.dependency_branch_ids for item in validated)
        ):
            follow_up_actions.append("search_dependencies")
            dependencies_only = replace(
                resolved,
                active_branch_id=None,
                ancestor_branch_ids=(),
                descendant_branch_ids=(),
                other_branch_ids=(),
            )
            try:
                async with asyncio.timeout(2):
                    dependency_candidates = await self._retriever.keyword_search(
                        scope, dependencies_only, request, limit=request.top_k, session=session
                    )
                    seen_ids = {item.doc["_id"] for item in validated}
                    dependency_candidates = [
                        item for item in dependency_candidates if item.memory_id not in seen_ids
                    ]
                    dependency_hits, dependency_dropped = await self._revalidator.revalidate(
                        scope, dependencies_only, request, dependency_candidates, session=session
                    )
                    validated.extend(
                        item
                        for item in dependency_hits
                        if item.doc.get("branch_id") in resolved.dependency_branch_ids
                    )
                    fused_candidates.extend(dependency_candidates)
                    dropped_count += dependency_dropped
            except TimeoutError:
                uncertainties.append("The dependency keyword follow-up timed out.")

        # 5. Rerank & expand authorized 1-hop relationships
        reranked = self._reranker.rerank(resolved, validated)
        relationships = await expand_relationships(self._db, scope, resolved, reranked, session=session)

        # 6. Assemble token-budgeted ContextPackage
        package = self._assembler.assemble(
            resolved=resolved,
            request=request,
            validated_memories=reranked,
            structured_context=structured_context,
            relationships=relationships,
            trace_id=trace_id,
            fusion_mode=fusion_mode,
            uncertainties=uncertainties,
        )
        package.follow_up_actions = follow_up_actions

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        returned_ids = list(package.memory_versions.keys())

        trace_doc = RetrievalTraceDoc(
            _id=trace_id,
            workspace_id=scope.workspace_id,
            project_id=resolved.project_id,
            branch_id=resolved.active_branch_id,
            actor_user_id=scope.actor_user_id,
            query_text=request.query,
            candidate_count=len(fused_candidates),
            returned_memory_ids=returned_ids,
            revalidation_dropped_count=dropped_count,
            token_count=package.context_token_count,
            latency_ms=latency_ms,
            follow_up_actions=follow_up_actions,
            embedding_cache_hit=embedding_cache_hit,
            candidate_cache_hit=candidate_cache_hit,
            candidate_cache_refreshed=candidate_cache_refreshed,
        )
        await self._db["retrieval_traces"].insert_one(trace_doc.model_dump(by_alias=True), session=session)

        return package

    async def _application_candidates(
        self,
        scope: TenantScope,
        resolved: ResolvedRetrievalScope,
        request: RetrievalRequest,
        query_vector: list[float] | None,
        limit: int,
        session: Any,
        *,
        primary_only: bool = False,
    ) -> list[RetrievalCandidate]:
        ranked_lists: dict[RetrievalChannel, list[RetrievalCandidate]] = {}
        if query_vector is not None and self._embedder is not None:
            ranked_lists["vector"] = await self._retriever.vector_search(
                scope,
                resolved,
                query_vector=query_vector,
                embedding_model_id=self._embedder.model_id,
                embedding_dimensions=self._embedder.dimensions,
                embedding_version=self._embedder.embedding_version,
                limit=limit,
                session=session,
            )
        ranked_lists["keyword"] = await self._retriever.keyword_search(
            scope,
            resolved,
            request,
            limit=limit,
            session=session,
            **({"allow_replica": False} if primary_only else {}),
        )
        return reciprocal_rank_fusion(ranked_lists)

    async def search_memories(
        self,
        scope: TenantScope,
        request: RetrievalRequest,
        *,
        session: Any | None = None,
    ) -> list[RetrievedMemoryItem]:
        """Return ranked, revalidated memory hits without full context assembly."""
        pkg = await self.retrieve_context(scope, request, session=session)
        combined = [
            *pkg.relevant_memories,
            *pkg.requirements,
            *pkg.constraints,
            *pkg.related_branch_knowledge,
        ]
        combined.sort(key=lambda m: m.relevance_score, reverse=True)
        return combined[: request.top_k]
