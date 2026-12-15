"""Domain repositories enforcing referential integrity, idempotency, and lifecycle safety."""

from __future__ import annotations

from typing import Any

from combined_ws_contracts.enums import MemoryStatus
from combined_ws_contracts.models import (
    AuditLogDoc,
    BranchDoc,
    ConflictDoc,
    ConversationDoc,
    DeletionRequestDoc,
    IngestionEventDoc,
    MemoryDoc,
    MemoryRelationshipDoc,
    MemorySourceDoc,
    MemoryVersionDoc,
    MessageDoc,
    ProjectDecisionDoc,
    ProjectDoc,
    ProviderConversationMappingDoc,
    ProviderProjectMappingDoc,
    new_id,
    utc_now,
)

from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError
from combined_ws_db.repositories.base import BaseTenantRepository
from combined_ws_db.tenant_guard import TenantScope


class HierarchyRepository(BaseTenantRepository):
    """Projects, hierarchical branches, and provider mappings with cycle & tenant checks."""

    async def create_project(
        self, scope: TenantScope, project: ProjectDoc, *, session: Any | None = None
    ) -> ProjectDoc:
        return await self._insert("projects", scope, project, session=session)

    async def get_project(
        self, scope: TenantScope, project_id: str, *, session: Any | None = None
    ) -> ProjectDoc | None:
        scope.assert_project_allowed(project_id)
        doc = await self._db["projects"].find_one(
            {"_id": project_id, "workspace_id": scope.workspace_id, "status": {"$ne": "deleted"}},
            session=session,
        )
        return ProjectDoc.model_validate(doc) if doc else None

    async def create_branch(
        self, scope: TenantScope, branch: BranchDoc, *, session: Any | None = None
    ) -> BranchDoc:
        scope.assert_write_role()
        parent = await self.get_project(scope, branch.project_id, session=session)
        if parent is None:
            raise ReferentialIntegrityError(
                f"Project '{branch.project_id}' does not exist in workspace '{scope.workspace_id}'."
            )

        ancestors: list[str] = []
        depth = 0
        if branch.parent_branch_id is not None:
            scope.assert_branch_allowed(branch.parent_branch_id)
            if branch.parent_branch_id == branch.id:
                raise ReferentialIntegrityError("Branch cannot be its own parent.")
            parent_branch_raw = await self._find_one_scoped(
                "branches",
                scope,
                branch.parent_branch_id,
                extra_filter={"project_id": branch.project_id},
                exclude_deleted=True,
                session=session,
            )
            if parent_branch_raw is None:
                raise ReferentialIntegrityError(
                    f"Parent branch '{branch.parent_branch_id}' not found in project '{branch.project_id}'."
                )
            ancestors = [*parent_branch_raw.get("ancestor_ids", []), branch.parent_branch_id]
            depth = len(ancestors)
            if depth > 16:
                raise ReferentialIntegrityError("The branch tree cannot exceed depth 16.")

        for dep_id in branch.depends_on_branch_ids:
            scope.assert_branch_allowed(dep_id)
            if dep_id == branch.id:
                raise ReferentialIntegrityError("Branch cannot depend on itself.")
            dep_raw = await self._find_one_scoped(
                "branches",
                scope,
                dep_id,
                extra_filter={"project_id": branch.project_id},
                exclude_deleted=True,
                session=session,
            )
            if dep_raw is None:
                raise ReferentialIntegrityError(
                    f"Dependency branch '{dep_id}' not found in project '{branch.project_id}'."
                )

        normalized = branch.model_copy(update={"ancestor_ids": ancestors, "depth": depth})
        return await self._insert("branches", scope, normalized, session=session)

    async def update_branch_dependencies(
        self,
        scope: TenantScope,
        branch_id: str,
        depends_on_branch_ids: list[str],
        expected_version: int,
        *,
        session: Any | None = None,
    ) -> BranchDoc:
        target_raw = await self._find_one_scoped("branches", scope, branch_id, session=session)
        if target_raw is None:
            raise ReferentialIntegrityError(f"Branch '{branch_id}' not found in workspace.")
        project_id = target_raw["project_id"]

        for dep_id in depends_on_branch_ids:
            if dep_id == branch_id:
                raise ReferentialIntegrityError("Self-dependency cycle rejected.")
            dep_raw = await self._find_one_scoped(
                "branches",
                scope,
                dep_id,
                extra_filter={"project_id": project_id},
                exclude_deleted=True,
                session=session,
            )
            if dep_raw is None:
                raise ReferentialIntegrityError(
                    f"Cross-project or missing dependency branch '{dep_id}' rejected."
                )
            # Detect 2-step or deeper cycle via BFS within project
            visited: set[str] = {dep_id}
            queue = list(dep_raw.get("depends_on_branch_ids", []))
            while queue:
                curr = queue.pop(0)
                if curr == branch_id:
                    raise ReferentialIntegrityError(
                        f"Dependency cycle detected involving branch '{branch_id}' and '{dep_id}'."
                    )
                if curr in visited:
                    continue
                visited.add(curr)
                curr_raw = await self._find_one_scoped(
                    "branches", scope, curr, extra_filter={"project_id": project_id}, session=session
                )
                if curr_raw:
                    queue.extend(curr_raw.get("depends_on_branch_ids", []))

        updated = await self._update_with_version(
            "branches",
            scope,
            branch_id,
            expected_version,
            {"depends_on_branch_ids": depends_on_branch_ids},
            session=session,
        )
        return BranchDoc.model_validate(updated)

    async def map_provider_project(
        self, scope: TenantScope, mapping: ProviderProjectMappingDoc, *, session: Any | None = None
    ) -> ProviderProjectMappingDoc:
        if await self.get_project(scope, mapping.project_id, session=session) is None:
            raise ReferentialIntegrityError(f"Project '{mapping.project_id}' not found in workspace.")
        return await self._insert("provider_project_mappings", scope, mapping, session=session)

    async def map_provider_conversation(
        self, scope: TenantScope, mapping: ProviderConversationMappingDoc, *, session: Any | None = None
    ) -> ProviderConversationMappingDoc:
        conv = await self._find_one_scoped(
            "conversations",
            scope,
            mapping.conversation_id,
            extra_filter={"project_id": mapping.project_id, "branch_id": mapping.branch_id},
            session=session,
        )
        if conv is None:
            raise ReferentialIntegrityError(
                f"Conversation '{mapping.conversation_id}' not found under branch '{mapping.branch_id}'."
            )
        return await self._insert("provider_conversation_mappings", scope, mapping, session=session)


