# Author: benoitmarsot

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query, Request, Response

from accounts.controller import IfMatch, ReadPrincipal, WritePrincipal, _require_version, _set_etag
from api_dependencies import DatabaseSession, IdempotencyKey
from auth import Principal
from ledger.dto import PageQuery
from portfolio.config_dto import (
    Assignment, AssignmentCreate, Draft, ModelCreate, ModelPatch, ModelRecord, Page, Publish,
    Restriction, RestrictionCreate, RestrictionPatch, VersionDetail, VersionRecord,
)
from portfolio.config_service import ASSIGNMENTS_PATH, MODELS_PATH, RESTRICTIONS_PATH, PortfolioConfig


router = APIRouter(tags=["portfolio configuration"])
Pagination = Annotated[PageQuery, Query()]


def _config(request: Request, session: DatabaseSession, principal: Principal) -> PortfolioConfig:
    return PortfolioConfig(session, principal, request.state.request_id)


@router.get(MODELS_PATH)
def list_models(
    request: Request, session: DatabaseSession, principal: ReadPrincipal, page: Pagination,
) -> Page[ModelRecord]:
    return _config(request, session, principal).models(page.limit, page.cursor)


@router.post(MODELS_PATH, status_code=201)
def create_model(
    body: ModelCreate, request: Request, response: Response, session: DatabaseSession,
    principal: WritePrincipal, key: IdempotencyKey,
) -> ModelRecord:
    result = _config(request, session, principal).create_model(body, key)
    response.headers["Location"] = f"{MODELS_PATH}/{result.id}"
    _set_etag(response, result.version)
    return result


@router.get(f"{MODELS_PATH}/{{model_id}}")
def get_model(
    model_id: UUID, request: Request, response: Response, session: DatabaseSession, principal: ReadPrincipal,
) -> ModelRecord:
    result = _config(request, session, principal).model(model_id)
    _set_etag(response, result.version)
    return result


@router.patch(f"{MODELS_PATH}/{{model_id}}")
def patch_model(
    model_id: UUID, body: ModelPatch, request: Request, response: Response, session: DatabaseSession,
    principal: WritePrincipal, if_match: IfMatch = None,
) -> ModelRecord:
    result = _config(request, session, principal).patch_model(model_id, body, _require_version(if_match))
    _set_etag(response, result.version)
    return result


_VERSIONS = f"{MODELS_PATH}/{{model_id}}/versions"
_VERSION = f"{_VERSIONS}/{{version_id}}"


@router.get(_VERSIONS)
def list_versions(
    model_id: UUID, request: Request, session: DatabaseSession, principal: ReadPrincipal, page: Pagination,
) -> Page[VersionRecord]:
    return _config(request, session, principal).versions(model_id, page.limit, page.cursor)


@router.post(_VERSIONS, status_code=201)
def create_version(
    model_id: UUID, body: Draft, request: Request, response: Response, session: DatabaseSession,
    principal: WritePrincipal, key: IdempotencyKey,
) -> VersionDetail:
    result = _config(request, session, principal).create_version(model_id, body, key)
    response.headers["Location"] = _VERSION.format(model_id=model_id, version_id=result.id)
    _set_etag(response, result.version)
    return result


@router.get(_VERSION)
def get_version(
    model_id: UUID, version_id: UUID, request: Request, response: Response,
    session: DatabaseSession, principal: ReadPrincipal,
) -> VersionDetail:
    result = _config(request, session, principal).detail(model_id, version_id)
    _set_etag(response, result.version)
    return result


@router.patch(_VERSION)
def patch_version(
    model_id: UUID, version_id: UUID, body: Draft, request: Request, response: Response,
    session: DatabaseSession, principal: WritePrincipal, if_match: IfMatch = None,
) -> VersionDetail:
    result = _config(request, session, principal).patch_version(model_id, version_id, body, _require_version(if_match))
    _set_etag(response, result.version)
    return result


@router.post(f"{_VERSION}/publish")
def publish_version(
    model_id: UUID, version_id: UUID, request: Request, response: Response,
    session: DatabaseSession, principal: WritePrincipal, key: IdempotencyKey,
    body: Annotated[Publish, Body()] = Publish(),
) -> VersionDetail:
    result = _config(request, session, principal).publish(model_id, version_id, body, key)
    _set_etag(response, result.version)
    return result


@router.get(ASSIGNMENTS_PATH)
def list_assignments(
    account_id: UUID, sleeve_id: UUID, request: Request, session: DatabaseSession, principal: ReadPrincipal,
    page: Pagination,
) -> Page[Assignment]:
    return _config(request, session, principal).assignments(account_id, sleeve_id, page.limit, page.cursor)


@router.get(f"{ASSIGNMENTS_PATH}/{{assignment_id}}")
def get_assignment(
    account_id: UUID, sleeve_id: UUID, assignment_id: UUID, request: Request, session: DatabaseSession,
    principal: ReadPrincipal,
) -> Assignment:
    return _config(request, session, principal).assignment(account_id, sleeve_id, assignment_id)


@router.post(ASSIGNMENTS_PATH, status_code=201)
def assign_model(
    account_id: UUID, sleeve_id: UUID, body: AssignmentCreate, request: Request, response: Response,
    session: DatabaseSession, principal: WritePrincipal, key: IdempotencyKey,
) -> Assignment:
    result = _config(request, session, principal).assign(account_id, sleeve_id, body, key)
    response.headers["Location"] = f"{ASSIGNMENTS_PATH.format(account_id=account_id, sleeve_id=sleeve_id)}/{result.id}"
    return result


@router.get(RESTRICTIONS_PATH)
def list_restrictions(
    account_id: UUID, request: Request, session: DatabaseSession, principal: ReadPrincipal, page: Pagination,
) -> Page[Restriction]:
    return _config(request, session, principal).restrictions(account_id, page.limit, page.cursor)


_RESTRICTION = f"{RESTRICTIONS_PATH}/{{restriction_id}}"


@router.post(RESTRICTIONS_PATH, status_code=201)
def create_restriction(
    account_id: UUID, body: RestrictionCreate, request: Request, response: Response, session: DatabaseSession,
    principal: WritePrincipal, key: IdempotencyKey,
) -> Restriction:
    result = _config(request, session, principal).create_restriction(account_id, body, key)
    response.headers["Location"] = _RESTRICTION.format(account_id=account_id, restriction_id=result.id)
    _set_etag(response, result.version)
    return result


@router.get(_RESTRICTION)
def get_restriction(
    account_id: UUID, restriction_id: UUID, request: Request, response: Response, session: DatabaseSession,
    principal: ReadPrincipal,
) -> Restriction:
    result = _config(request, session, principal).restriction(account_id, restriction_id)
    _set_etag(response, result.version)
    return result


@router.patch(_RESTRICTION)
def patch_restriction(
    account_id: UUID, restriction_id: UUID, body: RestrictionPatch, request: Request, response: Response,
    session: DatabaseSession, principal: WritePrincipal, if_match: IfMatch = None,
) -> Restriction:
    result = _config(request, session, principal).patch_restriction(account_id, restriction_id, body, _require_version(if_match))
    _set_etag(response, result.version)
    return result
