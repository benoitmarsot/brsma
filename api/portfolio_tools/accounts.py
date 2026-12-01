# Author: benoitmarsot

from uuid import UUID

from sqlalchemy.orm import Session

from accounts.dto import NamedResourceCreate, SleeveResponse
from accounts.service import AccountService
from auth import Principal


def create_sleeve(
    session: Session, principal: Principal, request_id: str, account_id: UUID,
    payload: NamedResourceCreate, idempotency_key: str,
) -> SleeveResponse:
    return AccountService(session, principal, request_id).create_sleeve(account_id, payload, idempotency_key)
