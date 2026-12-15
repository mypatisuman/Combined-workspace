from unittest.mock import Mock

import httpx
import pytest
from combined_ws_mcp.auth import OAuthError
from combined_ws_mcp.connector_pilot import PilotOAuth, restrict_routes
from combined_ws_mcp.connector_pilot_ngrok import UPSTREAM, discover_origin, wait_for_public_pilot
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient


@pytest.mark.parametrize("callback", [
    "https://chatgpt.com/connector/oauth/example-callback",
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://claude.ai/api/mcp/auth_callback",
    "https://oauth-redirect-sandbox.googleusercontent.com/r/example-app",
])
def test_pilot_registers_provider_callbacks_with_pkce(callback: str) -> None:
    oauth = PilotOAuth(issuer_url="https://pilot.example", signing_secret="s" * 48)
    client = oauth.register_client(client_name="Provider", redirect_uris=[callback])
    assert oauth.resolve_client(client.client_id, callback) == client
    assert oauth.authorization_server_metadata()["token_endpoint_auth_methods_supported"] == ["none"]


def test_pilot_rejects_unregistered_clients_and_nonprovider_redirects() -> None:
    oauth = PilotOAuth(issuer_url="https://pilot.example", signing_secret="s" * 48)
    with pytest.raises(OAuthError):
        oauth.resolve_client("https://unverified.example/client.json", "https://unverified.example/return")
    for callback in (
        "https://chatgpt.com.evil.example/connector/oauth/callback",
        "https://chatgpt.com@unverified.example/connector/oauth/callback",
        "http://claude.ai/api/mcp/auth_callback",
    ):
        with pytest.raises(OAuthError):
            oauth.register_client(client_name="Invalid provider", redirect_uris=[callback])


def test_pilot_only_exposes_oauth_and_mcp_routes_over_configured_https() -> None:
    origin = "https://pilot.example"
    app = FastAPI()

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.api_route("/mcp", methods=["GET", "POST"])
    def mcp() -> Response:
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})

    with TestClient(restrict_routes(app, origin), base_url=origin) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/docs").status_code == 404
        assert client.post("/oauth/authorize").status_code == 404
        assert client.get("http://pilot.example/healthz").status_code == 400
        assert client.get("https://invalid.example/healthz").status_code == 400
        assert "Connect Combined WS" in client.get("/").text
        assert client.get("/favicon.ico").status_code == 204
        navigation = {"Accept": "text/html", "Sec-Fetch-Mode": "navigate"}
        browser = client.get("/mcp?utm_source=chatgpt.com", headers=navigation)
        assert browser.status_code == 200 and f"{origin}/mcp" in browser.text
        assert browser.headers["cache-control"] == "no-store"
        assert client.get("/mcp").headers["www-authenticate"] == "Bearer"
        assert client.get("/mcp", headers={**navigation, "Mcp-Session-Id": "session"}).status_code == 401
        assert client.get("/mcp", headers={**navigation, "Authorization": "Bearer token"}).status_code == 401
        assert client.post("/mcp", headers=navigation).status_code == 401
        assert client.get("https://invalid.example/", headers=navigation).status_code == 400


def test_handoff_desktop_routes_only_use_the_separate_loopback_listener() -> None:
    app = FastAPI()
    route = "/api/v1/workspaces/ws/projects/proj/branches/main/handoffs/review"

    @app.post(route)
    def review() -> Response:
        return Response(status_code=401)

    origin = "https://pilot.example"
    serving = restrict_routes(app, origin, desktop=True)
    with TestClient(serving, base_url=origin) as public:
        assert public.post(route).status_code == 404
        assert public.post(route, headers={"Host": "127.0.0.1:8000"}).status_code == 404
    with TestClient(serving, base_url="http://127.0.0.1:8000") as desktop:
        assert desktop.post(route).status_code == 401
        assert desktop.post("/mcp").status_code == 404
        assert desktop.get("/docs").status_code == 404
        assert desktop.post(route, headers={"Host": "pilot.example"}).status_code == 404


def test_stable_tunnel_readiness_requires_current_oauth_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    origin = "https://pilot.example"
    issuers = iter(["https://stale.example", origin])
    metadata_tried = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"service": "combined-ws", "status": "ok"})
        issuer = next(issuers)
        metadata_tried.append(issuer)
        return httpx.Response(200, json={"resource": f"{issuer}/mcp", "authorization_servers": [issuer]})

    client = httpx.Client(base_url=origin, transport=httpx.MockTransport(respond))
    monkeypatch.setattr("combined_ws_mcp.connector_pilot_ngrok.httpx.Client", lambda **_: client)
    monkeypatch.setattr("combined_ws_mcp.connector_pilot_ngrok.time.sleep", lambda _: None)
    alive = Mock()
    alive.poll.return_value = None
    wait_for_public_pilot(origin, alive, alive)
    assert metadata_tried == ["https://stale.example", origin]


def test_automatic_tunnel_discovery_uses_only_the_pilot_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "combined-ws-pilot-test"
    origin = "https://my-account.ngrok-free.dev"

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/endpoints"
        return httpx.Response(200, json={"endpoints": [
            {"name": "other", "url": "https://unrelated.example", "upstream": {"url": UPSTREAM}},
            {"name": name, "url": "https://wrong.example", "upstream": {"url": "http://127.0.0.1:8000"}},
            {"name": name, "url": origin, "upstream": {"url": UPSTREAM}},
        ]})

    client = httpx.Client(base_url="http://127.0.0.1:4040", transport=httpx.MockTransport(respond))
    monkeypatch.setattr("combined_ws_mcp.connector_pilot_ngrok.httpx.Client", lambda **_: client)
    alive = Mock()
    alive.poll.return_value = None
    assert discover_origin(alive, name) == origin
