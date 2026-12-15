"""HTTP middleware enforcing OAuth 2.1 Bearer auth on the Remote MCP endpoint."""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from combined_ws_mcp import MCPCallerContext, current_mcp_caller
from combined_ws_mcp.auth import MongoOAuth2Service, OAuth2Service, OAuthError


class McpAuthMiddleware(BaseHTTPMiddleware):
    """Protects `/mcp` as an OAuth 2.1 Resource Server (RFC 9728 / RFC 6750)."""

    def __init__(self, app, *, oauth_service: OAuth2Service | MongoOAuth2Service) -> None:
        super().__init__(app)
        self._oauth = oauth_service

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not (request.url.path == "/mcp" or request.url.path.startswith("/mcp/")):
            return await call_next(request)

        metadata_url = f"{self._oauth.issuer_url}/.well-known/oauth-protected-resource"
        auth_header = request.headers.get("authorization", "")
        if not auth_header.startswith("Bearer "):
            return JSONResponse(
                {"error": "unauthorized", "error_description": "Missing Bearer access token."},
                status_code=401,
                headers={
                    "WWW-Authenticate": f'Bearer realm="combined-ws-mcp", resource_metadata="{metadata_url}"'
                },
            )

        raw_token = auth_header[len("Bearer ") :].strip()
        try:
            verified = await self._oauth.averify_access_token(raw_token)
        except OAuthError as exc:
            return JSONResponse(
                {"error": exc.error, "error_description": exc.description},
                status_code=exc.status_code,
                headers={
                    "WWW-Authenticate": (
                        f'Bearer realm="combined-ws-mcp", error="{exc.error}", '
                        f'resource_metadata="{metadata_url}"'
                    )
                },
            )

        caller = MCPCallerContext(
            actor_user_id=verified.user_id,
            client_id=verified.client_id,
            scopes=verified.scopes,
            token_jti=verified.jti,
        )
        token_ctx = current_mcp_caller.set(caller)
        try:
            return await call_next(request)
        finally:
            current_mcp_caller.reset(token_ctx)
