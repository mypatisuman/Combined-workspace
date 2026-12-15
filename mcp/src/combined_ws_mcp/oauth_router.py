"""OAuth 2.1 Discovery, Dynamic Client Registration, PKCE Authorize, Token & Revoke routes."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from combined_ws_core.config import Settings
from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from combined_ws_mcp.auth import MongoOAuth2Service, OAuth2Service
from combined_ws_mcp.auth.oauth import OAuthError, validate_challenge, validate_scope
from combined_ws_mcp.gateway.rate_limit import RateLimitExceededError

router = APIRouter(tags=["oauth"])

_LOCAL_AUTH_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _account_authorization(request: Request) -> bool:
    settings = request.app.state.settings
    secret = settings.oauth_account_password_hash
    has_verifier = bool(secret and secret.get_secret_value())
    if not settings.oauth_account_user_id and not has_verifier:
        return False
    issuer = urlsplit(settings.oauth_issuer_url)
    if (
        not settings.oauth_account_user_id
        or not has_verifier
        or issuer.hostname != request.url.hostname
        or issuer.scheme != request.url.scheme
        or (issuer.scheme != "https" and issuer.hostname not in _LOCAL_AUTH_HOSTS)
        or (issuer.scheme != "https" and settings.app_env not in {"development", "test"})
    ):
        raise HTTPException(503, "Connector account authentication is misconfigured.")
    return True


def _verify_password(password: str, verifier: str) -> bool:
    try:
        salt_hex, digest_hex = verifier.split(":")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if len(salt) != 16 or len(expected) != 32:
            return False
        digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, dklen=32,
                               maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(digest, expected)
    except ValueError:
        return False


async def _verify_connector_account(request: Request, password: str) -> str:
    settings = cast(Settings, request.app.state.settings)
    origin = request.headers.get("origin")
    if origin and origin != settings.oauth_issuer_url.rstrip("/"):
        raise HTTPException(403, "Invalid consent form origin.")
    try:
        await request.app.state.connector_login_limit.acheck("connector-account")
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Too many sign-in attempts. Try again shortly.") from exc
    password_hash = settings.oauth_account_password_hash
    if password_hash is None:
        raise HTTPException(503, "Connector account authentication is misconfigured.")
    verifier = password_hash.get_secret_value()
    user_id = settings.oauth_account_user_id
    if len(password) > 1024 or not await asyncio.to_thread(_verify_password, password, verifier):
        raise HTTPException(401, "Invalid connector password.")
    db = request.app.state.artifact_db
    if db is None or not await db["users"].find_one({"_id": user_id, "is_active": True}):
        raise HTTPException(401, "The Combined WS account is unavailable.")
    return user_id


def _require_local_demo_authorization(request: Request) -> None:
    settings = request.app.state.settings
    issuer_host = urlsplit(settings.oauth_issuer_url).hostname
    if (
        _account_authorization(request)
        or settings.app_env not in {"development", "test"}
        or issuer_host not in _LOCAL_AUTH_HOSTS
        or request.url.hostname not in _LOCAL_AUTH_HOSTS
    ):
        raise HTTPException(
            status_code=503,
            detail="Account authentication must be configured before authorizing connectors.",
        )


class ClientRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    client_name: str = Field(default="MCP Client", min_length=1, max_length=200)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    scope: str | None = Field(default=None, max_length=500)
    token_endpoint_auth_method: str = Field(default="none", max_length=50)


class AuthorizeApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    client_id: str
    redirect_uri: str
    code_challenge: str
    code_challenge_method: str = "S256"
    scope: str = "mcp:read mcp:write"
    resource: str | None = None
    state: str | None = None
    user_id: str = Field(min_length=1)
    approve: bool = True


def _oauth(request: Request) -> OAuth2Service | MongoOAuth2Service:
    return cast(OAuth2Service | MongoOAuth2Service, request.app.state.oauth)


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def protected_resource_metadata(request: Request) -> dict[str, Any]:
    return _oauth(request).protected_resource_metadata()


@router.get("/.well-known/oauth-authorization-server")
async def authorization_server_metadata(request: Request) -> dict[str, Any]:
    return _oauth(request).authorization_server_metadata()


@router.post("/oauth/register", status_code=201)
async def register_client(request: Request, body: ClientRegistrationRequest) -> JSONResponse:
    service = _oauth(request)
    try:
        if isinstance(service, MongoOAuth2Service):
            address = request.client.host if request.client else "unknown"
            await request.app.state.connector_login_limit.acheck(f"connector-registration:{address}")
        rec = await service.aregister_client(
            client_name=body.client_name,
            redirect_uris=body.redirect_uris,
            scope=body.scope,
            token_endpoint_auth_method=body.token_endpoint_auth_method,
        )
        return JSONResponse(
            status_code=201,
            headers=_NO_STORE,
            content={
                "client_id": rec.client_id,
                "client_name": rec.client_name,
                "redirect_uris": rec.redirect_uris,
                "grant_types": rec.grant_types,
                "token_endpoint_auth_method": rec.token_endpoint_auth_method,
                "scope": rec.scope,
            },
        )
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Too many registration attempts. Try again shortly.") from exc
    except OAuthError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error, "error_description": exc.description},
        )


def _build_redirect_url(base_uri: str, params: dict[str, str | None]) -> str:
    split = urlsplit(base_uri)
    existing = parse_qsl(split.query, keep_blank_values=True)
    merged = existing + [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit((split.scheme, split.netloc, split.path, urlencode(merged), split.fragment))


def _render_consent_html(
    *,
    client_name: str,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str,
    scope: str,
    resource: str,
    state: str | None,
    default_user_id: str,
    account_mode: bool = False,
) -> str:
    esc = html.escape
    state_input = f'<input type="hidden" name="state" value="{esc(state)}" />' if state is not None else ""
    credentials = (
        '<label for="password">Combined WS connector password</label>'
        '<input id="password" name="password" type="password" autocomplete="current-password" />'
        if account_mode else
        '<label for="user_id">User ID</label>'
        f'<input id="user_id" name="user_id" type="text" value="{esc(default_user_id)}" required />'
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Combined WS — Authorize MCP Client</title>
  <style>
    body {{
      font-family: system-ui, sans-serif;
      max-width: 520px;
      margin: 48px auto;
      padding: 0 16px;
      color: #111827;
    }}
    .card {{ border: 1px solid #d1d5db; border-radius: 10px; padding: 24px; background: #ffffff; }}
    label {{ display: block; font-weight: 600; margin-top: 14px; font-size: 14px; }}
    input[type=text], input[type=password] {{
      width: 100%;
      box-sizing: border-box;
      padding: 8px 10px;
      margin-top: 6px;
      border: 1px solid #9ca3af;
      border-radius: 6px;
    }}
    .meta {{
      background: #f3f4f6;
      padding: 12px;
      border-radius: 6px;
      font-size: 13px;
      line-height: 1.5;
      margin-top: 12px;
      word-break: break-all;
    }}
    .actions {{ display: flex; gap: 12px; margin-top: 20px; }}
    button {{ padding: 10px 18px; border-radius: 6px; border: none; font-weight: 600; cursor: pointer; }}
    .approve {{ background: #111827; color: #ffffff; }}
    .deny {{ background: #e5e7eb; color: #111827; }}
  </style>
</head>
<body>
  <div class="card">
    <h2>Authorize Combined WS Access</h2>
    <p><strong>{esc(client_name)}</strong> requests access to your Combined WS MCP server.</p>
    <div class="meta">
      <div><strong>Client ID:</strong> {esc(client_id)}</div>
      <div><strong>Requested Scopes:</strong> {esc(scope)}</div>
      <div><strong>Resource:</strong> {esc(resource)}</div>
      <div><strong>Redirect URI:</strong> {esc(redirect_uri)}</div>
    </div>
    <form method="post" action="/oauth/authorize/consent">
      <input type="hidden" name="client_id" value="{esc(client_id)}" />
      <input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}" />
      <input type="hidden" name="code_challenge" value="{esc(code_challenge)}" />
      <input type="hidden" name="code_challenge_method" value="{esc(code_challenge_method)}" />
      <input type="hidden" name="scope" value="{esc(scope)}" />
      <input type="hidden" name="resource" value="{esc(resource)}" />
      {state_input}
      {credentials}
      <div class="actions">
        <button class="approve" type="submit" name="decision" value="approve">Approve</button>
        <button class="deny" type="submit" name="decision" value="deny">Deny</button>
      </div>
    </form>
  </div>
</body>
</html>"""