class ConversationRepository(BaseTenantRepository):
    """Idempotent ingestion events, conversations, and bounded message documents."""

    async def create_conversation(
        self, scope: TenantScope, conv: ConversationDoc, *, session: Any | None = None
    ) -> ConversationDoc:
        branch = await self._find_one_scoped(
            "branches",
            scope,
            conv.branch_id,
            extra_filter={"project_id": conv.project_id},
            exclude_deleted=True,
            session=session,
        )
        if branch is None:
            raise ReferentialIntegrityError(
                f"Branch '{conv.branch_id}' not found in project '{conv.project_id}'."
            )
        return await self._insert("conversations", scope, conv, session=session)

    async def record_ingestion_idempotent(
        self, scope: TenantScope, event: IngestionEventDoc, *, session: Any | None = None
    ) -> tuple[IngestionEventDoc, bool]:
        """Insert ingestion event or return existing record when idempotency_key matches."""
        scope.assert_write_role()
        existing = await self._db["ingestion_events"].find_one(
            scope.scoped_filter(
                {
                    "provider": event.provider.value,
                    "idempotency_key": event.idempotency_key,
                }
            ),
            session=session,
        )
        if existing is not None:
            return IngestionEventDoc.model_validate(existing), False

        await self._insert("ingestion_events", scope, event, session=session)
        return event, True

    async def append_message(
        self, scope: TenantScope, message: MessageDoc, *, session: Any | None = None
    ) -> MessageDoc:
        conv = await self._find_one_scoped(
            "conversations",
            scope,
            message.conversation_id,
            extra_filter={"project_id": message.project_id, "branch_id": message.branch_id},
            session=session,
        )
        if conv is None:
            raise ReferentialIntegrityError(
                f"Conversation '{message.conversation_id}' not found in workspace '{scope.workspace_id}'."
            )
        saved = await self._insert("messages", scope, message, session=session)
        inc_doc = {"message_count": 1} if message.revision == 1 else {}
        update_doc: dict[str, Any] = {
            "$set": {"last_message_at": message.created_at, "updated_at": utc_now()},
            "$addToSet": {"providers_seen": message.provider.value},
        }
        if inc_doc:
            update_doc["$inc"] = inc_doc
        await self._db["conversations"].update_one(
            scope.scoped_filter({"_id": message.conversation_id}),
            update_doc,
            session=session,
        )
        return saved


