"""Offline verification of failover policy, dependency circuits, and request retries."""

import asyncio

import pytest
from combined_ws_api.main import create_app
from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_contracts.rag import RetrievalRequest
from combined_ws_core.circuit_breaker import CircuitBreaker, CircuitOpenError
from combined_ws_core.config import Settings
from combined_ws_db.mongodb import MongoClientManager
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_mcp.gateway.rate_limit import MCPRateLimiter, RateLimitExceededError
from combined_ws_rag.rag_engine import HierarchicalHybridRAGEngine, MongoHybridRetriever
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from test_knowledge_graph import PROJECT, WORKSPACE, fixture_database


def test_circuit_breaker_admits_one_probe_and_recovers() -> None:
    async def verify() -> None:
        current = [0.0]
        breaker = CircuitBreaker(2, 10, lambda: current[0])
        calls = 0

        async def fail() -> None:
            nonlocal calls
            calls += 1
            raise TimeoutError

        for _ in range(2):
            with pytest.raises(TimeoutError):
                await breaker.call(fail, lambda exc: isinstance(exc, TimeoutError))
        with pytest.raises(CircuitOpenError) as opened:
            await breaker.call(fail, lambda _: True)
        assert opened.value.retry_after == 10 and calls == 2
        current[0] = 10
        entered, release = asyncio.Event(), asyncio.Event()

        async def recover() -> str:
            entered.set()
            await release.wait()
            return "healthy"

        probe = asyncio.create_task(breaker.call(recover, lambda _: True))
        await entered.wait()
        with pytest.raises(CircuitOpenError):
            await breaker.call(fail, lambda _: True)
        release.set()
        assert await probe == "healthy"
        assert await breaker.call(recover, lambda _: True) == "healthy"

    asyncio.run(verify())


def test_replica_policy_and_stale_keyword_candidates() -> None:
    async def verify() -> None:
        manager = MongoClientManager(
            "mongodb://127.0.0.1:27017/?connect=false&readPreference=nearest",
            "configured_db",
            require_replica_set=True,
            replica_keyword_reads=True,
        )
        assert manager.database.read_preference.name == "Primary"
        assert manager.database.write_concern.document["w"] == "majority"
        replica_db = manager.keyword_database
        assert replica_db is not None and replica_db.read_preference.name == "SecondaryPreferred"
        assert replica_db.read_preference.max_staleness == 120
        await manager.close()

        primary, replica = fixture_database(), fixture_database()
        primary.memories.update_one({"_id": "mem_arch_mongo"}, {"$inc": {"version": 1}})
        primary_adapter, replica_adapter = _MockAsyncDb(primary), _MockAsyncDb(replica)
        retriever = MongoHybridRetriever(primary_adapter, keyword_db=replica_adapter)  # type: ignore[arg-type]
        engine = HierarchicalHybridRAGEngine(primary_adapter, retriever=retriever)  # type: ignore[arg-type]
        context = await engine.retrieve_context(
            TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER),
            RetrievalRequest(project_id=PROJECT, branch_id="br_frontend", query="Cursor-based pagination."),
        )
        assert context.memory_versions == {"mem_arch_mongo": 2}
        assert (
            primary.retrieval_traces.find_one({"_id": context.retrieval_trace_id})[
                "revalidation_dropped_count"
            ]
            >= 1
        )

    asyncio.run(verify())


def test_rate_limit_shared_budget_and_local_fallback() -> None:
    class Backend:
        count = 0
        offline = False

        async def eval(self, script: str, keys: int, key: str, ttl: int) -> int:
            assert "EXPIRE" in script and keys == 1 and ttl == 60
            assert key.startswith("cws:rate:v1:")
            if self.offline:
                raise RedisConnectionError
            self.count += 1
            return self.count

    async def verify() -> None:
        backend = Backend()
        first, second = [MCPRateLimiter(max_requests=1, backend=backend) for _ in range(2)]
        await first.acheck("same actor")
        with pytest.raises(RateLimitExceededError):
            await second.acheck("same actor")
        backend.offline = True
        await second.acheck("same actor")
        with pytest.raises(RateLimitExceededError):
            await second.acheck("same actor")

    asyncio.run(verify())


def test_artifact_idempotency_returns_original_and_rejects_changed_payload() -> None:
    mongo = fixture_database()
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    writes = []

    class Store:
        async def put(self, key: str, content: bytes) -> None:
            writes.append((key, content))

    app.state.s3 = Store()
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}", "Idempotency-Key": "file-retry-123"}
    url = f"/api/v1/workspaces/{WORKSPACE}/projects/{PROJECT}/artifacts"
    with TestClient(app) as client:
        first = client.post(url, params={"filename": "test.txt"}, content=b"same", headers=headers)
        assert first.status_code == 201, first.text
        again = client.post(url, params={"filename": "test.txt"}, content=b"same", headers=headers)
        assert again.json() == first.json()
        changed = client.post(url, params={"filename": "test.txt"}, content=b"changed", headers=headers)
        assert changed.status_code == 409
        assert len(writes) == 1
