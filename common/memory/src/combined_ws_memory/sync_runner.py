"""Mongo-backed extraction claims, transactional results, and retry scheduling."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from combined_ws_contracts.enums import IngestionOrigin, ProviderType, WorkspaceRole
from combined_ws_contracts.ingestion import ExtractionSummary
from combined_ws_contracts.models import SyncEventDoc, SyncJobDoc, new_id, utc_now
from combined_ws_db.errors import TenantIsolationError
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_db.transactions import mongo_transaction
from pymongo import AsyncMongoClient, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_memory.consent import ConsentGuard

_ATTEMPT_TIMEOUT_SECONDS = 35
_LEASE_SECONDS = 90


class ExtractionEngine(Protocol):
    async def process_ingestion_event(
        self,
        scope: TenantScope,
        ingestion_event_id: str,
        *,
        session: Any | None = None,
    ) -> ExtractionSummary: ...


class SourceUnavailable(TenantIsolationError):
    """The original capture is missing, superseded or inaccessible."""


def compute_retry_countdown(attempt: int, base_seconds: int = 15, max_seconds: int = 900) -> int:
    return min(base_seconds * (1 << max(0, min(attempt, 16) - 1)), max_seconds)


def due_extraction_jobs(now: datetime) -> dict[str, Any]:
    return {
        "job_type": "extraction",
        "$or": [
            {"status": {"$in": ["queued", "failed"]}, "next_attempt_at": {"$lte": now}},
            {"status": {"$in": ["queued", "failed"]}, "next_attempt_at": None},
            {"status": "running", "lease_until": {"$lte": now}},
            {"status": "running", "lease_until": None},
        ],
    }


class ExtractionJobProcessor:
    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        engine: ExtractionEngine,
        *,
        transactional_client: AsyncMongoClient[dict[str, Any]] | None = None,
    ) -> None:
        self._db = db
        self._engine = engine
        self._transactional_client = transactional_client
        self._consent = ConsentGuard(db)

    async def run_due(self, limit: int) -> int:
        jobs = await (
            self._db["sync_jobs"]
            .find(due_extraction_jobs(utc_now()))
            .sort([("updated_at", 1), ("_id", 1)])
            .limit(limit)
            .to_list(limit)
        )
        claimed = 0
        for job in jobs:
            acquired, _ = await self._run_claim(job)
            if acquired:
                claimed += 1
        return claimed

    async def run_job(
        self,
        scope: TenantScope,
        sync_job_id: str,
        ingestion_event_id: str,
        *,
        session: Any | None = None,
    ) -> tuple[SyncJobDoc, ExtractionSummary | None]:
        if session is not None:
            raise ValueError("Extraction manages its own transaction and lease.")
        scope.assert_write_role()
        filter_doc = scope.scoped_filter({"_id": sync_job_id, "job_type": "extraction"})
        job = await self._db["sync_jobs"].find_one(filter_doc)
        if job is None or self._event_id(job) != ingestion_event_id:
            raise SourceUnavailable("Extraction job and event are unavailable.")
        await self._event_scope(job, ingestion_event_id, requester=scope)
        _, summary = await self._run_claim(job)
        updated = await self._db["sync_jobs"].find_one(filter_doc)
        return SyncJobDoc.model_validate(updated), summary

    @staticmethod
    def _event_id(job: dict[str, Any]) -> str:
        key = str(job.get("idempotency_key", ""))
        event_id = key.removeprefix("extract:")
        if not key.startswith("extract:ing_") or job.get("ingestion_event_id") not in (None, event_id):
            raise SourceUnavailable("Extraction job is detached from its source event.")
        return event_id

    async def _run_claim(self, job: dict[str, Any]) -> tuple[bool, ExtractionSummary | None]:
        now = utc_now()
        due = {
            **due_extraction_jobs(now),
            "_id": job["_id"],
            "workspace_id": job["workspace_id"],
            "attempt_count": job["attempt_count"],
        }
        if job["attempt_count"] >= job["max_attempts"]:
            terminal = await self._db["sync_jobs"].find_one_and_update(
                due,
                {
                    "$set": {"status": "dead_letter", "last_error": "AttemptLimitReached", "updated_at": now},
                    "$unset": {"lease_id": "", "lease_until": "", "next_attempt_at": ""},
                },
                return_document=ReturnDocument.AFTER,
            )
            if terminal is not None:
                await self._log(terminal, "extraction.dead_letter", "failed", "AttemptLimitReached")
            return terminal is not None, None

        lease_id = new_id("lease")
        current = await self._db["sync_jobs"].find_one_and_update(
            due,
            {
                "$set": {
                    "status": "running",
                    "lease_id": lease_id,
                    "updated_at": now,
                    "lease_until": now + timedelta(seconds=_LEASE_SECONDS),
                },
                "$inc": {"attempt_count": 1},
                "$unset": {"next_attempt_at": ""},
            },
            return_document=ReturnDocument.AFTER,
        )
        if current is None:
            return False, None

        owned = {
            "workspace_id": current["workspace_id"],
            "_id": current["_id"],
            "lease_id": lease_id,
            "status": "running",
        }
        try:
            async with asyncio.timeout(_ATTEMPT_TIMEOUT_SECONDS):
                event_id = self._event_id(current)
                scope = await self._event_scope(current, event_id)
                async with mongo_transaction(self._transactional_client) as transaction:
                    # A write in the transaction fences expired or competing leases before processing.
                    result = await self._db["sync_jobs"].update_one(
                        {**owned, "lease_until": {"$gt": utc_now()}},
                        {"$inc": {"lease_fence": 1}},
                        session=transaction,
                    )
                    if not result.matched_count:
                        return True, None
                    summary = await self._engine.process_ingestion_event(scope, event_id, session=transaction)
                    if scope != await self._event_scope(current, event_id):
                        raise SourceUnavailable("Capture permissions changed during extraction.")
                    await self._db["sync_jobs"].update_one(
                        owned,
                        {
                            "$set": {"status": "completed", "last_error": None, "updated_at": utc_now()},
                            "$unset": {"lease_id": "", "lease_until": ""},
                        },
                        session=transaction,
                    )
                    await self._log(current, "extraction.completed", "ok", "Extraction finished", transaction)
                    return True, summary
        except Exception as exc:
            await self._fail(current, owned, exc)
        return True, None

    async def _event_scope(
        self,
        job: dict[str, Any],
        event_id: str,
        *,
        requester: TenantScope | None = None,
    ) -> TenantScope:
        workspace, project = job["workspace_id"], job.get("project_id")
        event_filter = {"_id": event_id, "workspace_id": workspace, "project_id": project}
        event = await self._db["ingestion_events"].find_one(event_filter)
        if event is None or not event.get("normalized_content") or not isinstance(project, str):
            raise SourceUnavailable("Capture is missing or incomplete.")
        branch = event.get("branch_id")
        if "branch_id" in job and job["branch_id"] != branch:
            raise SourceUnavailable("Capture branch changed.")
        actor = event.get("actor_user_id")
        if message_id := event.get("message_id"):
            message_filter = {
                "workspace_id": workspace,
                "project_id": project,
                "branch_id": branch,
                "conversation_id": event.get("conversation_id"),
            }
            message = await self._db["messages"].find_one({**message_filter, "_id": message_id})
            if (
                message is None
                or message.get("is_deleted")
                or message.get("content_hash") != event.get("payload_hash")
                or (actor is not None and message.get("captured_by_user_id") not in (None, actor))
            ):
                raise SourceUnavailable("Captured turn is missing or changed.")
            latest = await self._db["messages"].find_one(
                {**message_filter, "sequence_num": message["sequence_num"]},
                sort=[("revision", -1)],
            )
            if latest is None or latest["_id"] != message_id:
                raise SourceUnavailable("A newer revision replaced this captured turn.")
            if not await self._db["conversations"].find_one(
                {
                    "_id": event.get("conversation_id"),
                    "workspace_id": workspace,
                    "project_id": project,
                    "branch_id": branch,
                    "status": "active",
                },
            ):
                raise SourceUnavailable("Capture conversation is unavailable.")
            actor = actor or message.get("captured_by_user_id")

        if requester:
            requester.assert_project_allowed(project)
            if branch is not None:
                requester.assert_branch_allowed(branch)
            elif requester.allowed_branch_ids is not None:
                raise SourceUnavailable("Project-wide access is required for this capture.")
        if not isinstance(actor, str) or not await self._db["users"].find_one(
            {"_id": actor, "is_active": True}
        ):
            raise SourceUnavailable("The original capturing account is unavailable.")
        member = await self._db["workspace_members"].find_one(
            {"workspace_id": workspace, "user_id": actor, "status": "active"},
        )
        if not member or not await self._db["workspaces"].find_one(
            {"_id": workspace, "is_archived": {"$ne": True}}
        ):
            raise SourceUnavailable("The original capturing account no longer has workspace access.")
        projects, branches = member.get("allowed_project_ids"), member.get("allowed_branch_ids")
        scope = TenantScope(
            actor,
            workspace,
            WorkspaceRole(member["role"]),
            frozenset(projects) if projects is not None else None,
            frozenset(branches) if branches is not None else None,
        )
        scope.assert_write_role()
        scope.assert_project_allowed(project)
        if not await self._db["projects"].find_one(
            {"_id": project, "workspace_id": workspace, "status": "active"}
        ):
            raise SourceUnavailable("Capture project is unavailable.")
        if branch is not None:
            scope.assert_branch_allowed(branch)
            if not await self._db["branches"].find_one(
                {"_id": branch, "workspace_id": workspace, "project_id": project, "status": "active"},
            ):
                raise SourceUnavailable("Capture branch is unavailable.")
        elif scope.allowed_branch_ids is not None:
            raise SourceUnavailable("Project-wide access is required for this capture.")
        await self._consent.assert_consent(
            scope, provider=ProviderType(event["provider"]), origin=IngestionOrigin(event["origin"])
        )
        return scope

    async def _fail(self, job: dict[str, Any], owned: dict[str, Any], error: Exception) -> None:
        now = utc_now()
        exhausted = isinstance(error, TenantIsolationError) or job["attempt_count"] >= job["max_attempts"]
        # Provider errors can include request bodies. Durable status stores an error category only.
        reason = type(error).__name__
        status = "dead_letter" if exhausted else "failed"
        failed = await self._db["sync_jobs"].update_one(
            owned,
            {
                "$set": {
                    "status": status,
                    "last_error": reason,
                    "updated_at": now,
                    "next_attempt_at": None
                    if exhausted
                    else now
                    + timedelta(
                        seconds=compute_retry_countdown(job["attempt_count"]),
                    ),
                },
                "$unset": {"lease_id": "", "lease_until": ""},
            },
        )
        if failed.matched_count:
            await self._log(
                job,
                "extraction.dead_letter" if exhausted else "extraction.retry_scheduled",
                "failed" if exhausted else "retrying",
                reason,
            )

    async def _log(
        self,
        job: dict[str, Any],
        event: str,
        status: Literal["ok", "retrying", "failed"],
        detail: str,
        session: Any = None,
    ) -> None:
        await self._db["sync_events"].insert_one(
            SyncEventDoc(
                workspace_id=job["workspace_id"],
                sync_job_id=job["_id"],
                event_type=event,
                status=status,
                detail=detail,
            ).model_dump(by_alias=True),
            session=session,
        )

    async def requeue_dead_letter_job(
        self,
        scope: TenantScope,
        sync_job_id: str,
        *,
        session: Any | None = None,
    ) -> SyncJobDoc:
        scope.assert_write_role()
        query = scope.scoped_filter({"_id": sync_job_id, "job_type": "extraction", "status": "dead_letter"})
        if scope.allowed_branch_ids is not None:
            query["branch_id"] = {"$in": list(scope.allowed_branch_ids)}
        job = await self._db["sync_jobs"].find_one_and_update(
            query,
            {
                "$set": {"status": "queued", "attempt_count": 0, "last_error": None, "updated_at": utc_now()},
                "$unset": {"lease_id": "", "lease_until": "", "next_attempt_at": ""},
            },
            session=session,
            return_document=ReturnDocument.AFTER,
        )
        if job is None:
            raise ValueError("Dead-letter extraction job is unavailable.")
        await self._log(job, "extraction.manual_requeue", "ok", "Requeued for extraction", session)
        return SyncJobDoc.model_validate(job)
