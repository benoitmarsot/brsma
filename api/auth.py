# Author: benoitmarsot

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import PyJWKClientConnectionError, PyJWTError

from api_errors import Problem


@dataclass(frozen=True)
class Principal:
    tenant_id: UUID
    subject: str
    scopes: frozenset[str]
    client_id: str | None = None


@lru_cache(maxsize=1)
def _oidc_settings() -> tuple[str, str, jwt.PyJWKClient]:
    issuer = os.environ.get("OIDC_ISSUER", "")
    audience = os.environ.get("OIDC_AUDIENCE", "")
    jwks_url = os.environ.get("OIDC_JWKS_URL", "")
    for name, value in (("OIDC_ISSUER", issuer), ("OIDC_JWKS_URL", jwks_url)):
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username is not None:
            raise RuntimeError(f"{name} must be an HTTPS URL without credentials")
    if not audience:
        raise RuntimeError("OIDC_AUDIENCE must be set")
    return issuer, audience, jwt.PyJWKClient(jwks_url, timeout=5)


def _unauthorized() -> Problem:
    return Problem(
        401, "INVALID_ACCESS_TOKEN", "A valid bearer access token is required.",
        {"WWW-Authenticate": "Bearer"},
    )


def _authenticate(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> Principal:
    if credentials is None:
        raise _unauthorized()
    return verify_access_token(credentials.credentials)


def verify_access_token(token: str, *, resource: str | None = None) -> Principal:
    if not token or len(token) > 8192:
        raise _unauthorized()
    issuer, audience, jwks = _oidc_settings()
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
            raise _unauthorized()
        claims = jwt.decode(
            token,
            jwks.get_signing_key(kid).key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=resource if resource is not None else audience,
            options={"require": ["exp", "iss", "aud", "sub", "tenant_id"]},
        )
        tenant = claims["tenant_id"]
        subject = claims["sub"]
        scope = claims.get("scope", "")
        client_id = claims.get("azp")
        if (
            not isinstance(tenant, str)
            or not isinstance(subject, str)
            or not (1 <= len(subject) <= 200)
            or "\x00" in subject
            or not isinstance(scope, str)
        ):
            raise _unauthorized()
        if resource is not None and (
            resource == audience
            or claims["aud"] not in (resource, [resource])
            or claims.get("typ") != "Bearer"
            or not isinstance(client_id, str)
            or not client_id
        ):
            raise _unauthorized()
        return Principal(UUID(tenant), subject, frozenset(scope.split()), client_id if isinstance(client_id, str) else None)
    except PyJWKClientConnectionError as exc:
        raise Problem(503, "IDENTITY_PROVIDER_UNAVAILABLE", "Unable to load signing keys.") from exc
    except (PyJWTError, TypeError, ValueError) as exc:
        raise _unauthorized() from exc


def require_scope(principal: Principal, scope: str) -> Principal:
    if scope not in principal.scopes:
        raise Problem(403, "INSUFFICIENT_SCOPE", f"The {scope} scope is required.")
    return principal


def can_read_accounts(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "accounts:read")


def can_write_accounts(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "accounts:write")


def can_read_ledger(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "ledger:read")


def can_write_ledger(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "ledger:write")


def can_reverse_ledger(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "ledger:reverse")


def can_read_audit(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "audit:read")


def can_use_assistant(principal: Annotated[Principal, Depends(_authenticate)]) -> Principal:
    return require_scope(principal, "ai:chat")
