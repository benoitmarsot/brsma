# Author: benoitmarsot

import builtins
import hashlib
import json
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import TypeVar
from uuid import UUID

from itsdangerous import BadData
from psycopg.errors import UniqueViolation
from pydantic import ValidationError
from sqlalchemy import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from accounts import ACCOUNTS_PATH, HOUSEHOLDS_PATH, SLEEVES_PATH
from accounts.dto import (
    AccountCreate, AccountCursor, AccountPatch, AccountResponse, AccountsPage, HouseholdResponse,
    HouseholdsPage, NamedResourceCreate, NamedResourcePatch,
    SleeveCursor, SleeveResponse, SleevesPage,
)
from accounts.repository import AccountRepository
from api_dependencies import cursor_serializer
from api_errors import Problem
from ledger.paper import check_order_reservation
from ledger.tax_policy import HouseholdTaxPolicy
from auth import Principal, require_scope


_Resource = TypeVar("_Resource", AccountResponse, HouseholdResponse, SleeveResponse)


class AccountService:
    def __init__(
        self, session: Session, principal: Principal, request_id: str, *, audit_context: dict[str, object] | None = None,
    ) -> None:
        self.repository = AccountRepository(session, principal.tenant_id)
        self.principal = principal
        self.actor = principal.subject
        self.request_id = request_id
        self.audit_context = audit_context

    @contextmanager
    def _write(self) -> Generator[None, None, None]:
        try:
            with self.repository.session.begin():
                yield
        except IntegrityError as exc:
            if (
                isinstance(exc.orig, UniqueViolation)
                and exc.orig.diag.constraint_name == "account_external_reference"
            ):
                raise Problem(
                    409, "EXTERNAL_REFERENCE_EXISTS", "That external reference is already in use."
                ) from exc
            raise

    def _find(self, account_id: UUID, *, lock: bool = False) -> AccountResponse:
        row = self.repository.find(account_id, lock=lock)
        if row is None:
            raise Problem(404, "ACCOUNT_NOT_FOUND", "Account not found.")
        return AccountResponse.model_validate(dict(row))

    def _validate_household(self, household_id: UUID | None) -> None:
        if household_id is not None and not self.repository.lock_active_household(household_id):
            raise Problem(404, "HOUSEHOLD_NOT_FOUND", "Active household not found.")

    def get(self, account_id: UUID) -> AccountResponse:
        require_scope(self.principal, "accounts:read")
        return self._find(account_id)

    def list(self, limit: int, cursor: str | None) -> AccountsPage:
        require_scope(self.principal, "accounts:read")
        items, next_cursor = self._page(
            "accounts-list-v1", limit, cursor, self.repository.list_accounts, AccountResponse,
        )
        return AccountsPage(items=items, next_cursor=next_cursor)

    def list_sleeves(self, account_id: UUID, limit: int, cursor: str | None) -> SleevesPage:
        require_scope(self.principal, "accounts:read")
        self._find(account_id)
        items, next_cursor = self._page(
            "account-sleeves-v1", limit, cursor,
            lambda count, after: self.repository.list_sleeves(account_id, count, after),
            SleeveResponse, account_id=account_id,
        )
        return SleevesPage(items=items, next_cursor=next_cursor)

    def list_households(self, limit: int, cursor: str | None) -> HouseholdsPage:
        require_scope(self.principal, "accounts:read")
        items, next_cursor = self._page(
            "households-list-v1", limit, cursor, self.repository.list_households, HouseholdResponse,
        )
        return HouseholdsPage(items=items, next_cursor=next_cursor)

    def _page(
        self, salt: str, limit: int, cursor: str | None,
        load: Callable[[int, tuple[datetime, UUID] | None], Sequence[RowMapping]],
        response_type: type[_Resource], *, account_id: UUID | None = None,
    ) -> tuple[builtins.list[_Resource], str | None]:
        serializer = cursor_serializer(salt)
        tenant = self.repository.tenant_id
        after: tuple[datetime, UUID] | None = None
        if cursor is not None:
            try:
                data = serializer.loads(cursor)
                marker = (
                    AccountCursor.model_validate(data) if account_id is None
                    else SleeveCursor.model_validate(data)
                )
            except (BadData, ValidationError) as exc:
                raise Problem(422, "INVALID_CURSOR", "Invalid list cursor.") from exc
            if marker.tenant_id != tenant or (isinstance(marker, SleeveCursor) and marker.account_id != account_id):
                raise Problem(422, "INVALID_CURSOR", "Invalid list cursor.")
            after = (marker.created_at, marker.id)
        rows = load(limit + 1, after)
        items = [response_type.model_validate(dict(row)) for row in rows[:limit]]
        if len(rows) <= limit:
            return items, None
        last = items[-1]
        marker = (
            AccountCursor(tenant_id=tenant, created_at=last.created_at, id=last.id)
            if account_id is None else
            SleeveCursor(tenant_id=tenant, created_at=last.created_at, id=last.id, account_id=account_id)
        )
        return items, serializer.dumps(marker.model_dump(mode="json"))

    def create(self, payload: AccountCreate, key: str) -> AccountResponse:
        def create_account() -> AccountResponse:
            self._validate_household(payload.household_id)
            row = self.repository.insert_account(
                payload.name, payload.tax_status, payload.household_id, payload.external_reference
            )
            account = AccountResponse.model_validate(dict(row))
            self.repository.insert_default_sleeve(account.id)
            self._audit("account", account, account_id=account.id)
            return account

        return self._create(payload, key, ACCOUNTS_PATH, AccountResponse, create_account)

    def create_household(self, payload: NamedResourceCreate, key: str) -> HouseholdResponse:
        def create_household() -> HouseholdResponse:
            household = HouseholdResponse.model_validate(dict(self.repository.insert_household(payload.name)))
            self._audit("household", household)
            return household

        return self._create(payload, key, HOUSEHOLDS_PATH, HouseholdResponse, create_household)

    def create_sleeve(self, account_id: UUID, payload: NamedResourceCreate, key: str) -> SleeveResponse:
        def create_sleeve() -> SleeveResponse:
            self._lock_active_account(account_id)
            sleeve = SleeveResponse.model_validate(dict(self.repository.insert_sleeve(account_id, payload.name)))
            self._audit("sleeve", sleeve, account_id=account_id)
            return sleeve

        return self._create(payload, key, SLEEVES_PATH.format(account_id=account_id), SleeveResponse, create_sleeve)

    def _create(
        self, payload: AccountCreate | NamedResourceCreate, key: str, path: str,
        response_type: type[_Resource], create: Callable[[], _Resource],
    ) -> _Resource:
        require_scope(self.principal, "accounts:write")
        canonical = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()

        with self._write():
            if not self.repository.reserve_create(self.actor, key, fingerprint, path=path):
                original = self.repository.find_create(self.actor, key, path=path)
                if original["request_hash"] != fingerprint:
                    raise Problem(
                        409, "IDEMPOTENCY_CONFLICT", "The key was already used with a different body."
                    )
                if original["response_body"] is None:
                    raise Problem(409, "REQUEST_IN_PROGRESS", "Retry this request with the same key.")
                return response_type.model_validate(original["response_body"])

            result = create()
            self.repository.complete_create(self.actor, key, result.model_dump_json(), path=path)
            return result

    def get_household(self, household_id: UUID) -> HouseholdResponse:
        require_scope(self.principal, "accounts:read")
        return self._find_household(household_id)

    def _find_household(self, household_id: UUID, *, lock: bool = False) -> HouseholdResponse:
        row = self.repository.find_household(household_id, lock=lock)
        if row is None:
            raise Problem(404, "HOUSEHOLD_NOT_FOUND", "Household not found.")
        return HouseholdResponse.model_validate(dict(row))

    def get_sleeve(self, account_id: UUID, sleeve_id: UUID) -> SleeveResponse:
        require_scope(self.principal, "accounts:read")
        return self._find_sleeve(account_id, sleeve_id)

    def _find_sleeve(self, account_id: UUID, sleeve_id: UUID) -> SleeveResponse:
        row = self.repository.find_sleeve(account_id, sleeve_id)
        if row is None:
            raise Problem(404, "SLEEVE_NOT_FOUND", "Sleeve not found.")
        return SleeveResponse.model_validate(dict(row))

    def _lock_active_account(self, account_id: UUID) -> None:
        if self._find(account_id, lock=True).status == "ARCHIVED":
            raise Problem(409, "ACCOUNT_ARCHIVED", "Archived accounts cannot receive sleeve changes.")

    def update_household(
        self, household_id: UUID, payload: NamedResourcePatch, version: int,
    ) -> HouseholdResponse:
        require_scope(self.principal, "accounts:write")
        with self._write():
            before = self._find_household(household_id, lock=True)
            if before.version != version:
                raise Problem(412, "STALE_VERSION", "The household version has changed.")
            if before.status == "ARCHIVED":
                raise Problem(409, "HOUSEHOLD_ARCHIVED", "Archived households cannot be modified.")
            if payload.status == "ARCHIVED" and self.repository.has_active_accounts(household_id):
                raise Problem(409, "HOUSEHOLD_HAS_ACTIVE_ACCOUNTS", "Move or archive active accounts first.")
            row = self.repository.update_household(
                household_id, payload.name if payload.name is not None else before.name,
                payload.status or before.status,
            )
            after = HouseholdResponse.model_validate(dict(row))
            self._audit("household", after, before=before)
            return after

    def update_sleeve(
        self, account_id: UUID, sleeve_id: UUID, payload: NamedResourcePatch, version: int,
    ) -> SleeveResponse:
        require_scope(self.principal, "accounts:write")
        with self._write():
            self._lock_active_account(account_id)
            before = self._find_sleeve(account_id, sleeve_id)
            if before.version != version:
                raise Problem(412, "STALE_VERSION", "The sleeve version has changed.")
            if before.status == "ARCHIVED":
                raise Problem(409, "SLEEVE_ARCHIVED", "Archived sleeves cannot be modified.")
            if payload.status == "ARCHIVED":
                if before.is_default:
                    raise Problem(409, "DEFAULT_SLEEVE_REQUIRED", "An active account must keep its default sleeve.")
                if self.repository.has_balances(account_id, sleeve_id=sleeve_id):
                    raise Problem(409, "SLEEVE_NOT_EMPTY", "The sleeve's cash and positions must be zero.")
            row = self.repository.update_sleeve(
                account_id, sleeve_id, payload.name if payload.name is not None else before.name,
                payload.status or before.status,
            )
            after = SleeveResponse.model_validate(dict(row))
            self._audit("sleeve", after, before=before, account_id=account_id)
            return after

    def update(self, account_id: UUID, payload: AccountPatch, version: int) -> AccountResponse:
        require_scope(self.principal, "accounts:write")
        with self._write():
            tax_policy = HouseholdTaxPolicy(self.repository.session, self.principal.tenant_id)
            if "household_id" in payload.model_fields_set:
                tax_policy.lock()
            before = self._find(account_id, lock=True)
            if before.version != version:
                raise Problem(412, "STALE_VERSION", "The account version has changed.")
            if before.status == "ARCHIVED":
                raise Problem(409, "ACCOUNT_ARCHIVED", "Archived accounts cannot be modified.")

            fields = before.model_dump()
            fields.update(payload.model_dump(exclude_unset=True))
            requested = AccountResponse.model_validate(fields)
            if requested.household_id != before.household_id:
                check_order_reservation(self.repository.session, self.principal.tenant_id, account_id)
                self._validate_household(requested.household_id)
                tax_policy.check_membership_change(
                    account_id, before.household_id, requested.household_id, datetime.now(timezone.utc).date(),
                    taxable=before.tax_status == "TAXABLE",
                )
            if requested.tax_status != before.tax_status and before.ledger_version > 0:
                raise Problem(409, "TAX_STATUS_LOCKED", "Tax status cannot change after ledger activity.")
            if requested.status == "ARCHIVED":
                check_order_reservation(self.repository.session, self.principal.tenant_id, account_id)
            if requested.status == "ARCHIVED" and self.repository.has_balances(account_id):
                raise Problem(409, "ACCOUNT_NOT_EMPTY", "All sleeve balances and positions must be zero.")

            row = self.repository.update_account(
                account_id, name=requested.name, household_id=requested.household_id,
                tax_status=requested.tax_status, external_reference=requested.external_reference,
                status=requested.status,
            )
            after = AccountResponse.model_validate(dict(row))
            self._audit("account", after, before=before, account_id=account_id)
            return after

    def _audit(
        self, resource_type: str, after: AccountResponse | HouseholdResponse | SleeveResponse, *,
        before: AccountResponse | HouseholdResponse | SleeveResponse | None = None,
        account_id: UUID | None = None,
    ) -> None:
        changes: dict[str, object] = {"after": after.model_dump(mode="json")}
        if before is not None:
            changes["before"] = before.model_dump(mode="json")
        if self.audit_context is not None:
            changes["ai_workflow"] = self.audit_context
        action = "CREATE" if before is None else ("ARCHIVE" if after.status == "ARCHIVED" else "UPDATE")
        self.repository.audit(
            self.actor, self.request_id, action, json.dumps(changes),
            resource_type=resource_type, resource_id=after.id, account_id=account_id,
        )
