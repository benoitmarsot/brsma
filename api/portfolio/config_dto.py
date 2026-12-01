# Author: benoitmarsot

from decimal import Decimal
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import (
    AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints,
    WithJsonSchema, model_validator,
)

from ledger.dto import Fees, Money, Reason, Units, _decimal


Status = Literal["ACTIVE", "ARCHIVED"]
RestrictionType = Literal["SECURITY", "SECTOR", "ESG_TAG"]
RestrictionStatus = Literal["ACTIVE", "INACTIVE"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$")]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")]
WeightInput = Annotated[
    Units, BeforeValidator(lambda value: _decimal(value, 12)), Field(le=1),
    WithJsonSchema({"type": "string"}, mode="validation"),
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Publish(Input):
    pass


class ModelCreate(Input):
    name: Name
    description: Description | None = None


class ModelPatch(Input):
    name: Name | None = None
    description: Description | None = None
    status: Status | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "ModelPatch":
        if not self.model_fields_set or any(
            name in self.model_fields_set and getattr(self, name) is None for name in ("name", "status")
        ):
            raise ValueError("Provide changes; only description can be null.")
        return self


class ModelRecord(BaseModel):
    id: UUID
    name: str
    description: str | None
    status: Status
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


class Allocation(BaseModel):
    asset_type: Literal["CASH", "SECURITY"]
    security_id: UUID | None
    target_weight: Units
    tolerance: Units


class AllocationInput(Input):
    asset_type: Literal["CASH", "SECURITY"]
    security_id: UUID | None = None
    target_weight: WeightInput
    tolerance: WeightInput

    @model_validator(mode="after")
    def validate_asset(self) -> "AllocationInput":
        if (self.asset_type == "CASH") != (self.security_id is None):
            raise ValueError("Only security allocations require a security ID.")
        return self


class Draft(Input):
    allocations: Annotated[list[AllocationInput], Field(max_length=1000)]

    @model_validator(mode="after")
    def unique_assets(self) -> "Draft":
        if len({item.security_id for item in self.allocations}) != len(self.allocations):
            raise ValueError("Each security and cash may appear at most once.")
        return self


class VersionRecord(BaseModel):
    id: UUID
    model_id: UUID
    version_number: int
    state: Literal["DRAFT", "PUBLISHED"]
    published_at: AwareDatetime | None
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


class VersionDetail(VersionRecord):
    allocations: list[Allocation]


class AssignmentCreate(Input):
    model_version_id: UUID
    minimum_cash_amount: Fees = Decimal(0)
    minimum_cash_weight: WeightInput = Decimal(0)


class Assignment(BaseModel):
    id: UUID
    account_id: UUID
    sleeve_id: UUID
    model_version_id: UUID
    model_id: UUID | None = None
    model_name: str | None = None
    model_version_number: int | None = None
    minimum_cash_amount: Money
    minimum_cash_weight: Units
    assigned_at: AwareDatetime
    superseded_at: AwareDatetime | None
    created_at: AwareDatetime


RestrictionValue = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]+$")
]


class RestrictionCreate(Input):
    type: RestrictionType
    value: RestrictionValue
    scope: Literal["BUY_ONLY"] = "BUY_ONLY"
    reason: Reason | None = None

    @model_validator(mode="after")
    def canonicalize(self) -> "RestrictionCreate":
        if self.type == "SECURITY":
            self.value = str(UUID(self.value))
        else:
            self.value = self.value.upper()
            if len(self.value) > 64:
                raise ValueError("The canonical restriction code is too long.")
        return self


class RestrictionPatch(Input):
    type: RestrictionType | None = None
    value: RestrictionValue | None = None
    reason: Reason | None = None
    status: RestrictionStatus | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "RestrictionPatch":
        if not self.model_fields_set or any(
            name in self.model_fields_set and getattr(self, name) is None for name in ("type", "value", "status")
        ):
            raise ValueError("Provide changes; only reason can be null.")
        return self


class Restriction(BaseModel):
    id: UUID
    account_id: UUID
    type: RestrictionType
    value: str
    scope: Literal["BUY_ONLY"]
    reason: str | None
    status: RestrictionStatus
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


_Item = TypeVar("_Item", bound=BaseModel)


class Page(BaseModel, Generic[_Item]):
    items: list[_Item]
    next_cursor: str | None
