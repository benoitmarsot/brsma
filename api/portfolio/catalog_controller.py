# Author: benoitmarsot

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from accounts.controller import IfMatch, _require_version, _set_etag
from api_dependencies import DatabaseSession, IdempotencyKey
from auth import Principal, can_read_ledger, can_write_ledger
from ledger.alpaca import EquityImport, EquityMatch, Symbol
from portfolio.catalog import CATALOG_PATH, IMPORT_PATH, CatalogPatch, CatalogQuery, CatalogSecurity, SecurityCatalog
from portfolio.config_dto import Page


router = APIRouter(tags=["securities"])
ReadPrincipal = Annotated[Principal, Depends(can_read_ledger)]
WritePrincipal = Annotated[Principal, Depends(can_write_ledger)]


@router.get(CATALOG_PATH)
def list_catalog(
    request: Request, session: DatabaseSession, principal: ReadPrincipal, query: Annotated[CatalogQuery, Query()],
) -> Page[CatalogSecurity]:
    return SecurityCatalog(session, principal, request.state.request_id).securities(query.limit, query.cursor, symbol=query.symbol)


@router.get(f"{CATALOG_PATH}/lookup", dependencies=[Depends(can_read_ledger)])
def lookup_alpaca(symbol: Symbol) -> EquityMatch:
    return SecurityCatalog.lookup(symbol)


@router.post(IMPORT_PATH, status_code=201)
def import_catalog_equity(
    body: EquityImport, request: Request, response: Response, session: DatabaseSession,
    principal: WritePrincipal, key: IdempotencyKey,
) -> CatalogSecurity:
    result = SecurityCatalog(session, principal, request.state.request_id).import_equity(body, key)
    response.headers["Location"] = f"{CATALOG_PATH}/{result.id}"
    _set_etag(response, result.version)
    return result


@router.get(f"{CATALOG_PATH}/{{security_id}}")
def get_catalog_security(
    security_id: UUID, request: Request, response: Response, session: DatabaseSession, principal: ReadPrincipal,
) -> CatalogSecurity:
    result = SecurityCatalog(session, principal, request.state.request_id).security(security_id)
    _set_etag(response, result.version)
    return result


@router.patch(f"{CATALOG_PATH}/{{security_id}}")
def update_catalog_security(
    security_id: UUID, body: CatalogPatch, request: Request, response: Response,
    session: DatabaseSession, principal: WritePrincipal, if_match: IfMatch = None,
) -> CatalogSecurity:
    result = SecurityCatalog(session, principal, request.state.request_id).patch(security_id, body, _require_version(if_match))
    _set_etag(response, result.version)
    return result
