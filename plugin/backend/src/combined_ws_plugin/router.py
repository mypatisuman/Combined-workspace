"""Plugin and Chromium companion capability endpoints."""

from __future__ import annotations

from typing import cast

from combined_ws_contracts.enums import ProviderType
from combined_ws_core.config import Settings
from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter(tags=["plugin"])


class PluginCapabilitiesResponse(BaseModel):
    supported_providers: list[ProviderType]
    mcp_endpoint: str
    oauth_protected_resource: str
    oauth_authorization_server: str
    extension_origins_configured: int


@router.get("/api/v1/plugin/capabilities", response_model=PluginCapabilitiesResponse)
async def plugin_capabilities(request: Request) -> PluginCapabilitiesResponse:
    """Expose supported provider plugins, MCP discovery paths, and extension origin status."""
    settings = cast(Settings, request.app.state.settings)
    return PluginCapabilitiesResponse(
        supported_providers=[ProviderType.CHATGPT, ProviderType.CLAUDE, ProviderType.GEMINI],
        mcp_endpoint="/mcp",
        oauth_protected_resource="/.well-known/oauth-protected-resource",
        oauth_authorization_server="/.well-known/oauth-authorization-server",
        extension_origins_configured=len(settings.mcp_extension_origin_list),
    )
