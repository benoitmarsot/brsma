# Author: benoitmarsot

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer,
    StringConstraints, WithJsonSchema, model_validator,
)


def _decimal(value: object, scale: int) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(
        rf"[0-9]{{1,{28 - scale}}}(?:\.[0-9]{{1,{scale}}})?", value
    ):
        raise ValueError(f"Use a nonnegative decimal string with at most {scale} decimal places.")
    return Decimal(f"{Decimal(value):.{scale}f}")


def _date(value: object) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use a date in YYYY-MM-DD format.")
    return date.fromisoformat(value)


Money = Annotated[Decimal, PlainSerializer(lambda value: format(value, ".8f"), return_type=str, when_used="json")]
Units = Annotated[Decimal, PlainSerializer(lambda value: format(value, ".12f"), return_type=str, when_used="json")]
PositiveMoney = Annotated[
    Money, BeforeValidator(lambda value: _decimal(value, 8)), Field(gt=0),
    WithJsonSchema({"type": "string"}, mode="validation"),
]
PositiveUnits = Annotated[
    Units, BeforeValidator(lambda value: _decimal(value, 12)), Field(gt=0),
    WithJsonSchema({"type": "string"}, mode="validation"),
]
Fees = Annotated[
    Money, BeforeValidator(lambda value: _decimal(value, 8)),
    WithJsonSchema({"type": "string"}, mode="validation"),
]
TradeDate = Annotated[
    date, BeforeValidator(_date), WithJsonSchema({"type": "string", "format": "date"}, mode="validation"),
]
Source = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]+$")
]
ExternalId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$")
]
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")
]
LotMethod = Literal["FIFO", "LIFO", "HIFO", "SPECIFIC_ID"]
TransactionType = Literal["DEPOSIT", "WITHDRAWAL", "DIVIDEND", "BUY", "SELL", "REVERSAL"]
HoldingPeriod = Literal["SHORT_TERM", "LONG_TERM", "UNCLASSIFIED"]


class EventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sleeve_id: UUID
    trade_date: TradeDate
    source: Source = "API"
    external_event_id: ExternalId | None = None


class Deposit(EventInput):
    type: Literal["DEPOSIT"]
    amount: PositiveMoney


class Withdrawal(EventInput):
    type: Literal["WITHDRAWAL"]
    amount: PositiveMoney


class Dividend(EventInput):
    type: Literal["DIVIDEND"]
    amount: PositiveMoney
    security_id: UUID


class Trade(EventInput):
    security_id: UUID
    quantity: PositiveUnits
    unit_price: PositiveUnits
    fees: Fees = Decimal("0.00000000")


class Buy(Trade):
    type: Literal["BUY"]


class LotSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_id: UUID
    quantity: PositiveUnits


class Sell(Trade):
    type: Literal["SELL"]
    lot_method: LotMethod
    lots: Annotated[list[LotSelection], Field(min_length=1, max_length=1000)] | None = None

    @model_validator(mode="after")
    def validate_selection(self) -> "Sell":
        if self.lot_method == "SPECIFIC_ID":
            if not self.lots or len({lot.lot_id for lot in self.lots}) != len(self.lots):
                raise ValueError("SPECIFIC_ID requires unique lot IDs.")
        elif "lots" in self.model_fields_set:
            raise ValueError("Only SPECIFIC_ID accepts explicit lots.")
        return self


Posting = Annotated[Deposit | Withdrawal | Dividend | Buy | Sell, Field(discriminator="type")]


class ReversalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class TransactionFields(BaseModel):
    sleeve_id: UUID
    type: TransactionType
    trade_date: date
    security_id: UUID | None = None
    quantity: Units | None = None
    unit_price: Units | None = None
    amount: Money | None = None
    fees: Money = Decimal("0.00000000")
    lot_method: LotMethod | None = None
    source: str = "API"
    external_event_id: str | None = None
    reverses_id: UUID | None = None
    reason: str | None = None


class TransactionRecord(TransactionFields):
    id: UUID
    account_id: UUID
    actor_id: str
    ledger_version: int
    recorded_at: AwareDatetime
    created_at: AwareDatetime


