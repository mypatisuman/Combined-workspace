"""Authentication and OAuth 2.1 services."""

from combined_ws_mcp.auth.mongo_oauth import MongoOAuth2Service
from combined_ws_mcp.auth.oauth import (
    SUPPORTED_SCOPES,
    OAuth2Service,
    OAuthError,
    VerifiedAccessToken,
    compute_pkce_s256_challenge,
)

__all__ = [
    "OAuth2Service",
    "MongoOAuth2Service",
    "OAuthError",
    "SUPPORTED_SCOPES",
    "VerifiedAccessToken",
    "compute_pkce_s256_challenge",
]
