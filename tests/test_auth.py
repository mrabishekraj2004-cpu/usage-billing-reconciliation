"""OIDC token validation and explicit synthetic-mode checks."""
import asyncio
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

import billing.app as billing_app
import billing.security as billing_security


ISSUER = "https://tenant.example.auth0.com/"
AUDIENCE = "https://billing-api.example"
ROLE_CLAIM = "https://billing-demo.example/role"
ACCOUNT_CLAIM = "https://billing-demo.example/account_id"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwksClient:
    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=PRIVATE_KEY.public_key())


@pytest.fixture
def oidc_mode(monkeypatch):
    monkeypatch.setenv("BILLING_AUTH_MODE", "oidc")
    monkeypatch.setenv("AUTH0_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH0_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(billing_security, "jwks_client", lambda _: FakeJwksClient())


def access_token(overrides=None, *, omit=(), signing_key=PRIVATE_KEY, algorithm="RS256"):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "auth0|reviewer-1",
        "iat": now,
        "exp": now + 300,
        ROLE_CLAIM: "billing_reviewer",
        ACCOUNT_CLAIM: "acct_demo",
    }
    claims.update(overrides or {})
    for name in omit:
        claims.pop(name, None)
    return jwt.encode(claims, signing_key, algorithm=algorithm, headers={"kid": "test-signing-key"})


def call_actor(token):
    return asyncio.run(billing_app.actor(f"Bearer {token}"))


def test_valid_auth0_claims_become_actor_context(oidc_mode):
    assert call_actor(access_token()) == {
        "id": "auth0|reviewer-1",
        "role": "billing_reviewer",
        "account": "acct_demo",
    }


@pytest.mark.parametrize("overrides", [
    {"iss": "https://another-tenant.example/"},
    {"aud": "https://another-api.example"},
    {"exp": int(time.time()) - 60},
    {ROLE_CLAIM: "billing_superuser"},
    {ACCOUNT_CLAIM: ""},
    {"sub": ""},
])
def test_invalid_signature_context_or_billing_claims_are_denied(oidc_mode, overrides):
    with pytest.raises(HTTPException) as denied:
        call_actor(access_token(overrides))
    assert denied.value.status_code == 401


@pytest.mark.parametrize("claim", ["exp", "iss", "aud", "sub", ROLE_CLAIM, ACCOUNT_CLAIM])
def test_missing_required_claims_are_denied(oidc_mode, claim):
    with pytest.raises(HTTPException) as denied:
        call_actor(access_token(omit=[claim]))
    assert denied.value.status_code == 401


def test_bad_signature_is_denied(oidc_mode):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(HTTPException) as denied:
        call_actor(access_token(signing_key=other_key))
    assert denied.value.status_code == 401


def test_synthetic_token_is_not_an_oidc_token(oidc_mode):
    with pytest.raises(HTTPException) as denied:
        call_actor("synthetic-reviewer-token")
    assert denied.value.status_code == 401


def test_synthetic_token_requires_explicit_local_or_test_mode(monkeypatch):
    monkeypatch.setenv("BILLING_AUTH_MODE", "local")
    assert call_actor("synthetic-importer-token") == {
        "id": "demo_importer",
        "role": "billing_importer",
        "account": "acct_demo",
    }



@pytest.mark.parametrize("mode", ["local", "test"])
def test_synthetic_auth_is_disabled_on_hosted_vercel(mode, monkeypatch):
    monkeypatch.setenv("BILLING_AUTH_MODE", mode)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")

    with pytest.raises(HTTPException) as denied:
        call_actor("synthetic-reviewer-token")

    assert denied.value.status_code == 503
    assert denied.value.detail["code"] == "auth_configuration_error"


@pytest.mark.parametrize("mode", ["local", "test"])
def test_public_config_rejects_synthetic_auth_on_hosted_vercel(mode, monkeypatch):
    monkeypatch.setenv("BILLING_AUTH_MODE", mode)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")

    with pytest.raises(HTTPException) as denied:
        asyncio.run(billing_app.public_config())

    assert denied.value.status_code == 503
    assert denied.value.detail["code"] == "auth_configuration_error"


def test_admin_role_claim_is_accepted(oidc_mode):
    token=access_token({ROLE_CLAIM:"billing_admin"})
    assert call_actor(token)=={"id":"auth0|reviewer-1","role":"billing_admin","account":"acct_demo"}


def test_synthetic_admin_token_requires_explicit_local_mode(monkeypatch):
    monkeypatch.setenv("BILLING_AUTH_MODE","local")
    assert call_actor("synthetic-admin-token")=={
        "id":"demo_admin","role":"billing_admin","account":"acct_demo"
    }
