"""Structured memory extraction, deduplication, contradiction detection, and embedding."""

from __future__ import annotations

from typing import Any, Protocol

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryScope,
    MemoryStatus,
    ProviderType,
)
from combined_ws_contracts.ingestion import (
    ExtractedMemoryCandidate,
    ExtractionSummary,
    IngestionEventType,
)
from combined_ws_contracts.models import (
    ConflictDoc,
    MemoryDoc,
    MemoryEmbeddingDoc,
    MemoryRelationshipDoc,
    MemorySourceDoc,
    ProjectDecisionDoc,
    utc_now,
)
from combined_ws_db.repositories import MemoryRepository
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_provider_adapters import (
    ContradictionDetectorAdapter,
    EmbeddingProvider,
    MemoryExtractionAdapter,
)
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_memory.normalizer import (
    compute_content_hash,
    cosine_similarity,
    normalize_content,
    redact_sensitive_content,
)


class IndexUpdater(Protocol):
    """Hook notified when memory embeddings or documents are updated for search indexing."""

    async def notify_memory_indexed(self, workspace_id: str, memory_id: str) -> None: ...


class NoopIndexUpdater:
    async def notify_memory_indexed(self, workspace_id: str, memory_id: str) -> None:
        return None


def _determine_initial_status(
    *,
    candidate: ExtractedMemoryCandidate,
    event_type: IngestionEventType,
    origin: IngestionOrigin,
    user_confirmed: bool,
) -> MemoryStatus:
    """Enforce epistemic rule: assistant suggestions NEVER auto-become active facts."""
    if candidate.assistant_suggested or event_type == IngestionEventType.ASSISTANT_RESPONSE:
        return MemoryStatus.PROPOSED

    if (
        user_confirmed
        and origin == IngestionOrigin.MANUAL_SUBMISSION
        and event_type in {IngestionEventType.APPROVED_DECISION, IngestionEventType.MANUAL_MEMORY}
    ):
        return MemoryStatus.ACTIVE

    return MemoryStatus.PENDING_REVIEW