class MemoryRepository(BaseTenantRepository):
    """Versioned memories, sources, relationships, decisions, and conflicts."""

    async def create_memory_with_version_and_source(
        self,
        scope: TenantScope,
        memory: MemoryDoc,
        source: MemorySourceDoc,
        *,
        change_reason: str = "Initial extraction",
        session: Any | None = None,
    ) -> MemoryDoc:
        scope.assert_project_allowed(memory.project_id)
        proj = await self._db["projects"].find_one(
            {"_id": memory.project_id, "workspace_id": scope.workspace_id, "status": {"$ne": "deleted"}},
            session=session,
        )
        if proj is None:
            raise ReferentialIntegrityError(f"Project '{memory.project_id}' not found in workspace.")
        if source.memory_id != memory.id or source.project_id != memory.project_id:
            raise ReferentialIntegrityError("Memory source reference mismatch.")

        await self._insert("memories", scope, memory, session=session)
        version_doc = MemoryVersionDoc(
            workspace_id=scope.workspace_id,
            project_id=memory.project_id,
            memory_id=memory.id,
            version=memory.version,
            content=memory.content,
            approval_status=memory.approval_status,
            changed_by_user_id=scope.actor_user_id,
            change_reason=change_reason,
        )
        await self._insert("memory_versions", scope, version_doc, session=session)
        await self._insert("memory_sources", scope, source, session=session)
        return memory

    async def update_memory_content(
        self,
        scope: TenantScope,
        memory_id: str,
        expected_version: int,
        new_content: str,
        new_content_hash: str,
        new_status: MemoryStatus,
        *,
        change_reason: str,
        session: Any | None = None,
    ) -> MemoryDoc:
        updated_raw = await self._update_with_version(
            "memories",
            scope,
            memory_id,
            expected_version,
            {
                "content": new_content,
                "content_hash": new_content_hash,
                "approval_status": new_status.value,
            },
            session=session,
        )
        updated = MemoryDoc.model_validate(updated_raw)
        version_doc = MemoryVersionDoc(
            workspace_id=scope.workspace_id,
            project_id=updated.project_id,
            memory_id=updated.id,
            version=updated.version,
            content=updated.content,
            approval_status=updated.approval_status,
            changed_by_user_id=scope.actor_user_id,
            change_reason=change_reason,
        )
        await self._insert("memory_versions", scope, version_doc, session=session)
        return updated

    async def create_relationship(
        self, scope: TenantScope, rel: MemoryRelationshipDoc, *, session: Any | None = None
    ) -> MemoryRelationshipDoc:
        src = await self._find_one_scoped(
            "memories",
            scope,
            rel.source_memory_id,
            extra_filter={"project_id": rel.project_id},
            session=session,
        )
        tgt = await self._find_one_scoped(
            "memories",
            scope,
            rel.target_memory_id,
            extra_filter={"project_id": rel.project_id},
            session=session,
        )
        if src is None or tgt is None:
            raise ReferentialIntegrityError(
                "Both source and target memories must exist in the same authorized workspace/project."
            )
        return await self._insert("memory_relationships", scope, rel, session=session)

    async def propose_decision_update(
        self,
        scope: TenantScope,
        decision: ProjectDecisionDoc,
        *,
        session: Any | None = None,
    ) -> tuple[ProjectDecisionDoc, ConflictDoc | None]:
        """Never silently overwrite an active decision; create conflict if active key exists."""
        scope.assert_write_role()
        scope.assert_project_allowed(decision.project_id)
        if decision.branch_id is not None:
            scope.assert_branch_allowed(decision.branch_id)
        query = scope.scoped_filter(
            {
                "project_id": decision.project_id,
                "decision_key": decision.decision_key,
                "status": MemoryStatus.ACTIVE.value,
            }
        )
        if scope.allowed_branch_ids is not None:
            query["branch_id"] = {"$in": [None, *sorted(scope.allowed_branch_ids)]}
        active_existing = await self._db["project_decisions"].find_one(
            query,
            session=session,
        )
        if active_existing is None:
            saved = await self._insert("project_decisions", scope, decision, session=session)
            return saved, None

        conflicted_proposal = decision.model_copy(
            update={
                "status": MemoryStatus.CONFLICTED,
                "supersedes_decision_id": active_existing["_id"],
                "version": active_existing["version"] + 1,
            }
        )
        saved_prop = await self._insert("project_decisions", scope, conflicted_proposal, session=session)
        conflict = ConflictDoc(
            workspace_id=scope.workspace_id,
            project_id=decision.project_id,
            branch_id=decision.branch_id,
            existing_entity_type="project_decision",
            existing_entity_id=active_existing["_id"],
            candidate_memory_id=saved_prop.id,
            reason=(
                f"Proposed update conflicts with active decision '{decision.decision_key}' "
                f"(v{active_existing['version']})."
            ),
            severity="high",
            status="open",
        )
        await self._insert("conflicts", scope, conflict, session=session)
        return saved_prop, conflict


