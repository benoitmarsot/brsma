# Author: benoitmarsot

import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from accounts import ACCOUNTS_PATH, HOUSEHOLDS_PATH, SLEEVES_PATH
from accounts.dto import (
    AccountCreate, AccountPatch, AccountResponse, AccountsPage, HouseholdResponse,
    HouseholdsPage, NamedResourceCreate, NamedResourcePatch, SleeveResponse, SleevesPage,
)
from accounts.service import AccountService
from api_dependencies import DatabaseSession, IdempotencyKey
from api_errors import Problem
from auth import Principal, can_read_accounts, can_write_accounts


router = APIRouter(prefix=ACCOUNTS_PATH, tags=["accounts"])
households_router = APIRouter(prefix=HOUSEHOLDS_PATH, tags=["households"])


ReadPrincipal = Annotated[Principal, Depends(can_read_accounts)]
WritePrincipal = Annotated[Principal, Depends(can_write_accounts)]
IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _service(request: Request, session: Session, principal: Principal) -> AccountService:
    return AccountService(session, principal, request.state.request_id)


def _set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = f'"{version}"'


def _require_version(if_match: str | None) -> int:
    if if_match is None:
        raise Problem(428, "PRECONDITION_REQUIRED", "Send the resource's ETag in If-Match.")
    match = re.fullmatch(r'"([1-9][0-9]{0,9})"', if_match)
    if match is None:
        raise Problem(422, "INVALID_ETAG", "If-Match must contain a single version ETag.")
    return int(match[1])


@router.post("", status_code=201)
def create_account(
    payload: AccountCreate, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession,
    idempotency_key: IdempotencyKey,
) -> AccountResponse:
    account = _service(request, session, principal).create(payload, idempotency_key)
    _set_etag(response, account.version)
    response.headers["Location"] = f"{ACCOUNTS_PATH}/{account.id}"
    return account


@router.get("")
def list_accounts(
    request: Request, principal: ReadPrincipal, session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=1000)] = None,
) -> AccountsPage:
    return _service(request, session, principal).list(limit, cursor)


@router.get("/{account_id}")
def get_account(
    account_id: UUID, request: Request, response: Response,
    principal: ReadPrincipal, session: DatabaseSession,
) -> AccountResponse:
    account = _service(request, session, principal).get(account_id)
    _set_etag(response, account.version)
    return account


@router.get("/{account_id}/sleeves")
def list_sleeves(
    account_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=1000)] = None,
) -> SleevesPage:
    return _service(request, session, principal).list_sleeves(account_id, limit, cursor)


@router.patch("/{account_id}")
def update_account(
    account_id: UUID, payload: AccountPatch, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession,
    if_match: IfMatch = None,
) -> AccountResponse:
    version = _require_version(if_match)
    account = _service(request, session, principal).update(account_id, payload, version)
    _set_etag(response, account.version)
    return account


@router.post("/{account_id}/sleeves", status_code=201)
def create_sleeve(
    account_id: UUID, payload: NamedResourceCreate, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession, idempotency_key: IdempotencyKey,
) -> SleeveResponse:
    sleeve = _service(request, session, principal).create_sleeve(account_id, payload, idempotency_key)
    _set_etag(response, sleeve.version)
    response.headers["Location"] = f"{SLEEVES_PATH.format(account_id=account_id)}/{sleeve.id}"
    return sleeve


@router.get("/{account_id}/sleeves/{sleeve_id}")
def get_sleeve(
    account_id: UUID, sleeve_id: UUID, request: Request, response: Response,
    principal: ReadPrincipal, session: DatabaseSession,
) -> SleeveResponse:
    sleeve = _service(request, session, principal).get_sleeve(account_id, sleeve_id)
    _set_etag(response, sleeve.version)
    return sleeve


@router.patch("/{account_id}/sleeves/{sleeve_id}")
def update_sleeve(
    account_id: UUID, sleeve_id: UUID, payload: NamedResourcePatch, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession, if_match: IfMatch = None,
) -> SleeveResponse:
    version = _require_version(if_match)
    sleeve = _service(request, session, principal).update_sleeve(account_id, sleeve_id, payload, version)
    _set_etag(response, sleeve.version)
    return sleeve


@households_router.post("", status_code=201)
def create_household(
    payload: NamedResourceCreate, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession, idempotency_key: IdempotencyKey,
) -> HouseholdResponse:
    household = _service(request, session, principal).create_household(payload, idempotency_key)
    _set_etag(response, household.version)
    response.headers["Location"] = f"{HOUSEHOLDS_PATH}/{household.id}"
    return household


@households_router.get("")
def list_households(
    request: Request, principal: ReadPrincipal, session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=1000)] = None,
) -> HouseholdsPage:
    return _service(request, session, principal).list_households(limit, cursor)


@households_router.get("/{household_id}")
def get_household(
    household_id: UUID, request: Request, response: Response,
    principal: ReadPrincipal, session: DatabaseSession,
) -> HouseholdResponse:
    household = _service(request, session, principal).get_household(household_id)
    _set_etag(response, household.version)
    return household


@households_router.patch("/{household_id}")
def update_household(
    household_id: UUID, payload: NamedResourcePatch, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession, if_match: IfMatch = None,
) -> HouseholdResponse:
    version = _require_version(if_match)
    household = _service(request, session, principal).update_household(household_id, payload, version)
    _set_etag(response, household.version)
    return household
