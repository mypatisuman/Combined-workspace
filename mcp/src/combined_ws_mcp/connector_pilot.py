"""Run and verify an isolated Combined WS OAuth/MCP pilot."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sys
from contextlib import ExitStack
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import uvicorn
from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_db.handoff_indexes import ensure_handoff_collection
from dotenv import dotenv_values
from pydantic import SecretStr
from pymongo import MongoClient
from pymongo.uri_parser import parse_uri
from starlette.datastructures import Headers
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from combined_ws_mcp.auth import OAuth2Service, OAuthError, compute_pkce_s256_challenge
from combined_ws_mcp.auth.oauth import OAuthClientRecord
from scripts.seed.seed_demo import seed_demo

PORT = 8128
LOCAL_ORIGIN = f"http://127.0.0.1:{PORT}"
DESKTOP_PORT = 8000
ACCOUNT = "usr_alice"
GOOGLE_CALLBACKS = {
    "oauth-redirect.googleusercontent.com",
    "oauth-redirect-sandbox.googleusercontent.com",
    "oauth-redirect-test.googleusercontent.com",
}
PILOT_ROUTES = {
    "/mcp",
    "/healthz",
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/oauth/register",
    "/oauth/token",
    "/oauth/revoke",
    "/oauth/authorize/consent",
}


class PilotOAuth(OAuth2Service):
    def authorization_server_metadata(self) -> dict[str, Any]:
        return {
            **super().authorization_server_metadata(),
            "client_id_metadata_document_supported": False,
            "token_endpoint_auth_methods_supported": ["none"],
        }

    def register_client(
        self,
        *,
        client_name: str,
        redirect_uris: list[str],
        scope: str | None = None,
        token_endpoint_auth_method: str = "none",
    ) -> OAuthClientRecord:
        if token_endpoint_auth_method != "none":
            raise OAuthError("invalid_client_metadata", "The pilot uses public clients with PKCE.")
        if not redirect_uris or len(redirect_uris) > 10 or not all(map(self.allowed_redirect, redirect_uris)):
            raise OAuthError("invalid_redirect_uri", "Use an approved provider callback URL.")
        return super().register_client(
            client_name=client_name,
            redirect_uris=redirect_uris,
            scope=scope,
            token_endpoint_auth_method=token_endpoint_auth_method,
        )

    def resolve_client(self, client_id: str, redirect_uri: str | None = None) -> OAuthClientRecord:
        if not client_id.startswith("cws_cli_"):
            raise OAuthError("invalid_client", "Register this MCP client using dynamic client registration.")
        return super().resolve_client(client_id, redirect_uri)

    def allowed_redirect(self, uri: str) -> bool:
        if uri == f"{self.issuer_url}/oauth/pilot-callback":
            return True
        try:
            target = urlsplit(uri)
            if (
                target.scheme != "https"
                or target.port not in (None, 443)
                or target.username is not None
                or target.fragment
                or target.query
            ):
                return False
        except ValueError:
            return False
        if target.hostname == "chatgpt.com":
            return target.path == "/connector_platform_oauth_redirect" or bool(
                re.fullmatch(r"/connector/oauth/[A-Za-z0-9_-]+", target.path)
            )
        if target.hostname == "claude.ai":
            return target.path == "/api/mcp/auth_callback"
        return target.hostname in GOOGLE_CALLBACKS and bool(
            re.fullmatch(r"/[ra]/[A-Za-z0-9_.-]+", target.path)
        )


def pilot_config() -> Path:
    return (
        Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".local" / "state"))
        / "CombinedWS"
        / "pilot.json"
    )


def read_config() -> dict[str, str]:
    path = pilot_config()
    if not path.is_file():
        raise SystemExit("Initialize the pilot first with connector_pilot init.")
    config = json.loads(path.read_text(encoding="utf-8"))
    if not re.fullmatch(r"combined_ws_connector_pilot_[0-9a-f]{12}", config["database"]):
        raise SystemExit("The pilot database name is invalid.")
    return {"database": config["database"], "password": config["password"]}


def initialize() -> None:
    path = pilot_config()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
        ) as file:
            json.dump(
                {
                    "database": "combined_ws_connector_pilot_" + secrets.token_hex(6),
                    "password": secrets.token_urlsafe(24),
                },
                file,
            )
    except FileExistsError:
        pass
    print(f"Pilot configuration ready at {path}")


def local_mongo_uri() -> str:
    root = Path(__file__).resolve().parents[3]
    uri = dotenv_values(root / ".env", interpolate=False).get("MONGODB_URI")
    if not uri:
        uri = "mongodb://127.0.0.1:27017/?directConnection=true"
    try:
        if not uri.startswith("mongodb://"):
            raise ValueError
        options = parse_uri(uri)
        if (
            len(options["nodelist"]) != 1
            or options["nodelist"][0][0] not in {"localhost", "127.0.0.1", "::1"}
            or options["options"].get("directConnection") is not True
        ):
            raise ValueError
    except Exception:
        raise SystemExit(
            "Use a loopback MongoDB URI with directConnection=true for the isolated pilot."
        ) from None
    return uri


def validate_origin(origin: str) -> str:
    parsed = urlsplit(origin)
    if origin == LOCAL_ORIGIN:
        return origin
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.netloc != parsed.hostname
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise SystemExit("Use an HTTPS origin without a path or port, or use the default loopback origin.")
    return origin.rstrip("/")


def restrict_routes(app: ASGIApp, origin: str, *, desktop: bool = False) -> ASGIApp:
    parsed = urlsplit(origin)
    page = HTMLResponse(
        f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Combined WS connector pilot</title>
<style>
  :root {{ color-scheme: light dark; font: 16px/1.6 system-ui, sans-serif; }}
  main {{ max-width: 42rem; margin: 12vh auto; padding: 0 1.25rem; }}
  h1 {{ line-height: 1.2; }}
  code {{ overflow-wrap: anywhere; }}
</style>
</head>
<body><main>
<h1>Connect Combined WS</h1>
<p>Paste this MCP server URL into the connector setup in ChatGPT, Claude, or Gemini.</p>
<p><code>{escape(origin)}/mcp</code></p>
<p>Choose OAuth and Dynamic Client Registration if prompted. Your provider opens the sign-in page.</p>
<ul>
<li><a href="https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt">
ChatGPT setup</a></li>
<li><a href="https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp">
Claude setup</a></li>
<li><a href="https://support.google.com/gemini/answer/17209137?hl=en">Gemini setup</a></li>
</ul>
</main></body></html>""",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; frame-ancestors 'none'"
            ),
            "Referrer-Policy": "no-referrer",
            "Vary": "Accept, Sec-Fetch-Mode, Authorization, MCP-Protocol-Version, Mcp-Session-Id",
        },
    )

    async def pilot_app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] == "http":
            path, method = scope["path"], scope["method"]
            if desktop and tuple(scope.get("server") or ()) == ("127.0.0.1", DESKTOP_PORT):
                host = Headers(scope=scope).get("host")
                desktop_read = method == "GET" and path in {"/healthz", "/api/v1/desktop/chat-targets"}
                desktop_write = method == "POST" and re.fullmatch(
                    r"/api/v1/workspaces/[a-zA-Z0-9_-]+/projects/[a-zA-Z0-9_-]+/"
                    r"branches/[a-zA-Z0-9_-]+/(?:handoffs(?:/(?:drafts|resume|review))?|new-chat|answer-from-memory)",
                    path,
                )
                if host == f"127.0.0.1:{DESKTOP_PORT}" and scope["scheme"] == "http" and (
                    desktop_read or desktop_write
                ):
                    await app(scope, receive, send)
                else:
                    await JSONResponse({"detail": "Not found"}, 404)(scope, receive, send)
                return
            if scope["scheme"] != parsed.scheme:
                await JSONResponse({"detail": "Use the pilot's configured origin."}, 400)(
                    scope, receive, send
                )
                return
            if path == "/favicon.ico" and method in {"GET", "HEAD"}:
                await Response(status_code=204)(scope, receive, send)
                return
            if method == "GET" and path in {"/", "/mcp"}:
                headers = Headers(scope=scope)
                browser = (
                    headers.get("sec-fetch-mode") == "navigate"
                    and "text/html" in headers.get("accept", "")
                    and not {"authorization", "mcp-protocol-version", "mcp-session-id"}.intersection(headers)
                )
                if path == "/" or browser:
                    await page(scope, receive, send)
                    return
            if path not in PILOT_ROUTES and (path, method) != ("/oauth/authorize", "GET"):
                await JSONResponse({"detail": "Not found"}, 404)(scope, receive, send)
                return
        await app(scope, receive, send)

    hosts = {parsed.hostname or "127.0.0.1"}
    if desktop:
        hosts.add("127.0.0.1")
    return TrustedHostMiddleware(pilot_app, allowed_hosts=sorted(hosts))