class GovernanceRepository(BaseTenantRepository):
    """Soft-revocation-first cascading deletion and audit logging."""

    async def execute_memory_deletion(
        self,
        scope: TenantScope,
        memory_id: str,
        idempotency_key: str,
        *,
        session: Any | None = None,
    ) -> DeletionRequestDoc:
        scope.assert_write_role()
        existing_req = await self._db["deletion_requests"].find_one(
            scope.scoped_filter({"idempotency_key": idempotency_key}),
            session=session,
        )
        if existing_req is not None:
            return DeletionRequestDoc.model_validate(existing_req)

        mem_raw = await self._find_one_scoped("memories", scope, memory_id, session=session)
        if mem_raw is None:
            raise ReferentialIntegrityError(f"Memory '{memory_id}' not found in workspace.")

        # Step 1: Immediate authoritative soft-revocation so RAG revalidation excludes it at once
        rev_res = await self._db["memories"].update_one(
            scope.scoped_filter({"_id": memory_id, "version": mem_raw["version"]}),
            {
                "$set": {"approval_status": MemoryStatus.DELETED.value, "updated_at": utc_now()},
                "$inc": {"version": 1},
            },
            session=session,
        )
        if rev_res.matched_count == 0:
            raise ConcurrencyConflictError(f"Concurrent modification detected deleting memory '{memory_id}'.")

        await self._db["memory_embeddings"].update_many(
            scope.scoped_filter({"memory_id": memory_id}),
            {
                "$set": {
                    "approval_status": MemoryStatus.DELETED.value,
                    "indexing_status": "revoked",
                    "updated_at": utc_now(),
                }
            },
            session=session,
        )

        # Step 2: Durable purge of derived/child records
        del_emb = await self._db["memory_embeddings"].delete_many(
            scope.scoped_filter({"memory_id": memory_id}), session=session
        )
        del_src = await self._db["memory_sources"].delete_many(
            scope.scoped_filter({"memory_id": memory_id}), session=session
        )
        del_ver = await self._db["memory_versions"].delete_many(
            scope.scoped_filter({"memory_id": memory_id}), session=session
        )
        del_rel_src = await self._db["memory_relationships"].delete_many(
            scope.scoped_filter({"source_memory_id": memory_id}), session=session
        )
        del_rel_tgt = await self._db["memory_relationships"].delete_many(
            scope.scoped_filter({"target_memory_id": memory_id}), session=session
        )
        graph_source = scope.scoped_filter({"project_id": mem_raw["project_id"], "source_id": memory_id})
        del_graph = await self._db["knowledge_graph_projections"].delete_many(
            {**graph_source, "source_type": {"$in": ["memory", None]}}, session=session
        )
        del_reviews = await self._db["knowledge_graph_reviews"].delete_many(graph_source, session=session)
        del_mem = await self._db["memories"].delete_many(
            scope.scoped_filter({"_id": memory_id}), session=session
        )

        req = DeletionRequestDoc(
            _id=new_id("del"),
            workspace_id=scope.workspace_id,
            requested_by_user_id=scope.actor_user_id,
            target_type="memory",
            target_id=memory_id,
            idempotency_key=idempotency_key,
            status="completed",
            purged_counts={
                "memories": del_mem.deleted_count,
                "memory_versions": del_ver.deleted_count,
                "memory_sources": del_src.deleted_count,
                "memory_embeddings": del_emb.deleted_count,
                "memory_relationships": del_rel_src.deleted_count + del_rel_tgt.deleted_count,
                "knowledge_graph_projections": del_graph.deleted_count,
                "knowledge_graph_reviews": del_reviews.deleted_count,
            },
            completed_at=utc_now(),
        )
        await self._insert("deletion_requests", scope, req, session=session)

        audit = AuditLogDoc(
            workspace_id=scope.workspace_id,
            actor_user_id=scope.actor_user_id,
            action="memory.delete_cascade",
            resource_type="memory",
            resource_id=memory_id,
            outcome="allow",
            metadata={"purged_counts": req.purged_counts},
        )
        await self._db["audit_logs"].insert_one(audit.model_dump(by_alias=True), session=session)
        return req
