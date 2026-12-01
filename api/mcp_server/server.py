# Author: benoitmarsot

import inspect
import os
from collections.abc import Sequence
from urllib.parse import urlsplit
from uuid import uuid4

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ContentBlock, ToolAnnotations
from pydantic import AnyHttpUrl
from sqlalchemy.exc import OperationalError
from starlette.concurrency import run_in_threadpool

from ai.limits import rate_limit
from api_dependencies import IdempotencyKeyValue
from api_errors import Problem
from auth import Principal, verify_access_token
from portfolio_tools.registry import TOOLS, ToolSpec


class _VerifiedToken(AccessToken):
    principal: Principal


class _KeycloakVerifier:
    def __init__(self, resource: str) -> None:
        self.resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            principal = await run_in_threadpool(verify_access_token, token, resource=self.resource)
        except Problem as exc:
            if exc.status == 401:
                return None
            raise
        if principal.client_id is None:
            return None
        return _VerifiedToken(
            token=token, client_id=principal.client_id, scopes=list(principal.scopes),
            resource=self.resource, subject=principal.subject, principal=principal,
        )


class _PortfolioMCP(FastMCP[None]):
    async def call_tool(
        self, name: str, arguments: dict[str, object],
    ) -> Sequence[ContentBlock] | dict[str, object]:
        spec = TOOLS.get(name)
        if spec is not None:
            allowed = set(spec.arguments.model_fields)
            if spec.idempotency:
                allowed.add("idempotency_key")
            if not arguments.keys() <= allowed:
                raise ToolError("INVALID_TOOL_ARGUMENTS: Unknown fields are not accepted.")
        return await super().call_tool(name, arguments)


def _handler(spec: ToolSpec):
    async def execute(**arguments: object) -> dict[str, object]:
        token = get_access_token()
        if not isinstance(token, _VerifiedToken):
            raise ToolError("INVALID_ACCESS_TOKEN: A valid bearer access token is required.")
        request_id = str(uuid4())
        key = arguments.pop("idempotency_key", "") if spec.idempotency else ""
        try:
            rate_limit(token.principal, "mcp", 30, 120)
            return await run_in_threadpool(
                spec.execute, token.principal, request_id, arguments, str(key),
            )
        except Problem as exc:
            raise ToolError(f"{exc.code}: {exc} (request ID: {request_id})") from None
        except OperationalError:
            raise ToolError(f"DATABASE_UNAVAILABLE: Retry with the same key (request ID: {request_id}).") from None

    # FastMCP inspects the signature to publish the same argument schema as the in-process tools.
    parameters = [parameter.replace(kind=inspect.Parameter.KEYWORD_ONLY)
                  for parameter in spec.signature.parameters.values()]
    if spec.idempotency:
        parameters.append(inspect.Parameter("idempotency_key", inspect.Parameter.KEYWORD_ONLY,
                                            annotation=IdempotencyKeyValue))
    setattr(execute, "__signature__", inspect.Signature(parameters, return_annotation=dict[str, object]))
    return execute


def build_mcp_server() -> FastMCP[None] | None:
    resource = os.environ.get("MCP_RESOURCE_URL", "")
    if not resource:
        return None
    url = AnyHttpUrl(resource)
    if (
        url.scheme != "https" or url.path != "/mcp" or url.username is not None
        or url.password is not None or url.query is not None or url.fragment is not None
        or resource != str(url) or resource == os.environ.get("OIDC_AUDIENCE")
    ):
        raise RuntimeError("MCP_RESOURCE_URL must be a canonical HTTPS /mcp URL distinct from the API audience.")
    issuer = AnyHttpUrl(os.environ.get("OIDC_ISSUER", ""))
    if issuer.scheme != "https" or issuer.username is not None or issuer.password is not None:
        raise RuntimeError("OIDC_ISSUER must be an HTTPS URL without credentials.")

    authority = urlsplit(resource).netloc
    server = _PortfolioMCP(
        "BR-SMA",
        stateless_http=True,
        json_response=True,
        token_verifier=_KeycloakVerifier(resource),
        auth=AuthSettings(
            issuer_url=issuer, resource_server_url=url, required_scopes=["mcp:use"],
            validate_token_resource=True,
        ),
        transport_security=TransportSecuritySettings(
            allowed_hosts=[authority], allowed_origins=[f"https://{authority}"],
        ),
    )

    for spec in TOOLS.values():
        server.add_tool(
            _handler(spec), name=spec.name, description=spec.description,
            annotations=ToolAnnotations(readOnlyHint=not spec.mutation, idempotentHint=spec.idempotency or not spec.mutation),
        )

    return server
