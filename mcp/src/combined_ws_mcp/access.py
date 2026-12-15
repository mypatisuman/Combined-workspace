"""Shared bearer authentication, route identifiers, and artifact scope checks."""

from __future__ import annotations

from typing import Annotated, Any, cast

from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_db.errors import TenantIsolationError
from combined_ws_db.tenant_guard import TenantScope
from fastapi import HTTPException, Path, Request
from starlette.requests import HTTPConnection

from combined_ws_mcp.auth import (
    MongoOAuth2Service,
    OAuth2Service,
    OAuthError,
    VerifiedAccessToken,
)

ResourceId = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]


async def authenticate(
    request: HTTPConnection,
    write: bool,
    bearer_token: str | None = None,
) -> VerifiedAccessToken:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if bearer_token is not None:
        scheme, token = "Bearer", bearer_token
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "A Combined WS access token is required.")
    oauth = cast(OAuth2Service | MongoOAuth2Service, request.app.state.oauth)
    try:
        caller = await oauth.averify_access_token(token)
    except OAuthError as exc:
        if exc.status_code == 503:
            raise HTTPException(503, "The authorization service is temporarily unavailable.") from exc
        raise HTTPException(401, "Invalid or expired Combined WS access token.") from exc
    if "mcp:write" not in caller.scopes and (write or "mcp:read" not in caller.scopes):
        raise HTTPException(403, "The access token lacks the required scope.")
    return caller


async def authorize_project_artifacts(
    request: Request,
    workspace: str,
    project: str,
    write: bool,
) -> tuple[Any, TenantScope]:
    """Authorize caller for project-wide artifact access."""
    caller = await authenticate(request, write)
    db = request.app.state.artifact_db
    member = await db["workspace_members"].find_one(
        {"workspace_id": workspace, "user_id": caller.user_id, "status": "active"}
    )
    if not member:
        raise HTTPException(403, "Project access is required.")
    projects = member.get("allowed_project_ids")
    scope = TenantScope(
        caller.user_id,
        workspace,
        WorkspaceRole(member["role"]),
        frozenset(projects) if projects is not None else None,
    )
    try:
        scope.assert_project_allowed(project)
        if write:
            scope.assert_write_role()
    except TenantIsolationError as exc:
        raise HTTPException(403, "Project access is required.") from exc
    if member.get("allowed_branch_ids") is not None:
        raise HTTPException(403, "Project-wide access is required for project files.")
    if not await db["projects"].find_one({"workspace_id": workspace, "_id": project, "status": "active"}):
        raise HTTPException(404, "Active project not found.")
    return db, scope
