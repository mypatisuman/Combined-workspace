import asyncio
from datetime import timedelta
from typing import Any

import mongomock
import pytest
from combined_ws_contracts.enums import IngestionOrigin, ProviderType, WorkspaceRole
from combined_ws_contracts.ingestion import ExtractionSummary, IngestionEventType, IngestionInput
from combined_ws_contracts.models import utc_now
from combined_ws_db.errors import ReferentialIntegrityError
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_mcp.dev_server import _MockAsyncCollection, _MockAsyncDb
from combined_ws_memory.ingestion import MemoryIngestionService
from combined_ws_memory.sync_runner import ExtractionJobProcessor

from scripts.seed.seed_demo import seed_demo

WORKSPACE = "ws_demo_org"
PROJECT = "proj_sw_dev"
BRANCH = "br_arch"
SCOPE = TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER, frozenset({PROJECT}), frozenset({BRANCH}))


class DispatchCollection(_MockAsyncCollection):
    async def find_one(
        self,
        filter_doc: dict[str, Any],
        projection: dict[str, Any] | None = None,
        session: Any = None,
        **options: Any,
    ) -> dict[str, Any] | None:
        document: dict[str, Any] | None = self._coll.find_one(filter_doc, projection, **options)
        return document

    async def find_one_and_update(self, *args: Any, session: Any = None, **kwargs: Any) -> Any:
        return self._coll.find_one_and_update(*args, **kwargs)


class DispatchDB(_MockAsyncDb):
    def __getitem__(self, name: str) -> DispatchCollection:
        return DispatchCollection(self._sync_db[name])


class ExtractionDouble:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail = False

    async def process_ingestion_event(
        self,
        scope: TenantScope,
        ingestion_event_id: str,
        *,
        session: Any = None,
    ) -> ExtractionSummary:
        assert scope == SCOPE
        self.calls.append(ingestion_event_id)
        await asyncio.sleep(0)
        if self.fail:
            raise TimeoutError("provider contents must stay out of logs")
        return ExtractionSummary(ingestion_event_id=ingestion_event_id)


def fixtures() -> tuple[Any, DispatchDB, ExtractionDouble]:
    database = mongomock.MongoClient()["test"]
    seed_demo(database)
    database.workspace_members.update_one(
        {"workspace_id": WORKSPACE, "user_id": "usr_alice"},
        {"$set": {"allowed_project_ids": [PROJECT], "allowed_branch_ids": [BRANCH]}},
    )
    return database, DispatchDB(database), ExtractionDouble()


def input_event(revision: int = 1) -> IngestionInput:
    return IngestionInput(
        workspace_id=WORKSPACE,
        project_id=PROJECT,
        branch_id=BRANCH,
        conversation_id="conv_dispatch_test",
        provider=ProviderType.CHATGPT,
        origin=IngestionOrigin.NATIVE_OBSERVED,
        event_type=IngestionEventType.USER_PROMPT,
        idempotency_key=f"dispatch-revision-{revision}",
        content=f"Use test cache policy revision {revision}.",
        revision=revision,
        sequence_num=12,
    )


def test_idempotent_ingestion_and_competing_workers() -> None:
    database, db, engine = fixtures()

    async def run() -> None:
        ingestion = MemoryIngestionService(db)  # type: ignore[arg-type]
        payload = input_event()
        first = await ingestion.ingest(SCOPE, payload)
        replay = await ingestion.ingest(SCOPE, payload)
        assert replay.deduplicated and first.message_id == replay.message_id
        assert database.sync_jobs.find_one({"_id": first.sync_job_id})["branch_id"] == BRANCH
        with pytest.raises(ReferentialIntegrityError):
            await ingestion.ingest(SCOPE, payload.model_copy(update={"revision": 2}))
        processor = ExtractionJobProcessor(db, engine)  # type: ignore[arg-type]
        assert sum(await asyncio.gather(processor.run_due(4), processor.run_due(4))) == 1
        assert engine.calls == [first.ingestion_event_id]
        assert await processor.run_due(4) == 0
        assert database.sync_jobs.find_one({"_id": first.sync_job_id})["status"] == "completed"

    asyncio.run(run())


def test_worker_retries_after_due_time_and_recovers_expired_lease() -> None:
    database, db, engine = fixtures()

    async def run() -> None:
        event = await MemoryIngestionService(db).ingest(SCOPE, input_event())  # type: ignore[arg-type]
        processor = ExtractionJobProcessor(db, engine)  # type: ignore[arg-type]
        engine.fail = True
        assert await processor.run_due(1) == 1
        job = database.sync_jobs.find_one({"_id": event.sync_job_id})
        assert job["status"] == "failed" and job["last_error"] == "TimeoutError"
        assert await processor.run_due(1) == 0
        database.sync_jobs.update_one(
            {"_id": event.sync_job_id},
            {
                "$set": {
                    "status": "running",
                    "lease_id": "retired-process",
                    "lease_until": utc_now() - timedelta(seconds=1),
                    "attempt_count": 2,
                }
            },
        )
        engine.fail = False
        assert await processor.run_due(1) == 1
        job = database.sync_jobs.find_one({"_id": event.sync_job_id})
        assert job["status"] == "completed" and job["attempt_count"] == 3

    asyncio.run(run())


def test_worker_refuses_superseded_capture_and_late_consent_revocation() -> None:
    database, db, engine = fixtures()

    async def run() -> None:
        ingestion = MemoryIngestionService(db)  # type: ignore[arg-type]
        first = await ingestion.ingest(SCOPE, input_event())
        last = await ingestion.ingest(SCOPE, input_event(2))
        processor = ExtractionJobProcessor(db, engine)  # type: ignore[arg-type]
        assert await processor.run_due(1) == 1
        assert database.sync_jobs.find_one({"_id": first.sync_job_id})["last_error"] == "SourceUnavailable"
        database.consent_records.update_many(
            {"workspace_id": WORKSPACE, "user_id": "usr_alice", "provider": "chatgpt"},
            {"$set": {"revoked_at": utc_now()}},
        )
        assert await processor.run_due(1) == 1
        assert database.sync_jobs.find_one({"_id": last.sync_job_id})["status"] == "dead_letter"
        assert engine.calls == []

    asyncio.run(run())
