import asyncio
import hashlib
from typing import Any
from urllib.parse import parse_qs, urlsplit

import mongomock
import pytest
from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.auth import (
    MongoOAuth2Service,
    OAuth2Service,
    OAuthError,
    compute_pkce_s256_challenge,
)
from combined_ws_mcp.dev_server import _MockAsyncCollection, _MockAsyncDb
from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError

from scripts.migrations.versions.m0011_oauth_state import upgrade

_ISSUER = "https://connector.example.com"
_SECRET = "test-only-signing-key-for-durable-oauth-1234567890"
_CALLBACK = "https://client.example.com/return"
_VERIFIER = "A" * 43
pytestmark = pytest.mark.filterwarnings(
    "ignore:datetime.datetime.utcnow:DeprecationWarning:mongomock.helpers"
)


class _AtomicCollection(_MockAsyncCollection):
    async def find_one_and_update(self, query: dict[str, Any], updates: dict[str, Any]) -> Any:
        await asyncio.sleep(0)
        return self._coll.find_one_and_update(query, updates)


class _OAuthDatabase(_MockAsyncDb):
    def with_options(self, **options: Any) -> "_OAuthDatabase":
        assert options["read_concern"].level == "majority"
        assert options["write_concern"].document["w"] == "majority"
        return self

    def __getitem__(self, name: str) -> _AtomicCollection:
        return _AtomicCollection(self._sync_db[name])


@pytest.fixture
def shared_store() -> Any:
    database = mongomock.MongoClient()["oauth_test"]
    upgrade(database)
    database.users.insert_one({"_id": "usr_test", "is_active": True})
    return database


def _service(database: Any) -> MongoOAuth2Service:
    return MongoOAuth2Service(_OAuthDatabase(database), issuer_url=_ISSUER, signing_secret=_SECRET)


async def _authorize(service: MongoOAuth2Service) -> tuple[str, str]:
    client = await service.aregister_client(client_name="Test", redirect_uris=[_CALLBACK], scope="mcp:read")
    code = await service.acreate_authorization_code(
        client_id=client.client_id,
        user_id="usr_test",
        redirect_uri=_CALLBACK,
        code_challenge=compute_pkce_s256_challenge(_VERIFIER),
        code_challenge_method="S256",
        scope="mcp:read",
    )
    return client.client_id, code


async def _exchange(
    service: MongoOAuth2Service,
    client: str,
    code: str,
    *,
    verifier: str = _VERIFIER,
) -> dict[str, Any]:
    return await service.aexchange_authorization_code(
        code=code,
        client_id=client,
        redirect_uri=_CALLBACK,
        code_verifier=verifier,
    )


def test_oauth_registration_exchange_and_rotation_across_service_restarts(shared_store: Any) -> None:
    async def check() -> None:
        client, code = await _authorize(_service(shared_store))
        persisted = shared_store.oauth_grants.find_one()
        assert code not in str(persisted)
        restarted = _service(shared_store)
        assert (await restarted.aresolve_client(client, _CALLBACK)).scope == "mcp:read"
        with pytest.raises(OAuthError, match="invalid"):
            await _exchange(restarted, client, code, verifier="B" * 43)
        initial = await _exchange(restarted, client, code)
        with pytest.raises(OAuthError, match="invalid"):
            await _exchange(_service(shared_store), client, code)

        identity = await _service(shared_store).averify_access_token(initial["access_token"])
        assert identity.user_id == "usr_test"
        assert initial["refresh_token"] not in str(shared_store.oauth_grants.find_one())
        rotated = await _service(shared_store).arefresh_access_token(
            refresh_token=initial["refresh_token"],
            client_id=client,
        )
        assert rotated["refresh_token"] != initial["refresh_token"]

        with pytest.raises(OAuthError, match="invalid"):
            await restarted.arefresh_access_token(refresh_token=initial["refresh_token"], client_id=client)
        with pytest.raises(OAuthError, match="no longer active"):
            await _service(shared_store).averify_access_token(rotated["access_token"])
        with pytest.raises(OAuthError, match="invalid"):
            await _service(shared_store).arefresh_access_token(
                refresh_token=rotated["refresh_token"],
                client_id=client,
            )

    asyncio.run(check())


def test_code_exchange_is_atomic_across_workers_and_revocation_is_shared(shared_store: Any) -> None:
    async def check() -> None:
        first = _service(shared_store)
        second = _service(shared_store)
        client, code = await _authorize(first)
        results = await asyncio.gather(
            _exchange(first, client, code), _exchange(second, client, code), return_exceptions=True
        )
        tokens = [candidate for candidate in results if isinstance(candidate, dict)]
        assert len(tokens) == 1
        assert sum(isinstance(candidate, OAuthError) for candidate in results) == 1
        token = tokens[0]["access_token"]

        await first.arevoke_token(token, "other-registered-client")
        assert (await second.averify_access_token(token)).client_id == client
        await second.arevoke_token(tokens[0]["refresh_token"], client)
        with pytest.raises(OAuthError, match="no longer active"):
            await first.averify_access_token(token)

    asyncio.run(check())


