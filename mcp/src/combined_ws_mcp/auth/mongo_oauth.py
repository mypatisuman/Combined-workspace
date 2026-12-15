"""Durable public-client OAuth with atomic authorization-code use and grant rotation."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.read_preferences import ReadPreference
from pymongo.write_concern import WriteConcern

from combined_ws_mcp.auth.oauth import (
    OAuth2Service,
    OAuthClientRecord,
    OAuthError,
    VerifiedAccessToken,
    challenge_for_verifier,
    validate_challenge,
    validate_registration,
    validate_scope,
)

_REFRESH_PATTERN = re.compile(r"cwsr2_([a-f0-9]{32})_([0-9]{1,16})_([a-f0-9]{64})")


class MongoOAuth2Service:
    """Use the primary MongoDB store for account status and session revocation."""

    def __init__(
        self, database: AsyncDatabase[dict[str, Any]], *, issuer_url: str, signing_secret: str,
    ) -> None:
        issuer = urlsplit(issuer_url)
        if (
            issuer.scheme != "https" or not issuer.hostname or issuer.username is not None
            or issuer.path not in {"", "/"} or issuer.query or issuer.fragment
        ):
            raise ValueError("Durable OAuth requires an HTTPS issuer origin.")
        self._db = database.with_options(
            read_preference=ReadPreference.PRIMARY,
            read_concern=ReadConcern("majority"),
            write_concern=WriteConcern(w="majority"),
        )
        self._clients = self._db["oauth_clients"]
        self._grants = self._db["oauth_grants"]
        self._tokens = OAuth2Service(issuer_url=issuer_url, signing_secret=signing_secret)
        self._refresh_key = hmac.digest(
            signing_secret.encode(), f"combined-ws refresh grant v2\0{self.issuer_url}".encode(), "sha256"
        )

    @property
    def issuer_url(self) -> str:
        return self._tokens.issuer_url

    @property
    def mcp_resource_url(self) -> str:
        return self._tokens.mcp_resource_url

    def protected_resource_metadata(self) -> dict[str, Any]:
        return self._tokens.protected_resource_metadata()

    def authorization_server_metadata(self) -> dict[str, Any]:
        return self._tokens.authorization_server_metadata()

    async def aregister_client(
        self, *, client_name: str, redirect_uris: list[str], scope: str | None = None,
        token_endpoint_auth_method: str = "none",
    ) -> OAuthClientRecord:
        validate_registration(redirect_uris, token_endpoint_auth_method, allow_loopback=False)
        client = OAuthClientRecord(
            client_id=f"cws_cli_{uuid4().hex}",
            client_name=client_name,
            redirect_uris=redirect_uris,
            scope=validate_scope(scope if scope is not None else "mcp:read mcp:write"),
        )
        try:
            await self._clients.insert_one(
                {"_id": client.client_id, "issuer": self.issuer_url, **asdict(client)},
            )
        except PyMongoError as exc:
            raise self._unavailable() from exc
        return client

    async def aresolve_client(self, client_id: str, redirect_uri: str | None = None) -> OAuthClientRecord:
        try:
            record = await self._clients.find_one({"_id": client_id, "issuer": self.issuer_url})
        except PyMongoError as exc:
            raise self._unavailable() from exc
        if record is None:
            raise OAuthError("invalid_client", "Unknown OAuth client.", status_code=401)
        if redirect_uri is not None and redirect_uri not in record["redirect_uris"]:
            raise OAuthError("invalid_request", "redirect_uri does not match registered client.")
        return OAuthClientRecord(
            client_id=client_id,
            client_name=record["client_name"],
            redirect_uris=record["redirect_uris"],
            scope=record["scope"],
        )

    async def acreate_authorization_code(
        self, *, client_id: str, user_id: str, redirect_uri: str, code_challenge: str,
        code_challenge_method: str, scope: str = "mcp:read mcp:write", resource: str | None = None,
    ) -> str:
        client = await self.aresolve_client(client_id, redirect_uri)
        validate_challenge(code_challenge, code_challenge_method)
        scope = validate_scope(scope, client.scope)
        target = self._tokens.resource_target(resource)
        await self._require_active_account(user_id)

        code = f"cwscode_{secrets.token_urlsafe(32)}"
        try:
            await self._grants.insert_one({
                "_id": uuid4().hex,
                "issuer": self.issuer_url,
                "code_hash": hashlib.sha256(code.encode()).hexdigest(),
                "client_id": client_id,
                "user_id": user_id,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge,
                "scope": scope,
                "resource": target,
                "status": "pending",
                "expires_at": datetime.now(UTC) + timedelta(minutes=5),
            })
        except PyMongoError as exc:
            raise self._unavailable() from exc
        return code

    async def aexchange_authorization_code(
        self, *, code: str, client_id: str, redirect_uri: str, code_verifier: str,
        resource: str | None = None,
    ) -> dict[str, Any]:
        target = self._tokens.resource_target(resource)
        now = datetime.now(UTC)
        pending = {
            "issuer": self.issuer_url,
            "code_hash": hashlib.sha256(code.encode()).hexdigest(),
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge_for_verifier(code_verifier),
            "resource": target,
            "status": "pending",
            "expires_at": {"$gt": now},
        }
        # A single update consumes the code and creates the grant; retries cannot exchange it twice.
        try:
            record = await self._grants.find_one_and_update(
                pending,
                {
                    "$set": {
                        "status": "active", "generation": 0, "expires_at": now + timedelta(days=14),
                    },
                    "$unset": {"code_hash": "", "code_challenge": "", "redirect_uri": ""},
                },
            )
        except PyMongoError as exc:
            raise self._unavailable() from exc
        if record is None:
            raise self._invalid_grant()
        await self._require_active_account(record["user_id"])
        return self._grant_tokens(record, 0)

    async def arefresh_access_token(
        self, *, refresh_token: str, client_id: str, resource: str | None = None,
    ) -> dict[str, Any]:
        target = self._tokens.resource_target(resource)
        parsed = self._read_refresh_token(refresh_token)
        if parsed is None:
            raise self._invalid_grant()
        grant_id, generation = parsed
        query = self._active_grant(grant_id, client_id, target)
        try:
            record = await self._grants.find_one_and_update(
                {**query, "generation": generation}, {"$inc": {"generation": 1}},
            )
            if record is None:
                # A valid token from an earlier generation is proof of reuse. Revoke the family.
                await self._grants.update_one(
                    {**query, "generation": {"$gt": generation}}, {"$set": {"status": "revoked"}},
                )
                raise self._invalid_grant()
        except PyMongoError as exc:
            raise self._unavailable() from exc
        await self._require_active_account(record["user_id"])
        return self._grant_tokens(record, generation + 1)

    async def arevoke_token(self, token: str, client_id: str | None = None) -> None:
        parsed = self._read_refresh_token(token)
        if parsed is not None:
            grant_id = parsed[0]
        else:
            try:
                claims = self._tokens.decode_token(token)
            except OAuthError:
                return
            claim_grant_id = claims.get("grant_id")
            if not isinstance(claim_grant_id, str) or (
                client_id is not None and claims.get("client_id") != client_id
            ):
                return
            grant_id = claim_grant_id
        query: dict[str, Any] = {"_id": grant_id, "issuer": self.issuer_url, "status": "active"}
        if client_id is not None:
            query["client_id"] = client_id
        try:
            await self._grants.update_one(query, {"$set": {"status": "revoked"}})
        except PyMongoError as exc:
            raise self._unavailable() from exc

    async def averify_access_token(self, token: str) -> VerifiedAccessToken:
        claims = self._tokens.decode_token(token)
        identity = self._tokens.token_identity(claims)
        grant_id = claims.get("grant_id")
        if not isinstance(grant_id, str) or not identity.client_id:
            raise OAuthError("invalid_token", "An active grant is required.", status_code=401)
        query = self._active_grant(grant_id, identity.client_id, self.mcp_resource_url)
        try:
            active = await self._grants.find_one(
                {**query, "user_id": identity.user_id, "scope": claims["scope"]}, {"_id": 1},
            )
        except PyMongoError as exc:
            raise self._unavailable() from exc
        if not active:
            raise OAuthError("invalid_token", "The grant is no longer active.", status_code=401)
        await self._require_active_account(identity.user_id)
        return identity

    def _active_grant(self, grant_id: str, client_id: str, target: str) -> dict[str, Any]:
        return {
            "_id": grant_id,
            "issuer": self.issuer_url,
            "client_id": client_id,
            "resource": target,
            "status": "active",
            "expires_at": {"$gt": datetime.now(UTC)},
        }

    async def _require_active_account(self, user_id: str) -> None:
        try:
            account = await self._db["users"].find_one({"_id": user_id, "is_active": True}, {"_id": 1})
        except PyMongoError as exc:
            raise self._unavailable() from exc
        if not account:
            raise OAuthError("invalid_token", "The account is unavailable.", status_code=401)

    def _format_refresh_token(self, grant_id: str, generation: int) -> str:
        identifier = f"cwsr2_{grant_id}_{generation}"
        signature = hmac.digest(self._refresh_key, identifier.encode(), "sha256").hex()
        return f"{identifier}_{signature}"

    def _read_refresh_token(self, token: str) -> tuple[str, int] | None:
        match = _REFRESH_PATTERN.fullmatch(token)
        if match is None:
            return None
        grant_id, generation_text, _signature = match.groups()
        generation = int(generation_text)
        if not hmac.compare_digest(token, self._format_refresh_token(grant_id, generation)):
            return None
        return grant_id, generation

    def _grant_tokens(self, grant: dict[str, Any], generation: int) -> dict[str, Any]:
        grant_id = grant["_id"]
        return self._tokens.token_response(
            grant["user_id"], grant["client_id"], grant["scope"],
            self._format_refresh_token(grant_id, generation), grant_id=grant_id,
        )

    @staticmethod
    def _invalid_grant() -> OAuthError:
        return OAuthError("invalid_grant", "The authorization code or refresh grant is invalid.")

    @staticmethod
    def _unavailable() -> OAuthError:
        return OAuthError("temporarily_unavailable", "The OAuth store is unavailable.", status_code=503)
