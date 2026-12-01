# Author: benoitmarsot

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from api_dependencies import DatabaseSession, IdempotencyKey
from auth import Principal, can_read_audit, can_read_ledger, can_reverse_ledger, can_write_ledger
from ledger import ACCOUNT_LEDGER_PATH, TRANSACTIONS_PATH
from ledger.alpaca import EquityImport, EquityMatch, EquityPrice, Symbol
from ledger.dto import (
    AuditEventsPage, HoldingsPage, HoldingsQuery, PageQuery, Posting, ReversalRequest, SecurityLabel, SecurityLabelsPage,
    TaxLotDetail, TaxLotsPage, TaxLotsQuery, TransactionFilters, TransactionQuery,
    TransactionResponse, TransactionsPage,
)
from ledger.service import LedgerService


router = APIRouter(prefix=ACCOUNT_LEDGER_PATH, tags=["ledger"])
ReadPrincipal = Annotated[Principal, Depends(can_read_ledger)]
WritePrincipal = Annotated[Principal, Depends(can_write_ledger)]
ReversePrincipal = Annotated[Principal, Depends(can_reverse_ledger)]
AuditPrincipal = Annotated[Principal, Depends(can_read_audit)]


def _service(
    request: Request, session: DatabaseSession, principal: Principal, account_id: UUID,
) -> LedgerService:
    return LedgerService(session, principal, request.state.request_id, account_id)


def _set_location(response: Response, result: TransactionResponse) -> None:
    path = TRANSACTIONS_PATH.format(account_id=result.account_id)
    response.headers["Location"] = f"{path}/{result.id}"


@router.post("/transactions", status_code=201)
def post_transaction(
    account_id: UUID, payload: Posting, request: Request, response: Response,
    principal: WritePrincipal, session: DatabaseSession, idempotency_key: IdempotencyKey,
) -> TransactionResponse:
    result = _service(request, session, principal, account_id).post(payload, idempotency_key)
    _set_location(response, result)
    return result


@router.get("/transactions")
def list_transactions(
    account_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
    query: Annotated[TransactionQuery, Query()],
) -> TransactionsPage:
    filters = TransactionFilters.model_validate(query.model_dump(mode="json", exclude={"limit", "cursor"}))
    return _service(request, session, principal, account_id).list(filters, query.limit, query.cursor)


@router.get("/transactions/{transaction_id}")
def get_transaction(
    account_id: UUID, transaction_id: UUID, request: Request,
    principal: ReadPrincipal, session: DatabaseSession,
) -> TransactionResponse:
    return _service(request, session, principal, account_id).get(transaction_id)


@router.post("/transactions/{transaction_id}/reverse", status_code=201)
def reverse_transaction(
    account_id: UUID, transaction_id: UUID, payload: ReversalRequest, request: Request, response: Response,
    principal: ReversePrincipal, session: DatabaseSession, idempotency_key: IdempotencyKey,
) -> TransactionResponse:
    result = _service(request, session, principal, account_id).reverse(transaction_id, payload, idempotency_key)
    _set_location(response, result)
    return result


@router.get("/holdings")
def list_holdings(
    account_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
    query: Annotated[HoldingsQuery, Query()],
) -> HoldingsPage:
    return _service(request, session, principal, account_id).list_holdings(query)


@router.get("/securities")
def list_security_labels(
    account_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: UUID | None = None, security_id: UUID | None = None,
) -> SecurityLabelsPage:
    return _service(request, session, principal, account_id).list_security_labels(limit, cursor, security_id)


@router.get("/securities/lookup")
def lookup_equity_symbol(
    account_id: UUID, symbol: Symbol, request: Request, principal: ReadPrincipal, session: DatabaseSession,
) -> EquityMatch:
    return _service(request, session, principal, account_id).lookup_equity_symbol(symbol)


@router.post("/securities/import")
def import_equity(
    account_id: UUID, payload: EquityImport, request: Request, principal: WritePrincipal, session: DatabaseSession,
) -> SecurityLabel:
    return _service(request, session, principal, account_id).import_equity(payload)


@router.get("/securities/price")
def lookup_symbol_price(
    account_id: UUID, symbol: Symbol, request: Request, principal: ReadPrincipal, session: DatabaseSession,
) -> EquityPrice:
    return _service(request, session, principal, account_id).lookup_symbol_price(symbol)


@router.get("/securities/{security_id}/price")
def lookup_security_price(
    account_id: UUID, security_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
) -> EquityPrice:
    return _service(request, session, principal, account_id).lookup_security_price(security_id)


@router.get("/tax-lots")
def list_tax_lots(
    account_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
    query: Annotated[TaxLotsQuery, Query()],
) -> TaxLotsPage:
    return _service(request, session, principal, account_id).list_tax_lots(query)


@router.get("/tax-lots/{lot_id}")
def get_tax_lot(
    account_id: UUID, lot_id: UUID, request: Request, principal: ReadPrincipal, session: DatabaseSession,
    query: Annotated[PageQuery, Query()],
) -> TaxLotDetail:
    return _service(request, session, principal, account_id).get_tax_lot(lot_id, query)


@router.get("/audit-events")
def list_audit_events(
    account_id: UUID, request: Request, principal: AuditPrincipal, session: DatabaseSession,
    query: Annotated[PageQuery, Query()],
) -> AuditEventsPage:
    return _service(request, session, principal, account_id).list_audit_events(query)