def test_production_oauth_validates_scope_audience_account_and_client_metadata(shared_store: Any) -> None:
    async def check() -> None:
        service = _service(shared_store)
        assert service.authorization_server_metadata()["client_id_metadata_document_supported"] is False
        assert service.authorization_server_metadata()["token_endpoint_auth_methods_supported"] == ["none"]
        with pytest.raises(OAuthError, match="Unknown"):
            await service.aresolve_client("https://client.example.com/metadata", _CALLBACK)
        with pytest.raises(OAuthError, match="HTTPS"):
            await service.aregister_client(
                client_name="Test", redirect_uris=["http://localhost:8000/callback"]
            )
        with pytest.raises(OAuthError, match="public client"):
            await service.aregister_client(
                client_name="Test",
                redirect_uris=[_CALLBACK],
                token_endpoint_auth_method="client_secret_post",
            )

        client, code = await _authorize(service)
        with pytest.raises(OAuthError, match="never registered"):
            await service.acreate_authorization_code(
                client_id=client,
                user_id="usr_test",
                redirect_uri=_CALLBACK,
                scope="mcp:write",
                code_challenge_method="S256",
                code_challenge=compute_pkce_s256_challenge(_VERIFIER),
            )
        tokens = await _exchange(service, client, code)
        with pytest.raises(OAuthError, match="Requested resource"):
            await service.arefresh_access_token(
                refresh_token=tokens["refresh_token"],
                client_id=client,
                resource="https://other.example.com/mcp",
            )
        local = OAuth2Service(issuer_url=_ISSUER, signing_secret=_SECRET)
        legacy = local.issue_tokens(user_id="usr_test", client_id=client, scope="mcp:read")["access_token"]
        with pytest.raises(OAuthError, match="active grant"):
            await service.averify_access_token(legacy)
        shared_store.users.update_one({"_id": "usr_test"}, {"$set": {"is_active": False}})
        with pytest.raises(OAuthError, match="account is unavailable"):
            await service.averify_access_token(tokens["access_token"])

    asyncio.run(check())


def test_durable_revocation_store_failure_returns_unavailable(shared_store: Any, monkeypatch: Any) -> None:
    async def offline(*args: Any, **kwargs: Any) -> None:
        raise ServerSelectionTimeoutError("The raw database error stays private.")

    async def check() -> None:
        service = _service(shared_store)
        client, code = await _authorize(service)
        tokens = await _exchange(service, client, code)
        monkeypatch.setattr(_AtomicCollection, "find_one", offline)
        with pytest.raises(OAuthError, match="OAuth store is unavailable") as result:
            await service.averify_access_token(tokens["access_token"])
        assert result.value.status_code == 503

    asyncio.run(check())


def test_staging_app_routes_reuse_authorization_state_after_restart(shared_store: Any) -> None:
    password = "private test connector password"
    salt = bytes(16)
    verifier = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, dklen=32, maxmem=64 << 20)
    settings = Settings(
        _env_file=None,
        app_env="staging",
        app_secret_key=_SECRET,
        s3_access_key_id="test-access",
        s3_secret_access_key="test-secret",
        envelope_master_key_b64="independent-test-key",
        oauth_issuer_url=_ISSUER,
        oauth_account_user_id="usr_test",
        oauth_account_password_hash=f"{salt.hex()}:{verifier.hex()}",
    )

    def new_client() -> TestClient:
        app = create_app(settings=settings, db_override=_OAuthDatabase(shared_store))
        assert isinstance(app.state.oauth, MongoOAuth2Service)
        return TestClient(app, base_url=_ISSUER)

    with new_client() as client:
        registration = client.post(
            "/oauth/register", json={"redirect_uris": [_CALLBACK], "scope": "mcp:read"}
        )
        assert registration.status_code == 201
    client_id = registration.json()["client_id"]
    with new_client() as client:
        approved = client.post(
            "/oauth/authorize/consent",
            headers={"Origin": _ISSUER},
            data={
                "client_id": client_id,
                "redirect_uri": _CALLBACK,
                "code_challenge": compute_pkce_s256_challenge(_VERIFIER),
                "password": password,
            },
            follow_redirects=False,
        )
        assert approved.status_code == 302
    code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
    with new_client() as client:
        response = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "redirect_uri": _CALLBACK,
                "code": code,
                "code_verifier": _VERIFIER,
            },
        )
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert (
            client.post("/oauth/revoke", data={"token": response.json()["refresh_token"]}).status_code == 200
        )
    with new_client() as client:
        unauthorized = client.get(
            "/mcp", headers={"Authorization": f"Bearer {response.json()['access_token']}"}
        )
        assert unauthorized.status_code == 401
