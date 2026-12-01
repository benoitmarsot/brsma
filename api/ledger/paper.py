# Author: benoitmarsot

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from api_errors import Problem


PAPER_SOURCE = "PAPER_EXECUTION"


def check_order_reservation(session: Session, tenant_id: UUID, account_id: UUID, batch_id: UUID | None = None) -> None:
    holder = session.execute(text("""
        SELECT batch_id FROM core.paper_order_reservation
        WHERE tenant_id = :tenant AND account_id = :account
    """), {"tenant": tenant_id, "account": account_id}).scalar_one_or_none()
    if batch_id is not None and holder != batch_id:
        raise Problem(409, "ORDER_RESERVATION_MISSING", "This account is not reserved for this paper batch.")
    if batch_id is None and holder is not None:
        raise Problem(409, "ORDER_RESERVATION_ACTIVE", "Complete or cancel the paper batch before changing the ledger.")
