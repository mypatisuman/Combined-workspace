import json

from combined_ws_api.main import create_app
from combined_ws_contracts.models import utc_now
from combined_ws_core.config import Settings
from combined_ws_mcp.dev_server import _MockAsyncDb
from fastapi.testclient import TestClient
from test_knowledge_graph import PATH, PROJECT, WORKSPACE, fixture_database


def test_strict_memory_checks_message_revisions_and_capture_consent() -> None:
    mongo = fixture_database()
    text = "Orders API uses Cursor-based pagination."
    parent = mongo.memories.find_one({"_id": "mem_arch_mongo"})
    conversation = parent.get("conversation_id") or "conv_strict_arch"
    identity = {"workspace_id": WORKSPACE, "project_id": PROJECT, "branch_id": "br_arch"}
    mongo.conversations.update_one(
        {"_id": conversation}, {"$set": {**identity, "status": "active"}}, upsert=True
    )
    mongo.messages.insert_one(
        {
            **identity,
            "_id": "msg_test_cursor",
            "conversation_id": conversation,
            "provider": "chatgpt",
            "role": "user",
            "origin": "native_observed",
            "captured_by_user_id": "usr_alice",
            "sequence_num": 987,
            "revision": 1,
            "content": text,
            "created_at": utc_now(),
            "is_deleted": False,
        }
    )
    mongo.memory_sources.update_one(
        {"memory_id": "mem_arch_mongo"},
        {"$set": {"conversation_id": conversation, "message_id": "msg_test_cursor", "excerpt": text}},
    )
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="claude_smoke", scope="mcp:read")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    url = f"{PATH}/br_frontend/answer-from-memory"
    with TestClient(app) as client:
        assert client.post(url, json={"query": "Cursor pagination"}).status_code == 401
        grounded = client.post(url, headers=headers, json={"query": "Cursor pagination"}).json()
        assert grounded["status"] == "grounded", grounded
        assert [
            (item["source_id"], item["version"], item["provider"], item["quote"])
            for item in grounded["passages"]
        ] == [("mem_arch_mongo", 1, "chatgpt", text)]
        assert grounded["retrieval_trace_id"]

        handoff = {"query": "Continue the same approach", "handoff_memory_id": "mem_arch_mongo"}
        ambiguous = client.post(url, headers=headers, json={"query": handoff["query"]}).json()
        assert ambiguous["status"] == "needs_clarification"
        assert client.post(url, headers=headers, json=handoff).status_code == 422
        resumed = client.post(url, headers=headers, json={**handoff, "handoff_memory_version": 1}).json()
        assert resumed["status"] == "grounded", resumed
        stale = client.post(url, headers=headers, json={**handoff, "handoff_memory_version": 2}).json()
        assert stale["status"] == "insufficient_evidence"

        mongo.consent_records.update_one({"_id": "cns_alice_chatgpt"}, {"$set": {"revoked_at": utc_now()}})
        revoked = client.post(url, headers=headers, json={"query": "Cursor pagination"}).json()
        assert revoked["status"] == "insufficient_evidence" and not revoked["passages"]
        mongo.consent_records.update_one({"_id": "cns_alice_chatgpt"}, {"$set": {"revoked_at": None}})
        original = mongo.messages.find_one({"_id": "msg_test_cursor"})
        mongo.messages.insert_one(
            {**original, "_id": "msg_cursor_edited", "revision": 2, "content": "Use offsets."}
        )
        assert client.post(url, headers=headers, json={"query": "Cursor pagination"}).json()["passages"] == []


def test_strict_memory_ranks_decisions_and_refuses_conflict() -> None:
    mongo = fixture_database()
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:read")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    url = f"{PATH}/br_arch/answer-from-memory"
    with TestClient(app) as client:
        record = client.post(url, headers=headers, json={"query": "Which database did we choose?"}).json()
        assert record["status"] == "grounded", record
        assert record["passages"][0]["source_id"] == "dec_primary_db"
        missing = client.post(url, headers=headers, json={"query": "What is the mascot's name?"}).json()
        assert missing["status"] == "insufficient_evidence"
        mongo.conflicts.insert_one(
            {
                "workspace_id": WORKSPACE,
                "project_id": PROJECT,
                "branch_id": "br_arch",
                "status": "open",
                "existing_entity_type": "project_decision",
                "existing_entity_id": "dec_primary_db",
            }
        )
        conflict = client.post(url, headers=headers, json={"query": "Which database did we choose?"}).json()
        assert conflict["status"] == "conflict" and not conflict["passages"]


def test_mcp_exposes_the_same_strict_evidence_path_as_rest() -> None:
    mongo = fixture_database()
    extension_origin = "chrome-extension://" + "a" * 32
    settings = Settings(app_env="test", mcp_allowed_extension_origins=extension_origin)
    app = create_app(settings=settings, db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:read")
    headers = {
        "Authorization": f"Bearer {token['access_token']}",
        "Accept": "application/json, text/event-stream",
    }
    with TestClient(app) as client:
        list_tools = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        untrusted_origin = "chrome-extension://" + "b" * 32
        denied = client.post("/mcp", headers={**headers, "Origin": untrusted_origin}, json=list_tools)
        assert denied.status_code == 403
        response = client.post(
            "/mcp",
            headers={**headers, "Origin": extension_origin},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "answer_from_memory",
                    "arguments": {
                        "params": {
                            "workspace_id": WORKSPACE,
                            "project_id": PROJECT,
                            "branch_id": "br_arch",
                            "query": "Which database did we choose?",
                        }
                    },
                },
            },
        )
        assert response.status_code == 200, response.text
        packet = next(
            json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
        )
        assert not packet["result"].get("isError"), packet
        result = packet["result"]["structuredContent"]
        assert result["status"] == "grounded" and result["passages"][0]["source_id"] == "dec_primary_db"
