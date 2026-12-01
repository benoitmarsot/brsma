# Author: benoitmarsot

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.orm import Session

from accounts import ACCOUNTS_PATH


ACCOUNT_COLUMNS = """
    id, household_id, external_reference, name, tax_status, base_currency,
    status, ledger_version, version, created_at, updated_at
"""
HOUSEHOLD_COLUMNS = "id, name, status, version, created_at, updated_at"
SLEEVE_COLUMNS = f"{HOUSEHOLD_COLUMNS}, account_id, is_default"


class AccountRepository:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id

    def find(self, account_id: UUID, *, lock: bool = False) -> RowMapping | None:
        query = f"SELECT {ACCOUNT_COLUMNS} FROM core.account WHERE tenant_id = :tenant AND id = :id"
        if lock:
            query += " FOR UPDATE"
        return self.session.execute(
            text(query), {"tenant": self.tenant_id, "id": account_id}
        ).mappings().one_or_none()

    def list_accounts(
        self, limit: int, after: tuple[datetime, UUID] | None,
    ) -> Sequence[RowMapping]:
        query = f"SELECT {ACCOUNT_COLUMNS} FROM core.account WHERE tenant_id = :tenant"
        params: dict[str, object] = {"tenant": self.tenant_id, "limit": limit}
        if after is not None:
            query += " AND (created_at, id) > (:created_at, :id)"
            params.update(created_at=after[0], id=after[1])
        query += " ORDER BY created_at, id LIMIT :limit"
        return self.session.execute(text(query), params).mappings().all()

    def lock_active_household(self, household_id: UUID) -> bool:
        return self.session.execute(
            text("""
                SELECT id FROM core.household
                WHERE tenant_id = :tenant AND id = :id AND status = 'ACTIVE'
                FOR SHARE
            """),
            {"tenant": self.tenant_id, "id": household_id},
        ).scalar_one_or_none() is not None

    def find_household(self, household_id: UUID, *, lock: bool = False) -> RowMapping | None:
        query = f"SELECT {HOUSEHOLD_COLUMNS} FROM core.household WHERE tenant_id = :tenant AND id = :id"
        if lock:
            query += " FOR UPDATE"
        return self.session.execute(
            text(query), {"tenant": self.tenant_id, "id": household_id}
        ).mappings().one_or_none()

    def list_households(self, limit: int, after: tuple[datetime, UUID] | None) -> Sequence[RowMapping]:
        query = f"SELECT {HOUSEHOLD_COLUMNS} FROM core.household WHERE tenant_id = :tenant"
        params: dict[str, object] = {"tenant": self.tenant_id, "limit": limit}
        if after is not None:
            query += " AND (created_at, id) > (:created_at, :id)"
            params.update(created_at=after[0], id=after[1])
        query += " ORDER BY created_at, id LIMIT :limit"
        return self.session.execute(text(query), params).mappings().all()

    def insert_household(self, name: str) -> RowMapping:
        return self.session.execute(
            text(f"""
                INSERT INTO core.household (tenant_id, name) VALUES (:tenant, :name)
                RETURNING {HOUSEHOLD_COLUMNS}
            """),
            {"tenant": self.tenant_id, "name": name},
        ).mappings().one()

    def has_active_accounts(self, household_id: UUID) -> bool:
        return self.session.execute(
            text("""
                SELECT EXISTS (
                    SELECT 1 FROM core.account
                    WHERE tenant_id = :tenant AND household_id = :id AND status = 'ACTIVE'
                )
            """),
            {"tenant": self.tenant_id, "id": household_id},
        ).scalar_one()

    def update_household(self, household_id: UUID, name: str, status: str) -> RowMapping:
        return self.session.execute(
            text(f"""
                UPDATE core.household
                SET name = :name, status = CAST(:status AS core.record_status),
                    version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND id = :id
                RETURNING {HOUSEHOLD_COLUMNS}
            """),
            {"tenant": self.tenant_id, "id": household_id, "name": name, "status": status},
        ).mappings().one()

    def insert_account(
        self, name: str, tax_status: str, household_id: UUID | None,
        external_reference: str | None,
    ) -> RowMapping:
        return self.session.execute(
            text(f"""
                INSERT INTO core.account (tenant_id, name, tax_status, household_id, external_reference)
                VALUES (:tenant, :name, CAST(:tax_status AS core.tax_status), :household, :external)
                RETURNING {ACCOUNT_COLUMNS}
            """),
            {"tenant": self.tenant_id, "name": name, "tax_status": tax_status,
             "household": household_id, "external": external_reference},
        ).mappings().one()

    def insert_default_sleeve(self, account_id: UUID) -> None:
        self.session.execute(
            text("""
                INSERT INTO core.sleeve (tenant_id, account_id, name, is_default)
                VALUES (:tenant, :id, 'Default', true)
            """),
            {"tenant": self.tenant_id, "id": account_id},
        )

    def insert_sleeve(self, account_id: UUID, name: str) -> RowMapping:
        return self.session.execute(
            text(f"""
                INSERT INTO core.sleeve (tenant_id, account_id, name)
                VALUES (:tenant, :account, :name)
                RETURNING {SLEEVE_COLUMNS}
            """),
            {"tenant": self.tenant_id, "account": account_id, "name": name},
        ).mappings().one()

    def find_sleeve(self, account_id: UUID, sleeve_id: UUID) -> RowMapping | None:
        return self.session.execute(
            text(f"""
                SELECT {SLEEVE_COLUMNS} FROM core.sleeve
                WHERE tenant_id = :tenant AND account_id = :account AND id = :id
            """),
            {"tenant": self.tenant_id, "account": account_id, "id": sleeve_id},
        ).mappings().one_or_none()

    def update_sleeve(self, account_id: UUID, sleeve_id: UUID, name: str, status: str) -> RowMapping:
        return self.session.execute(
            text(f"""
                UPDATE core.sleeve
                SET name = :name, status = CAST(:status AS core.record_status),
                    version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND account_id = :account AND id = :id
                RETURNING {SLEEVE_COLUMNS}
            """),
            {"tenant": self.tenant_id, "account": account_id, "id": sleeve_id, "name": name, "status": status},
        ).mappings().one()

    def list_sleeves(
        self, account_id: UUID, limit: int, after: tuple[datetime, UUID] | None,
    ) -> Sequence[RowMapping]:
        query = f"""
            SELECT {SLEEVE_COLUMNS}
            FROM core.sleeve WHERE tenant_id = :tenant AND account_id = :account
        """
        params: dict[str, object] = {"tenant": self.tenant_id, "account": account_id, "limit": limit}
        if after is not None:
            query += " AND (created_at, id) > (:created_at, :id)"
            params.update(created_at=after[0], id=after[1])
        query += " ORDER BY created_at, id LIMIT :limit"
        return self.session.execute(text(query), params).mappings().all()

    def has_balances(self, account_id: UUID, *, sleeve_id: UUID | None = None) -> bool:
        sleeve_filter = "AND sleeve_id = :sleeve" if sleeve_id is not None else ""
        return bool(self.session.execute(
            text(f"""
                SELECT EXISTS (
                    SELECT 1 FROM core.cash_balance
                    WHERE tenant_id = :tenant AND account_id = :id AND balance <> 0
                    {sleeve_filter}
                ) OR EXISTS (
                    SELECT 1 FROM core.holding
                    WHERE tenant_id = :tenant AND account_id = :id AND quantity <> 0
                    {sleeve_filter}
                )
            """),
            {"tenant": self.tenant_id, "id": account_id, "sleeve": sleeve_id},
        ).scalar_one())

    def update_account(
        self, account_id: UUID, *, name: str, tax_status: str, household_id: UUID | None,
        external_reference: str | None, status: str,
    ) -> RowMapping:
        return self.session.execute(
            text(f"""
                UPDATE core.account
                SET name = :name, tax_status = CAST(:tax_status AS core.tax_status),
                    household_id = :household, external_reference = :external,
                    status = CAST(:status AS core.record_status),
                    version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND id = :id
                RETURNING {ACCOUNT_COLUMNS}
            """),
            {"tenant": self.tenant_id, "id": account_id, "name": name,
             "tax_status": tax_status, "household": household_id,
             "external": external_reference, "status": status},
        ).mappings().one()

    def audit(
        self, actor: str, request_id: str, action: str, changes: str, *,
        resource_type: str, resource_id: UUID, account_id: UUID | None,
    ) -> None:
        self.session.execute(
            text("""
                INSERT INTO core.audit_event
                    (tenant_id, actor_id, request_id, resource_type, resource_id,
                     account_id, action, changes)
                VALUES (:tenant, :actor, :request_id, :resource_type, :resource, :account, :action,
                        CAST(:changes AS jsonb))
            """),
            {"tenant": self.tenant_id, "resource_type": resource_type, "resource": resource_id,
             "account": account_id, "actor": actor,
             "request_id": request_id, "action": action, "changes": changes},
        )

    def _key_params(self, principal: str, key: str, path: str) -> dict[str, object]:
        return {"tenant": self.tenant_id, "principal": principal, "key": key, "path": path}

    def reserve_create(self, principal: str, key: str, fingerprint: str, *, path: str = ACCOUNTS_PATH) -> bool:
        return self.session.execute(
            text("""
                INSERT INTO core.idempotency_key AS existing
                    (tenant_id, principal_id, http_method, request_path, idempotency_key,
                     request_hash, expires_at)
                VALUES (:tenant, :principal, 'POST', :path, :key, :fingerprint,
                        statement_timestamp() + interval '24 hours')
                ON CONFLICT ON CONSTRAINT idempotency_key_scope_uk DO UPDATE
                SET request_hash = EXCLUDED.request_hash, status = 'IN_PROGRESS',
                    response_status = NULL, response_body = NULL, completed_at = NULL,
                    created_at = statement_timestamp(), expires_at = EXCLUDED.expires_at
                WHERE existing.expires_at <= statement_timestamp()
                RETURNING id
            """),
            {**self._key_params(principal, key, path), "fingerprint": fingerprint},
        ).scalar_one_or_none() is not None

    def find_create(self, principal: str, key: str, *, path: str = ACCOUNTS_PATH) -> RowMapping:
        return self.session.execute(
            text("""
                SELECT request_hash, response_body
                FROM core.idempotency_key
                WHERE tenant_id = :tenant AND principal_id = :principal
                  AND http_method = 'POST' AND request_path = :path AND idempotency_key = :key
            """),
            self._key_params(principal, key, path),
        ).mappings().one()

    def complete_create(
        self, principal: str, key: str, response: str, *, path: str = ACCOUNTS_PATH, status: int = 201,
    ) -> None:
        self.session.execute(
            text("""
                UPDATE core.idempotency_key
                SET status = 'COMPLETED', response_status = :status, response_body = CAST(:response AS jsonb),
                    completed_at = statement_timestamp(),
                    expires_at = statement_timestamp() + interval '24 hours'
                WHERE tenant_id = :tenant AND principal_id = :principal
                  AND http_method = 'POST' AND request_path = :path AND idempotency_key = :key
            """),
            {**self._key_params(principal, key, path), "response": response, "status": status},
        )