class MemoryConsolidationEngine:
    """Extracts, classifies, deduplicates, checks contradictions, embeds, and stores memories."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        *,
        extractor: MemoryExtractionAdapter,
        embedding_provider: EmbeddingProvider,
        contradiction_detector: ContradictionDetectorAdapter | None = None,
        index_updater: IndexUpdater | None = None,
        semantic_dup_threshold: float = 0.92,
        require_embeddings: bool = False,
    ) -> None:
        self._db = db
        self._repo = MemoryRepository(db)
        self._extractor = extractor
        self._embedder = embedding_provider
        self._contradiction_detector = contradiction_detector
        self._index_updater: IndexUpdater = index_updater or NoopIndexUpdater()
        self._semantic_dup_threshold = semantic_dup_threshold
        self._require_embeddings = require_embeddings

    async def process_ingestion_event(
        self,
        scope: TenantScope,
        ingestion_event_id: str,
        *,
        session: Any | None = None,
    ) -> ExtractionSummary:
        scope.assert_write_role()
        raw_evt = await self._db["ingestion_events"].find_one(
            scope.scoped_filter({"_id": ingestion_event_id}),
            session=session,
        )
        if raw_evt is None:
            raise ValueError(f"Ingestion event '{ingestion_event_id}' not found in workspace.")

        await self._db["ingestion_events"].update_one(
            scope.scoped_filter({"_id": ingestion_event_id}),
            {"$set": {"processing_status": "processing", "updated_at": utc_now()}},
            session=session,
        )

        project_id = raw_evt["project_id"]
        scope.assert_project_allowed(project_id)
        branch_id = raw_evt.get("branch_id")
        if branch_id is not None:
            scope.assert_branch_allowed(branch_id)
        conversation_id = raw_evt.get("conversation_id")
        message_id = raw_evt.get("message_id")
        provider = ProviderType(raw_evt["provider"])
        origin = IngestionOrigin(raw_evt["origin"])
        event_type = IngestionEventType(raw_evt.get("event_type", IngestionEventType.USER_PROMPT.value))
        user_confirmed = bool(raw_evt.get("user_confirmed", False))
        content = raw_evt.get("normalized_content", "")

        existing_memories = await (
            self._db["memories"]
            .find(
                scope.scoped_filter(
                    {
                        "project_id": project_id,
                        "branch_id": branch_id,
                        "approval_status": MemoryStatus.ACTIVE.value,
                    }
                ),
                session=session,
            )
            .limit(100)
            .to_list(length=100)
        )

        extracted = await self._extractor.extract(
            content=content,
            event_type=event_type,
            provider=provider.value,
            branch_id=branch_id,
            existing_memories=existing_memories,
        )

        summary = ExtractionSummary(ingestion_event_id=ingestion_event_id)

        # Precompute embeddings for all candidate texts in one batch
        candidate_texts = [
            redact_sensitive_content(normalize_content(c.content))[0] for c in extracted.memories
        ]
        vectors: list[list[float] | None]
        embedding_failed = False
        if candidate_texts:
            try:
                raw_vecs = await self._embedder.embed_texts(candidate_texts)
                if len(raw_vecs) != len(candidate_texts) or any(
                    len(vector) != self._embedder.dimensions for vector in raw_vecs
                ):
                    raise ValueError("Embedding batch does not match the extractor's candidates.")
                vectors = list(raw_vecs)
            except Exception:
                if self._require_embeddings:
                    raise
                vectors = [None for _ in candidate_texts]
                embedding_failed = True
        else:
            vectors = []

        existing_embeddings = await (
            self._db["memory_embeddings"]
            .find(
                scope.scoped_filter(
                    {
                        "project_id": project_id,
                        "branch_id": branch_id,
                        "approval_status": MemoryStatus.ACTIVE.value,
                        "embedding_model_id": self._embedder.model_id,
                        "embedding_version": self._embedder.embedding_version,
                        "embedding_dimensions": self._embedder.dimensions,
                    }
                ),
                session=session,
            )
            .limit(200)
            .to_list(length=200)
        )

        last_created_memory_id: str | None = None
        seen_hashes: set[str] = set()
        for idx, cand in enumerate(extracted.memories):
            norm_text = candidate_texts[idx]
            content_hash = compute_content_hash(norm_text)
            if not norm_text or content_hash in seen_hashes:
                continue
            seen_hashes.add(content_hash)
            vec = vectors[idx] if idx < len(vectors) else None

            # 1. Exact duplicate check
            dup_mem = await self._db["memories"].find_one(
                scope.scoped_filter(
                    {
                        "project_id": project_id,
                        "branch_id": branch_id,
                        "content_hash": content_hash,
                        "approval_status": MemoryStatus.ACTIVE.value,
                    }
                ),
                session=session,
            )

            # 2. Semantic duplicate check (only within compatible embedding space)
            if dup_mem is None and vec is not None:
                best_mem_id: str | None = None
                best_sim = 0.0
                for emb_doc in existing_embeddings:
                    sim = cosine_similarity(vec, emb_doc.get("vector", []))
                    if sim >= self._semantic_dup_threshold and sim > best_sim:
                        best_sim = sim
                        best_mem_id = emb_doc["memory_id"]
                if best_mem_id is not None:
                    dup_mem = await self._db["memories"].find_one(
                        scope.scoped_filter(
                            {
                                "_id": best_mem_id,
                                "project_id": project_id,
                                "branch_id": branch_id,
                                "approval_status": MemoryStatus.ACTIVE.value,
                            }
                        ),
                        session=session,
                    )

            if dup_mem is not None:
                dup_src = MemorySourceDoc(
                    workspace_id=scope.workspace_id,
                    project_id=project_id,
                    memory_id=dup_mem["_id"],
                    memory_version=dup_mem["version"],
                    provider=provider,
                    origin=origin,
                    conversation_id=conversation_id,
                    message_id=message_id,
                    ingestion_event_id=ingestion_event_id,
                    excerpt=norm_text[:500],
                )
                await self._db["memory_sources"].insert_one(
                    dup_src.model_dump(by_alias=True), session=session
                )
                summary.consolidated_memory_ids.append(dup_mem["_id"])
                last_created_memory_id = dup_mem["_id"]
                continue

            # 3. Assign scope & initial approval state
            # A model-selected scope cannot widen the audience of the underlying capture.
            assigned_scope = (
                MemoryScope.PROJECT
                if branch_id is None
                else (
                    MemoryScope.CONVERSATION
                    if cand.scope == MemoryScope.CONVERSATION and conversation_id
                    else MemoryScope.BRANCH
                )
            )
            assigned_branch = branch_id
            initial_status = _determine_initial_status(
                candidate=cand,
                event_type=event_type,
                origin=origin,
                user_confirmed=user_confirmed,
            )

            # 4. Contradiction check against active memories/decisions
            contradiction_target: dict[str, Any] | None = None
            contradiction_reason = ""
            contradiction_severity: str = "medium"

            if cand.is_decision and cand.decision_key:
                active_dec = await self._db["project_decisions"].find_one(
                    scope.scoped_filter(
                        {
                            "project_id": project_id,
                            "branch_id": branch_id,
                            "decision_key": cand.decision_key,
                            "status": MemoryStatus.ACTIVE.value,
                        }
                    ),
                    session=session,
                )
                if active_dec is not None and compute_content_hash(active_dec["statement"]) != content_hash:
                    contradiction_target = active_dec
                    contradiction_reason = (
                        f"Contradicts active project decision '{cand.decision_key}' "
                        f"(v{active_dec['version']})."
                    )
                    contradiction_severity = "high"

            if contradiction_target is None and self._contradiction_detector is not None:
                for active_mem in existing_memories[:15]:
                    assessment = await self._contradiction_detector.check_contradiction(
                        existing_title=active_mem["title"],
                        existing_content=active_mem["content"],
                        candidate_title=cand.title,
                        candidate_content=norm_text,
                    )
                    if assessment.is_contradiction:
                        contradiction_target = active_mem
                        contradiction_reason = assessment.reason or "Semantic contradiction detected."
                        contradiction_severity = assessment.severity
                        break

            final_status = MemoryStatus.CONFLICTED if contradiction_target is not None else initial_status

            mem = MemoryDoc(
                workspace_id=scope.workspace_id,
                project_id=project_id,
                branch_id=assigned_branch,
                conversation_id=conversation_id,
                category=cand.category,
                scope=assigned_scope,
                title=cand.title,
                content=norm_text,
                content_hash=content_hash,
                source_provider=provider,
                version=1,
                approval_status=final_status,
                confidence=cand.confidence,
                tags=cand.tags or raw_evt.get("tags", []),
                embedding_model_id=self._embedder.model_id,
                embedding_version=self._embedder.embedding_version,
            )
            src = MemorySourceDoc(
                workspace_id=scope.workspace_id,
                project_id=project_id,
                memory_id=mem.id,
                memory_version=1,
                provider=provider,
                origin=origin,
                conversation_id=conversation_id,
                message_id=message_id,
                ingestion_event_id=ingestion_event_id,
                excerpt=norm_text[:500],
            )
            await self._repo.create_memory_with_version_and_source(
                scope,
                mem,
                src,
                change_reason=f"Extracted from {event_type.value} ({provider.value})",
                session=session,
            )
            summary.created_memory_ids.append(mem.id)
            summary.final_statuses[mem.id] = final_status
            last_created_memory_id = mem.id

            # Persist decision record if decision candidate
            if cand.is_decision and cand.decision_key:
                dec_doc = ProjectDecisionDoc(
                    workspace_id=scope.workspace_id,
                    project_id=project_id,
                    branch_id=assigned_branch,
                    decision_key=cand.decision_key,
                    title=cand.title,
                    statement=norm_text,
                    rationale=cand.rationale,
                    source_provider=provider,
                    status=final_status,
                    approved_by_user_id=scope.actor_user_id if final_status == MemoryStatus.ACTIVE else None,
                )
                if contradiction_target is None:
                    await self._db["project_decisions"].insert_one(
                        dec_doc.model_dump(by_alias=True), session=session
                    )
                else:
                    await self._db["project_decisions"].insert_one(
                        dec_doc.model_copy(
                            update={
                                "status": MemoryStatus.CONFLICTED,
                                "supersedes_decision_id": contradiction_target["_id"],
                            }
                        ).model_dump(by_alias=True),
                        session=session,
                    )

            # Persist conflict record if contradiction detected
            if contradiction_target is not None:
                is_decision_target = "decision_key" in contradiction_target
                conflict_doc = ConflictDoc(
                    workspace_id=scope.workspace_id,
                    project_id=project_id,
                    branch_id=assigned_branch,
                    existing_entity_type="project_decision" if is_decision_target else "memory",
                    existing_entity_id=contradiction_target["_id"],
                    candidate_memory_id=mem.id,
                    reason=contradiction_reason,
                    severity=contradiction_severity,  # type: ignore[arg-type]
                    status="open",
                )
                await self._db["conflicts"].insert_one(
                    conflict_doc.model_dump(by_alias=True), session=session
                )
                summary.conflict_ids.append(conflict_doc.id)

                if not is_decision_target:
                    rel_contra = MemoryRelationshipDoc(
                        workspace_id=scope.workspace_id,
                        project_id=project_id,
                        source_memory_id=mem.id,
                        target_memory_id=contradiction_target["_id"],
                        relation_type="contradicts",
                        created_by_user_id=scope.actor_user_id,
                    )
                    await self._db["memory_relationships"].insert_one(
                        rel_contra.model_dump(by_alias=True), session=session
                    )
                    summary.created_relationship_ids.append(rel_contra.id)

            # Persist embedding & notify index updater
            if vec is not None and not embedding_failed:
                emb = MemoryEmbeddingDoc(
                    workspace_id=scope.workspace_id,
                    project_id=project_id,
                    branch_id=assigned_branch,
                    memory_id=mem.id,
                    memory_version=1,
                    approval_status=final_status,
                    embedding_provider=self._embedder.provider_id,
                    embedding_model_id=self._embedder.model_id,
                    embedding_dimensions=self._embedder.dimensions,
                    embedding_version=self._embedder.embedding_version,
                    source_content_hash=content_hash,
                    vector=vec,
                    indexed_at=utc_now(),
                    indexing_status="indexed",
                )
                await self._db["memory_embeddings"].insert_one(emb.model_dump(by_alias=True), session=session)
                await self._index_updater.notify_memory_indexed(scope.workspace_id, mem.id)
                summary.embedding_statuses[mem.id] = "indexed"
            else:
                summary.embedding_statuses[mem.id] = "failed"

        # 5. Relationship extraction (only between verified in-project memories)
        if last_created_memory_id is not None:
            for rel_cand in extracted.relationships:
                target_raw = await self._db["memories"].find_one(
                    scope.scoped_filter(
                        {
                            "_id": rel_cand.target_memory_id,
                            "project_id": project_id,
                            "branch_id": branch_id,
                            "approval_status": MemoryStatus.ACTIVE.value,
                        }
                    ),
                    session=session,
                )
                if target_raw is None or target_raw["_id"] == last_created_memory_id:
                    continue
                rel = MemoryRelationshipDoc(
                    workspace_id=scope.workspace_id,
                    project_id=project_id,
                    source_memory_id=last_created_memory_id,
                    target_memory_id=rel_cand.target_memory_id,
                    relation_type=rel_cand.relation_type,
                    created_by_user_id=scope.actor_user_id,
                )
                await self._db["memory_relationships"].insert_one(
                    rel.model_dump(by_alias=True), session=session
                )
                summary.created_relationship_ids.append(rel.id)

        await self._db["ingestion_events"].update_one(
            scope.scoped_filter({"_id": ingestion_event_id}),
            {"$set": {"processing_status": "completed", "updated_at": utc_now()}},
            session=session,
        )
        return summary