class CashEntry(BaseModel):
    id: UUID
    signed_amount: Money
    currency: Literal["USD"]


class DisposalFields(BaseModel):
    tax_lot_id: UUID
    quantity: Units
    basis_removed: Money
    net_proceeds: Money
    realized_gain_loss: Money
    holding_period_class: HoldingPeriod


class Disposal(DisposalFields):
    id: UUID


class TransactionResponse(TransactionRecord):
    cash_entries: list[CashEntry]
    created_lot_ids: list[UUID]
    disposals: list[Disposal]


class TaxLot(BaseModel):
    id: UUID
    acquired_date: date
    remaining_quantity: Units
    remaining_cost_basis: Money
    created_at: AwareDatetime


class TransactionFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sleeve_id: UUID | None = None
    type: TransactionType | None = None
    from_date: TradeDate | None = None
    to_date: TradeDate | None = None
    external_event_id: ExternalId | None = None


class TransactionQuery(TransactionFilters):
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    cursor: Annotated[str, Field(min_length=1, max_length=1000)] | None = None


class TransactionsPage(BaseModel):
    items: list[TransactionRecord]
    ledger_version: int
    next_cursor: str | None


class LedgerCursor(BaseModel):
    tenant_id: UUID
    account_id: UUID
    filter_hash: str
    ledger_version: int | None
    created_at: AwareDatetime
    id: UUID


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: Annotated[int, Field(ge=1, le=200)] = 50
    cursor: Annotated[str, Field(min_length=1, max_length=1000)] | None = None


class HoldingsQuery(PageQuery):
    sleeve_id: UUID | None = None


class SecurityLabel(BaseModel):
    id: UUID
    symbol: str
    name: str
    status: str


class SecurityLabelsPage(BaseModel):
    items: list[SecurityLabel]
    next_cursor: UUID | None


class SymbolMatches(BaseModel):
    symbol: str
    items: list[SecurityLabel]
    has_more: bool


class SecurityLookup(BaseModel):
    results: list[SymbolMatches]


class SaleSuggestion(BaseModel):
    status: Literal["MOCK_DRAFT"] = "MOCK_DRAFT"
    account_id: UUID
    sleeve_id: UUID
    security: SecurityLabel
    quantity: Units
    available_quantity: Units
    ledger_version: int


class Holding(BaseModel):
    id: UUID
    sleeve_id: UUID
    sleeve_name: str
    security_id: UUID
    security_symbol: str
    security_name: str
    quantity: Units
    adjusted_cost_basis: Money
    created_at: AwareDatetime


class HoldingsPage(BaseModel):
    items: list[Holding]
    cash_balance: Money
    currency: Literal["USD"] = "USD"
    ledger_version: int
    next_cursor: str | None


class TaxLotsQuery(PageQuery):
    sleeve_id: UUID | None = None
    security_id: UUID | None = None
    state: Literal["OPEN", "CLOSED"] | None = None


class TaxLotRecord(TaxLot):
    sleeve_id: UUID
    security_id: UUID
    opening_transaction_id: UUID
    original_quantity: Units
    original_cost_basis: Money
    opening_reversed_by_transaction_id: UUID | None


class TaxLotsPage(BaseModel):
    items: list[TaxLotRecord]
    ledger_version: int
    next_cursor: str | None


class LotDisposalRecord(Disposal):
    sell_transaction_id: UUID
    reversed_by_transaction_id: UUID | None
    created_at: AwareDatetime


class TaxLotDetail(TaxLotRecord):
    disposals: list[LotDisposalRecord]
    ledger_version: int
    next_cursor: str | None


class AuditEvent(BaseModel):
    id: UUID
    actor_id: str
    request_id: str
    resource_type: str
    resource_id: UUID
    account_id: UUID
    transaction_id: UUID | None
    action: str
    reason: str | None
    changes: dict[str, object]
    created_at: AwareDatetime


class AuditEventsPage(BaseModel):
    items: list[AuditEvent]
    next_cursor: str | None
