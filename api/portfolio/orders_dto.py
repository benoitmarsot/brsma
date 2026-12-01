# Author: benoitmarsot

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from ledger.dto import Fees, Money, PositiveUnits, Units
from portfolio.config_dto import Input


OrderState = Literal[
    "CREATED", "APPROVED", "QUEUED", "SUBMITTED", "PARTIALLY_FILLED", "FILLED",
    "REJECTED", "CANCEL_REQUESTED", "CANCELLED",
]


class BatchRequest(Input):
    proposal_ids: Annotated[list[UUID], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique(self) -> "BatchRequest":
        if len(set(self.proposal_ids)) != len(self.proposal_ids):
            raise ValueError("Proposal IDs must be unique.")
        self.proposal_ids.sort()
        return self


class OrderAction(Input):
    action: Literal["APPROVE", "REJECT", "ACKNOWLEDGE", "CANCEL"]


class FillTerms(Input):
    block_id: UUID
    quantity: PositiveUnits
    unit_price: PositiveUnits
    fees: Fees = Decimal(0)


class SimulatedFill(FillTerms):
    id: UUID


class ReservedLot(BaseModel):
    lot_id: UUID
    quantity: Units


class ChildOrder(BaseModel):
    id: UUID
    account_id: UUID
    sleeve_id: UUID
    quantity: Units
    filled_quantity: Units = Decimal(0)
    remaining_lots: list[ReservedLot]


class OrderBlock(BaseModel):
    id: UUID
    security_id: UUID
    symbol: str
    side: Literal["BUY", "SELL"]
    limit_price: Units
    quantity_increment: Units
    venue: Literal["LOCAL_PAPER"] = "LOCAL_PAPER"
    order_type: Literal["LIMIT"] = "LIMIT"
    settlement: Literal["SIMULATED_T_PLUS_1"] = "SIMULATED_T_PLUS_1"
    orders: list[ChildOrder]


class Transition(BaseModel):
    state: OrderState
    at: AwareDatetime


class OrderBatch(BaseModel):
    id: UUID
    proposal_ids: list[UUID]
    state: OrderState
    created_at: AwareDatetime
    expires_at: AwareDatetime
    history: list[Transition]
    blocks: list[OrderBlock]


class BatchSummary(BaseModel):
    id: UUID
    state: OrderState
    created_at: AwareDatetime
    proposal_ids: list[UUID]


class FillAllocation(BaseModel):
    child_id: UUID
    account_id: UUID
    sleeve_id: UUID
    transaction_id: UUID
    quantity: Units
    consideration: Money
    fees: Money
    lots: list[ReservedLot]


class PaperFill(BaseModel):
    id: UUID
    batch_id: UUID
    block_id: UUID
    quantity: Units
    unit_price: Units
    consideration: Money
    fees: Money
    trade_date: date
    settle_date: date
    reconciled_at_posting: Literal[True] = True
    allocations: list[FillAllocation]


class Reconciliation(BaseModel):
    status: Literal["RECONCILED", "MISMATCH"]
    fill_count: int
    mismatched_fill_ids: list[UUID]