@router.get("/oauth/authorize", response_model=None)
async def authorize_info(
    request: Request,
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    response_type: str = Query("code"),
    code_challenge: str = Query(...),
    code_challenge_method: str = Query("S256"),
    scope: str | None = Query(None),
    resource: str | None = Query(None),
    state: str | None = Query(None),
    format: str | None = Query(None),
) -> Any:
    account_mode = _account_authorization(request)
    if not account_mode:
        _require_local_demo_authorization(request)
    if response_type != "code":
        raise HTTPException(status_code=400, detail="Only response_type=code is supported.")
    try:
        client = await _oauth(request).aresolve_client(client_id, redirect_uri=redirect_uri)
        validate_challenge(code_challenge, code_challenge_method)
        resolved_scope = validate_scope(scope if scope is not None else client.scope, client.scope)
    except OAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.description) from exc
    resolved_resource = _oauth(request).mcp_resource_url
    if resource is not None and resource.rstrip("/") != resolved_resource:
        raise HTTPException(400, "Requested resource does not match authorization.")
    accept = request.headers.get("accept", "")
    if "text/html" in accept and format != "json":
        cfg = getattr(request.app.state, "settings", None)
        env_name = getattr(cfg, "app_env", "development")
        default_user = "usr_alice" if env_name in {"development", "test"} else ""
        return HTMLResponse(
            content=_render_consent_html(
                client_name=client.client_name,
                client_id=client.client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                scope=resolved_scope,
                resource=resolved_resource,
                state=state,
                default_user_id=default_user,
                account_mode=account_mode,
            ),
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                # Keep the browser's Origin on the form POST and omit referrers to providers.
                "Referrer-Policy": "same-origin",
            },
        )
    return {
        "client_id": client.client_id,
        "client_name": client.client_name,
        "redirect_uri": redirect_uri,
        "code_challenge_method": code_challenge_method,
        "requested_scope": resolved_scope,
        "resource": resolved_resource,
        "state": state,
        "requires_consent": True,
    }


