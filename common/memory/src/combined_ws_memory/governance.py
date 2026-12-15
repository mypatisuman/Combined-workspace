"""Explicit memory review, approval, rejection, supersession, and conflict resolution."""

from __future__ import annotations

from typing import Any, Literal

from combined_ws_contracts.enums import IngestionOrigin, MemoryStatus
from combined_ws_contracts.models import (
    AuditLogDoc,
    ConflictDoc,
    DeletionRequestDoc,
    MemoryDoc,
    MemoryRelationshipDoc,
    MemorySourceDoc,
    MemoryVersionDoc,
    utc_now,
)
from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError
from combined_ws_db.repositories import GovernanceRepository, MemoryRepository
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_memory.normalizer import compute_content_hash, normalize_content


class MemoryGovernanceService:
    """Enforces human/authorized review gates and protects approved decisions."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db
        self._mem_repo = MemoryRepository(db)
        self._gov_repo = GovernanceRepository(db)

    async def _transition_memory_status(
        self,
        scope: TenantScope,
        *,
        memory_id: str,
        expected_version: int,
        allowed_from: set[MemoryStatus],
        target_status: MemoryStatus,
        reason: str,
        action: str,
        session: Any | None = None,
    ) -> MemoryDoc:
        scope.assert_write_role()
        raw = await self._db["memories"].find_one(
            scope.scoped_filter({"_id": memory_id}),
            session=session,
        )
        if raw is None:
            raise ReferentialIntegrityError(f"Memory '{memory_id}' not found in workspace.")
        if raw["version"] != expected_version:
            raise ConcurrencyConflictError(
                f"Optimistic concurrency conflict on memory '{memory_id}': "
                f"expected version {expected_version}, found {raw['version']}."
            )
        current_status = MemoryStatus(raw["approval_status"])
        if current_status not in allowed_from:
            raise ReferentialIntegrityError(
                f"Cannot transition memory '{memory_id}' from '{current_status.value}' "
                f"to '{target_status.value}'."
            )

        updated = await self._mem_repo.update_memory_content(
            scope,
            memory_id,
            expected_version,
            raw["content"],
            raw["content_hash"],
            target_status,
            change_reason=reason,
            session=session,
        )

        emb_indexing_status = (
            "revoked" if target_status in {MemoryStatus.REJECTED, MemoryStatus.SUPERSEDED} else "indexed"
        )
        await self._db["memory_embeddings"].update_many(
            scope.scoped_filter({"memory_id": memory_id}),
            {
                "$set": {
                    "approval_status": target_status.value,
                    "indexing_status": emb_indexing_status,
                    "updated_at": utc_now(),
                }
            },
            session=session,
        )

        audit = AuditLogDoc(
            workspace_id=scope.workspace_id,
            actor_user_id=scope.actor_user_id,
            action=action,
            resource_type="memory",
            resource_id=memory_id,
            outcome="allow",
            metadata={"from": current_status.value, "to": target_status.value, "reason": reason},
        )
        await self._db["audit_logs"].insert_one(audit.model_dump(by_alias=True), session=session)
        return updated

    async def submit_for_review(
        self,
        scope: TenantScope,
        memory_id: str,
        expected_version: int,
        *,
        reason: str = "Submitted for review",
        session: Any | None = None,
    ) -> MemoryDoc:
        return await self._transition_memory_status(
            scope,
            memory_id=memory_id,
            expected_version=expected_version,
            allowed_from={MemoryStatus.PROPOSED},
            target_status=MemoryStatus.PENDING_REVIEW,
            reason=reason,
            action="memory.submit_review",
            session=session,
        )

    async def approve_memory(
        self,
        scope: TenantScope,
        memory_id: str,
        expected_version: int,
        *,
        reason: str = "Approved by reviewer",
        session: Any | None = None,
    ) -> MemoryDoc:
        return await self._transition_memory_status(
            scope,
            memory_id=memory_id,
            expected_version=expected_version,
            allowed_from={MemoryStatus.PROPOSED, MemoryStatus.PENDING_REVIEW},
            target_status=MemoryStatus.ACTIVE,
            reason=reason,
            action="memory.approve",
            session=session,
        )

    async def reject_memory(
        self,
        scope: TenantScope,
        memory_id: str,
        expected_version: int,
        *,
        reason: str = "Rejected by reviewer",
        session: Any | None = None,
    ) -> MemoryDoc:
        return await self._transition_memory_status(
            scope,
            memory_id=memory_id,
            expected_version=expected_version,
            allowed_from={MemoryStatus.PROPOSED, MemoryStatus.PENDING_REVIEW, MemoryStatus.CONFLICTED},
            target_status=MemoryStatus.REJECTED,
            reason=reason,
            action="memory.reject",
            session=session,
        )

    async def supersede_memory(
        self,
        scope: TenantScope,
        old_memory_id: str,
        expected_version: int,
        *,
        new_title: str,
        new_content: str,
        reason: str,
        session: Any | None = None,
    ) -> tuple[MemoryDoc, MemoryDoc]:
        scope.assert_write_role()
        old_raw = await self._db["memories"].find_one(
            scope.scoped_filter({"_id": old_memory_id}),
            session=session,
        )
        if old_raw is None:
            raise ReferentialIntegrityError(f"Memory '{old_memory_id}' not found in workspace.")
        if old_raw["version"] != expected_version:
            raise ConcurrencyConflictError(
                f"Optimistic concurrency conflict superseding memory '{old_memory_id}'."
            )

        norm_new = normalize_content(new_content)
        new_mem = MemoryDoc(
            workspace_id=scope.workspace_id,
            project_id=old_raw["project_id"],
            branch_id=old_raw.get("branch_id"),
            conversation_id=old_raw.get("conversation_id"),
            category=old_raw["category"],
            scope=old_raw["scope"],
            title=new_title,
            content=norm_new,
            content_hash=compute_content_hash(norm_new),
            source_provider=old_raw["source_provider"],
            version=1,
            approval_status=MemoryStatus.ACTIVE,
            tags=old_raw.get("tags", []),
        )
        new_src = MemorySourceDoc(
            workspace_id=scope.workspace_id,
            project_id=new_mem.project_id,
            memory_id=new_mem.id,
            memory_version=1,
            provider=new_mem.source_provider,
            origin=IngestionOrigin.MANUAL_SUBMISSION,
            excerpt=norm_new[:500],
        )
        await self._mem_repo.create_memory_with_version_and_source(
            scope, new_mem, new_src, change_reason=reason, session=session
        )

        # Mark old memory superseded and link to replacement
        res = await self._db["memories"].update_one(
            scope.scoped_filter({"_id": old_memory_id, "version": expected_version}),
            {
                "$set": {
                    "approval_status": MemoryStatus.SUPERSEDED.value,
                    "superseded_by_memory_id": new_mem.id,
                    "valid_to": utc_now(),
                    "updated_at": utc_now(),
                },
                "$inc": {"version": 1},
            },
            session=session,
        )
        if res.matched_count == 0:
            raise ConcurrencyConflictError(f"Concurrent edit while superseding '{old_memory_id}'.")

        old_ver = MemoryVersionDoc(
            workspace_id=scope.workspace_id,
            project_id=old_raw["project_id"],
            memory_id=old_memory_id,
            version=expected_version + 1,
            content=old_raw["content"],
            approval_status=MemoryStatus.SUPERSEDED,
            changed_by_user_id=scope.actor_user_id,
            change_reason=reason,
        )
        await self._db["memory_versions"].insert_one(old_ver.model_dump(by_alias=True), session=session)
        await self._db["memory_embeddings"].update_many(
            scope.scoped_filter({"memory_id": old_memory_id}),
            {
                "$set": {
                    "approval_status": MemoryStatus.SUPERSEDED.value,
                    "indexing_status": "revoked",
                    "updated_at": utc_now(),
                }
            },
            session=session,
        )
        rel = MemoryRelationshipDoc(
            workspace_id=scope.workspace_id,
            project_id=new_mem.project_id,
            source_memory_id=new_mem.id,
            target_memory_id=old_memory_id,
            relation_type="supersedes",
            created_by_user_id=scope.actor_user_id,
        )
        await self._db["memory_relationships"].insert_one(rel.model_dump(by_alias=True), session=session)

        old_updated = MemoryDoc.model_validate(
            await self._db["memories"].find_one(scope.scoped_filter({"_id": old_memory_id}), session=session)
        )
        return old_updated, new_mem

    async def resolve_conflict(
        self,
        scope: TenantScope,
        conflict_id: str,
        strategy: Literal["accept_new", "keep_existing", "merge", "scope_split"],
        *,
        resolution_notes: str = "",
        merged_content: str | None = None,
        session: Any | None = None,
    ) -> ConflictDoc:
        scope.assert_write_role()
        conf_raw = await self._db["conflicts"].find_one(
            scope.scoped_filter({"_id": conflict_id}),
            session=session,
        )
        if conf_raw is None:
            raise ReferentialIntegrityError(f"Conflict '{conflict_id}' not found in workspace.")
        if conf_raw["status"] != "open":
            raise ReferentialIntegrityError(f"Conflict '{conflict_id}' is already {conf_raw['status']}.")

        existing_id = conf_raw["existing_entity_id"]
        candidate_id = conf_raw["candidate_memory_id"]
        existing_type = conf_raw["existing_entity_type"]

        cand_raw = await self._db["memories"].find_one(
            scope.scoped_filter({"_id": candidate_id}),
            session=session,
        )

        if strategy == "accept_new":
            if existing_type == "project_decision":
                await self._db["project_decisions"].update_one(
                    scope.scoped_filter({"_id": existing_id}),
                    {
                        "$set": {"status": MemoryStatus.SUPERSEDED.value, "updated_at": utc_now()},
                        "$inc": {"version": 1},
                    },
                    session=session,
                )
                await self._db["project_decisions"].update_many(
                    scope.scoped_filter(
                        {"supersedes_decision_id": existing_id, "status": MemoryStatus.CONFLICTED.value}
                    ),
                    {
                        "$set": {
                            "status": MemoryStatus.ACTIVE.value,
                            "approved_by_user_id": scope.actor_user_id,
                            "updated_at": utc_now(),
                        }
                    },
                    session=session,
                )
            else:
                existing_mem = await self._db["memories"].find_one(
                    scope.scoped_filter({"_id": existing_id}), session=session
                )
                if existing_mem is not None:
                    await self._transition_memory_status(
                        scope,
                        memory_id=existing_id,
                        expected_version=existing_mem["version"],
                        allowed_from={MemoryStatus.ACTIVE, MemoryStatus.CONFLICTED},
                        target_status=MemoryStatus.SUPERSEDED,
                        reason=resolution_notes or f"Superseded via conflict {conflict_id}",
                        action="conflict.supersede_existing",
                        session=session,
                    )

            if cand_raw is not None:
                await self._transition_memory_status(
                    scope,
                    memory_id=candidate_id,
                    expected_version=cand_raw["version"],
                    allowed_from={
                        MemoryStatus.CONFLICTED,
                        MemoryStatus.PROPOSED,
                        MemoryStatus.PENDING_REVIEW,
                    },
                    target_status=MemoryStatus.ACTIVE,
                    reason=resolution_notes or f"Accepted via conflict {conflict_id}",
                    action="conflict.accept_new",
                    session=session,
                )

        elif strategy == "keep_existing":
            if existing_type == "project_decision":
                await self._db["project_decisions"].update_many(
                    scope.scoped_filter(
                        {"supersedes_decision_id": existing_id, "status": MemoryStatus.CONFLICTED.value}
                    ),
                    {"$set": {"status": MemoryStatus.REJECTED.value, "updated_at": utc_now()}},
                    session=session,
                )
            if cand_raw is not None:
                await self.reject_memory(
                    scope,
                    candidate_id,
                    cand_raw["version"],
                    reason=resolution_notes or f"Rejected via conflict {conflict_id}",
                    session=session,
                )

        elif strategy in {"merge", "scope_split"} and cand_raw is not None:
            content_to_use = normalize_content(merged_content) if merged_content else cand_raw["content"]
            await self._mem_repo.update_memory_content(
                scope,
                candidate_id,
                cand_raw["version"],
                content_to_use,
                compute_content_hash(content_to_use),
                MemoryStatus.ACTIVE,
                change_reason=resolution_notes or f"Resolved via {strategy}",
                session=session,
            )

        now = utc_now()
        await self._db["conflicts"].update_one(
            scope.scoped_filter({"_id": conflict_id}),
            {
                "$set": {
                    "status": "resolved",
                    "resolution_strategy": strategy,
                    "resolved_by_user_id": scope.actor_user_id,
                    "resolved_at": now,
                    "updated_at": now,
                }
            },
            session=session,
        )
        audit = AuditLogDoc(
            workspace_id=scope.workspace_id,
            actor_user_id=scope.actor_user_id,
            action="conflict.resolve",
            resource_type="conflict",
            resource_id=conflict_id,
            outcome="allow",
            metadata={"strategy": strategy, "notes": resolution_notes},
        )
        await self._db["audit_logs"].insert_one(audit.model_dump(by_alias=True), session=session)
        resolved = await self._db["conflicts"].find_one(
            scope.scoped_filter({"_id": conflict_id}), session=session
        )
        assert resolved is not None
        return ConflictDoc.model_validate(resolved)

    async def delete_memory(
        self,
        scope: TenantScope,
        memory_id: str,
        idempotency_key: str,
        *,
        session: Any | None = None,
    ) -> DeletionRequestDoc:
        return await self._gov_repo.execute_memory_deletion(
            scope, memory_id, idempotency_key, session=session
        )
