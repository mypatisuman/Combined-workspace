"""OAuth 2.1 Authorization & Resource Server service for Remote MCP and Extension auth."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import jwt
from jwt import InvalidTokenError

SUPPORTED_SCOPES: tuple[str, ...] = (
    "mcp:read",
    "mcp:write",
    "workspace:read",
    "workspace:write",
    "offline_access",
)

_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


def validate_registration(
    redirect_uris: list[str], token_endpoint_auth_method: str, *, allow_loopback: bool,
) -> None:
    if token_endpoint_auth_method != "none" or not 1 <= len(redirect_uris) <= 10:
        raise OAuthError("invalid_client_metadata", "Register a public client with one to ten redirect URIs.")
    for uri in redirect_uris:
        try:
            parsed = urlsplit(uri)
            loopback = allow_loopback and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            valid = (
                len(uri) <= 2048
                and not any(ch.isspace() or ch == "\\" or ord(ch) < 32 for ch in uri)
                and parsed.port != 0
                and bool(parsed.hostname)
                and parsed.username is None
                and not parsed.fragment
                and (parsed.scheme == "https" or (loopback and parsed.scheme == "http"))
            )
        except ValueError:
            valid = False
        if not valid or "#" in uri:
            raise OAuthError("invalid_redirect_uri", "Register a valid HTTPS callback URL.")


def validate_scope(scope: str, allowed: str | None = None) -> str:
    requested = set(scope.split())
    supported = set(SUPPORTED_SCOPES) if allowed is None else set(allowed.split())
    if not requested or requested - supported:
        raise OAuthError("invalid_scope", "The requested scopes are unsupported or were never registered.")
    return " ".join(sorted(requested))


def validate_challenge(challenge: str, method: str) -> None:
    if method != "S256" or not _CHALLENGE.fullmatch(challenge):
        raise OAuthError("invalid_request", "A valid PKCE S256 code challenge is required.")


def challenge_for_verifier(verifier: str) -> str:
    if not _VERIFIER.fullmatch(verifier):
        raise OAuthError("invalid_grant", "Invalid PKCE code verifier.")
    return compute_pkce_s256_challenge(verifier)


class OAuthError(Exception):
    """Structured OAuth 2.1 error mapped to RFC 6749/6750 error codes."""

    def __init__(self, error: str, description: str, status_code: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code


@dataclass
class OAuthClientRecord:
    client_id: str
    client_name: str
    redirect_uris: list[str]
    grant_types: list[str] = field(default_factory=lambda: ["authorization_code", "refresh_token"])
    token_endpoint_auth_method: str = "none"
    scope: str = "mcp:read mcp:write"


@dataclass
class AuthorizationCodeRecord:
    code: str
    client_id: str
    user_id: str
    redirect_uri: str
    code_challenge: str
    code_challenge_method: str
    scope: str
    resource: str | None
    expires_at: datetime
    used: bool = False


@dataclass
class RefreshTokenRecord:
    token_hash: str
    client_id: str
    user_id: str
    scope: str
    resource: str | None
    expires_at: datetime
    revoked: bool = False


@dataclass(frozen=True)
class VerifiedAccessToken:
    user_id: str
    client_id: str
    scopes: frozenset[str]
    jti: str
    resource: str | None


def compute_pkce_s256_challenge(code_verifier: str) -> str:
    """Compute RFC 7636 S256 code challenge from a code_verifier."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class OAuth2Service:
    """OAuth 2.1 Authorization & Resource Server supporting PKCE S256, DCR, and RFC 8707."""

    def __init__(
        self,
        *,
        issuer_url: str,
        signing_secret: str,
        access_ttl_seconds: int = 900,
        refresh_ttl_seconds: int = 86400 * 14,
    ) -> None:
        self._issuer = issuer_url.rstrip("/")
        self._secret = signing_secret
        self._access_ttl = access_ttl_seconds
        self._refresh_ttl = refresh_ttl_seconds
        self._clients: dict[str, OAuthClientRecord] = {}
        self._codes: dict[str, AuthorizationCodeRecord] = {}
        self._refresh_tokens: dict[str, RefreshTokenRecord] = {}
        self._revoked_jtis: set[str] = set()

    async def aregister_client(self, **kwargs: Any) -> OAuthClientRecord:
        return self.register_client(**kwargs)

    async def aresolve_client(self, client_id: str, redirect_uri: str | None = None) -> OAuthClientRecord:
        return self.resolve_client(client_id, redirect_uri)

    async def acreate_authorization_code(self, **kwargs: Any) -> str:
        return self.create_authorization_code(**kwargs)

    async def aexchange_authorization_code(self, **kwargs: Any) -> dict[str, Any]:
        return self.exchange_authorization_code(**kwargs)

    async def arefresh_access_token(self, **kwargs: Any) -> dict[str, Any]:
        return self.refresh_access_token(**kwargs)

    async def arevoke_token(self, token: str, client_id: str | None = None) -> None:
        self.revoke_token(token, client_id)

    async def averify_access_token(self, token: str) -> VerifiedAccessToken:
        return self.verify_access_token(token)

    @property
    def issuer_url(self) -> str:
        return self._issuer

    @property
    def mcp_resource_url(self) -> str:
        return f"{self._issuer}/mcp"

    def protected_resource_metadata(self) -> dict[str, Any]:
        """RFC 9728 OAuth 2.0 Protected Resource Metadata."""
        return {
            "resource": self.mcp_resource_url,
            "authorization_servers": [self._issuer],
            "scopes_supported": list(SUPPORTED_SCOPES),
            "bearer_methods_supported": ["header"],
        }

    def authorization_server_metadata(self) -> dict[str, Any]:
        """RFC 8414 OAuth 2.0 Authorization Server Metadata."""
        return {
            "issuer": self._issuer,
            "authorization_endpoint": f"{self._issuer}/oauth/authorize",
            "token_endpoint": f"{self._issuer}/oauth/token",
            "registration_endpoint": f"{self._issuer}/oauth/register",
            "revocation_endpoint": f"{self._issuer}/oauth/revoke",
            "scopes_supported": list(SUPPORTED_SCOPES),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "client_id_metadata_document_supported": False,
        }

    def register_client(
        self,
        *,
        client_name: str,
        redirect_uris: list[str],
        scope: str | None = None,
        token_endpoint_auth_method: str = "none",
    ) -> OAuthClientRecord:
        validate_registration(redirect_uris, token_endpoint_auth_method, allow_loopback=True)
        client_id = f"cws_cli_{uuid4().hex[:16]}"
        record = OAuthClientRecord(
            client_id=client_id,
            client_name=client_name,
            redirect_uris=list(redirect_uris),
            token_endpoint_auth_method=token_endpoint_auth_method,
            scope=validate_scope(scope if scope is not None else "mcp:read mcp:write"),
        )
        self._clients[client_id] = record
        return record

    def resolve_client(self, client_id: str, redirect_uri: str | None = None) -> OAuthClientRecord:
        """Look up a registered public client and verify its exact callback."""
        client = self._clients.get(client_id)
        if client is not None:
            if redirect_uri and redirect_uri not in client.redirect_uris:
                raise OAuthError("invalid_request", "redirect_uri does not match registered client.")
            return client

        raise OAuthError("invalid_client", "Unknown OAuth client.", status_code=401)

    def create_authorization_code(
        self,
        *,
        client_id: str,
        user_id: str,
        redirect_uri: str,
        code_challenge: str,
        code_challenge_method: str,
        scope: str = "mcp:read mcp:write",
        resource: str | None = None,
    ) -> str:
        client = self.resolve_client(client_id, redirect_uri=redirect_uri)
        validate_challenge(code_challenge, code_challenge_method)
        scope = validate_scope(scope, client.scope)
        target = self.resource_target(resource)

        code = f"cwscode_{secrets.token_urlsafe(32)}"
        self._codes[code] = AuthorizationCodeRecord(
            code=code,
            client_id=client_id,
            user_id=user_id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            scope=scope,
            resource=target,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        return code

    def exchange_authorization_code(
        self,
        *,
        code: str,
        client_id: str,
        redirect_uri: str,
        code_verifier: str,
        resource: str | None = None,
    ) -> dict[str, Any]:
        rec = self._codes.get(code)
        if rec is None or rec.used:
            raise OAuthError("invalid_grant", "Authorization code is invalid or already used.")
        if rec.expires_at < datetime.now(UTC):
            raise OAuthError("invalid_grant", "Authorization code has expired.")
        if rec.client_id != client_id or rec.redirect_uri != redirect_uri:
            raise OAuthError("invalid_grant", "Client or redirect_uri mismatch.")

        expected_challenge = challenge_for_verifier(code_verifier)
        if not hmac.compare_digest(expected_challenge, rec.code_challenge):
            raise OAuthError("invalid_grant", "PKCE code_verifier verification failed.")

        self.resource_target(resource)

        rec.used = True
        return self.issue_tokens(
            user_id=rec.user_id,
            client_id=rec.client_id,
            scope=rec.scope,
            resource=rec.resource,
        )

    def issue_tokens(
        self,
        *,
        user_id: str,
        client_id: str,
        scope: str,
        resource: str | None = None,
    ) -> dict[str, Any]:
        target_resource = self.resource_target(resource)
        raw_refresh = f"cwsrt_{secrets.token_urlsafe(36)}"
        self._refresh_tokens[_hash_token(raw_refresh)] = RefreshTokenRecord(
            token_hash=_hash_token(raw_refresh),
            client_id=client_id,
            user_id=user_id,
            scope=scope,
            resource=target_resource,
            expires_at=datetime.now(UTC) + timedelta(seconds=self._refresh_ttl),
        )
        return self.token_response(user_id, client_id, scope, raw_refresh)

    def resource_target(self, resource: str | None) -> str:
        if resource is not None and resource.rstrip("/") != self.mcp_resource_url:
            raise OAuthError("invalid_target", "Requested resource does not match authorization.")
        return self.mcp_resource_url

    def token_response(
        self, user_id: str, client_id: str, scope: str, refresh_token: str, *, grant_id: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        payload = {
            "iss": self._issuer,
            "sub": user_id,
            "aud": self.mcp_resource_url,
            "client_id": client_id,
            "scope": scope,
            "jti": f"jti_{uuid4().hex}",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=self._access_ttl)).timestamp()),
        }
        if grant_id is not None:
            payload["grant_id"] = grant_id
        return {
            "access_token": jwt.encode(payload, self._secret, algorithm="HS256"),
            "token_type": "Bearer",
            "expires_in": self._access_ttl,
            "refresh_token": refresh_token,
            "scope": scope,
        }

    def refresh_access_token(
        self, *, refresh_token: str, client_id: str, resource: str | None = None,
    ) -> dict[str, Any]:
        self.resource_target(resource)
        hashed = _hash_token(refresh_token)
        rec = self._refresh_tokens.get(hashed)
        if rec is None or rec.revoked or rec.client_id != client_id:
            raise OAuthError("invalid_grant", "Refresh token is invalid or revoked.")
        if rec.expires_at < datetime.now(UTC):
            raise OAuthError("invalid_grant", "Refresh token has expired.")

        rec.revoked = True
        return self.issue_tokens(
            user_id=rec.user_id,
            client_id=rec.client_id,
            scope=rec.scope,
            resource=rec.resource,
        )

    def revoke_token(self, token: str, client_id: str | None = None) -> None:
        hashed = _hash_token(token)
        if hashed in self._refresh_tokens:
            record = self._refresh_tokens[hashed]
            if client_id is None or record.client_id == client_id:
                record.revoked = True
            return
        try:
            decoded = self.decode_token(token)
            jti = decoded.get("jti")
            if isinstance(jti, str) and (client_id is None or decoded.get("client_id") == client_id):
                self._revoked_jtis.add(jti)
        except OAuthError:
            pass

    def decode_token(self, token: str) -> dict[str, Any]:
        try:
            return jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=self.mcp_resource_url,
                options={"require": ["exp", "iat", "jti", "sub", "iss", "aud"]},
            )
        except InvalidTokenError as exc:
            raise OAuthError("invalid_token", "Invalid or expired bearer token.", status_code=401) from exc

    def verify_access_token(self, token: str) -> VerifiedAccessToken:
        claims = self.decode_token(token)
        jti = str(claims.get("jti", ""))
        if jti in self._revoked_jtis:
            raise OAuthError("invalid_token", "Token has been revoked.", status_code=401)
        return self.token_identity(claims)

    @staticmethod
    def token_identity(claims: dict[str, Any]) -> VerifiedAccessToken:
        user_id = claims.get("sub")
        client_id = claims.get("client_id", "")
        if not isinstance(user_id, str) or not user_id:
            raise OAuthError("invalid_token", "Missing token subject claim.", status_code=401)

        scopes = frozenset(s for s in str(claims.get("scope", "")).split() if s)
        return VerifiedAccessToken(
            user_id=user_id,
            client_id=str(client_id),
            scopes=scopes,
            jti=str(claims["jti"]),
            resource=claims.get("aud"),
        )
