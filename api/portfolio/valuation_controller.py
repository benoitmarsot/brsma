# Author: benoitmarsot

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from api_dependencies import DatabaseSession, IdempotencyKey
from auth import Principal, can_read_ledger, require_scope
from portfolio.valuation_dto import AccountDrift, PreviewRequest, PreviewResult, Proposal
from portfolio.valuation_service import PREVIEW_PATH, PROPOSAL_PATH, ValuationService


router = APIRouter(tags=["valuation and rebalance"])
LedgerRead = Annotated[Principal, Depends(can_read_ledger)]


@router.get("/api/v1/accounts/{account_id}/drift")
def get_drift(account_id: UUID, request: Request, session: DatabaseSession, principal: LedgerRead) -> AccountDrift:
    require_scope(principal, "accounts:read")
    return ValuationService(session, principal, request.state.request_id).drift(account_id)


@router.post(PREVIEW_PATH)
def preview(
    body: PreviewRequest, request: Request, session: DatabaseSession, principal: LedgerRead, key: IdempotencyKey,
) -> PreviewResult:
    require_scope(principal, "accounts:write")
    return ValuationService(session, principal, request.state.request_id).preview(body, key)


@router.get(PROPOSAL_PATH)
def get_proposal(proposal_id: UUID, request: Request, session: DatabaseSession, principal: LedgerRead) -> Proposal:
    require_scope(principal, "accounts:read")
    return ValuationService(session, principal, request.state.request_id).get_proposal(proposal_id)
