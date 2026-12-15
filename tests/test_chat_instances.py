from uuid import uuid4

from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.dev_server import _MockAsyncDb
from fastapi.testclient import TestClient
from test_knowledge_graph import PATH, PROJECT, WORKSPACE, fixture_database


def test_desktop_targets_require_write_access_and_return_only_active_authorized_names() -> None:
    mongo = fixture_database()
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    url = "/api/v1/desktop/chat-targets"

    def auth(scope: str) -> dict[str, str]:
        token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope=scope)
        return {"Authorization": f"Bearer {token['access_token']}"}

    headers = auth("mcp:write")
    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        assert client.get(url, headers=auth("mcp:read")).status_code == 403
        workspaces = client.get(url, headers=headers)
        assert workspaces.status_code == 200, workspaces.text
        assert any(entry["id"] == WORKSPACE and entry["name"] for entry in workspaces.json())

        params = {"workspace": WORKSPACE}
        projects = client.get(url, headers=headers, params=params).json()
        assert any(entry["id"] == PROJECT and entry["name"] for entry in projects)
        mongo.branches.update_one({"_id": "br_frontend"}, {"$set": {"status": "archived"}})
        branch_rows = client.get(url, headers=headers, params={**params, "project": PROJECT}).json()
        assert "br_arch" in {entry["id"] for entry in branch_rows}
        assert "br_frontend" not in {entry["id"] for entry in branch_rows}

        member = {"workspace_id": WORKSPACE, "user_id": "usr_alice"}
        mongo.workspace_members.update_one(member, {"$set": {"allowed_project_ids": ["proj_other"]}})
        restricted_projects = client.get(url, headers=headers, params=params).json()
        assert PROJECT not in {entry["id"] for entry in restricted_projects}
        assert client.get(url, headers=headers, params={**params, "project": PROJECT}).status_code == 403
        mongo.workspace_members.update_one(member, {"$set": {"allowed_branch_ids": ["br_arch"]}})
        assert client.get(url, headers=headers, params=params).status_code == 403
        assert WORKSPACE not in {entry["id"] for entry in client.get(url, headers=headers).json()}


def test_new_chat_has_empty_conversation_and_inherits_only_authorized_memory() -> None:
    mongo = fixture_database()
    parent = "br_arch"
    transcript = {
        "_id": "msg_old_transcript",
        "workspace_id": WORKSPACE,
        "project_id": PROJECT,
        "branch_id": parent,
        "conversation_id": "conv_parent_only",
        "content": "Long parent transcript " * 500,
    }
    mongo.messages.insert_one(transcript)
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:read mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    payload = {"request_id": str(uuid4()), "name": "Next pagination chat"}
    url = f"{PATH}/{parent}/new-chat"
    with TestClient(app) as client:
        assert client.post(url, json=payload).status_code == 401
        response = client.post(url, headers=headers, json=payload)
        assert response.status_code == 200, response.text
        child = response.json()
        assert child["parent_branch_id"] == parent and parent in child["ancestor_ids"]
        assert client.post(url, headers=headers, json=payload).json() == child
        assert client.post(f"{PATH}/{parent}/split", headers=headers, json=payload).status_code == 409
        conv = mongo.conversations.find_one({"_id": child["conversation_id"]})
        assert conv["branch_id"] == child["branch_id"] and conv["message_count"] == 0
        assert mongo.messages.count_documents({"branch_id": child["branch_id"]}) == 0
        assert mongo.messages.find_one({"_id": transcript["_id"]}) == transcript

        run_url = f"{PATH}/{child['branch_id']}/agent-runs"
        query = {"query": "Cursor-based pagination", "conversation_id": conv["_id"]}
        result = client.post(run_url, headers=headers, json={**query, "request_id": str(uuid4())})
        assert result.status_code == 200, result.text
        context = result.json()["contexts"][0]
        assert context["conversation_references"] == []
        assert "mem_arch_mongo" in context["memory_versions"]
        assert any(
            item["memory_id"] == "mem_arch_mongo" and item["branch_id"] == parent
            for item in context["related_branch_knowledge"]
        )

        mongo.workspace_members.update_one(
            {"workspace_id": WORKSPACE, "user_id": "usr_alice"},
            {"$set": {"allowed_branch_ids": [child["branch_id"]]}},
        )
        result = client.post(run_url, headers=headers, json={**query, "request_id": str(uuid4())})
        assert result.status_code == 200, result.text
        assert "mem_arch_mongo" not in result.json()["contexts"][0]["memory_versions"]
        assert client.post(url, headers=headers, json=payload).status_code == 403
