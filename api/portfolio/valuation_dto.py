# Author: benoitmarsot

import re
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, Field, WithJsonSchema, model_validator

from ledger.dto import Money, Units
from portfolio.config_dto import Assignment, Input, Restriction, Status


def _flow(value: object) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,20}(?:\.[0-9]{1,8})?", value):
        raise ValueError("Use a signed decimal string with at most eight decimal places.")
    amount = Decimal(value)
    return amount if amount else Decimal(0)


Flow = Annotated[Money, BeforeValidator(_flow), WithJsonSchema({"type": "string"}, mode="validation")]
PreviewLotMethod = Literal["FIFO", "LIFO", "HIFO"]
Warning = Literal[
    "ALL_NONCASH_TARGETS_RESTRICTED", "UNASSIGNED_MODEL", "ARCHIVED_SECURITY", "RESIDUAL_DRIFT",
]


class PreviewRequest(Input):
    account_ids: Annotated[list[UUID], Field(min_length=1, max_length=100)]
    lot_method: PreviewLotMethod
    net_cash_flows: Annotated[dict[UUID, Flow], Field(max_length=100)] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_accounts(self) -> "PreviewRequest":
        ids = set(self.account_ids)
        if len(ids) != len(self.account_ids) or not self.net_cash_flows.keys() <= ids:
            raise ValueError("Account IDs must be unique, and cash flows must refer to requested accounts.")
        return self


class Security(BaseModel):
    id: UUID
    symbol: str
    name: str
    asset_class: str | None
    sector: str | None
    esg_tags: list[str]
    quantity_increment: Units
    status: Status
    version: int


class Price(BaseModel):
    security_id: UUID
    price: Units
    as_of: AwareDatetime


class Snapshot(BaseModel):
    snapshot_id: UUID
    currency: Literal["USD"] = "USD"
    source: Literal["ALPACA_IEX_LATEST_TRADE"] = "ALPACA_IEX_LATEST_TRADE"
    retrieved_at: AwareDatetime
    max_age_seconds: int
    prices: list[Price]


class AssetDrift(BaseModel):
    security_id: UUID | None
    symbol: str | None
    quantity: Units | None
    asset_value: Money
    modeled: bool
    unmodeled_holding: bool
    restriction_ids: list[UUID]
    actual_weight: Units | None
    master_target_weight: Units | None
    effective_target_weight: Units | None
    tolerance: Units | None
    drift: Units | None
    outside_tolerance: bool | None
    effective_drift: Units | None
    outside_effective_tolerance: bool | None


class SleeveDrift(BaseModel):
    sleeve_id: UUID
    sleeve_name: str
    sleeve_version: int
    assignment: Assignment | None
    nav: Money
    status: Literal["CALCULATED", "NOT_CALCULABLE", "UNASSIGNED_MODEL"]
    assets: list[AssetDrift]
    warnings: list[Warning]


class AccountDrift(BaseModel):
    account_id: UUID
    account_version: int
    ledger_version: int
    nav: Money
    snapshot: Snapshot
    active_restrictions: list[Restriction]
    sleeves: list[SleeveDrift]


class SelectedLot(BaseModel):
    lot_id: UUID
    quantity: Units
    estimated_basis: Money
    estimated_proceeds: Money
    estimated_gain_loss: Money


class Order(BaseModel):
    security_id: UUID
    side: Literal["SELL", "BUY"]
    quantity: Units
    price: Units
    estimated_value: Money
    estimated_gain_loss: Money | None
    selected_lots: list[SelectedLot]


class TradeConstraint(BaseModel):
    security_id: UUID
    code: Literal["QUANTITY_INCREMENT", "INSUFFICIENT_AVAILABLE_CASH", "ARCHIVED_SECURITY", "MINIMUM_TRADE_VALUE"]


class SleevePreview(BaseModel):
    sleeve_id: UUID
    cash_flow: Money
    post_flow_nav: Money
    minimum_cash: Money | None
    residual_cash: Money
    orders: list[Order]
    constraints: list[TradeConstraint]
    residual: SleeveDrift


class Proposal(BaseModel):
    id: UUID
    created_at: AwareDatetime
    expires_at: AwareDatetime
    lot_method: PreviewLotMethod
    requested_net_cash_flow: Money
    requires_posted_flow_and_fresh_preview: bool
    current: AccountDrift
    security_metadata: list[Security]
    sleeves: list[SleevePreview]
    estimated_gain_loss: Money
    warnings: list[Warning]
    not_evaluated: tuple[
        Literal["TAX_BUDGET"], Literal["WASH_SALE"], Literal["TRANSACTION_COST"],
        Literal["HOUSEHOLD"], Literal["ASSET_LOCATION"],
    ] = ("TAX_BUDGET", "WASH_SALE", "TRANSACTION_COST", "HOUSEHOLD", "ASSET_LOCATION")
    compliance_status: Literal["NOT_EVALUATED"] = "NOT_EVALUATED"
    execution_eligible: Literal[False] = False


class PreviewSuccess(BaseModel):
    account_id: UUID
    status: Literal["SUCCEEDED"] = "SUCCEEDED"
    proposal: Proposal


class PreviewFailure(BaseModel):
    account_id: UUID
    status: Literal["FAILED"] = "FAILED"
    http_status: int
    code: str
    detail: str


class PreviewResult(BaseModel):
    results: list[Annotated[PreviewSuccess | PreviewFailure, Field(discriminator="status")]]
