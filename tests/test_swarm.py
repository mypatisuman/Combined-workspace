"""End-to-end durable graph workflows through the authenticated API."""

import asyncio
from datetime import timedelta
from uuid import uuid4

from combined_ws_api.main import create_app
from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_contracts.models import utc_now
from combined_ws_core.config import Settings
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_rag.knowledge_graph import KnowledgeGraph
from combined_ws_rag.swarm import PlannedTask, SwarmService, WorkerPlan
from fastapi.testclient import TestClient
from test_knowledge_graph import PATH, PROJECT, WORKSPACE, fixture_database


def test_workflow_model_dependencies_recovery_and_revocation() -> None:
    mongo = fixture_database()
    db = _MockAsyncDb(mongo)
    graph = KnowledgeGraph(db)  # type: ignore[arg-type]
    scope = TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER)
    for branch in ("br_arch", "br_backend_auth"):
        asyncio.run(graph.rebuild(scope, PROJECT, branch, None, 25))
    app = create_app(settings=Settings(app_env="test"), db_override=db)

    class Planner:
        calls = 0

        async def structured_response(self, payload, instructions, name, response_type, tokens):
            self.calls += 1
            assert "Continue with the same approach" in payload
            return WorkerPlan(
                tasks=[
                    PlannedTask(slot=1, depends_on=[]),
                    PlannedTask(slot=0, depends_on=[1]),
                ],
                branch_proposal="Pagination rollout",
            )

    planner = Planner()
    app.state.workflow_planner = planner
    scopes = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {scopes['access_token']}"}
    runs = f"{PATH}/br_frontend/agent-runs"
    with TestClient(app) as client:
        initial = client.post(
            runs,
            headers=headers,
            json={
                "request_id": str(uuid4()),
                "query": "Continue with the same approach",
                "graph_routing": True,
                "handoff_memory_id": "mem_arch_mongo",
            },
        )
        assert initial.status_code == 200, initial.text
        run = initial.json()["run"]["run_id"]
        url = f"{runs}/{run}/workflow"
        created = client.post(url, headers=headers, json={"use_model_planner": True})
        assert created.status_code == 200, created.text
        assert created.json()["status"] == "queued"
        assert created.json()["model_planned"]
        assert client.post(url, headers=headers, json={"use_model_planner": True}).json() == created.json()
        assert planner.calls == 1

        mongo.agent_workflows.update_one(
            {"_id": run},
            {
                "$set": {
                    "status": "running",
                    "lease": "old-process",
                    "lease_until": utc_now() + timedelta(minutes=1),
                }
            },
        )
        assert client.post(f"{url}/advance", headers=headers).status_code == 409
        mongo.agent_workflows.update_one(
            {"_id": run},
            {
                "$set": {
                    "lease_until": utc_now() - timedelta(seconds=1),
                }
            },
        )
        step = client.post(f"{url}/advance", headers=headers).json()
        assert step["status"] == "queued"
        assert [task["status"] for task in step["tasks"]] == ["completed", "pending"]
        assert asyncio.run(SwarmService(db).advance_ready()) == 1  # type: ignore[arg-type]
        final = client.get(url, headers=headers).json()
        assert final["status"] == "completed"
        assert final["review"]["status"] == "grounded"
        assert len(final["review"]["findings"]) == 2
        proposal = client.post(f"{url}/propose-memory", headers=headers)
        assert proposal.status_code == 200, proposal.text
        assert proposal.json()["status"] == "proposed"
        memory_id = proposal.json()["memory_id"]
        assert mongo.memory_relationships.count_documents({"source_memory_id": memory_id}) == 2
        assert client.post(f"{url}/propose-memory", headers=headers).json() == proposal.json()
        approved = client.post(f"{url}/approve-branch", headers=headers)
        assert approved.status_code == 200, approved.text
        assert approved.json()["parent_branch_id"] == "br_frontend"
        assert client.post(f"{url}/approve-branch", headers=headers).json() == approved.json()
        queued_run = client.post(
            runs,
            headers=headers,
            json={
                "request_id": str(uuid4()),
                "query": "Continue with the same approach",
                "graph_routing": True,
                "handoff_memory_id": "mem_arch_mongo",
            },
        ).json()["run"]["run_id"]
        queued_url = f"{runs}/{queued_run}/workflow"
        assert client.post(queued_url, json={}, headers=headers).json()["status"] == "queued"
        assert client.post(f"{queued_url}/cancel", headers=headers).json()["status"] == "cancelled"
        assert client.post(f"{queued_url}/advance", headers=headers).json()["status"] == "cancelled"
        mongo.memories.update_one({"_id": "mem_backend_oauth"}, {"$inc": {"version": 1}})
        assert len(client.get(url, headers=headers).json()["review"]["findings"]) == 1

        second = client.post(
            runs,
            headers=headers,
            json={
                "request_id": str(uuid4()),
                "query": "Continue with the same approach",
                "graph_routing": True,
                "handoff_memory_id": "mem_arch_mongo",
            },
        ).json()
        assert not second["graph"]["knowledge_grants"]
