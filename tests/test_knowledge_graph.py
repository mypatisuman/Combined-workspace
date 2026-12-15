"""Acceptance tests for source-derived knowledge and authorized node workers."""

import asyncio

import mongomock
from combined_ws_api.main import create_app
from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_core.config import Settings
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_mcp.gateway.service import MCPGatewayService
from combined_ws_mcp.protocols import MCPCallerContext, RetrieveContextInput
from combined_ws_rag.knowledge_graph import (
    CandidateClaim,
    CandidateClaims,
    KnowledgeGraph,
    KnowledgeGraphReconciler,
)
from fastapi.testclient import TestClient

from scripts.migrations.versions.m0004_knowledge_graph import upgrade
from scripts.seed.seed_demo import seed_demo

WORKSPACE = "ws_demo_org"
PROJECT = "proj_sw_dev"
PATH = f"/api/v1/workspaces/{WORKSPACE}/projects/{PROJECT}/branches"


def fixture_database() -> mongomock.Database:
    mongo = mongomock.MongoClient()["knowledge_graph"]
    seed_demo(mongo)
    upgrade(mongo)
    for memory, content in [
        ("mem_arch_mongo", "Orders API uses Cursor-based pagination."),
        ("mem_backend_oauth", "Cursor based pagination requires Stable ordering."),
    ]:
        mongo.memories.update_one({"_id": memory}, {"$set": {"content": content, "tags": []}})
    mongo.memory_relationships.delete_many({})
    return mongo


def test_graph_build_deduplicates_concepts_and_invalidates_superseded_input() -> None:
    mongo = fixture_database()
    db = _MockAsyncDb(mongo)
    app = create_app(settings=Settings(app_env="test"), db_override=db)
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    with TestClient(app) as client:
        for branch in ("br_arch", "br_backend_auth", "br_arch"):
            response = client.post(f"{PATH}/{branch}/knowledge-graph/rebuild", headers=headers, json={})
            assert response.status_code == 200, response.text
            assert response.json()["projected"] == 1
        visible = client.get(f"{PATH}/br_arch/knowledge-graph", headers=headers).json()
        assert [item["source_id"] for item in visible] == ["mem_arch_mongo"]
    projections = mongo.knowledge_graph_projections
    assert projections.count_documents({}) == 2
    assert "idx_graph_node_branch" in projections.index_information()
    architecture = projections.find_one({"source_id": "mem_arch_mongo"})
    backend = projections.find_one({"source_id": "mem_backend_oauth"})
    assert architecture["claims"][0]["object_id"] == backend["claims"][0]["subject_id"]
    assert architecture["claims"][0]["excerpt"] == "Orders API uses Cursor-based pagination"
    assert backend["claims"][0]["predicate"] == "requires"
    graph = KnowledgeGraph(db)  # type: ignore[arg-type]
    scope = TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER)
    mongo.memories.update_one({"_id": "mem_backend_oauth"}, {"$inc": {"version": 1}})
    results = asyncio.run(graph.current(scope, PROJECT, {"source_id": "mem_backend_oauth"}, 1))
    assert results == []


