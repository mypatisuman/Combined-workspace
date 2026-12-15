from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.dev_server import _MockAsyncDb
from fastapi.testclient import TestClient
from test_knowledge_graph import fixture_database


def test_plugin_capabilities_reports_providers_and_extension_origins() -> None:
    mongo = fixture_database()
    app = create_app(
        settings=Settings(
            app_env="test",
            mcp_allowed_extension_origins="chrome-extension://" + ("a" * 32),
        ),
        db_override=_MockAsyncDb(mongo),
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/plugin/capabilities")
        assert response.status_code == 200
        payload = response.json()
        assert payload["supported_providers"] == ["chatgpt", "claude", "gemini"]
        assert payload["mcp_endpoint"] == "/mcp"
        assert payload["extension_origins_configured"] == 1


def test_desktop_project_link_creates_deterministic_workspace_and_project() -> None:
    mongo = fixture_database()
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="desktop", scope="mcp:write")
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/desktop/project-link",
            json={"local_id": "proj-local-1", "name": "Desktop Alpha"},
            headers=headers,
        )
        assert first.status_code == 200, first.text
        second = client.post(
            "/api/v1/desktop/project-link",
            json={"local_id": "proj-local-1", "name": "Desktop Alpha"},
            headers=headers,
        )
        assert second.status_code == 200
        assert first.json() == second.json()
        assert first.json()["workspace"].startswith("ws_desktop_")
        assert first.json()["project"].startswith("proj_desktop_")
