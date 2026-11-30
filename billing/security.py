"""Bearer authentication, role checks, and tenant-scope enforcement."""
import asyncio
from functools import lru_cache

import jwt
from fastapi import Depends, Header

from .config import get_settings
from .errors import error


ROLE_CLAIM = "https://billing-demo.example/role"
ACCOUNT_CLAIM = "https://billing-demo.example/account_id"
VALID_ROLES = {"billing_importer", "billing_reviewer", "billing_admin"}


def is_hosted_runtime():
    """Identify deployed Vercel runtimes; local Vercel development stays local."""
    settings = get_settings()
    return settings.vercel == "1" and settings.vercel_env != "development"


def reject_synthetic_auth_when_hosted(mode):
    if mode in {"local", "test"} and is_hosted_runtime():
        error(
            503,
            "auth_configuration_error",
            "Local and test authentication are disabled on hosted deployments",
        )


@lru_cache(maxsize=8)
def jwks_client(uri):
    return jwt.PyJWKClient(uri, cache_keys=True, timeout=5)


def decode_access_token(token):
    settings = get_settings()
    issuer = settings.auth0_issuer
    audience = settings.auth0_audience
    if not issuer or not audience:
        raise RuntimeError("Auth0 issuer and audience must be configured")
    if not issuer.startswith("https://"):
        raise RuntimeError("Auth0 issuer must use HTTPS")
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "RS256" or not header.get("kid"):
        raise jwt.InvalidTokenError("Unsupported signing algorithm or missing key ID")
    jwks_uri = settings.auth0_jwks_url
    if not jwks_uri:
        jwks_uri = issuer.rstrip("/") + "/.well-known/jwks.json"
    if not jwks_uri.startswith("https://"):
        raise RuntimeError("Auth0 JWKS endpoint must use HTTPS")
    signing_key = jwks_client(jwks_uri).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        issuer=issuer,
        audience=audience,
        options={"require": ["exp", "iss", "aud", "sub"]},
    )
    actor_id = claims.get("sub")
    role = claims.get(ROLE_CLAIM)
    account_id = claims.get(ACCOUNT_CLAIM)
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise jwt.InvalidTokenError("Missing subject")
    if not isinstance(role, str) or role not in VALID_ROLES:
        raise jwt.InvalidTokenError("Missing or invalid billing role claim")
    if not isinstance(account_id, str) or not account_id.strip():
        raise jwt.InvalidTokenError("Missing billing account claim")
    return {"id": actor_id, "role": role, "account": account_id}


async def actor(authorization: str | None = Header(None)):
    token = (authorization or "").removeprefix("Bearer ")
    if not token:
        error(401, "unauthorized", "A bearer access token is required")
    mode = get_settings().billing_auth_mode
    reject_synthetic_auth_when_hosted(mode)
    if mode in {"local", "test"}:
        settings = get_settings()
        if token == settings.demo_reviewer_token:
            return {"id": "demo_reviewer", "role": "billing_reviewer", "account": "acct_demo"}
        if token == settings.demo_importer_token:
            return {"id": "demo_importer", "role": "billing_importer", "account": "acct_demo"}
        if token == settings.demo_admin_token:
            return {"id": "demo_admin", "role": "billing_admin", "account": "acct_demo"}
        error(401, "unauthorized", "A local or test bearer token was not accepted")
    if mode != "oidc":
        error(503, "auth_configuration_error", "BILLING_AUTH_MODE must be oidc, local, or test")
    try:
        return await asyncio.to_thread(decode_access_token, token)
    except RuntimeError:
        error(503, "identity_provider_not_configured", "Auth0 issuer and audience are not configured")
    except Exception:
        error(401, "unauthorized", "Access token signature or required claims were not accepted")


async def reviewer(user=Depends(actor)):
    if user["role"] != "billing_reviewer":
        error(403, "forbidden", "billing_reviewer role required")
    return user


async def importer(user=Depends(actor)):
    if user["role"] != "billing_importer":
        error(403, "forbidden", "billing_importer role required for source writes")
    return user


def enforce_account_scope(user, account_id):
    if account_id != user["account"]:
        error(403, "forbidden", "The authenticated actor cannot access this billing account")


def enforce_import_scope(kind, raw, user):
    if not isinstance(raw, dict):
        return
    record_account = raw.get("account_id")
    if not isinstance(record_account, str) or not record_account.strip():
        error(422, "invalid_import", "Each source record must include account_id")
    enforce_account_scope(user, record_account)




async def admin(user=Depends(actor)):
    if user["role"] != "billing_admin":
        error(403,"forbidden","billing_admin role required")
    return user
