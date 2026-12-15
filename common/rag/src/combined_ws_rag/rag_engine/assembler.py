"""Token-budgeted, provenance-grounded ContextPackage assembler."""

from __future__ import annotations

import math
from typing import Any, Literal

from combined_ws_contracts.enums import MemoryCategory, MemoryScope, MemoryStatus, ProviderType
from combined_ws_contracts.rag import (
    ContextPackage,
    RetrievalRequest,
    RetrievedConflictItem,
    RetrievedDecisionItem,
    RetrievedMemoryItem,
    RetrievedMessageRef,
    RetrievedRelationshipItem,
    SyncFreshnessInfo,
)

from combined_ws_rag.rag_engine.relevance import evidence_match, evidence_terms
from combined_ws_rag.rag_engine.revalidator import ValidatedCandidate
from combined_ws_rag.rag_engine.scope_resolver import ResolvedRetrievalScope


def estimate_tokens(text: str) -> int:
    """Deterministic lightweight token estimator (~4 chars/token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def _to_retrieved_memory(item: ValidatedCandidate) -> RetrievedMemoryItem:
    doc = item.doc
    return RetrievedMemoryItem(
        memory_id=doc["_id"],
        title=doc["title"],
        content=doc["content"],
        category=MemoryCategory(doc["category"]),
        scope=MemoryScope(doc["scope"]),
        branch_id=doc.get("branch_id"),
        source_provider=ProviderType(doc["source_provider"]),
        version=int(doc["version"]),
        approval_status=MemoryStatus(doc["approval_status"]),
        relevance_score=round(item.candidate.score, 6),
        retrieval_channels=sorted(item.candidate.channels),  # type: ignore[arg-type]
        source_refs=item.source_refs,
    )


class ContextPackageAssembler:
    """Assembles a prioritized, token-budgeted ContextPackage with provenance."""

    def assemble(
        self,
        *,
        resolved: ResolvedRetrievalScope,
        request: RetrievalRequest,
        validated_memories: list[ValidatedCandidate],
        structured_context: dict[str, Any],
        relationships: list[RetrievedRelationshipItem],
        trace_id: str,
        fusion_mode: Literal["mongodb_rank_fusion", "application_rrf"],
        uncertainties: list[str] | None = None,
    ) -> ContextPackage:
        budget = request.max_tokens
        used_tokens = 60 if request.evidence_only else (
            estimate_tokens(resolved.project_summary) + estimate_tokens(resolved.active_branch_name) + 60
        )
        note_list = list(uncertainties or [])

        approved_decisions: list[RetrievedDecisionItem] = []
        decisions = structured_context.get("decisions", [])
        if request.evidence_only:
            terms = evidence_terms(request.query)
            scored = [(evidence_match(terms, item["title"], item["statement"]), item) for item in decisions]
            decisions = [item for score, item in sorted(scored, key=lambda pair: -pair[0]) if score]
        for dec in decisions:
            item = RetrievedDecisionItem(
                decision_id=dec["_id"],
                decision_key=dec["decision_key"],
                title=dec["title"],
                statement=dec["statement"],
                rationale=dec.get("rationale", ""),
                branch_id=dec.get("branch_id"),
                source_provider=ProviderType(dec["source_provider"]),
                version=int(dec["version"]),
                status=MemoryStatus(dec["status"]),
            )
            cost = estimate_tokens(item.title) + estimate_tokens(item.statement) + 12
            if used_tokens + cost <= budget:
                approved_decisions.append(item)
                used_tokens += cost

        conflicts: list[RetrievedConflictItem] = []
        for conf in (() if request.evidence_only else structured_context.get("conflicts", [])):
            c_item = RetrievedConflictItem(
                conflict_id=conf["_id"],
                existing_entity_type=conf["existing_entity_type"],
                existing_entity_id=conf["existing_entity_id"],
                candidate_memory_id=conf["candidate_memory_id"],
                reason=conf["reason"],
                severity=conf["severity"],
            )
            cost = estimate_tokens(c_item.reason) + 12
            if used_tokens + cost <= budget:
                conflicts.append(c_item)
                used_tokens += cost

        relevant_memories: list[RetrievedMemoryItem] = []
        requirements: list[RetrievedMemoryItem] = []
        constraints: list[RetrievedMemoryItem] = []
        related_branch_knowledge: list[RetrievedMemoryItem] = []
        memory_versions: dict[str, int] = {}
        providers_seen: set[ProviderType] = {d.source_provider for d in approved_decisions}

        if request.evidence_only:
            validated_memories = [
                item for item in validated_memories
                if evidence_match(terms, item.doc["title"], item.doc["content"])
            ]
        for cand in validated_memories[: request.top_k]:
            mem_item = _to_retrieved_memory(cand)
            cost = estimate_tokens(mem_item.title) + estimate_tokens(mem_item.content) + 16
            if used_tokens + cost > budget:
                continue

            used_tokens += cost
            memory_versions[mem_item.memory_id] = mem_item.version
            providers_seen.add(mem_item.source_provider)

            is_related_branch = (
                mem_item.branch_id is not None
                and resolved.active_branch_id is not None
                and mem_item.branch_id != resolved.active_branch_id
            )
            if is_related_branch:
                related_branch_knowledge.append(mem_item)
            elif "constraint" in cand.doc.get("tags", []):
                constraints.append(mem_item)
            elif "requirement" in cand.doc.get("tags", []):
                requirements.append(mem_item)
            else:
                relevant_memories.append(mem_item)

        conversation_refs: list[RetrievedMessageRef] = []
        for msg in structured_context.get("messages", []):
            excerpt = str(msg.get("content", ""))[:240]
            cost = estimate_tokens(excerpt) + 10
            if used_tokens + cost > budget:
                break
            used_tokens += cost
            prov = ProviderType(msg["provider"])
            providers_seen.add(prov)
            conversation_refs.append(
                RetrievedMessageRef(
                    message_id=msg["_id"],
                    conversation_id=msg["conversation_id"],
                    branch_id=msg["branch_id"],
                    provider=prov,
                    role=msg["role"],
                    excerpt=excerpt,
                    created_at=msg["created_at"],
                )
            )

        confirmed_negative_notes: list[str] = [
            f"Confirmed rejected/excluded record: {r['title']}"
            for r in structured_context.get("rejected_memories", [])[:5]
        ]
        missing_knowledge_notes: list[str] = []
        if not memory_versions and not approved_decisions:
            missing_knowledge_notes.append(
                "No active authorized memories or approved decisions matched this query "
                "in the selected scope."
            )

        sync_freshness: SyncFreshnessInfo = structured_context["sync_freshness"]

        return ContextPackage(
            workspace_id=resolved.workspace_id,
            project_id=resolved.project_id,
            active_branch_id=resolved.active_branch_id,
            searched_branch_ids=list(resolved.prioritized_branch_ids),
            project_summary="" if request.evidence_only else resolved.project_summary,
            branch_summary="" if request.evidence_only else resolved.active_branch_name,
            relevant_memories=relevant_memories,
            approved_decisions=approved_decisions,
            requirements=requirements,
            constraints=constraints,
            related_branch_knowledge=related_branch_knowledge,
            dependency_relationships=relationships,
            conversation_references=conversation_refs,
            source_provider_references=sorted(providers_seen, key=lambda p: p.value),
            conflicts=conflicts,
            uncertainties=note_list,
            missing_knowledge_notes=missing_knowledge_notes,
            confirmed_negative_notes=confirmed_negative_notes,
            memory_versions=memory_versions,
            context_token_count=min(used_tokens, budget),
            max_tokens_budget=budget,
            retrieval_trace_id=trace_id,
            sync_freshness=sync_freshness,
            fusion_mode=fusion_mode,
        )