def test_router_delegates_through_derived_nodes_and_stops_after_source_change() -> None:
    mongo = fixture_database()
    db = _MockAsyncDb(mongo)
    graph = KnowledgeGraph(db)  # type: ignore[arg-type]
    gateway = MCPGatewayService(db)  # type: ignore[arg-type]
    scope = TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER)
    caller = MCPCallerContext("usr_alice", "gemini_test", frozenset({"mcp:read"}), "test_jti")

    async def build() -> None:
        for branch in ("br_arch", "br_backend_auth"):
            await graph.rebuild(scope, PROJECT, branch, None, 25)

    def retrieve() -> dict:
        return asyncio.run(
            gateway.retrieve_context(
                caller,
                RetrieveContextInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id="br_frontend",
                    query="Use the same approach",
                    graph_routing=True,
                    handoff_memory_id="mem_arch_mongo",
                ),
            )
        )

    asyncio.run(build())
    result = retrieve()
    assert result["graph"]["edges"] == []
    assert result["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1, "mem_backend_oauth": 1}
    seed, neighbor = result["graph"]["knowledge_grants"]
    assert seed["branch_id"] == "br_arch" and neighbor["branch_id"] == "br_backend_auth"
    assert seed["node_ids"] == neighbor["node_ids"] and len(seed["node_ids"]) == 1
    assert (
        "mem_backend_oauth"
        in mongo.retrieval_traces.find_one(
            {
                "_id": result["graph"]["graph_trace_id"],
            }
        )["returned_memory_ids"]
    )

    mongo.memories.update_one({"_id": "mem_backend_oauth"}, {"$inc": {"version": 1}})
    stale = retrieve()
    assert stale["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1}
    assert stale["graph"]["knowledge_grants"] == []

    asyncio.run(build())
    assert retrieve()["contexts"][0]["memory_versions"]["mem_backend_oauth"] == 2
    mongo.workspace_members.update_one(
        {"user_id": "usr_alice"},
        {"$set": {"allowed_branch_ids": ["br_frontend", "br_arch"]}},
    )
    denied = retrieve()
    assert denied["graph"]["knowledge_grants"] == []
    assert denied["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1}


def test_reconciliation_resumes_and_projects_decisions_and_project_artifacts() -> None:
    mongo = fixture_database()
    file_memory = mongo.memories.find_one({"_id": "mem_arch_mongo"})
    mongo.memories.insert_one(
        {
            **file_memory,
            "_id": "artifact_memory",
            "branch_id": None,
            "scope": "project",
            "content": "Upload API requires File metadata.",
        }
    )
    mongo.project_decisions.update_one(
        {"status": "active"},
        {"$set": {"statement": "Project design requires Stable ordering."}},
    )
    db = _MockAsyncDb(mongo)
    first = KnowledgeGraphReconciler(db)  # type: ignore[arg-type]
    batch = asyncio.run(first.run_batch("memory", limit=1))
    assert batch.next_after == "artifact_memory"
    restarted = KnowledgeGraphReconciler(db)  # type: ignore[arg-type]
    resumed = asyncio.run(restarted.run_batch("memory", limit=1))
    assert resumed.next_after and resumed.next_after != batch.next_after
    asyncio.run(restarted.run_batch("decision"))
    assert mongo.knowledge_graph_projections.find_one({"source_id": "artifact_memory"})["branch_id"] is None
    assert (
        mongo.knowledge_graph_projections.find_one({"source_type": "decision"})["claims"][0]["predicate"]
        == "requires"
    )
    assert mongo.knowledge_graph_sync.find_one({"_id": "memory"})["revision"] == 2


def test_model_claims_require_review_and_current_source_version() -> None:
    mongo = fixture_database()
    db = _MockAsyncDb(mongo)
    app = create_app(settings=Settings(app_env="test"), db_override=db)

    class Extractor:
        async def extract(self, text: str) -> CandidateClaims:
            return CandidateClaims(
                claims=[
                    CandidateClaim(
                        subject="Orders API",
                        predicate="uses",
                        object="Cursor-based pagination",
                        excerpt=text,
                    ),
                    CandidateClaim(
                        subject="Orders API",
                        predicate="requires",
                        object="Unverified technology",
                        excerpt="Invented quote about Unverified technology.",
                    ),
                ]
            )

    app.state.claim_extractor = Extractor()
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    branch = f"{PATH}/br_arch/knowledge-graph"
    endpoint = f"{branch}/memories/mem_arch_mongo"
    with TestClient(app) as client:
        result = client.post(f"{endpoint}/propose", headers=headers)
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "pending_review"
        assert len(result.json()["claims"]) == 1
        assert client.get(branch, headers=headers).json() == []
        rejected_version = client.post(
            f"{endpoint}/review",
            headers=headers,
            json={"source_version": 2, "approve": True},
        )
        assert rejected_version.status_code == 409
        result = client.post(
            f"{endpoint}/review",
            headers=headers,
            json={"source_version": 1, "approve": True},
        )
        assert result.status_code == 200, result.text
        assert client.get(branch, headers=headers).json()[0]["reviewed"] is True
        mongo.memories.update_one({"_id": "mem_arch_mongo"}, {"$inc": {"version": 1}})
        assert client.get(branch, headers=headers).json() == []
