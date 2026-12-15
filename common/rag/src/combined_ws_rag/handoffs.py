"""Durable, permission-scoped continuation of approved project work."""

from typing import Any

from combined_ws_contracts.agents import StrictMemoryInput, StrictMemoryResult
from combined_ws_contracts.handoffs import (
    HandoffChoice,
    HandoffResult,
    ResumeHandoffInput,
    ReviewHandoffInput,
    SaveHandoffInput,
)
from combined_ws_contracts.models import utc_now
from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError, TenantIsolationError
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from combined_ws_rag.agent_runs import scoped_request_id
from combined_ws_rag.rag_engine.relevance import evidence_match, evidence_terms
from combined_ws_rag.strict_memory import StrictMemoryService


class HandoffService:
    def __init__(self, db: AsyncDatabase[dict[str, Any]], memory: StrictMemoryService) -> None:
        self._db = db
        self._memory = memory

    async def _branch(self, scope: TenantScope, project: str, branch: str) -> dict[str, Any]:
        scope.assert_project_allowed(project)
        scope.assert_branch_allowed(branch)
        row = await self._db["branches"].find_one(
            scope.scoped_filter({"project_id": project, "_id": branch, "status": "active"})
        )
        if row is None:
            raise ReferentialIntegrityError("The branch is unavailable.")
        return row

    async def _conversation(
        self, scope: TenantScope, project: str, branch: str, conversation: str | None
    ) -> None:
        if conversation and not await self._db["conversations"].find_one(
            scope.scoped_filter(
                {
                    "project_id": project,
                    "branch_id": branch,
                    "_id": conversation,
                    "status": "active",
                }
            )
        ):
            raise ReferentialIntegrityError("The conversation is unavailable in this branch.")

    async def save(
        self, scope: TenantScope, project: str, source: str, body: SaveHandoffInput
    ) -> HandoffResult:
        scope.assert_write_role()
        await self._branch(scope, project, source)
        destination = body.destination_branch_id or source
        await self._branch(scope, project, destination)
        await self._conversation(scope, project, source, body.source_conversation_id)
        await self._conversation(scope, project, destination, body.destination_conversation_id)
        request_key = scoped_request_id("handoff", scope, project, source, body.request_id)
        identity = scope.scoped_filter(
            {
                "project_id": project,
                "source_branch_id": source,
                "_id": body.handoff_id or request_key,
            }
        )
        payload_fields = set(SaveHandoffInput.model_fields) - {
            "request_id",
            "destination_branch_id",
            "handoff_id",
            "expected_revision",
        }
        payload = body.model_dump(mode="json", include=payload_fields)
        existing = await self._db["handoffs"].find_one(identity)
        if existing and existing["last_request_key"] == request_key:
            if existing["payload"] != payload or existing["destination_branch_id"] != destination:
                raise ConcurrencyConflictError("This handoff request ID is already in use.")
            return await self._result(scope, project, existing)
        if body.handoff_id:
            if existing is None:
                raise ReferentialIntegrityError("The handoff is unavailable.")
            await self._branch(scope, project, existing["destination_branch_id"])
            if existing["revision"] != body.expected_revision or existing["state"] == "archived":
                raise ConcurrencyConflictError("This handoff changed. Reload it before editing.")
        if existing is None or body.handoff_id:
            evidence = await self._memory.answer(
                scope,
                project,
                source,
                StrictMemoryInput(query=f"{body.title} {body.objective} {body.next_action}"),
            )
            if evidence.status == "unavailable":
                return HandoffResult(status="unavailable", detail=evidence.detail)
            changes = {
                "destination_branch_id": destination,
                "last_request_key": request_key,
                "payload": payload,
                "state": "draft",
                "updated_at": utc_now(),
                "evidence": [
                    {
                        "kind": item.source_type,
                        "id": item.source_id,
                        "version": item.version,
                        "source_refs": item.source_refs,
                    }
                    for item in evidence.passages
                ],
            }
            if existing is None:
                row = {
                    **identity,
                    **changes,
                    "revision": 1,
                    "creator_user_id": scope.actor_user_id,
                    "schema_version": 1,
                    "created_at": utc_now(),
                    "history": [],
                }
                try:
                    await self._db["handoffs"].insert_one(row)
                    existing = row
                except DuplicateKeyError:
                    existing = await self._db["handoffs"].find_one(identity)
            else:
                await self._db["handoffs"].update_one(
                    {**identity, "revision": body.expected_revision},
                    {
                        "$set": changes,
                        "$inc": {"revision": 1},
                        "$push": {
                            "history": {
                                "$each": [
                                    {
                                        "revision": existing["revision"],
                                        "state": existing["state"],
                                        "evidence": existing["evidence"],
                                        "updated_at": existing["updated_at"],
                                        "actor_user_id": scope.actor_user_id,
                                    }
                                ],
                                "$slice": -25,
                            }
                        },
                    },
                )
                existing = await self._db["handoffs"].find_one(identity)
        if (
            existing is None
            or existing["last_request_key"] != request_key
            or existing["payload"] != payload
            or existing["destination_branch_id"] != destination
        ):
            raise ConcurrencyConflictError("This handoff request ID is already in use.")
        return await self._result(scope, project, existing)

    async def _verify(
        self, scope: TenantScope, project: str, row: dict[str, Any], *, latest: bool = False
    ) -> StrictMemoryResult:
        refs = [(item["kind"], item["id"], item["version"]) for item in row["evidence"]]
        if latest:
            refreshed = []
            for kind, item_id, version in refs:
                collection = "memories" if kind == "memory" else "project_decisions"
                current = await self._db[collection].find_one(
                    scope.scoped_filter({"project_id": project, "_id": item_id}), {"version": 1}
                )
                refreshed.append((kind, item_id, current["version"] if current else version))
            refs = refreshed
        return await self._memory.answer(
            scope,
            project,
            row["source_branch_id"],
            StrictMemoryInput(query=row["payload"]["objective"]),
            pinned_evidence=refs,
        )

    @staticmethod
    def _choice(row: dict[str, Any]) -> HandoffChoice:
        return HandoffChoice(
            handoff_id=row["_id"],
            title=row["payload"]["title"],
            revision=row["revision"],
            state=row["state"],
            source_branch_id=row["source_branch_id"],
            destination_branch_id=row["destination_branch_id"],
            source_conversation_id=row["payload"]["source_conversation_id"],
            destination_conversation_id=row["payload"]["destination_conversation_id"],
            source_provider=row["payload"]["source_provider"],
            target_provider=row["payload"]["target_provider"],
        )

    async def _result(self, scope: TenantScope, project: str, row: dict[str, Any]) -> HandoffResult:
        if row["state"] == "archived":
            return HandoffResult(status="archived", detail="This handoff was archived.")
        evidence = await self._verify(scope, project, row)
        if evidence.status in ("unavailable", "conflict"):
            return HandoffResult(status=evidence.status, detail=evidence.detail)
        if not row["evidence"]:
            return HandoffResult(
                status="insufficient_evidence",
                handoff=self._choice(row) if scope.actor_user_id == row["creator_user_id"] else None,
                detail="This handoff needs approved evidence. Approve the evidence and refresh the draft.",
            )
        pinned = {
            (item["kind"], item["id"], item["version"]): frozenset(item["source_refs"])
            for item in row["evidence"]
        }
        verified = {
            (item.source_type, item.source_id, item.version): frozenset(item.source_refs)
            for item in evidence.passages
        }
        if pinned != verified:
            current = await self._verify(scope, project, row, latest=True)
            if current.status in ("unavailable", "conflict"):
                return HandoffResult(status=current.status, detail=current.detail)
            return HandoffResult(
                status="needs_review",
                handoff=self._choice(row).model_copy(update={"title": "Handoff needs review"}),
                passages=current.passages,
                detail="Handoff evidence changed or is unavailable. Review the current evidence first.",
            )
        notes = row["payload"]
        return HandoffResult(
            status=row["state"],
            handoff=self._choice(row),
            objective=notes["objective"],
            last_completed=notes["last_completed"],
            next_action=notes["next_action"],
            blockers=notes["blockers"],
            open_questions=notes["open_questions"],
            passages=evidence.passages,
            detail="Current evidence verified. Work notes are proposals for continuation.",
        )

    async def review(
        self, scope: TenantScope, project: str, branch: str, body: ReviewHandoffInput
    ) -> HandoffResult:
        scope.assert_write_role()
        await self._branch(scope, project, branch)
        identity = scope.scoped_filter(
            {"project_id": project, "source_branch_id": branch, "_id": body.handoff_id}
        )
        row = await self._db["handoffs"].find_one(identity)
        if row is None:
            raise ReferentialIntegrityError("The handoff is unavailable.")
        await self._branch(scope, project, row["destination_branch_id"])
        if row["revision"] != body.revision:
            raise ConcurrencyConflictError("This handoff changed. Reload it before reviewing.")
        if body.action == "ready":
            if row["state"] != "draft":
                raise ConcurrencyConflictError("Only a draft handoff can be marked ready.")
            preview = await self._result(scope, project, row)
            if preview.status != "draft":
                return preview
        next_state = "ready" if body.action == "ready" else "archived"
        now = utc_now()
        updated = await self._db["handoffs"].update_one(
            {**identity, "revision": body.revision, "state": {"$ne": "archived"}},
            {
                "$set": {"state": next_state, "updated_at": now},
                "$inc": {"revision": 1},
                "$push": {
                    "history": {
                        "$each": [
                            {
                                "state": row["state"],
                                "revision": body.revision,
                                "at": now,
                                "actor_user_id": scope.actor_user_id,
                            }
                        ],
                        "$slice": -25,
                    }
                },
            },
        )
        if not updated.modified_count:
            raise ConcurrencyConflictError("This handoff changed. Reload it before reviewing.")
        return await self._result(scope, project, {**row, "state": next_state, "revision": body.revision + 1})

    async def resume(
        self, scope: TenantScope, project: str, branch: str, body: ResumeHandoffInput, *, drafts: bool = False
    ) -> HandoffResult:
        destination = await self._branch(scope, project, branch)
        await self._conversation(scope, project, branch, body.conversation_id)
        candidates = [branch]
        if body.handoff_id and destination.get("handoff_id") == body.handoff_id:
            candidates.extend(destination.get("ancestor_ids", []))
        selector = scope.scoped_filter({"project_id": project, "state": "ready"})
        selector["destination_branch_id"] = {"$in": candidates}
        if scope.allowed_branch_ids is not None:
            selector["source_branch_id"] = {"$in": list(scope.allowed_branch_ids)}
        if body.target_provider:
            selector["payload.target_provider"] = body.target_provider.value
        if body.handoff_id:
            selector["_id"] = body.handoff_id
        elif body.conversation_id:
            selector["payload.destination_conversation_id"] = {"$in": [None, body.conversation_id]}
        if drafts:
            scope.assert_write_role()
            selector.pop("destination_branch_id")
            selector.update({"source_branch_id": branch, "state": "draft"})
        rows = await self._db["handoffs"].find(selector).sort("updated_at", -1).limit(20).to_list(20)
        visible = []
        for row in rows:
            try:
                await self._branch(scope, project, row["destination_branch_id"])
                await self._branch(scope, project, row["source_branch_id"])
            except (TenantIsolationError, ReferentialIntegrityError):
                continue
            bound = row["payload"].get("destination_conversation_id")
            if (
                not drafts
                and bound
                and bound != body.conversation_id
                and row["destination_branch_id"] == branch
            ):
                continue
            visible.append(row)
        if not visible:
            return HandoffResult(
                status="insufficient_evidence", detail="No available handoff matches this branch."
            )
        if len(visible) == 1:
            return await self._result(scope, project, visible[0])
        mapped = [
            row
            for row in visible
            if body.conversation_id
            and row["payload"].get("destination_conversation_id") == body.conversation_id
        ]
        if len(mapped) == 1:
            return await self._result(scope, project, mapped[0])
        terms = evidence_terms(body.query)
        matches = [
            row
            for row in mapped or visible
            if terms
            and evidence_match(
                terms,
                row["payload"]["title"],
                row["payload"]["objective"],
            )
        ]
        if len(matches) == 1 and len(rows) < 20:
            return await self._result(scope, project, matches[0])
        choices = []
        for row in matches or mapped or visible:
            result = await self._result(scope, project, row)
            if result.status in ("ready", "draft") and result.handoff:
                choices.append(result.handoff)
            if len(choices) == 5:
                break
        return HandoffResult(
            status="needs_clarification", detail="Choose a handoff or name the task.", choices=choices
        )
