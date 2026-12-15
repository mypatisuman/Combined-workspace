import hashlib
from urllib.parse import parse_qs, urlsplit

import mongomock
from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.auth.oauth import compute_pkce_s256_challenge
from combined_ws_mcp.dev_server import _MockAsyncDb
from fastapi.testclient import TestClient


def test_https_consent_uses_verified_account() -> None:
    password = "test connector password"
    salt = b"x" * 16
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=32768, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024,
    )
    issuer = "https://mcp.example.com"
    settings = Settings(
        app_env="test", oauth_issuer_url=issuer, oauth_account_user_id="usr_owner",
        oauth_account_password_hash=f"{salt.hex()}:{digest.hex()}",
    )
    database = mongomock.MongoClient()["test_db"]
    database.users.insert_one({"_id": "usr_owner", "is_active": True})
    application = create_app(settings=settings, db_override=_MockAsyncDb(database))
    verifier = "a" * 43
    with TestClient(application, base_url=issuer) as client:
        callback = "https://client.example/callback"
        registration = client.post("/oauth/register", json={"redirect_uris": [callback]})
        client_id = registration.json()["client_id"]
        form = {
            "client_id": client_id, "redirect_uri": callback,
            "code_challenge": compute_pkce_s256_challenge(verifier), "scope": "mcp:read",
        }
        page = client.get("/oauth/authorize", params=form, headers={"Accept": "text/html"})
        assert page.status_code == 200
        assert 'type="password"' in page.text and 'name="user_id"' not in page.text
        assert page.headers["referrer-policy"] == "same-origin"
        url = "/oauth/authorize/consent"
        for invalid_origin in ("null", "https://other.example"):
            rejected = client.post(
                url, data={**form, "password": password}, headers={"Origin": invalid_origin},
            )
            assert rejected.status_code == 403
        invalid_password = client.post(
            url, data={**form, "user_id": "usr_forged"}, headers={"Origin": issuer},
        )
        assert invalid_password.status_code == 401
        approved = client.post(
            url, data={**form, "user_id": "usr_forged", "password": password}, headers={"Origin": issuer},
            follow_redirects=False,
        )
        assert approved.status_code == 302
        code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
        token = client.post("/oauth/token", data={
            "grant_type": "authorization_code", "client_id": client_id, "redirect_uri": callback,
            "code": code, "code_verifier": verifier,
        })
        assert token.status_code == 200, token.text
        identity = application.state.oauth.verify_access_token(token.json()["access_token"])
        assert identity.user_id == "usr_owner"
