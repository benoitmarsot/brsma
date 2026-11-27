import json
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.orm import Session

from ledger.dto import (
    AuditEvent, CashEntry, Disposal, DisposalFields, Holding, LotDisposalRecord, SecurityLabel, TaxLot,
    TaxLotRecord, TaxLotsQuery, TransactionFields, TransactionFilters,
    TransactionRecord, TransactionResponse,
)


TRANSACTION_COLUMNS = """
    id, account_id, sleeve_id, type, trade_date, recorded_at, created_at, security_id,
    quantity, unit_price, amount, fees, lot_method, source, external_event_id,
    reverses_id, reason, actor_id, ledger_version
"""

LOT_COLUMNS = """
    lot.id, lot.sleeve_id, lot.security_id, lot.opening_transaction_id, lot.acquired_date,
    lot.original_quantity, lot.remaining_quantity, lot.original_cost_basis,
    lot.remaining_cost_basis, lot.created_at,
    correction.id AS opening_reversed_by_transaction_id
"""

LOT_WITH_CORRECTION = """
    FROM core.tax_lot AS lot
    LEFT JOIN core.ledger_transaction AS correction
      ON correction.tenant_id = lot.tenant_id AND correction.account_id = lot.account_id
      AND correction.sleeve_id = lot.sleeve_id
      AND correction.reverses_id = lot.opening_transaction_id
"""


