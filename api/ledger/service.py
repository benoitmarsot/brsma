# Author: benoitmarsot

import builtins
import hashlib
import json
import logging
from calendar import isleap
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from typing import NoReturn, TypeVar
from uuid import UUID

from itsdangerous import BadData
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy import RowMapping, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from accounts.repository import AccountRepository
from api_dependencies import cursor_serializer
from api_errors import Problem
from auth import Principal, require_scope
from ledger import TRANSACTIONS_PATH
from ledger.alpaca import EquityImport, EquityMatch, EquityPrice, latest_equity_price, lookup_equity
from ledger.dto import (
    AuditEvent, AuditEventsPage, Buy, Dividend, DisposalFields, Holding, HoldingPeriod,
    HoldingsPage, HoldingsQuery, LedgerCursor, LotDisposalRecord, PageQuery, Posting,
    PositiveUnits, ReversalRequest, SaleSuggestion, SecurityLabel, SecurityLabelsPage, SecurityLookup, Sell, TaxLot,
    TaxLotDetail, TaxLotRecord, TaxLotsPage, TaxLotsQuery,
    TransactionFields, TransactionFilters, TransactionRecord, TransactionResponse, TransactionsPage,
    Withdrawal,
)
from ledger.repository import LedgerRepository
from ledger.paper import PAPER_SOURCE, check_order_reservation
from ledger.tax_policy import HouseholdTaxPolicy
from portfolio.catalog import SecurityCatalog


_LOG = logging.getLogger(__name__)
_ZERO = Decimal(0)
_UNKNOWN_SECTOR = "UNKNOWN"
_SALE_QUANTITY = TypeAdapter(PositiveUnits)
_PageItem = TypeVar(
    "_PageItem", bound=TransactionRecord | Holding | TaxLotRecord | LotDisposalRecord | AuditEvent,
)


def _money(value: Decimal | Fraction) -> Decimal:
    # Round exact ratios once, to integer units of 10^-8 USD.
    units = round(Fraction(value) * 10**8)
    if abs(units) >= 10**28:
        raise Problem(422, "MONEY_OVERFLOW", "The monetary result exceeds the ledger range.")
    return Decimal(units).scaleb(-8)


