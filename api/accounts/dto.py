# Author: benoitmarsot

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, model_validator


TaxStatus = Literal["TAXABLE", "IRA"]
AccountStatus = Literal["ACTIVE", "ARCHIVED"]
AccountName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$")
]
ExternalReference = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$")
]


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AccountName
    tax_status: TaxStatus
    household_id: UUID | None = None
    external_reference: ExternalReference | None = None
    base_currency: Literal["USD"] = "USD"


class AccountPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AccountName | None = None
    tax_status: TaxStatus | None = None
    household_id: UUID | None = None
    external_reference: ExternalReference | None = None
    status: Literal["ARCHIVED"] | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "AccountPatch":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        for field in ("name", "tax_status", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        return self


class AccountResponse(BaseModel):
    id: UUID
    name: str
    tax_status: TaxStatus
    household_id: UUID | None
    external_reference: str | None
    base_currency: Literal["USD"]
    status: AccountStatus
    ledger_version: int
    version: int
    created_at: datetime
    updated_at: datetime


class AccountsPage(BaseModel):
    items: list[AccountResponse]
    next_cursor: str | None = None


class AccountCursor(BaseModel):
    tenant_id: UUID
    created_at: AwareDatetime
    id: UUID


class NamedResourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AccountName


class NamedResourcePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AccountName | None = None
    status: Literal["ARCHIVED"] | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "NamedResourcePatch":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        if ("name" in self.model_fields_set and self.name is None) or (
            "status" in self.model_fields_set and self.status is None
        ):
            raise ValueError("Name and status cannot be null.")
        return self


class NamedResourceResponse(BaseModel):
    id: UUID
    name: str
    status: AccountStatus
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


class HouseholdResponse(NamedResourceResponse):
    pass


class HouseholdsPage(BaseModel):
    items: list[HouseholdResponse]
    next_cursor: str | None = None


class SleeveResponse(NamedResourceResponse):
    account_id: UUID
    is_default: bool


class SleevesPage(BaseModel):
    items: list[SleeveResponse]
    next_cursor: str | None = None


class SleeveCursor(AccountCursor):
    account_id: UUID
