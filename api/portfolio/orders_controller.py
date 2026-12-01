# Author: benoitmarsot

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from api_dependencies import DatabaseSession, IdempotencyKey
from auth import Principal, _authenticate
from ledger.dto import PageQuery
from portfolio.config_dto import Page
from portfolio.orders_dto import BatchRequest, BatchSummary, OrderAction, OrderBatch, PaperFill, Reconciliation, SimulatedFill
from portfolio.orders_service import ORDERS_PATH, PaperOrders


router = APIRouter(prefix=ORDERS_PATH, tags=["paper orders"])
Authenticated = Annotated[Principal, Depends(_authenticate)]
Pagination = Annotated[PageQuery, Query()]


def _orders(request: Request, session: DatabaseSession, principal: Authenticated) -> PaperOrders:
    return PaperOrders(session, principal, request.state.request_id)


@router.get("")
def list_order_batches(request: Request, session: DatabaseSession, principal: Authenticated, page: Pagination) -> Page[BatchSummary]:
    return _orders(request, session, principal).batches(page.limit, page.cursor)


@router.post("/approvals", status_code=201)
def request_approval(
    body: BatchRequest, request: Request, response: Response, session: DatabaseSession,
    principal: Authenticated, key: IdempotencyKey,
) -> OrderBatch:
    batch = _orders(request, session, principal).request(body, key)
    response.headers["Location"] = f"{ORDERS_PATH}/{batch.id}"
    return batch


@router.post("/batch")
def submit_order_batch(
    body: BatchRequest, request: Request, session: DatabaseSession, principal: Authenticated, key: IdempotencyKey,
) -> OrderBatch:
    return _orders(request, session, principal).submit(body, key)


@router.get("/{batch_id}")
def get_order_batch(batch_id: UUID, request: Request, session: DatabaseSession, principal: Authenticated) -> OrderBatch:
    return _orders(request, session, principal).detail(batch_id)


@router.post("/{batch_id}/actions")
def update_order_batch(
    batch_id: UUID, body: OrderAction, request: Request, session: DatabaseSession,
    principal: Authenticated, key: IdempotencyKey,
) -> OrderBatch:
    return _orders(request, session, principal).action(batch_id, body, key)


@router.get("/{batch_id}/fills")
def list_paper_fills(
    batch_id: UUID, request: Request, session: DatabaseSession, principal: Authenticated, page: Pagination,
) -> Page[PaperFill]:
    return _orders(request, session, principal).fills(batch_id, page.limit, page.cursor)


@router.post("/{batch_id}/fills", status_code=201)
def simulate_paper_fill(
    batch_id: UUID, body: SimulatedFill, request: Request, session: DatabaseSession,
    principal: Authenticated, key: IdempotencyKey,
) -> PaperFill:
    return _orders(request, session, principal).fill(batch_id, body, key)


@router.get("/{batch_id}/reconciliation")
def reconcile_paper_batch(
    batch_id: UUID, request: Request, session: DatabaseSession, principal: Authenticated,
) -> Reconciliation:
    return _orders(request, session, principal).reconciliation(batch_id)