def run(origin: str, *, port: int = PORT, desktop: bool = False) -> None:
    config = read_config()
    uri = local_mongo_uri()
    mongo: MongoClient[dict[str, Any]]
    with MongoClient(uri, serverSelectionTimeoutMS=3000) as mongo:
        database = mongo[config["database"]]  # type: ignore[var-annotated]
        if not database["users"].find_one({"_id": ACCOUNT}):
            seed_demo(database)
        ensure_handoff_collection(database)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        config["password"].encode(), salt=salt, n=32768, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024
    )
    signing_secret = secrets.token_urlsafe(48)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        app_env="test" if origin == LOCAL_ORIGIN else "staging",
        log_level="WARNING",
        app_secret_key=SecretStr(signing_secret),
        oauth_issuer_url=origin,
        oauth_account_user_id=ACCOUNT,
        oauth_account_password_hash=SecretStr(f"{salt.hex()}:{digest.hex()}"),
        mcp_public_domain=urlsplit(origin).netloc,
        mongodb_uri=SecretStr(uri),
        mongodb_db_name=config["database"],
        mongodb_require_replica_set=False,
        mongodb_replica_keyword_reads=False,
        rag_mongodb_search_enabled=False,
        rag_cache_enabled=False,
        rag_openai_embedding_version=None,
        agent_openai_planner_model=None,
        agent_openai_answer_model=None,
        knowledge_graph_extraction_model=None,
        distributed_rate_limit_enabled=False,
        cors_origins="",
        envelope_master_key_b64=SecretStr(base64.b64encode(secrets.token_bytes(32)).decode()),
        s3_endpoint_url="http://127.0.0.1:1",
        s3_access_key_id=SecretStr("pilot-unused"),
        s3_secret_access_key=SecretStr(secrets.token_urlsafe(24)),
    )
    oauth = PilotOAuth(issuer_url=origin, signing_secret=signing_secret)
    app = restrict_routes(create_app(settings=settings, oauth_service=oauth), origin, desktop=desktop)
    print(f"Combined WS isolated connector pilot: {origin}/mcp", flush=True)
    server_config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        proxy_headers=origin != LOCAL_ORIGIN,
        forwarded_allow_ips="127.0.0.1",
        access_log=False,
    )
    if not desktop:
        uvicorn.Server(server_config).run()
        return
    with ExitStack() as stack:
        listeners = [stack.enter_context(socket.socket()) for _ in range(2)]
        for listener, address in zip(listeners, (port, DESKTOP_PORT), strict=True):
            listener.bind(("127.0.0.1", address))
        print(f"Electron handoff API: http://127.0.0.1:{DESKTOP_PORT}", flush=True)
        if sys.stdout.isatty():
            token = oauth.issue_tokens(
                user_id=ACCOUNT, client_id="combined-ws-pilot-desktop", scope="mcp:read mcp:write",
            )
            print("Pilot access token for Electron’s shared-memory connection:", flush=True)
            print(token["access_token"], flush=True)
        uvicorn.Server(server_config).run(sockets=listeners)