@router.post("/oauth/authorize/consent")
async def authorize_consent_form(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    code_challenge: str = Form(...),
    code_challenge_method: str = Form("S256"),
    scope: str | None = Form(None),
    resource: str | None = Form(None),
    state: str | None = Form(None),
    user_id: str = Form(""),
    password: str = Form(""),
    decision: str = Form("approve"),
) -> RedirectResponse:
    account_mode = _account_authorization(request)
    if not account_mode:
        _require_local_demo_authorization(request)
    svc = _oauth(request)
    try:
        client = await svc.aresolve_client(client_id, redirect_uri=redirect_uri)
    except OAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.description) from exc

    if decision != "approve":
        denied_url = _build_redirect_url(
            redirect_uri,
            {"error": "access_denied", "error_description": "User denied consent.", "state": state},
        )
        return RedirectResponse(url=denied_url, status_code=302)

    identity = await _verify_connector_account(request, password) if account_mode else user_id.strip()
    try:
        code = await svc.acreate_authorization_code(
            client_id=client_id,
            user_id=identity,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            scope=scope if scope is not None else client.scope,
            resource=resource,
        )
    except OAuthError as exc:
        if exc.status_code == 503:
            raise HTTPException(503, exc.description) from exc
        err_url = _build_redirect_url(
            redirect_uri,
            {"error": exc.error, "error_description": exc.description, "state": state},
        )
        return RedirectResponse(url=err_url, status_code=302)

    callback_url = _build_redirect_url(redirect_uri, {"code": code, "state": state})
    return RedirectResponse(url=callback_url, status_code=302)


@router.post("/oauth/authorize")
async def authorize_approve(request: Request, body: AuthorizeApprovalRequest) -> JSONResponse:
    _require_local_demo_authorization(request)
    if not body.approve:
        return JSONResponse(
            status_code=400,
            content={"error": "access_denied", "error_description": "User denied consent."},
        )
    try:
        code = await _oauth(request).acreate_authorization_code(
            client_id=body.client_id,
            user_id=body.user_id,
            redirect_uri=body.redirect_uri,
            code_challenge=body.code_challenge,
            code_challenge_method=body.code_challenge_method,
            scope=body.scope,
            resource=body.resource,
        )
        return JSONResponse(
            status_code=200,
            content={"code": code, "state": body.state, "redirect_uri": body.redirect_uri},
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error, "error_description": exc.description},
        )


@router.post("/oauth/token")
async def token_endpoint(
    request: Request,
    grant_type: str = Form(...),
    client_id: str = Form(...),
    code: str | None = Form(None),
    redirect_uri: str | None = Form(None),
    code_verifier: str | None = Form(None),
    refresh_token: str | None = Form(None),
    resource: str | None = Form(None),
    client_secret: str | None = Form(None),
) -> JSONResponse:
    svc = _oauth(request)
    try:
        if client_secret is not None or request.headers.get("authorization"):
            raise OAuthError("invalid_client", "Use a registered public client.", status_code=401)
        if grant_type == "authorization_code":
            if not code or not redirect_uri or not code_verifier:
                raise OAuthError("invalid_request", "code, redirect_uri, and code_verifier are required.")
            tokens = await svc.aexchange_authorization_code(
                code=code,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier,
                resource=resource,
            )
            return JSONResponse(status_code=200, headers=_NO_STORE, content=tokens)

        if grant_type == "refresh_token":
            if not refresh_token:
                raise OAuthError("invalid_request", "refresh_token is required.")
            tokens = await svc.arefresh_access_token(
                refresh_token=refresh_token, client_id=client_id, resource=resource,
            )
            return JSONResponse(status_code=200, headers=_NO_STORE, content=tokens)

        raise OAuthError("unsupported_grant_type", f"Unsupported grant_type '{grant_type}'.")
    except OAuthError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            headers=_NO_STORE,
            content={"error": exc.error, "error_description": exc.description},
        )


@router.post("/oauth/revoke")
async def revoke_endpoint(
    request: Request, token: str = Form(...), client_id: str | None = Form(None),
) -> JSONResponse:
    try:
        await _oauth(request).arevoke_token(token, client_id)
    except OAuthError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            headers=_NO_STORE,
            content={"error": exc.error, "error_description": exc.description},
        )
    return JSONResponse(status_code=200, headers=_NO_STORE, content={"revoked": True})
