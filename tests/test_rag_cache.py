"""Cache regressions for authorization, version refresh, and Redis failure."""

import asyncio
from dataclasses import replace

from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_contracts.rag import RetrievalRequest
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_rag.rag_engine.cache import RetrievalCache
from combined_ws_rag.rag_engine.engine import HierarchicalHybridRAGEngine
from combined_ws_rag.rag_engine.retrievers import MongoHybridRetriever
from redis.exceptions import ConnectionError as RedisConnectionError
from test_knowledge_graph import PROJECT, WORKSPACE, fixture_database


class _Redis:
    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.ttls: set[int] = set()
        self.unavailable = False

    async def get(self, key: str) -> str | None:
        if self.unavailable:
            raise RedisConnectionError()
        return self.entries.get(key)

    async def set(self, key: str, value: str, *, ex: int) -> None:
        if self.unavailable:
            raise RedisConnectionError()
        self.entries[key] = value
        self.ttls.add(ex)


class _Embedder:
    provider_id = "test"
    model_id = "test-model"
    embedding_version = "v1"
    dimensions = 2
    calls = 0

    async def embed_texts(self, texts) -> list[list[float]]:
        self.calls += 1
        return [[1.0, 0.0] for _ in texts]


class _CountingRetriever(MongoHybridRetriever):
    calls = 0

    async def keyword_search(self, *args, **kwargs):
        self.calls += 1
        return await super().keyword_search(*args, **kwargs)


def test_cache_hits_scope_changes_and_authoritative_source_refresh() -> None:
    async def verify() -> None:
        mongo = fixture_database()
        mongo.memory_embeddings.delete_many({})
        db = _MockAsyncDb(mongo)
        redis = _Redis()
        cache = RetrievalCache(redis, "private-test-key", "test", 900, 30)
        embedder = _Embedder()
        retriever = _CountingRetriever(db)  # type: ignore[arg-type]
        engine = HierarchicalHybridRAGEngine(
            db,
            embedding_provider=embedder,
            retriever=retriever,
            cache=cache,  # type: ignore[arg-type]
        )
        scope = TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER)
        query = RetrievalRequest(
            project_id=PROJECT, branch_id="br_frontend", query="Cursor-based pagination.",
        )
        first = await engine.retrieve_context(scope, query)
        assert first.memory_versions == {"mem_arch_mongo": 1}
        second = await engine.retrieve_context(scope, query)
        assert second.memory_versions == first.memory_versions
        assert (embedder.calls, retriever.calls) == (1, 1)
        trace = mongo.retrieval_traces.find_one({"_id": second.retrieval_trace_id})
        assert trace["embedding_cache_hit"] and trace["candidate_cache_hit"]
        assert redis.ttls == {30, 900}
        assert not any(
            query.query in key or "Orders API" in value for key, value in redis.entries.items()
        )

        restricted = replace(scope, allowed_branch_ids=frozenset({"br_frontend"}))
        denied = await engine.retrieve_context(restricted, query)
        assert denied.memory_versions == {}
        assert retriever.calls == 2
        mongo.memories.update_one({"_id": "mem_arch_mongo"}, {"$inc": {"version": 1}})
        updated = await engine.retrieve_context(scope, query)
        assert updated.memory_versions == {"mem_arch_mongo": 2}
        assert mongo.retrieval_traces.find_one({"_id": updated.retrieval_trace_id})[
            "candidate_cache_refreshed"
        ]
        mongo.memories.delete_one({"_id": "mem_arch_mongo"})
        assert (await engine.retrieve_context(scope, query)).memory_versions == {}

        redis.unavailable = True
        degraded_cache = await engine.retrieve_context(scope, query)
        assert degraded_cache.memory_versions == {}
        assert embedder.calls == 2

    asyncio.run(verify())


def test_signed_cache_rejects_payload_moved_between_keys() -> None:
    async def verify() -> None:
        redis = _Redis()
        cache = RetrievalCache(redis, "private-test-key", "test", 900, 30)
        original = cache.key("embedding", ["workspace-a", "query"])
        copied = cache.key("embedding", ["workspace-b", "query"])
        await cache.put_embedding(original, [1.0, 0.0])
        redis.entries[copied] = redis.entries[original]
        assert await cache.get_embedding(copied, 2) is None
        assert await cache.get_embedding(original, 3) is None
        assert await cache.get_embedding(original, 2) == [1.0, 0.0]

    asyncio.run(verify())