def verify(origin: str) -> None:
    resource = f"{origin}/mcp"
    with httpx.Client(
        base_url=origin, timeout=18, trust_env=False,
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        discovery = client.get("/.well-known/oauth-protected-resource/mcp").raise_for_status().json()
        assert discovery["resource"] == resource and discovery["authorization_servers"] == [origin]
        server = client.get("/.well-known/oauth-authorization-server").raise_for_status().json()
        assert server["issuer"] == origin and server["registration_endpoint"] == f"{origin}/oauth/register"
        assert client.get("/docs").status_code == 404
        browser = client.get("/mcp?utm_source=chatgpt.com", headers={
            "Accept": "text/html", "Sec-Fetch-Mode": "navigate",
        })
        assert browser.status_code == 200 and "Connect Combined WS" in browser.text
        assert client.get("/favicon.ico").status_code == 204
        anonymous = client.get("/mcp", headers={"Accept": "text/event-stream"})
        assert anonymous.status_code == 401 and "resource_metadata=" in anonymous.headers["www-authenticate"]
        callback = f"{origin}/oauth/pilot-callback"
        invalid = client.post("/oauth/register", json={"redirect_uris": ["https://example.net/callback"]})
        assert invalid.status_code == 400
        registered = (
            client.post(
                "/oauth/register",
                json={
                    "client_name": "Combined WS pilot check",
                    "redirect_uris": [callback],
                    "token_endpoint_auth_method": "none",
                },
            )
            .raise_for_status()
            .json()
        )
        verifier = secrets.token_urlsafe(48)
        form = {
            "client_id": registered["client_id"],
            "redirect_uri": callback,
            "code_challenge": compute_pkce_s256_challenge(verifier),
            "code_challenge_method": "S256",
            "scope": "mcp:read mcp:write",
            "resource": resource,
            "state": secrets.token_urlsafe(20),
        }
        page = client.get("/oauth/authorize", params=form, headers={"Accept": "text/html"}).raise_for_status()
        assert 'type="password"' in page.text and 'name="user_id"' not in page.text
        assert page.headers["referrer-policy"] == "same-origin"
        consent_url = "/oauth/authorize/consent"
        for invalid_origin in ("null", "https://unrelated.example"):
            rejected = client.post(consent_url, data=form, headers={"Origin": invalid_origin})
            assert rejected.status_code == 403
        browser_headers = {"Origin": origin}
        denied = client.post(consent_url, data={**form, "password": "wrong"}, headers=browser_headers)
        assert denied.status_code == 401
        approved = client.post(
            consent_url, data={**form, "password": read_config()["password"]}, headers=browser_headers,
        )
        assert approved.status_code == 302
        result = parse_qs(urlsplit(approved.headers["location"]).query)
        assert result["state"] == [form["state"]]
        tokens = (
            client.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": registered["client_id"],
                    "redirect_uri": callback,
                    "code": result["code"][0],
                    "code_verifier": verifier,
                    "resource": resource,
                },
            )
            .raise_for_status()
            .json()
        )
        headers = {
            "Authorization": f"Bearer {tokens['access_token']}",
            "Accept": "application/json, text/event-stream",
        }
        initialized = rpc(
            client,
            headers,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "combined-ws-connector-pilot", "version": "1"},
            },
        )
        headers["MCP-Protocol-Version"] = initialized["protocolVersion"]
        tools = rpc(client, headers, "tools/list", {})["tools"]
        assert {"list_workspaces", "get_memory", "propose_memory"} <= {item["name"] for item in tools}
        workspace = rpc(client, headers, "tools/call", {"name": "list_workspaces", "arguments": {}})
        assert not workspace.get("isError") and "ws_demo_org" in json.dumps(workspace)
        memory = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "get_memory",
                "arguments": {
                    "params": {"workspace_id": "ws_demo_org", "memory_id": "mem_arch_mongo"},
                },
            },
        )
        assert not memory.get("isError") and "MongoDB" in json.dumps(memory)
        refreshed = (
            client.post(
                "/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "client_id": registered["client_id"],
                    "refresh_token": tokens["refresh_token"],
                    "resource": resource,
                },
            )
            .raise_for_status()
            .json()
        )
        assert refreshed["refresh_token"] != tokens["refresh_token"]
        for token in (tokens["access_token"], refreshed["access_token"], refreshed["refresh_token"]):
            client.post("/oauth/revoke", data={"token": token}).raise_for_status()
        assert client.get("/mcp", headers=headers).status_code == 401
    print(f"PASS {origin}/mcp: OAuth, MCP tools, seeded memory, refresh and revocation")


def rpc(client: httpx.Client, headers: dict[str, str], method: str, params: dict[str, Any]) -> dict[str, Any]:
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        },
    ).raise_for_status()
    if "text/event-stream" in response.headers.get("content-type", ""):
        message = next(
            json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
        )
    else:
        message = response.json()
    return dict(message["result"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "run", "verify", "show-password"))
    parser.add_argument("--origin", default=LOCAL_ORIGIN)
    parser.add_argument("--port", type=int, default=PORT, help="Loopback listen port for a public pilot")
    parser.add_argument("--desktop", action="store_true", help="Also enable the loopback-only handoff API")
    args = parser.parse_args()
    if args.command == "init":
        initialize()
    elif args.command == "show-password":
        print(read_config()["password"])
    else:
        origin = validate_origin(args.origin)
        if args.command == "run":
            if not 1024 <= args.port <= 65535 or (origin == LOCAL_ORIGIN and args.port != PORT):
                parser.error("Use the default loopback port or an unprivileged port with a public origin.")
            if args.desktop and args.port == DESKTOP_PORT:
                parser.error("Use separate ports for MCP ingress and the local Electron API.")
            run(origin, port=args.port, desktop=args.desktop)
        else:
            verify(origin)


if __name__ == "__main__":
    main()
