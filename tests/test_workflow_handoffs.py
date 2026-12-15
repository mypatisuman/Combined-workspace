"""Handoff round trips across authenticated MCP identities and desktop REST."""

import asyncio
import json
from uuid import uuid4

from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_mcp.gateway.service import MCPGatewayService
from combined_ws_mcp.protocols import MCPCallerContext, ResumeWorkflowHandoffInput, SaveWorkflowHandoffInput
from fastapi.testclient import TestClient
from test_knowledge_graph import PATH, PROJECT, WORKSPACE, fixture_database

from scripts.migrations.versions.m0012_workflow_handoffs import upgrade

BRANCH = "br_arch"
URL = f"{PATH}/{BRANCH}"
TARGET = {"workspace_id": WORKSPACE, "project_id": PROJECT, "branch_id": BRANCH}
NOTES = {
    "title": "Orders API pagination",
    "objective": "Implement Cursor-based pagination for the Orders API.",
    "last_completed": "Reviewed the pagination contract.",
    "next_action": "Implement Cursor-based pagination in Orders API.",
    "blockers": ["Decide how expired cursors should be handled."],
    "source_provider": "chatgpt",
    "target_provider": "claude",
}


def handoff_database():
    mongo = fixture_database()
    upgrade(mongo)
    memory = mongo.memories.find_one({"_id": "mem_arch_mongo"})
    mongo.memory_sources.delete_many({"memory_id": memory["_id"]})
    mongo.memory_sources.insert_one(
        {
            "_id": "src_handoff_v1",
            "workspace_id": WORKSPACE,
            "project_id": PROJECT,
            "memory_id": memory["_id"],
            "memory_version": 1,
            "provider": "chatgpt",
            "origin": "manual_submission",
            "excerpt": memory["content"],
        }
    )
    return mongo


def test_chatgpt_draft_claude_resume_and_fresh_desktop_chat() -> None:
    mongo = handoff_database()
    db = _MockAsyncDb(mongo)
    app = create_app(settings=Settings(app_env="test"), db_override=db)
    gateway = MCPGatewayService(db)  # type: ignore[arg-type]
    chatgpt = MCPCallerContext("usr_alice", "chatgpt", frozenset({"mcp:write"}), "test_chatgpt")
    claude = MCPCallerContext("usr_alice", "claude", frozenset({"mcp:read"}), "test_claude")
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="desktop", scope="mcp:read mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    params = SaveWorkflowHandoffInput.model_validate({**TARGET, **NOTES, "request_id": "handoff_create_a"})
    resume_params = ResumeWorkflowHandoffInput(
        **TARGET, target_provider="claude", query="Finish what we left open."
    )
    draft = asyncio.run(gateway.save_workflow_handoff(chatgpt, params))
    assert draft["status"] == "draft", draft
    assert asyncio.run(gateway.save_workflow_handoff(chatgpt, params)) == draft
    assert mongo.handoffs.count_documents({}) == 1
    assert (
        asyncio.run(gateway.resume_workflow_handoff(claude, resume_params))["status"]
        == "insufficient_evidence"
    )
    handoff_id = draft["handoff"]["handoff_id"]
    with TestClient(app) as client:
        preview = client.post(f"{URL}/handoffs/drafts", headers=headers, json={})
        assert preview.status_code == 200, preview.text
        assert preview.json() == draft
        approval = {"handoff_id": handoff_id, "revision": 1, "action": "ready"}
        approved = client.post(f"{URL}/handoffs/review", headers=headers, json=approval)
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "ready"
        assert client.post(f"{URL}/handoffs/review", headers=headers, json=approval).status_code == 409

        result = asyncio.run(gateway.resume_workflow_handoff(claude, resume_params))
        assert result["status"] == "ready", result
        assert result["next_action"] == NOTES["next_action"]
        assert any(item["source_id"] == "mem_arch_mongo" for item in result["passages"])

        create = {"name": "Pagination continuation", "request_id": str(uuid4()), "handoff_id": handoff_id}
        child_response = client.post(f"{URL}/new-chat", headers=headers, json=create)
        assert child_response.status_code == 200, child_response.text
        child = child_response.json()
        assert client.post(f"{URL}/new-chat", headers=headers, json=create).json() == child
        assert mongo.branches.find_one({"_id": child["branch_id"]})["handoff_id"] == handoff_id
        assert mongo.messages.count_documents({"conversation_id": child["conversation_id"]}) == 0
        child_url = f"{PATH}/{child['branch_id']}/handoffs/resume"
        selection = {"handoff_id": handoff_id, "conversation_id": child["conversation_id"]}
        assert client.post(child_url, headers=headers, json=selection).json()["status"] == "ready"

        mongo.workspace_members.update_one(
            {"user_id": "usr_alice", "workspace_id": WORKSPACE},
            {"$set": {"allowed_branch_ids": [child["branch_id"]]}},
        )
        denied = client.post(child_url, headers=headers, json=selection)
        assert denied.json()["status"] == "insufficient_evidence", denied.text
        assert not denied.json()["passages"]
        mongo.workspace_members.update_one(
            {"user_id": "usr_alice", "workspace_id": WORKSPACE},
            {"$set": {"allowed_branch_ids": None}},
        )

        mongo.memories.update_one(
            {"_id": "mem_arch_mongo"}, {"$set": {"version": 2, "content": "Use cursor v2."}}
        )
        previous_source = mongo.memory_sources.find_one({"memory_id": "mem_arch_mongo"})
        mongo.memory_sources.insert_one(
            {
                **previous_source,
                "_id": "src_handoff_v2",
                "memory_version": 2,
                "excerpt": "Use cursor v2.",
            }
        )
        changed = client.post(child_url, headers=headers, json=selection).json()
        assert changed["status"] == "needs_review"
        assert changed["next_action"] is None
        assert all(
            item["version"] != 1 for item in changed["passages"] if item["source_id"] == "mem_arch_mongo"
        )
        assert any(item["quote"] == "Use cursor v2." for item in changed["passages"])