def _fingerprint(model: BaseModel) -> str:
    body = json.dumps(model.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _allocate_sale(
    sale: Sell, lots: list[TaxLot], net: Decimal, taxable: bool,
) -> list[DisposalFields]:
    eligible = [lot for lot in lots if lot.acquired_date <= sale.trade_date]
    def fifo(lot: TaxLot):
        return lot.acquired_date, lot.created_at, lot.id

    if sale.lot_method == "SPECIFIC_ID":
        by_id = {lot.id: lot for lot in eligible}
        selected: list[tuple[TaxLot, Decimal]] = []
        for item in sale.lots or []:
            lot = by_id.get(item.lot_id)
            if lot is None or lot.remaining_quantity < item.quantity:
                raise Problem(422, "INVALID_LOT_SELECTION", "A selected lot is unavailable or too small.")
            selected.append((lot, item.quantity))
        if sum((quantity for _, quantity in selected), _ZERO) != sale.quantity:
            raise Problem(422, "INVALID_LOT_SELECTION", "Selected lot quantities must equal the sale quantity.")
    else:
        if sale.lot_method == "HIFO":
            eligible.sort(key=lambda lot: (
                -Fraction(lot.remaining_cost_basis) / Fraction(lot.remaining_quantity), fifo(lot),
            ))
        else:
            eligible.sort(key=fifo, reverse=sale.lot_method == "LIFO")
        selected = []
        remaining = sale.quantity
        for lot in eligible:
            quantity = min(remaining, lot.remaining_quantity)
            selected.append((lot, quantity))
            remaining -= quantity
            if not remaining:
                break
        if remaining:
            raise Problem(409, "INSUFFICIENT_SHARES", "The sleeve has insufficient shares for this sale.")

    disposals: list[DisposalFields] = []
    unallocated = net
    for index, (lot, quantity) in enumerate(selected):
        basis = lot.remaining_cost_basis if quantity == lot.remaining_quantity else _money(
            Fraction(lot.remaining_cost_basis) * Fraction(quantity) / Fraction(lot.remaining_quantity)
        )
        proceeds = unallocated if index == len(selected) - 1 else min(
            # Cap rounded shares so tiny proceeds cannot leave a negative final remainder.
            unallocated, _money(Fraction(net) * Fraction(quantity) / Fraction(sale.quantity))
        )
        unallocated -= proceeds
        holding_period: HoldingPeriod = "UNCLASSIFIED"
        if taxable:
            acquired = lot.acquired_date
            year = acquired.year + 1
            month, day = acquired.month, acquired.day
            if (month, day) == (2, 29) and not isleap(year):
                day = 28
            holding_period = "LONG_TERM" if (
                sale.trade_date.year, sale.trade_date.month, sale.trade_date.day
            ) > (year, month, day) else "SHORT_TERM"
        disposals.append(DisposalFields(
            tax_lot_id=lot.id, quantity=quantity, basis_removed=basis, net_proceeds=proceeds,
            realized_gain_loss=proceeds - basis, holding_period_class=holding_period,
        ))
    return disposals


@dataclass
class _Effects:
    cash: Decimal
    open_lot: bool = False
    disposals: list[DisposalFields] = field(default_factory=list)
    lot_deltas: list[tuple[UUID, Decimal, Decimal]] = field(default_factory=list)


class LedgerService:
    def __init__(
        self, session: Session, principal: Principal, request_id: str, account_id: UUID, *,
        audit_context: dict[str, object] | None = None,
    ) -> None:
        self.repo = LedgerRepository(session, principal.tenant_id, account_id)
        self.principal = principal
        self.actor = principal.subject
        self.request_id = request_id
        self.audit_context = audit_context

    def get(self, transaction_id: UUID) -> TransactionResponse:
        require_scope(self.principal, "ledger:read")
        return self.repo.details(self._transaction(transaction_id))

    def _transaction(self, transaction_id: UUID) -> TransactionRecord:
        record = self.repo.find_transaction(transaction_id)
        if record is None:
            raise Problem(404, "TRANSACTION_NOT_FOUND", "Transaction not found.")
        return record

    def _account(self, *, lock: bool = False) -> RowMapping:
        account = AccountRepository(self.repo.session, self.repo.tenant_id).find(
            self.repo.account_id, lock=lock
        )
        if account is None:
            raise Problem(404, "ACCOUNT_NOT_FOUND", "Account not found.")
        return account

    def list(self, filters: TransactionFilters, limit: int, cursor: str | None) -> TransactionsPage:
        require_scope(self.principal, "ledger:read")
        if filters.from_date and filters.to_date and filters.from_date > filters.to_date:
            raise Problem(422, "INVALID_DATE_RANGE", "The start date must not follow the end date.")
        with self._snapshot() as version:
            self._require_sleeve(filters.sleeve_id)
            items, next_cursor = self._paginate(
                "transactions", _fingerprint(filters), version, limit, cursor,
                lambda count, after: self.repo.list_transactions(filters, count, after),
            )
            return TransactionsPage(items=items, ledger_version=version, next_cursor=next_cursor)

    def list_holdings(self, query: HoldingsQuery) -> HoldingsPage:
        require_scope(self.principal, "ledger:read")
        with self._snapshot() as version:
            self._require_sleeve(query.sleeve_id)
            items, next_cursor = self._paginate(
                "holdings", str(query.sleeve_id), version, query.limit, query.cursor,
                lambda count, after: self.repo.list_holdings(query.sleeve_id, count, after),
            )
            return HoldingsPage(
                items=items, cash_balance=self.repo.holdings_cash(query.sleeve_id),
                ledger_version=version, next_cursor=next_cursor,
            )

    def list_security_labels(
        self, limit: int, cursor: UUID | None, security_id: UUID | None, *, symbol: str | None = None,
    ) -> SecurityLabelsPage:
        require_scope(self.principal, "ledger:read")
        with self.repo.session.begin():
            self._account()
            rows = self.repo.security_labels(limit + 1, cursor, security_id, symbol=symbol)
        return SecurityLabelsPage(items=rows[:limit], next_cursor=rows[limit - 1].id if len(rows) > limit else None)

    def find_security_symbols(self, symbols: builtins.list[str]) -> SecurityLookup:
        require_scope(self.principal, "ledger:read")
        with self.repo.session.begin():
            self._account()
            return SecurityCatalog(self.repo.session, self.principal, self.request_id).find_symbols(symbols)

    def lookup_equity_symbol(self, symbol: str) -> EquityMatch:
        require_scope(self.principal, "ledger:read")
        with self.repo.session.begin():
            self._account()
        return lookup_equity(symbol)

    def lookup_symbol_price(self, symbol: str) -> EquityPrice:
        require_scope(self.principal, "ledger:read")
        with self.repo.session.begin():
            self._account()
        return latest_equity_price(symbol)

    def lookup_security_price(self, security_id: UUID) -> EquityPrice:
        require_scope(self.principal, "ledger:read")
        with self.repo.session.begin():
            self._account()
            securities = self.repo.security_labels(1, None, security_id)
        if not securities:
            raise Problem(404, "SECURITY_NOT_FOUND", "Security not found.")
        return latest_equity_price(securities[0].symbol)

    def import_equity(self, payload: EquityImport) -> SecurityLabel:
        require_scope(self.principal, "ledger:write")
        with self.repo.session.begin():
            self._account()
        catalog = SecurityCatalog(self.repo.session, self.principal, self.request_id, audit_context=self.audit_context)
        return SecurityLabel.model_validate(catalog.import_equity(payload).model_dump())

    def suggest_sale(self, sleeve_id: UUID, symbol: str, quantity: str) -> SaleSuggestion:
        require_scope(self.principal, "ledger:read")
        try:
            units = _SALE_QUANTITY.validate_python(quantity)
        except ValidationError:
            raise Problem(422, "INVALID_SALE_QUANTITY", "Enter a positive quantity with at most 12 decimal places.") from None
        with self._snapshot() as version:
            if self._account()["status"] != "ACTIVE":
                raise Problem(409, "ACCOUNT_ARCHIVED", "Archived accounts cannot receive transactions.")
            sleeve = self.repo.find_sleeve(sleeve_id)
            if sleeve is None:
                raise Problem(404, "SLEEVE_NOT_FOUND", "Sleeve not found.")
            if sleeve["status"] != "ACTIVE":
                raise Problem(409, "SLEEVE_ARCHIVED", "Archived sleeves cannot receive transactions.")
            rows = self.repo.holdings_for_symbol(sleeve_id, symbol)
            if not rows:
                raise Problem(409, "INSUFFICIENT_SHARES", "The sleeve does not hold this symbol.")
            if len(rows) > 1:
                raise Problem(409, "AMBIGUOUS_SYMBOL", "The sleeve holds more than one security with this symbol.")
            holding = rows[0]
            if holding["status"] != "ACTIVE":
                raise Problem(409, "SECURITY_ARCHIVED", "Archived securities cannot receive new events.")
            if units > holding["quantity"]:
                raise Problem(409, "INSUFFICIENT_SHARES", "The sleeve has insufficient shares for this sale.")
            if Fraction(units) % Fraction(holding["quantity_increment"]):
                raise Problem(422, "INVALID_QUANTITY_INCREMENT", "Quantity must follow the security increment.")
            return SaleSuggestion(
                account_id=self.repo.account_id, sleeve_id=sleeve_id,
                security=SecurityLabel.model_validate(dict(holding)), quantity=units,
                available_quantity=holding["quantity"], ledger_version=version,
            )

    def list_tax_lots(self, query: TaxLotsQuery) -> TaxLotsPage:
        require_scope(self.principal, "ledger:read")
        with self._snapshot() as version:
            self._require_sleeve(query.sleeve_id)
            if query.security_id is not None and not self.repo.has_security(query.security_id):
                raise Problem(404, "SECURITY_NOT_FOUND", "Security not found.")
            filters = json.dumps(query.model_dump(mode="json", exclude={"limit", "cursor"}), sort_keys=True)
            items, next_cursor = self._paginate(
                "tax-lots", hashlib.sha256(filters.encode()).hexdigest(), version, query.limit, query.cursor,
                lambda count, after: self.repo.list_tax_lots(query, count, after),
            )
            return TaxLotsPage(items=items, ledger_version=version, next_cursor=next_cursor)

    def get_tax_lot(self, lot_id: UUID, query: PageQuery) -> TaxLotDetail:
        require_scope(self.principal, "ledger:read")
        with self._snapshot() as version:
            lot = self.repo.find_tax_lot(lot_id)
            if lot is None:
                raise Problem(404, "TAX_LOT_NOT_FOUND", "Tax lot not found.")
            disposals, next_cursor = self._paginate(
                "lot-disposals", str(lot_id), version, query.limit, query.cursor,
                lambda count, after: self.repo.list_lot_disposals(lot_id, count, after),
            )
            return TaxLotDetail(
                **lot.model_dump(), disposals=disposals, ledger_version=version, next_cursor=next_cursor,
            )

    def list_audit_events(self, query: PageQuery) -> AuditEventsPage:
        require_scope(self.principal, "audit:read")
        with self.repo.session.begin():
            self._account()
            items, next_cursor = self._paginate(
                "audit-events", "", None, query.limit, query.cursor, self.repo.list_audit_events,
            )
            return AuditEventsPage(items=items, next_cursor=next_cursor)

    @contextmanager
    def _snapshot(self) -> Generator[int, None, None]:
        with self.repo.session.begin():
            self.repo.session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            yield self._account()["ledger_version"]

    def _require_sleeve(self, sleeve_id: UUID | None) -> None:
        if sleeve_id is not None and self.repo.find_sleeve(sleeve_id) is None:
            raise Problem(404, "SLEEVE_NOT_FOUND", "Sleeve not found.")

    def _paginate(
        self, resource: str, filter_hash: str, ledger_version: int | None, limit: int, cursor: str | None,
        load: Callable[[int, tuple[datetime, UUID] | None], builtins.list[_PageItem]],
    ) -> tuple[builtins.list[_PageItem], str | None]:
        serializer = cursor_serializer(f"ledger-{resource}-v1")
        after = None
        if cursor is not None:
            try:
                marker = LedgerCursor.model_validate(serializer.loads(cursor))
            except (BadData, ValidationError) as exc:
                raise Problem(422, "INVALID_CURSOR", "Invalid ledger cursor.") from exc
            if (marker.tenant_id, marker.account_id, marker.filter_hash) != (
                self.repo.tenant_id, self.repo.account_id, filter_hash,
            ):
                raise Problem(422, "INVALID_CURSOR", "Invalid ledger cursor.")
            if marker.ledger_version != ledger_version:
                raise Problem(409, "SNAPSHOT_CHANGED", "The ledger changed. Restart pagination.")
            after = (marker.created_at, marker.id)
        records = load(limit + 1, after)
        if len(records) <= limit:
            return records, None
        last = records[limit - 1]
        marker = LedgerCursor(
            tenant_id=self.repo.tenant_id, account_id=self.repo.account_id,
            filter_hash=filter_hash, ledger_version=ledger_version, created_at=last.created_at, id=last.id,
        )
        return records[:limit], serializer.dumps(marker.model_dump(mode="json"))

    def post(self, payload: Posting, key: str) -> TransactionResponse:
        require_scope(self.principal, "ledger:write")
        return self._submit(payload, key)

    def reverse(self, transaction_id: UUID, payload: ReversalRequest, key: str) -> TransactionResponse:
        require_scope(self.principal, "ledger:reverse")
        return self._submit(payload, key, reverses_id=transaction_id)

    def _submit(
        self, payload: Posting | ReversalRequest, key: str, *, reverses_id: UUID | None = None,
        paper_batch: UUID | None = None, paper_consideration: Decimal | None = None,
    ) -> TransactionResponse:
        path = TRANSACTIONS_PATH.format(account_id=self.repo.account_id)
        if paper_batch is not None:
            path += "/paper-fill"
        elif not isinstance(payload, ReversalRequest) and payload.source.upper() == PAPER_SOURCE:
            raise Problem(422, "RESERVED_LEDGER_SOURCE", "Paper execution events can only be recorded by the simulator.")
        if reverses_id is not None:
            path += f"/{reverses_id}/reverse"
        fingerprint = _fingerprint(payload)
        try:
            with self.repo.session.begin():
                if not self.repo.reserve(self.actor, path, key, fingerprint):
                    replay = self.repo.replay(self.actor, path, key)
                    if replay["request_hash"] != fingerprint:
                        raise Problem(409, "IDEMPOTENCY_CONFLICT", "The key was used with a different body.")
                    if replay["response_body"] is None:
                        raise Problem(409, "REQUEST_IN_PROGRESS", "Retry this request with the same key.")
                    return TransactionResponse.model_validate(replay["response_body"])

                tax_policy = HouseholdTaxPolicy(self.repo.session, self.principal.tenant_id)
                if paper_batch is None and isinstance(payload, (Buy, Sell, ReversalRequest)):
                    tax_policy.lock()
                account = self._account(lock=True)
                check_order_reservation(self.repo.session, self.principal.tenant_id, self.repo.account_id, paper_batch)
                if account["status"] != "ACTIVE":
                    raise Problem(409, "ACCOUNT_ARCHIVED", "Archived accounts cannot receive transactions.")
                latest = self.repo.latest_unreversed()
                if isinstance(payload, ReversalRequest):
                    assert reverses_id is not None
                    original = self._transaction(reverses_id)
                    if original.source == PAPER_SOURCE:
                        raise Problem(409, "PAPER_FILL_IMMUTABLE", "Paper fills cannot be reversed as manual events.")
                    if latest is None or original.id != latest.id:
                        raise Problem(409, "REVERSAL_NOT_LATEST", "Only the latest unreversed event can be reversed.")
                    event = TransactionFields(
                        type="REVERSAL", sleeve_id=original.sleeve_id, trade_date=original.trade_date,
                        security_id=original.security_id, reverses_id=original.id, reason=payload.reason,
                    )
                else:
                    original = None
                    if payload.trade_date > datetime.now(timezone.utc).date():
                        raise Problem(422, "FUTURE_TRADE_DATE", "Trade date cannot be in the future.")
                    if latest is not None and payload.trade_date < latest.trade_date:
                        raise Problem(422, "OUT_OF_ORDER_TRADE_DATE", "Trade date predates the latest effective event.")
                    event = TransactionFields.model_validate(payload.model_dump(exclude={"lots"}))

                sleeve = self.repo.find_sleeve(event.sleeve_id)
                if sleeve is None:
                    raise Problem(404, "SLEEVE_NOT_FOUND", "Sleeve not found.")
                if sleeve["status"] != "ACTIVE":
                    raise Problem(409, "SLEEVE_ARCHIVED", "Archived sleeves cannot receive transactions.")

                position_event = isinstance(payload, (Buy, Sell)) or (
                    original is not None and original.type in {"BUY", "SELL"}
                )
                lots: list[TaxLot] = []
                if position_event and event.security_id is not None:
                    lots = self.repo.open_lots(event.sleeve_id, event.security_id)
                    holding = self.repo.holding_state(event.sleeve_id, event.security_id)
                    if holding != (
                        sum((lot.remaining_quantity for lot in lots), _ZERO),
                        sum((lot.remaining_cost_basis for lot in lots), _ZERO),
                    ):
                        self._reconciliation_failed("holding")

                if original is not None:
                    effects = self._reverse(original, lots)
                else:
                    assert not isinstance(payload, ReversalRequest)
                    taxable = account["tax_status"] == "TAXABLE"
                    effects = self._post(payload, lots, taxable, consideration=paper_consideration)
                    if isinstance(payload, (Buy, Sell)):
                        tax_policy.check_trade(
                            account["household_id"], payload.security_id, payload.trade_date,
                            buy=isinstance(payload, Buy), taxable=taxable, paper=paper_batch is not None,
                            lot_results=[disposal.realized_gain_loss for disposal in effects.disposals],
                        )

                cash, posted = self.repo.cash_state(event.sleeve_id)
                if cash != posted:
                    self._reconciliation_failed("cash")
                if cash + effects.cash < 0:
                    raise Problem(409, "INSUFFICIENT_CASH", "The sleeve has insufficient cash.")
                balance = _money(cash + effects.cash)

                record = self.repo.append(event, self.actor, account["ledger_version"] + 1)
                if effects.cash:
                    self.repo.write_cash(record, effects.cash, balance)
                if effects.open_lot:
                    self.repo.create_lot(record, -effects.cash)
                for lot_id, quantity, basis in effects.lot_deltas:
                    self.repo.adjust_lot(lot_id, quantity, basis)
                for disposal in effects.disposals:
                    self.repo.append_disposal(record, disposal)
                if position_event and event.security_id is not None:
                    self._write_position(event.sleeve_id, event.security_id)

                self.repo.finalize(record, self.request_id, self.audit_context)
                response = self.repo.details(record)
                self.repo.complete(self.actor, path, key, response.model_dump_json())
                return response
        except IntegrityError as exc:
            if isinstance(exc.orig, UniqueViolation) and (
                exc.orig.diag.constraint_name == "ledger_transaction_external_event"
            ):
                raise Problem(409, "EXTERNAL_EVENT_EXISTS", "This source event is already posted.") from exc
            raise

    def post_paper_fill(self, payload: Buy | Sell, batch_id: UUID, consideration: Decimal) -> TransactionResponse:
        require_scope(self.principal, "orders:simulate")
        assert payload.source == PAPER_SOURCE and payload.external_event_id is not None
        if consideration <= 0 or abs(Fraction(consideration) - Fraction(payload.quantity) * Fraction(payload.unit_price)) >= Fraction(1, 10**8):
            raise Problem(422, "INVALID_FILL_CONSIDERATION", "The allocated consideration does not match the fill economics.")
        return self._submit(
            payload, payload.external_event_id, paper_batch=batch_id, paper_consideration=consideration,
        )

    def _post(
        self, payload: Posting, lots: builtins.list[TaxLot], taxable: bool, *, consideration: Decimal | None = None,
    ) -> _Effects:
        if isinstance(payload, (Dividend, Buy, Sell)):
            security = self.repo.find_security(payload.security_id)
            if security is None:
                raise Problem(404, "SECURITY_NOT_FOUND", "Security not found.")
            if security["status"] != "ACTIVE":
                raise Problem(409, "SECURITY_ARCHIVED", "Archived securities cannot receive new events.")
            if isinstance(payload, (Buy, Sell)) and (
                Fraction(payload.quantity) % Fraction(security["quantity_increment"])
            ):
                raise Problem(422, "INVALID_QUANTITY_INCREMENT", "Quantity must follow the security increment.")
            if isinstance(payload, Buy):
                self._validate_purchase(payload.security_id, security["sector"], security["esg_tags"])
        if isinstance(payload, (Buy, Sell)):
            gross = Fraction(consideration) if consideration is not None else Fraction(payload.quantity) * Fraction(payload.unit_price)
            if isinstance(payload, Buy):
                return _Effects(cash=-_money(gross + Fraction(payload.fees)), open_lot=True)
            if payload.fees > gross:
                raise Problem(422, "EXCESS_SELL_FEES", "Sell fees cannot exceed gross proceeds.")
            net = _money(gross - Fraction(payload.fees))
            disposals = _allocate_sale(payload, lots, net, taxable)
            return _Effects(
                cash=net, disposals=disposals,
                lot_deltas=[(item.tax_lot_id, -item.quantity, -item.basis_removed) for item in disposals],
            )
        return _Effects(cash=-payload.amount if isinstance(payload, Withdrawal) else payload.amount)

    def _validate_purchase(self, security_id: UUID, sector: str | None, tags: builtins.list[str]) -> None:
        for restriction in self.repo.buy_restrictions():
            code, value = restriction["type"], restriction["value"]
            if code == "SECURITY":
                try:
                    matched = UUID(value) == security_id
                except ValueError as exc:
                    raise Problem(422, "UNRESOLVED_RESTRICTION", "A security restriction cannot be evaluated.") from exc
            elif code == "SECTOR":
                if not sector or sector == _UNKNOWN_SECTOR:
                    raise Problem(422, "UNRESOLVED_RESTRICTION", "Sector metadata is required for this purchase.")
                matched = sector == value
            else:
                matched = value in tags
            if matched:
                raise Problem(422, "PURCHASE_RESTRICTED", "An account restriction prohibits this purchase.")

    def _reverse(self, original: TransactionRecord, lots: builtins.list[TaxLot]) -> _Effects:
        details = self.repo.details(original)
        effects = _Effects(cash=-_money(sum((entry.signed_amount for entry in details.cash_entries), _ZERO)))
        if original.type == "BUY":
            opened = [lot for lot in lots if lot.id in details.created_lot_ids]
            if len(opened) != 1 or (
                opened[0].remaining_quantity, opened[0].remaining_cost_basis
            ) != (original.quantity, effects.cash):
                self._reconciliation_failed("original buy lot")
            lot = opened[0]
            effects.lot_deltas.append((lot.id, -lot.remaining_quantity, -lot.remaining_cost_basis))
        elif original.type == "SELL":
            assert original.security_id is not None
            security = self.repo.find_security(original.security_id)
            if security is not None and security["status"] == "ARCHIVED":
                raise Problem(409, "SECURITY_ARCHIVED", "Reactivate the security before reversing this sale.")
            if sum((item.quantity for item in details.disposals), _ZERO) != original.quantity:
                self._reconciliation_failed("original sale disposals")
            if sum((item.net_proceeds for item in details.disposals), _ZERO) != -effects.cash:
                self._reconciliation_failed("original sale proceeds")
            effects.lot_deltas = [
                (item.tax_lot_id, item.quantity, item.basis_removed) for item in details.disposals
            ]
        return effects

    def _write_position(self, sleeve_id: UUID, security_id: UUID) -> None:
        lots = self.repo.open_lots(sleeve_id, security_id)
        quantity = sum((lot.remaining_quantity for lot in lots), _ZERO)
        if quantity >= Decimal(10**16):
            raise Problem(422, "QUANTITY_OVERFLOW", "The holding quantity exceeds the ledger range.")
        basis = _money(sum((lot.remaining_cost_basis for lot in lots), _ZERO))
        self.repo.write_holding(sleeve_id, security_id, quantity, basis)

    def _reconciliation_failed(self, projection: str) -> NoReturn:
        _LOG.error(
            "Ledger reconciliation failed: projection=%s tenant=%s account=%s request=%s",
            projection, self.repo.tenant_id, self.repo.account_id, self.request_id,
        )
        raise Problem(409, "RECONCILIATION_FAILED", "A ledger projection does not reconcile.")