class LedgerRepository:
    def __init__(self, session: Session, tenant_id: UUID, account_id: UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.account_id = account_id

    def _execute(self, sql: str, **params: object):
        return self.session.execute(text(sql), {
            **params, "tenant": self.tenant_id, "account": self.account_id,
        })

    def find_sleeve(self, sleeve_id: UUID) -> RowMapping | None:
        return self._execute("""
            SELECT status FROM core.sleeve
            WHERE tenant_id = :tenant AND account_id = :account AND id = :sleeve
        """, sleeve=sleeve_id).mappings().one_or_none()

    def find_security(self, security_id: UUID) -> RowMapping | None:
        return self._execute("""
            SELECT status, quantity_increment, sector, esg_tags FROM core.security
            WHERE tenant_id = :tenant AND id = :security FOR SHARE
        """, security=security_id).mappings().one_or_none()

    def security_labels(
        self, limit: int, cursor: UUID | None, security_id: UUID | None, *, symbol: str | None = None,
    ) -> list[SecurityLabel]:
        rows = self._execute("""
            SELECT id, symbol, name, status FROM core.security
            WHERE tenant_id = :tenant
                AND (CAST(:security AS uuid) IS NULL OR id = :security)
                AND (CAST(:symbol AS text) IS NULL OR upper(symbol) = :symbol)
                AND (CAST(:cursor AS uuid) IS NULL OR id > :cursor)
            ORDER BY id LIMIT :limit
        """, security=security_id, cursor=cursor, limit=limit, symbol=symbol).mappings()
        return [SecurityLabel.model_validate(dict(row)) for row in rows]

    def imported_equity(self, asset_id: UUID) -> SecurityLabel | None:
        row = self._execute("""
            SELECT id, symbol, name, status FROM core.security
            WHERE tenant_id = :tenant AND alpaca_asset_id = :asset
        """, asset=asset_id).mappings().one_or_none()
        return None if row is None else SecurityLabel.model_validate(dict(row))

    def insert_equity(self, asset_id: UUID, symbol: str, name: str, increment: Decimal, *, sector: str | None) -> None:
        self._execute("""
            INSERT INTO core.security (tenant_id, alpaca_asset_id, symbol, name, asset_class, quantity_increment, sector)
            VALUES (:tenant, :asset, :symbol, :name, 'us_equity', :increment, :sector)
            ON CONFLICT (tenant_id, alpaca_asset_id) WHERE alpaca_asset_id IS NOT NULL DO NOTHING
        """, asset=asset_id, symbol=symbol, name=name, increment=increment, sector=sector)

    def holdings_for_symbol(self, sleeve_id: UUID, symbol: str) -> Sequence[RowMapping]:
        return self._execute("""
            SELECT security.id, security.symbol, security.name, security.status,
                   security.quantity_increment, holding.quantity
            FROM core.holding AS holding
            JOIN core.security AS security
              ON security.tenant_id = holding.tenant_id AND security.id = holding.security_id
            WHERE holding.tenant_id = :tenant AND holding.account_id = :account
              AND holding.sleeve_id = :sleeve AND upper(security.symbol) = :symbol AND holding.quantity > 0
            LIMIT 2
        """, sleeve=sleeve_id, symbol=symbol).mappings().all()

    def buy_restrictions(self) -> Sequence[RowMapping]:
        return self._execute("""
            SELECT type, value FROM core.restriction
            WHERE tenant_id = :tenant AND account_id = :account
              AND status = 'ACTIVE' AND scope = 'BUY_ONLY'
        """).mappings().all()

    def reserve(self, actor: str, path: str, key: str, fingerprint: str) -> bool:
        return self._execute("""
            INSERT INTO core.idempotency_key
                (tenant_id, principal_id, http_method, request_path, idempotency_key,
                 request_hash, is_financial)
            VALUES (:tenant, :actor, 'POST', :path, :key, :fingerprint, true)
            ON CONFLICT ON CONSTRAINT idempotency_key_scope_uk DO NOTHING
            RETURNING id
        """, actor=actor, path=path, key=key, fingerprint=fingerprint).scalar_one_or_none() is not None

    def replay(self, actor: str, path: str, key: str) -> RowMapping:
        return self._execute("""
            SELECT request_hash, response_body FROM core.idempotency_key
            WHERE tenant_id = :tenant AND principal_id = :actor AND http_method = 'POST'
              AND request_path = :path AND idempotency_key = :key
        """, actor=actor, path=path, key=key).mappings().one()

    def complete(self, actor: str, path: str, key: str, response: str) -> None:
        self._execute("""
            UPDATE core.idempotency_key
            SET status = 'COMPLETED', response_status = 201, response_body = CAST(:response AS jsonb),
                completed_at = statement_timestamp()
            WHERE tenant_id = :tenant AND principal_id = :actor AND http_method = 'POST'
              AND request_path = :path AND idempotency_key = :key
        """, actor=actor, path=path, key=key, response=response)

    def latest_unreversed(self) -> TransactionRecord | None:
        row = self._execute(f"""
            SELECT {TRANSACTION_COLUMNS} FROM core.ledger_transaction AS original
            WHERE original.tenant_id = :tenant AND original.account_id = :account
              AND original.type <> 'REVERSAL'
              AND NOT EXISTS (
                  SELECT 1 FROM core.ledger_transaction AS correction
                  WHERE correction.tenant_id = :tenant AND correction.account_id = :account
                    AND correction.reverses_id = original.id
              )
            ORDER BY original.ledger_version DESC LIMIT 1
        """).mappings().one_or_none()
        return None if row is None else TransactionRecord.model_validate(dict(row))

    def find_transaction(self, transaction_id: UUID) -> TransactionRecord | None:
        row = self._execute(f"""
            SELECT {TRANSACTION_COLUMNS} FROM core.ledger_transaction
            WHERE tenant_id = :tenant AND account_id = :account AND id = :transaction
        """, transaction=transaction_id).mappings().one_or_none()
        return None if row is None else TransactionRecord.model_validate(dict(row))

    def list_transactions(
        self, filters: TransactionFilters, limit: int, after: tuple[datetime, UUID] | None,
    ) -> list[TransactionRecord]:
        conditions = ["tenant_id = :tenant", "account_id = :account"]
        params: dict[str, object] = {"limit": limit}
        for field, condition in (
            ("sleeve_id", "sleeve_id = :sleeve_id"),
            ("type", "type = CAST(:type AS core.transaction_type)"),
            ("from_date", "trade_date >= :from_date"),
            ("to_date", "trade_date <= :to_date"),
            ("external_event_id", "external_event_id = :external_event_id"),
        ):
            value = getattr(filters, field)
            if value is not None:
                conditions.append(condition)
                params[field] = value
        if after is not None:
            conditions.append("(created_at, id) > (:created, :id)")
            params.update(created=after[0], id=after[1])
        rows = self._execute(f"""
            SELECT {TRANSACTION_COLUMNS} FROM core.ledger_transaction
            WHERE {" AND ".join(conditions)}
            ORDER BY created_at, id LIMIT :limit
        """, **params).mappings()
        return [TransactionRecord.model_validate(dict(row)) for row in rows]

    def list_holdings(
        self, sleeve_id: UUID | None, limit: int, after: tuple[datetime, UUID] | None,
    ) -> list[Holding]:
        params: dict[str, object] = {"limit": limit}
        query = """
            SELECT h.id, h.sleeve_id, sl.name AS sleeve_name, h.security_id,
                   s.symbol AS security_symbol, s.name AS security_name,
                   h.quantity, h.adjusted_cost_basis, h.created_at
            FROM core.holding AS h
            JOIN core.sleeve AS sl
              ON (sl.tenant_id, sl.account_id, sl.id) = (h.tenant_id, h.account_id, h.sleeve_id)
            JOIN core.security AS s ON (s.tenant_id, s.id) = (h.tenant_id, h.security_id)
            WHERE h.tenant_id = :tenant AND h.account_id = :account AND h.quantity > 0
        """
        if sleeve_id is not None:
            query += " AND h.sleeve_id = :sleeve"
            params["sleeve"] = sleeve_id
        if after is not None:
            query += " AND (h.created_at, h.id) > (:created, :id)"
            params.update(created=after[0], id=after[1])
        query += " ORDER BY h.created_at, h.id LIMIT :limit"
        rows = self._execute(query, **params).mappings()
        return [Holding.model_validate(dict(row)) for row in rows]

    def holdings_cash(self, sleeve_id: UUID | None) -> Decimal:
        query = """
            SELECT COALESCE(SUM(balance), 0)
            FROM core.cash_balance WHERE tenant_id = :tenant AND account_id = :account
        """
        if sleeve_id is not None:
            query += " AND sleeve_id = :sleeve"
        return self._execute(query, sleeve=sleeve_id).scalar_one()

    def has_security(self, security_id: UUID) -> bool:
        return self._execute("""
            SELECT EXISTS (SELECT 1 FROM core.security WHERE tenant_id = :tenant AND id = :security)
        """, security=security_id).scalar_one()

    def list_tax_lots(
        self, filters: TaxLotsQuery, limit: int, after: tuple[datetime, UUID] | None,
    ) -> list[TaxLotRecord]:
        query = f"""
            SELECT {LOT_COLUMNS} {LOT_WITH_CORRECTION}
            WHERE lot.tenant_id = :tenant AND lot.account_id = :account
        """
        params: dict[str, object] = {"limit": limit}
        if filters.sleeve_id is not None:
            query += " AND lot.sleeve_id = :sleeve"
            params["sleeve"] = filters.sleeve_id
        if filters.security_id is not None:
            query += " AND lot.security_id = :security"
            params["security"] = filters.security_id
        if filters.state == "OPEN":
            query += " AND lot.remaining_quantity > 0"
        elif filters.state == "CLOSED":
            query += " AND lot.remaining_quantity = 0"
        if after is not None:
            query += " AND (lot.created_at, lot.id) > (:created, :id)"
            params.update(created=after[0], id=after[1])
        query += " ORDER BY lot.created_at, lot.id LIMIT :limit"
        rows = self._execute(query, **params).mappings()
        return [TaxLotRecord.model_validate(dict(row)) for row in rows]

    def find_tax_lot(self, lot_id: UUID) -> TaxLotRecord | None:
        row = self._execute(f"""
            SELECT {LOT_COLUMNS} {LOT_WITH_CORRECTION}
            WHERE lot.tenant_id = :tenant AND lot.account_id = :account AND lot.id = :id
        """, id=lot_id).mappings().one_or_none()
        return None if row is None else TaxLotRecord.model_validate(dict(row))

    def list_lot_disposals(
        self, lot_id: UUID, limit: int, after: tuple[datetime, UUID] | None,
    ) -> list[LotDisposalRecord]:
        query = """
            SELECT disposal.id, disposal.tax_lot_id, disposal.sell_transaction_id,
                   disposal.quantity, disposal.basis_removed, disposal.net_proceeds,
                   disposal.realized_gain_loss, disposal.holding_period_class, disposal.created_at,
                   correction.id AS reversed_by_transaction_id
            FROM core.lot_disposal AS disposal
            LEFT JOIN core.ledger_transaction AS correction
              ON correction.tenant_id = disposal.tenant_id AND correction.account_id = disposal.account_id
              AND correction.sleeve_id = disposal.sleeve_id
              AND correction.reverses_id = disposal.sell_transaction_id
            WHERE disposal.tenant_id = :tenant AND disposal.account_id = :account
              AND disposal.tax_lot_id = :lot
        """
        params: dict[str, object] = {"lot": lot_id, "limit": limit}
        if after is not None:
            query += " AND (disposal.created_at, disposal.id) > (:created, :id)"
            params.update(created=after[0], id=after[1])
        query += " ORDER BY disposal.created_at, disposal.id LIMIT :limit"
        rows = self._execute(query, **params).mappings()
        return [LotDisposalRecord.model_validate(dict(row)) for row in rows]

    def list_audit_events(self, limit: int, after: tuple[datetime, UUID] | None) -> list[AuditEvent]:
        query = """
            SELECT id, actor_id, request_id, resource_type, resource_id, account_id, transaction_id,
                   action, reason, changes, created_at
            FROM core.audit_event
            WHERE tenant_id = :tenant AND account_id = :account
        """
        params: dict[str, object] = {"limit": limit}
        if after is not None:
            query += " AND (created_at, id) > (:created, :id)"
            params.update(created=after[0], id=after[1])
        query += " ORDER BY created_at, id LIMIT :limit"
        rows = self._execute(query, **params).mappings()
        return [AuditEvent.model_validate(dict(row)) for row in rows]

    def details(self, record: TransactionRecord) -> TransactionResponse:
        cash = self._execute("""
            SELECT id, signed_amount, currency FROM core.cash_entry
            WHERE tenant_id = :tenant AND account_id = :account AND transaction_id = :id
            ORDER BY id
        """, id=record.id).mappings()
        lot_ids = self._execute("""
            SELECT id FROM core.tax_lot
            WHERE tenant_id = :tenant AND account_id = :account AND opening_transaction_id = :id
            ORDER BY id
        """, id=record.id).scalars()
        disposals = self._execute("""
            SELECT id, tax_lot_id, quantity, basis_removed, net_proceeds, realized_gain_loss,
                   holding_period_class
            FROM core.lot_disposal
            WHERE tenant_id = :tenant AND account_id = :account AND sell_transaction_id = :id
            ORDER BY tax_lot_id
        """, id=record.id).mappings()
        return TransactionResponse(
            **record.model_dump(),
            cash_entries=[CashEntry.model_validate(dict(row)) for row in cash],
            created_lot_ids=list(lot_ids),
            disposals=[Disposal.model_validate(dict(row)) for row in disposals],
        )

    def append(self, event: TransactionFields, actor: str, ledger_version: int) -> TransactionRecord:
        row = self._execute(f"""
            INSERT INTO core.ledger_transaction
                (tenant_id, account_id, sleeve_id, type, trade_date, security_id, quantity,
                 unit_price, amount, fees, lot_method, source, external_event_id, reverses_id,
                 reason, actor_id, ledger_version, recorded_at, created_at)
            VALUES (:tenant, :account, :sleeve_id, CAST(:type AS core.transaction_type), :trade_date,
                    :security_id, :quantity, :unit_price, :amount, :fees,
                    CAST(:lot_method AS core.lot_method), :source, :external_event_id,
                    :reverses_id, :reason, :actor, :ledger_version,
                    statement_timestamp(), statement_timestamp())
            RETURNING {TRANSACTION_COLUMNS}
        """, **event.model_dump(), actor=actor, ledger_version=ledger_version).mappings().one()
        return TransactionRecord.model_validate(dict(row))

    def cash_state(self, sleeve_id: UUID) -> tuple[Decimal, Decimal]:
        row = self._execute("""
            SELECT COALESCE((
                SELECT balance FROM core.cash_balance
                WHERE tenant_id = :tenant AND account_id = :account AND sleeve_id = :sleeve
            ), 0) AS balance, COALESCE((
                SELECT sum(signed_amount) FROM core.cash_entry
                WHERE tenant_id = :tenant AND account_id = :account AND sleeve_id = :sleeve
            ), 0) AS posted
        """, sleeve=sleeve_id).mappings().one()
        return row["balance"], row["posted"]

    def write_cash(self, record: TransactionRecord, delta: Decimal, balance: Decimal) -> None:
        self._execute("""
            INSERT INTO core.cash_entry (tenant_id, account_id, sleeve_id, transaction_id, signed_amount)
            VALUES (:tenant, :account, :sleeve, :id, :delta)
        """, sleeve=record.sleeve_id, id=record.id, delta=delta)
        self._execute("""
            INSERT INTO core.cash_balance (tenant_id, account_id, sleeve_id, balance)
            VALUES (:tenant, :account, :sleeve, :balance)
            ON CONFLICT ON CONSTRAINT cash_balance_sleeve_uk DO UPDATE
            SET balance = EXCLUDED.balance, updated_at = statement_timestamp()
        """, sleeve=record.sleeve_id, balance=balance)

    def open_lots(self, sleeve_id: UUID, security_id: UUID) -> list[TaxLot]:
        rows = self._execute("""
            SELECT id, acquired_date, remaining_quantity, remaining_cost_basis, created_at
            FROM core.tax_lot
            WHERE tenant_id = :tenant AND account_id = :account AND sleeve_id = :sleeve
              AND security_id = :security AND remaining_quantity > 0
        """, sleeve=sleeve_id, security=security_id).mappings()
        return [TaxLot.model_validate(dict(row)) for row in rows]

    def create_lot(self, record: TransactionRecord, basis: Decimal) -> None:
        self._execute("""
            INSERT INTO core.tax_lot
                (tenant_id, account_id, sleeve_id, security_id, opening_transaction_id, acquired_date,
                 original_quantity, remaining_quantity, original_cost_basis, remaining_cost_basis, created_at)
            VALUES (:tenant, :account, :sleeve, :security, :id, :acquired,
                    :quantity, :quantity, :basis, :basis, :recorded)
        """, sleeve=record.sleeve_id, security=record.security_id, id=record.id,
            acquired=record.trade_date, quantity=record.quantity, basis=basis, recorded=record.recorded_at)

    def adjust_lot(self, lot_id: UUID, quantity_delta: Decimal, basis_delta: Decimal) -> None:
        self._execute("""
            UPDATE core.tax_lot SET remaining_quantity = remaining_quantity + :quantity,
                remaining_cost_basis = remaining_cost_basis + :basis, updated_at = statement_timestamp()
            WHERE tenant_id = :tenant AND account_id = :account AND id = :id
            RETURNING id
        """, id=lot_id, quantity=quantity_delta, basis=basis_delta).scalar_one()

    def append_disposal(self, record: TransactionRecord, disposal: DisposalFields) -> None:
        self._execute("""
            INSERT INTO core.lot_disposal
                (tenant_id, account_id, sleeve_id, sell_transaction_id, tax_lot_id, quantity,
                 basis_removed, net_proceeds, realized_gain_loss, holding_period_class)
            VALUES (:tenant, :account, :sleeve, :id, :tax_lot_id, :quantity, :basis_removed,
                    :net_proceeds, :realized_gain_loss, CAST(:holding_period_class AS core.holding_period_class))
        """, sleeve=record.sleeve_id, id=record.id, **disposal.model_dump())

    def holding_state(self, sleeve_id: UUID, security_id: UUID) -> tuple[Decimal, Decimal]:
        row = self._execute("""
            SELECT quantity, adjusted_cost_basis FROM core.holding
            WHERE tenant_id = :tenant AND account_id = :account AND sleeve_id = :sleeve
              AND security_id = :security
        """, sleeve=sleeve_id, security=security_id).mappings().one_or_none()
        return (Decimal(0), Decimal(0)) if row is None else (row["quantity"], row["adjusted_cost_basis"])

    def write_holding(
        self, sleeve_id: UUID, security_id: UUID, quantity: Decimal, basis: Decimal,
    ) -> None:
        self._execute("""
            INSERT INTO core.holding (tenant_id, account_id, sleeve_id, security_id, quantity, adjusted_cost_basis)
            VALUES (:tenant, :account, :sleeve, :security, :quantity, :basis)
            ON CONFLICT ON CONSTRAINT holding_security_uk DO UPDATE
            SET quantity = EXCLUDED.quantity, adjusted_cost_basis = EXCLUDED.adjusted_cost_basis,
                updated_at = statement_timestamp()
        """, sleeve=sleeve_id, security=security_id, quantity=quantity, basis=basis)

    def finalize(
        self, record: TransactionRecord, request_id: str, audit_context: dict[str, object] | None,
    ) -> None:
        self._execute("""
            UPDATE core.account SET ledger_version = :version
            WHERE tenant_id = :tenant AND id = :account
        """, version=record.ledger_version)
        self._execute("""
            INSERT INTO core.audit_event
                (tenant_id, account_id, actor_id, request_id, resource_type, resource_id,
                 transaction_id, action, reason, changes)
            VALUES (:tenant, :account, :actor, :request_id, 'transaction', :id, :id, :action, :reason,
                    CAST(:changes AS jsonb))
        """, actor=record.actor_id, request_id=request_id, id=record.id,
            action="REVERSE" if record.reverses_id is not None else "POST", reason=record.reason,
            changes=json.dumps({"ai_workflow": audit_context} if audit_context is not None else {}))
