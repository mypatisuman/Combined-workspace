"""Cross-provider handoffs, project discovery, and restricted graph nodes."""

import asyncio
from uuid import uuid4

import mongomock
from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_mcp.gateway.service import MCPGatewayService
from combined_ws_mcp.protocols import MCPCallerContext, RetrieveContextInput
from fastapi.testclient import TestClient

from scripts.seed.seed_demo import seed_demo

WORKSPACE = "ws_demo_org"
PROJECT = "proj_sw_dev"
BRANCH = "br_frontend"
RUNS = f"/api/v1/workspaces/{WORKSPACE}/projects/{PROJECT}/branches/{BRANCH}/agent-runs"


def test_graph_routing_handoff_discovery_and_scope() -> None:
    mongo = mongomock.MongoClient()["graph_routing"]
    seed_demo(mongo)
    db = _MockAsyncDb(mongo)
    gateway = MCPGatewayService(db)  # type: ignore[arg-type]
    caller = MCPCallerContext("usr_alice", "gemini_test", frozenset({"mcp:read"}), "test_jti")

    def retrieve(query: str, handoff: str | None = None) -> dict:
        return asyncio.run(
            gateway.retrieve_context(
                caller,
                RetrieveContextInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id=BRANCH,
                    query=query,
                    graph_routing=True,
                    handoff_memory_id=handoff,
                ),
            )
        )

    ambiguous = retrieve("Use the same approach for the next piece of work")
    assert ambiguous["graph"]["relation"] == "needs_clarification"
    assert ambiguous["contexts"] == []

    handoff = retrieve("Use the same approach", "mem_arch_mongo")
    assert handoff["graph"]["reason"] == "verified_handoff"
    assert handoff["graph"]["relation"] == "continuation"
    related = {
        item["memory_id"]: item["source_provider"]
        for item in handoff["contexts"][0]["related_branch_knowledge"]
    }
    assert related == {"mem_arch_mongo": "chatgpt", "mem_backend_oauth": "claude"}
    assert {worker["branch_id"] for worker in handoff["graph"]["workers"]} == {"br_arch", "br_backend_auth"}
    assert handoff["graph"]["edges"][0]["relation_type"] == "depends_on"

    discovered = retrieve("Enforce PKCE OAuth")
    assert discovered["graph"]["relation"] == "related_new"
    assert discovered["graph"]["discovery_trace_id"]
    assert "mem_backend_oauth" in discovered["contexts"][-1]["memory_versions"]
    assert sum(pkg["context_token_count"] for pkg in discovered["contexts"]) <= 3000
    assert retrieve("Continue OAuth")["graph"]["relation"] == "continuation"

    unmatched = retrieve("Calculate hyperbolic trigonometry")
    assert unmatched["graph"]["relation"] == "no_matching_evidence"
    assert unmatched["contexts"] == []

    mongo.workspace_members.update_one(
        {"user_id": "usr_alice"},
        {"$set": {"allowed_branch_ids": [BRANCH, "br_arch"]}},
    )
    restricted = retrieve("Use the same approach", "mem_arch_mongo")
    assert restricted["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1}
    assert restricted["graph"]["workers"] == [{"branch_id": "br_arch", "memory_ids": ["mem_arch_mongo"]}]
    assert restricted["graph"]["edges"] == []
    denied = retrieve("Use the same approach", "mem_backend_oauth")
    absent = retrieve("Use the same approach", "mem_nonexistent")
    assert denied == absent
    assert denied["graph"]["reason"] == "unavailable_handoff"


def test_graph_assignment_is_checkpointed_without_history_replay() -> None:
    mongo = mongomock.MongoClient()["graph_runs"]
    seed_demo(mongo)
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:read")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    with TestClient(app) as client:
        request = {
            "request_id": str(uuid4()),
            "query": "Continue with the same thing",
            "graph_routing": True,
            "handoff_memory_id": "mem_arch_mongo",
        }
        response = client.post(RUNS, json=request, headers=headers)
        assert response.status_code == 200, response.text
        output = response.json()
        assert output["run"]["status"] == "completed"
        assert output["run"]["context_relation"] == "continuation"
        assert output["graph"]["graph_trace_id"]
        assert mongo.agent_runs.find_one({"_id": output["run"]["run_id"]})["graph"] == output["graph"]
        retry = client.post(RUNS, json=request, headers=headers).json()
        assert retry["run"] == output["run"]
        assert retry["graph"] is None and retry["contexts"] == []
