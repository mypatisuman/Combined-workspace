"""One-hop graph retrieval with per-worker grants for exact MongoDB memory nodes."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from typing import Any

from combined_ws_contracts.agents import (
    GraphEdgeResult,
    GraphKnowledgeGrant,
    GraphRoutingResult,
    GraphWorkerResult,
)
from combined_ws_contracts.models import RetrievalTraceDoc, new_id
from combined_ws_contracts.rag import ContextPackage, RetrievalRequest
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_rag.knowledge_aliases import KnowledgeAliases
from combined_ws_rag.knowledge_graph import KnowledgeGraph, KnowledgeProjection
from combined_ws_rag.rag_engine import (
    AuthoritativeRevalidator,
    ContextPackageAssembler,
    HierarchicalHybridRAGEngine,
    ResolvedRetrievalScope,
    RetrievalCandidate,
    extract_query_terms,
)
from combined_ws_rag.rag_engine.revalidator import ValidatedCandidate

_CONTINUATION = re.compile(r"\b(previous|earlier|same|continue|last time|we decided|the other one)\b", re.I)
_REFERENCE = re.compile(r"\b(it|this|that|those|these|them)\b", re.I)
_GENERIC = frozenset(
    {
        "add",
        "apply",
        "build",
        "change",
        "continue",
        "could",
        "do",
        "explain",
        "finish",
        "get",
        "implement",
        "last",
        "make",
        "move",
        "next",
        "one",
        "other",
        "please",
        "previous",
        "same",
        "should",
        "start",
        "tell",
        "time",
        "update",
        "use",
        "want",
        "work",
        "earlier",
        "need",
        "would",
        "approach",
        "thing",
        "things",
        "part",
        "piece",
        "way",
        "here",
    }
)
_EDGES = ["depends_on", "implements", "relates_to", "derived_from"]


def _terms(text: str) -> set[str]:
    return set(extract_query_terms(text)) - _GENERIC


def _matches(terms: set[str], title: str, body: str) -> bool:
    return bool(terms) and (bool(terms & _terms(title)) or len(terms & _terms(body)) >= min(2, len(terms)))


class GraphRouter:
    def __init__(self, db: AsyncDatabase[dict[str, Any]], retrieval: HierarchicalHybridRAGEngine) -> None:
        self._db = db
        self._retrieval = retrieval
        self._revalidate = AuthoritativeRevalidator(db)
        self._assemble = ContextPackageAssembler()
        self._knowledge = KnowledgeGraph(db)
        self._aliases = KnowledgeAliases(db)

    async def route(
        self,
        scope: TenantScope,
        request: RetrievalRequest,
        contexts: list[ContextPackage],
        handoff: str | None,
        budget: int,
        refined_query: str | None,
    ) -> tuple[GraphRoutingResult, list[ContextPackage]]:
        terms = _terms(request.query)
        continuation = bool(_CONTINUATION.search(request.query))
        ambiguous = continuation or not terms or bool(_REFERENCE.search(request.query) and len(terms) <= 1)
        matched_decision = False
        if handoff:
            result = GraphRoutingResult(relation="continuation", reason="verified_handoff")
            anchors = [handoff]
        elif ambiguous and not terms:
            return GraphRoutingResult(relation="needs_clarification", reason="ambiguous_reference"), []
        else:
            result = GraphRoutingResult(relation="no_matching_evidence", reason="no_verified_match")
            # Terms proposed by the planner can improve discovery without granting access.
            if refined_query:
                terms |= _terms(refined_query)
            anchors, matched_decision = self._find_anchors(contexts, terms)
            if not anchors and not matched_decision:
                discovery = await self._retrieval.retrieve_context(
                    scope,
                    RetrievalRequest(
                        project_id=request.project_id,
                        query=refined_query or request.query,
                        max_tokens=budget // 2,
                        top_k=6,
                        include_workspace_scope=False,
                    ),
                )
                result.discovery_trace_id = discovery.retrieval_trace_id
                anchors, matched_decision = self._find_anchors([discovery], terms)
                budget -= discovery.max_tokens_budget
                if matched_decision and not anchors:
                    result.relation = "continuation" if continuation else "related_new"
                    result.reason = "matching_evidence"
                    relevant = [
                        item
                        for item in discovery.approved_decisions
                        if _matches(terms, item.title, item.statement)
                    ]
                    return result, [
                        ContextPackage(
                            workspace_id=scope.workspace_id,
                            project_id=request.project_id,
                            approved_decisions=relevant,
                            context_token_count=discovery.context_token_count,
                            max_tokens_budget=discovery.max_tokens_budget,
                            retrieval_trace_id=discovery.retrieval_trace_id,
                            sync_freshness=discovery.sync_freshness,
                        )
                    ]
            if anchors or matched_decision:
                result.relation = "continuation" if continuation else "related_new"
                result.reason = "matching_evidence"
            elif ambiguous:
                result.relation = "needs_clarification"
                result.reason = "ambiguous_reference"

        if not anchors:
            return result, []
        identity = scope.scoped_filter({"project_id": request.project_id})
        anchor_groups = await self._node_grants(scope, identity, anchors)
        verified = await self._read_nodes(scope, request, anchor_groups)
        if not verified:
            if handoff:
                result.relation, result.reason = "needs_clarification", "unavailable_handoff"
            elif not matched_decision:
                result.relation, result.reason = "no_matching_evidence", "no_verified_match"
            return result, []
        verified_ids = [item.doc["_id"] for item in verified]
        seed_versions = {item.doc["_id"]: item.doc["version"] for item in verified}
        seeds = await self._knowledge.current(
            scope, request.project_id, {"source_id": {"$in": verified_ids}}, 2, memory_only=True
        )
        seeds = [seed for seed in seeds if seed_versions.get(seed.source_id) == seed.source_version]
        node_ids = sorted({node.id for seed in seeds for node in seed.nodes})
        aliases = await self._aliases.current(scope, request.project_id, node_ids) if node_ids else []
        canonical = {link.alias.node_id: link.canonical.node_id for link in aliases}
        node_ids = sorted(
            {
                *node_ids,
                *(node for link in aliases for node in (link.alias.node_id, link.canonical.node_id)),
            }
        )
        derived = (
            await self._knowledge.current(
                scope,
                request.project_id,
                {"nodes.id": {"$in": node_ids}, "source_id": {"$nin": verified_ids}},
                8,
                memory_only=True,
            )
            if node_ids
            else []
        )
        node_set = set(node_ids)
        node_paths = {projection.source_id: self._grant(projection, node_set) for projection in derived}
        edges = (
            await self._db["memory_relationships"]
            .find(
                {
                    **identity,
                    "relation_type": {"$in": _EDGES},
                    "$or": [
                        {"source_memory_id": {"$in": verified_ids}},
                        {"target_memory_id": {"$in": verified_ids}},
                    ],
                }
            )
            .sort("_id", 1)
            .limit(16)
            .to_list(length=16)
        )
        neighbors = list(
            dict.fromkeys(
                [
                    *node_paths,
                    *(
                        node
                        for edge in edges
                        for node in (edge["source_memory_id"], edge["target_memory_id"])
                        if node not in verified_ids
                    ),
                ]
            )
        )[:8]
        known_branches = set(anchor_groups)
        neighbor_groups = await self._node_grants(scope, identity, neighbors)
        for branch in list(neighbor_groups):
            if branch not in known_branches and len(known_branches) >= 3:
                del neighbor_groups[branch]
            else:
                known_branches.add(branch)
        neighbors_read = await self._read_nodes(scope, request, neighbor_groups, node_paths)
        graph_request = request.model_copy(update={"max_tokens": budget})
        trace_id = new_id("trace")
        package = self._assemble.assemble(
            resolved=self._scope(scope, request, request.branch_id),
            request=graph_request,
            validated_memories=[*verified, *neighbors_read],
            structured_context={"sync_freshness": contexts[0].sync_freshness},
            relationships=[],
            trace_id=trace_id,
            fusion_mode="application_rrf",
        )
        visible = package.memory_versions
        visible_seed_nodes = {
            node.id
            for seed in seeds
            if visible.get(seed.source_id) == seed.source_version
            for node in seed.nodes
        }
        visible_topics = {canonical.get(node, node) for node in visible_seed_nodes}
        used_paths = [
            grant.model_copy(
                update={
                    "node_ids": [
                        node for node in grant.node_ids if canonical.get(node, node) in visible_topics
                    ],
                }
            )
            for grant in node_paths.values()
            if visible.get(grant.source_memory_id) == grant.source_version
            and any(canonical.get(node, node) in visible_topics for node in grant.node_ids)
        ]
        shared_topics = {canonical.get(node, node) for grant in used_paths for node in grant.node_ids}
        shared_nodes = {node for node in visible_seed_nodes if canonical.get(node, node) in shared_topics}
        result.knowledge_grants = [
            *(
                self._grant(seed, shared_nodes)
                for seed in seeds
                if visible.get(seed.source_id) == seed.source_version
                and shared_nodes.intersection(node.id for node in seed.nodes)
            ),
            *used_paths,
        ]
        returned: dict[str | None, list[str]] = {}
        for item in [*verified, *neighbors_read]:
            if item.doc["_id"] in visible:
                returned.setdefault(item.doc.get("branch_id"), []).append(item.doc["_id"])
        result.workers = [
            GraphWorkerResult(branch_id=branch, memory_ids=ids) for branch, ids in returned.items()
        ]
        result.edges = [
            GraphEdgeResult(
                edge_id=edge["_id"],
                source_memory_id=edge["source_memory_id"],
                target_memory_id=edge["target_memory_id"],
                relation_type=edge["relation_type"],
            )
            for edge in edges
            if edge["source_memory_id"] in visible and edge["target_memory_id"] in visible
        ]
        result.graph_trace_id = trace_id
        package.searched_branch_ids = [branch for branch in returned if branch is not None]
        trace = RetrievalTraceDoc(
            _id=trace_id,
            workspace_id=scope.workspace_id,
            project_id=request.project_id,
            branch_id=request.branch_id,
            actor_user_id=scope.actor_user_id,
            query_text=request.query,
            candidate_count=len(anchors) + len(neighbors),
            returned_memory_ids=list(visible),
            token_count=package.context_token_count,
        )
        await self._db["retrieval_traces"].insert_one(trace.model_dump(by_alias=True))
        return result, [package]

    @staticmethod
    def _find_anchors(contexts: list[ContextPackage], terms: set[str]) -> tuple[list[str], bool]:
        anchors = dict.fromkeys(
            memory.memory_id
            for context in contexts
            for memory in (
                *context.relevant_memories,
                *context.requirements,
                *context.constraints,
                *context.related_branch_knowledge,
            )
            if _matches(terms, memory.title, memory.content)
        )
        decisions = any(
            _matches(terms, decision.title, decision.statement)
            for context in contexts
            for decision in context.approved_decisions
        )
        return list(anchors)[:2], decisions

    async def _node_grants(
        self,
        scope: TenantScope,
        identity: dict[str, Any],
        memory_ids: list[str],
    ) -> dict[str | None, list[str]]:
        if not memory_ids:
            return {}
        match: dict[str, Any] = {**identity, "_id": {"$in": memory_ids}, "approval_status": "active"}
        if scope.allowed_branch_ids is not None:
            match["branch_id"] = {"$in": [*scope.allowed_branch_ids, None]}
        rows = (
            await self._db["memories"]
            .find(
                match,
                {"_id": 1, "branch_id": 1},
            )
            .to_list(length=len(memory_ids))
        )
        branches = {row["branch_id"] for row in rows if row.get("branch_id")}
        entries = (
            await self._db["branches"]
            .find(
                {
                    **identity,
                    "_id": {"$in": list(branches)},
                    "status": "active",
                },
                {"_id": 1},
            )
            .to_list(length=len(branches))
            if branches
            else []
        )
        allowed = {row["_id"] for row in entries} | {None}
        node_branches = {row["_id"]: row.get("branch_id") for row in rows}
        grants: dict[str | None, list[str]] = {}
        for node in memory_ids:
            if node in node_branches and node_branches[node] in allowed:
                grants.setdefault(node_branches[node], []).append(node)
        return grants

    async def _read_nodes(
        self,
        scope: TenantScope,
        request: RetrievalRequest,
        grants: dict[str | None, list[str]],
        knowledge_grants: dict[str, GraphKnowledgeGrant] | None = None,
    ) -> list[ValidatedCandidate]:
        async def read(branch: str | None, nodes: list[str]) -> list[ValidatedCandidate]:
            narrowed = replace(scope, allowed_branch_ids=frozenset([branch]) if branch else frozenset())
            resolved = self._scope(narrowed, request, branch)
            # Exact IDs are issued by the router. Workers do not accept model-directed queries or tools.
            valid, _ = await self._revalidate.revalidate(
                narrowed,
                resolved,
                request,
                [RetrievalCandidate(memory_id=node, score=1.0, channels={"relationship"}) for node in nodes],
            )
            selected = []
            for item in valid:
                if item.doc.get("branch_id") != branch:
                    continue
                grant = knowledge_grants.get(item.doc["_id"]) if knowledge_grants else None
                if grant and (item.doc["version"] != grant.source_version or branch != grant.branch_id):
                    continue
                selected.append(item)
            return selected

        return [
            item
            for group in await asyncio.gather(*(read(branch, nodes) for branch, nodes in grants.items()))
            for item in group
        ]

    @staticmethod
    def _grant(projection: KnowledgeProjection, nodes: set[str]) -> GraphKnowledgeGrant:
        return GraphKnowledgeGrant(
            branch_id=projection.branch_id,
            source_memory_id=projection.source_id,
            source_version=projection.source_version,
            node_ids=sorted(node.id for node in projection.nodes if node.id in nodes),
        )

    @staticmethod
    def _scope(scope: TenantScope, request: RetrievalRequest, branch: str | None) -> ResolvedRetrievalScope:
        return ResolvedRetrievalScope(
            workspace_id=scope.workspace_id,
            project_id=request.project_id,
            project_name="",
            project_summary="",
            active_branch_id=branch,
            active_branch_name="",
            ancestor_branch_ids=(),
            dependency_branch_ids=(),
            other_branch_ids=(),
            active_conversation_id=None,
            query_terms=(),
            include_workspace_scope=False,
        )
