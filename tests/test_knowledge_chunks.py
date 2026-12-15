"""Direct source extraction, summary invalidation, and reviewed alias routing."""

import asyncio
import hashlib

from combined_ws_api.main import create_app
from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_core.config import Settings
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_mcp.gateway.service import MCPGatewayService
from combined_ws_mcp.protocols import MCPCallerContext, RetrieveContextInput
from combined_ws_rag.knowledge_graph import KnowledgeGraph
from fastapi.testclient import TestClient
from test_knowledge_graph import PATH, PROJECT, WORKSPACE, fixture_database


def test_conversation_chunk_versions_and_consent_are_rechecked() -> None:
    mongo = fixture_database()
    conv_id = "conv_claude_backend"
    message = mongo.messages.find_one({"conversation_id": conv_id})
    mongo.messages.update_one(
        {"_id": message["_id"]},
        {
            "$set": {
                "content": "Orders API requires Stable ordering.",
                "captured_by_user_id": "usr_alice",
            }
        },
    )
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    path = f"{PATH}/br_backend_auth/conversations/{conv_id}/knowledge-chunks"
    with TestClient(app) as client:
        response = client.post(path, json={}, headers=headers)
        assert response.status_code == 200, response.text
        chunk = response.json()
        assert chunk["summary"] and chunk["claims"][0]["predicate"] == "requires"
        assert client.get(path, headers=headers).json() == [chunk]
        mongo.messages.insert_one(
            {
                **message,
                "_id": "new_revision",
                "revision": message["revision"] + 1,
                "content": "Orders API requires Cursor pagination.",
                "captured_by_user_id": "usr_alice",
            }
        )
        assert client.get(path, headers=headers).json() == []
        rebuilt = client.post(path, headers=headers, json={}).json()
        assert any(item["message_id"] == "new_revision" for item in rebuilt["summary"])
        mongo.consent_records.update_one({"_id": "cns_alice_claude"}, {"$set": {"granted": False}})
        assert client.get(path, headers=headers).json() == []
        assert client.post(path, headers=headers, json={}).json()["summary"] == []


def test_artifact_extraction_reads_the_document_and_rechecks_its_digest() -> None:
    mongo = fixture_database()
    content = b"Orders API uses Cursor pagination."
    artifact = {
        "_id": "art_text",
        "workspace_id": WORKSPACE,
        "project_id": PROJECT,
        "branch_id": None,
        "content_type": "text/plain",
        "s3_key": "test-only",
        "status": "active",
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    mongo.artifacts.insert_one(artifact)
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))

    class Store:
        async def get(self, key: str, limit: int) -> bytes:
            assert key == "test-only" and len(content) <= limit
            return content

    app.state.s3 = Store()
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    path = f"{PATH.rsplit('/', 1)[0]}/artifacts/art_text/knowledge-chunks"
    with TestClient(app) as client:
        response = client.post(path, json={}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["claims"][0]["predicate"] == "uses"
        assert client.get(path, headers=headers).json() == [response.json()]
        mongo.artifacts.update_one({"_id": "art_text"}, {"$set": {"sha256": "different"}})
        assert client.get(path, headers=headers).json() == []
        assert client.post(path, json={}, headers=headers).status_code == 409


def test_reviewed_alias_routes_to_current_evidence_under_a_different_name() -> None:
    mongo = fixture_database()
    mongo.memories.update_one(
        {"_id": "mem_backend_oauth"},
        {"$set": {"content": "Keyset pagination requires Stable ordering."}},
    )
    db = _MockAsyncDb(mongo)
    graph = KnowledgeGraph(db)  # type: ignore[arg-type]
    gateway = MCPGatewayService(db)  # type: ignore[arg-type]
    scope = TenantScope("usr_alice", WORKSPACE, WorkspaceRole.OWNER)
    caller = MCPCallerContext("usr_alice", "gemini_test", frozenset({"mcp:read"}), "test_jti")
    for branch in ("br_arch", "br_backend_auth"):
        asyncio.run(graph.rebuild(scope, PROJECT, branch, None, 25))

    def retrieve() -> dict:
        return asyncio.run(
            gateway.retrieve_context(
                caller,
                RetrieveContextInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id="br_frontend",
                    graph_routing=True,
                    handoff_memory_id="mem_arch_mongo",
                    query="Continue the same approach",
                ),
            )
        )

    assert retrieve()["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1}
    arch = mongo.knowledge_graph_projections.find_one({"source_id": "mem_arch_mongo"})
    backend = mongo.knowledge_graph_projections.find_one({"source_id": "mem_backend_oauth"})
    payload = {
        "alias": {
            "node_id": backend["claims"][0]["subject_id"],
            "source_id": backend["source_id"],
            "source_version": 1,
        },
        "canonical": {
            "node_id": arch["claims"][0]["object_id"],
            "source_id": arch["source_id"],
            "source_version": 1,
        },
    }
    app = create_app(settings=Settings(app_env="test"), db_override=db)
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    path = f"{PATH.rsplit('/', 1)[0]}/knowledge-graph/aliases"
    with TestClient(app) as client:
        approved = client.post(path, json=payload, headers=headers)
        assert approved.status_code == 200, approved.text
        assert len(client.get(path, headers=headers).json()) == 1
        assert retrieve()["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1, "mem_backend_oauth": 1}
        mongo.memories.update_one({"_id": "mem_backend_oauth"}, {"$inc": {"version": 1}})
        assert client.get(path, headers=headers).json() == []
        assert retrieve()["contexts"][0]["memory_versions"] == {"mem_arch_mongo": 1}