def test_edit_and_choice_do_not_promote_working_notes() -> None:
    mongo = handoff_database()
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="desktop", scope="mcp:read mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    with TestClient(app) as client:
        for key in ("draft_one", "draft_two"):
            draft = client.post(f"{URL}/handoffs", headers=headers, json={**NOTES, "request_id": key}).json()
            approval = {"handoff_id": draft["handoff"]["handoff_id"], "revision": 1, "action": "ready"}
            assert (
                client.post(f"{URL}/handoffs/review", headers=headers, json=approval).json()["status"]
                == "ready"
            )
        choices = client.post(f"{URL}/handoffs/resume", headers=headers, json={"query": "Continue."}).json()
        assert choices["status"] == "needs_clarification"
        assert len(choices["choices"]) == 2
        picked = choices["choices"][0]
        change = {
            **NOTES,
            "next_action": "Measure Cursor pagination latency.",
            "request_id": "edit_one",
            "handoff_id": picked["handoff_id"],
            "expected_revision": 2,
        }
        edited = client.post(f"{URL}/handoffs", headers=headers, json=change)
        assert edited.status_code == 200, edited.text
        assert edited.json()["status"] == "draft" and edited.json()["handoff"]["revision"] == 3
        assert client.post(f"{URL}/handoffs", headers=headers, json=change).json() == edited.json()
        assert (
            client.post(
                f"{URL}/handoffs",
                headers=headers,
                json={**change, "request_id": "stale_edit"},
            ).status_code
            == 409
        )
        assert mongo.memories.count_documents({"content": change["next_action"]}) == 0


def test_streamable_mcp_handoff_and_revoked_source() -> None:
    mongo = handoff_database()
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    with TestClient(app) as client:

        def invoke(tool: str, data: dict, headers: dict) -> dict:
            response = client.post(
                "/mcp",
                headers={**headers, "Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": tool,
                        "arguments": {"params": data},
                    },
                },
            )
            assert response.status_code == 200, response.text
            packet = next(
                json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
            )
            assert not packet["result"].get("isError"), packet
            return packet["result"]["structuredContent"]

        writer = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="chatgpt", scope="mcp:write")
        reader = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="claude", scope="mcp:read")
        write_headers = {"Authorization": f"Bearer {writer['access_token']}"}
        read_headers = {"Authorization": f"Bearer {reader['access_token']}"}
        saved = invoke("save_workflow_handoff", {**TARGET, **NOTES, "request_id": "mcp_save"}, write_headers)
        handoff_id = saved["handoff"]["handoff_id"]
        ready = client.post(
            f"{URL}/handoffs/review",
            headers=write_headers,
            json={"handoff_id": handoff_id, "revision": 1, "action": "ready"},
        )
        assert ready.json()["status"] == "ready", ready.text
        lookup = {**TARGET, "target_provider": "claude", "query": "Finish what we left open."}
        assert invoke("resume_workflow_handoff", lookup, read_headers)["status"] == "ready"
        mongo.memory_sources.delete_one({"_id": "src_handoff_v1"})
        revoked = invoke("resume_workflow_handoff", lookup, read_headers)
        assert revoked["status"] == "needs_review"
        assert revoked["next_action"] is None and revoked["passages"] == []
