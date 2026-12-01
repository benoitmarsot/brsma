# Author: benoitmarsot

import os
from datetime import date, datetime, timezone
from decimal import Decimal
from fractions import Fraction
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel
from sqlalchemy.orm import Session

from api_errors import Problem
from auth import require_scope
from ledger.dto import Buy, Sell
from ledger.paper import PAPER_SOURCE, check_order_reservation
from ledger.service import LedgerService, _money
from ledger.tax_policy import HouseholdTaxPolicy
from portfolio.common import PortfolioStore
from portfolio.config_dto import Page
from portfolio.orders_dto import (
    BatchRequest, BatchSummary, ChildOrder, FillAllocation, OrderAction, OrderBatch, OrderBlock,
    OrderState, PaperFill, Reconciliation, ReservedLot, SimulatedFill, Transition,
)
from portfolio.orders_math import apportion, paper_settle_date, round_shares
from portfolio.valuation_dto import Proposal


ORDERS_PATH = "/api/v1/orders"
MONEY_SCALE = 10**8


def _enabled() -> None:
    if os.getenv("SMA_PAPER_ORDERS_ENABLED") != "1":
        raise Problem(503, "PAPER_ORDERS_DISABLED", "Local paper execution is not enabled.")


def _max_weight() -> Fraction:
    _enabled()
    try:
        value = Fraction(os.getenv("SMA_PAPER_MAX_SECURITY_WEIGHT", ""))
        if not 0 < value <= 1:
            raise ValueError
        return value
    except (ValueError, ZeroDivisionError) as exc:
        raise Problem(503, "COMPLIANCE_NOT_CONFIGURED", "Configure a paper security weight limit before approval.") from exc


class PaperOrders(PortfolioStore):
    def batches(self, limit: int, cursor: str | None) -> Page[BatchSummary]:
        require_scope(self.principal, "orders:read")
        items, marker = self.page(
            ORDERS_PATH, """
                SELECT id, state, created_at, proposal_ids FROM core.paper_order_batch WHERE tenant_id = :tenant
            """, BatchSummary, limit, cursor,
        )
        return Page(items=items, next_cursor=marker)

    def _batch(self, batch_id: UUID, *, lock: bool = False) -> tuple[OrderBatch, str, str | None]:
        row = self.execute("""
            SELECT document, created_by, approved_by FROM core.paper_order_batch WHERE tenant_id = :tenant AND id = :id
        """ + (" FOR UPDATE" if lock else ""), id=batch_id).mappings().one_or_none()
        if row is None:
            raise Problem(404, "ORDER_BATCH_NOT_FOUND", "Order batch not found.")
        return OrderBatch.model_validate(row["document"]), row["created_by"], row["approved_by"]

    def detail(self, batch_id: UUID) -> OrderBatch:
        require_scope(self.principal, "orders:read")
        return self._batch(batch_id)[0]

    def _proposals(self, ids: list[UUID], owner: str) -> list[Proposal]:
        rows = self.execute("""
            SELECT proposal FROM core.rebalance_proposal
            WHERE tenant_id = :tenant AND created_by = :owner AND id = ANY(CAST(:ids AS uuid[]))
            ORDER BY account_id
        """, ids=ids, owner=owner).scalars().all()
        if len(rows) != len(ids):
            raise Problem(404, "PROPOSAL_NOT_FOUND", "A proposal was not found or is not owned by the requester.")
        proposals = [Proposal.model_validate(row) for row in rows]
        if len({item.current.account_id for item in proposals}) != len(proposals):
            raise Problem(422, "DUPLICATE_ORDER_ACCOUNT", "Include at most one proposal for each account.")
        return proposals

    def _lock_accounts(self, proposals: list[Proposal]) -> dict[UUID, dict]:
        rows = self.execute("""
            SELECT id, version, ledger_version, tax_status, status, household_id FROM core.account
            WHERE tenant_id = :tenant AND id = ANY(CAST(:ids AS uuid[])) ORDER BY id FOR UPDATE
        """, ids=[item.current.account_id for item in proposals]).mappings()
        return {row["id"]: dict(row) for row in rows}

    def _settled_cash(self, account: UUID, sleeve: UUID, today: date) -> Fraction:
        amount = self.execute("""
            SELECT COALESCE(sum(c.signed_amount), 0)
            FROM core.cash_entry c
            JOIN core.ledger_transaction t ON (t.tenant_id, t.account_id, t.id) = (c.tenant_id, c.account_id, c.transaction_id)
            LEFT JOIN core.paper_order_posting p ON (p.tenant_id, p.transaction_id) = (t.tenant_id, t.id)
            WHERE c.tenant_id = :tenant AND c.account_id = :account AND c.sleeve_id = :sleeve
              AND t.trade_date <= :today
              AND (t.type IN ('DEPOSIT', 'WITHDRAWAL', 'BUY') OR (t.type = 'SELL' AND p.settle_date <= :today))
              AND NOT EXISTS (
                  SELECT 1 FROM core.ledger_transaction r
                  WHERE r.tenant_id = t.tenant_id AND r.account_id = t.account_id AND r.reverses_id = t.id
              )
        """, account=account, sleeve=sleeve, today=today).scalar_one()
        return Fraction(amount)

    def _validate_proposals(
        self, proposals: list[Proposal], batch_id: UUID | None = None, *, filling: bool = False,
    ) -> None:
        weight_limit = _max_weight()
        tax_policy = HouseholdTaxPolicy(self.session, self.principal.tenant_id)
        tax_policy.lock()
        now = datetime.now(timezone.utc)
        today = now.date()
        accounts = self._lock_accounts(proposals)
        buys: set[tuple[UUID, UUID]] = set()
        loss_sales: set[tuple[UUID, UUID]] = set()
        projected_gains: dict[UUID, Fraction] = {}
        annual_cap = tax_policy.annual_cap() if any(a["tax_status"] == "TAXABLE" for a in accounts.values()) else None
        for item in proposals:
            account_id = item.current.account_id
            account = accounts[account_id]
            if account["status"] != "ACTIVE" or account["version"] != item.current.account_version or (
                not filling and account["ledger_version"] != item.current.ledger_version
            ):
                raise Problem(409, "ORDER_PROPOSAL_STALE", "Account or ledger state changed. Generate a fresh proposal.")
            taxable = account["tax_status"] == "TAXABLE"
            household = account["household_id"]
            if taxable:
                household = tax_policy.require_taxable_household(household)
            if item.requires_posted_flow_and_fresh_preview or item.requested_net_cash_flow:
                raise Problem(422, "SIMULATED_FLOW_NOT_ELIGIBLE", "Post the actual cash event and generate a fresh proposal.")
            if not filling:
                if now >= item.expires_at:
                    raise Problem(409, "ORDER_PROPOSAL_EXPIRED", "The proposal expired. Generate a fresh preview.")
                try:
                    max_age = min(int(os.getenv("SMA_PRICE_MAX_AGE_SECONDS", "86400")), item.current.snapshot.max_age_seconds)
                    if max_age < 1:
                        raise ValueError
                except ValueError as exc:
                    raise Problem(503, "PRICING_NOT_CONFIGURED", "Configure a positive price freshness limit.") from exc
                if any(not 0 <= (now - price.as_of).total_seconds() <= max_age for price in item.current.snapshot.prices):
                    raise Problem(503, "ORDER_PRICE_STALE", "The proposal price snapshot is outside the freshness limit.")
            check_order_reservation(self.session, self.principal.tenant_id, account_id, batch_id)
            self._check_configuration(item)
            asset_values: dict[UUID, Fraction] = {}
            for sleeve in item.sleeves:
                for asset in sleeve.residual.assets:
                    if asset.security_id is not None:
                        asset_values[asset.security_id] = asset_values.get(asset.security_id, Fraction()) + Fraction(asset.asset_value)
                if not filling and sleeve.orders:
                    outlay = sum((Fraction(order.estimated_value) for order in sleeve.orders if order.side == "BUY"), Fraction())
                    if outlay and self._settled_cash(account_id, sleeve.sleeve_id, today) < outlay + Fraction(sleeve.minimum_cash or 0):
                        raise Problem(409, "INSUFFICIENT_SETTLED_CASH", "The sleeve cannot fund all buys and its cash floor with settled cash.")
                    self._check_lots(item, sleeve.sleeve_id, today)
                    if household is not None:
                        for order in sleeve.orders:
                            if order.side == "BUY":
                                buys.add((household, order.security_id))
                            elif taxable:
                                gains = projected_gains.get(household, Fraction())
                                for lot in order.selected_lots:
                                    if lot.estimated_gain_loss < 0:
                                        loss_sales.add((household, order.security_id))
                                    elif lot.estimated_gain_loss > 0:
                                        gains += Fraction(lot.estimated_gain_loss)
                                projected_gains[household] = gains
            if any(value > Fraction(item.current.nav) * weight_limit for value in asset_values.values()):
                raise Problem(422, "CONCENTRATION_LIMIT", "The proposed ending account weights exceed the paper concentration limit.")
        if buys & loss_sales:
            raise Problem(409, "PAPER_WASH_SALE_BATCH_CONFLICT", "The batch proposes both a purchase and a taxable loss sale of the same security in one household.")
        for household, security in buys:
            tax_policy.check_buy(household, security, today)
        for household, security in loss_sales:
            tax_policy.check_loss_sale(household, security, today)
        if annual_cap is not None:
            for household, gains in projected_gains.items():
                if gains and gains > tax_policy.remaining_budget(household, today, annual_cap):
                    raise Problem(409, "PAPER_TAX_BUDGET_EXCEEDED", "The proposed taxable sales would exceed the household's annual paper gains cap.")

    def _check_configuration(self, item: Proposal) -> None:
        account_id = item.current.account_id
        sleeves = self.execute("""
            SELECT s.id, s.version, a.id AS assignment_id, a.model_version_id
            FROM core.sleeve s
            LEFT JOIN core.model_assignment a ON (a.tenant_id, a.account_id, a.sleeve_id) = (s.tenant_id, s.account_id, s.id)
              AND a.superseded_at IS NULL
            WHERE s.tenant_id = :tenant AND s.account_id = :account AND s.status = 'ACTIVE'
        """, account=account_id).tuples().all()
        expected = {
            (s.sleeve_id, s.sleeve_version, s.assignment.id if s.assignment else None,
             s.assignment.model_version_id if s.assignment else None) for s in item.current.sleeves
        }
        restrictions = self.execute("""
            SELECT id, version FROM core.restriction
            WHERE tenant_id = :tenant AND account_id = :account AND status = 'ACTIVE'
        """, account=account_id).tuples().all()
        securities = self.execute("""
            SELECT id, version FROM core.security WHERE tenant_id = :tenant AND id = ANY(CAST(:ids AS uuid[]))
            ORDER BY id FOR SHARE
        """, ids=[security.id for security in item.security_metadata]).tuples().all()
        if (
            {tuple(row) for row in sleeves} != expected
            or {tuple(row) for row in restrictions} != {(r.id, r.version) for r in item.current.active_restrictions}
            or {tuple(row) for row in securities} != {(s.id, s.version) for s in item.security_metadata}
        ):
            raise Problem(409, "ORDER_PROPOSAL_STALE", "Sleeves, assignments, restrictions, or security metadata changed.")

    def _check_lots(self, item: Proposal, sleeve_id: UUID, today: date) -> None:
        sleeve = next(s for s in item.sleeves if s.sleeve_id == sleeve_id)
        required = {lot.lot_id: (order.security_id, lot.quantity) for order in sleeve.orders for lot in order.selected_lots}
        if not required:
            return
        rows = self.execute("""
            SELECT id, security_id, acquired_date, remaining_quantity FROM core.tax_lot
            WHERE tenant_id = :tenant AND account_id = :account AND sleeve_id = :sleeve
              AND id = ANY(CAST(:ids AS uuid[]))
        """, account=item.current.account_id, sleeve=sleeve_id, ids=list(required)).mappings().all()
        if len(rows) != len(required) or any(
            row["security_id"] != required[row["id"]][0] or row["remaining_quantity"] < required[row["id"]][1]
            or paper_settle_date(row["acquired_date"]) > today for row in rows
        ):
            raise Problem(409, "UNSETTLED_OR_CHANGED_LOTS", "A proposed lot is unavailable, has changed, or is not settled.")

    @staticmethod
    def _blocks(proposals: list[Proposal], batch_id: UUID) -> list[OrderBlock]:
        blocks: dict[tuple[UUID, str, Decimal, Decimal], OrderBlock] = {}
        for item in proposals:
            metadata = {s.id: s for s in item.security_metadata}
            for sleeve in item.sleeves:
                for order in sleeve.orders:
                    security = metadata[order.security_id]
                    increment = security.quantity_increment
                    if security.status != "ACTIVE" or (Fraction(order.quantity) % Fraction(increment)):
                        raise Problem(422, "ORDER_NOT_ELIGIBLE", "An approved trade has a non-tradable security or quantity.")
                    if order.side == "SELL" and sum((Fraction(lot.quantity) for lot in order.selected_lots), Fraction()) != Fraction(order.quantity):
                        raise Problem(422, "ORDER_LOTS_NOT_ELIGIBLE", "A sale does not have complete lot instructions.")
                    key = (security.id, order.side, order.price, increment)
                    if key not in blocks:
                        blocks[key] = OrderBlock(
                            id=uuid5(batch_id, f"{security.id}:{order.side}:{order.price}:{increment}"),
                            security_id=security.id, symbol=security.symbol, side=order.side, limit_price=order.price,
                            quantity_increment=increment, orders=[],
                        )
                    block = blocks[key]
                    block.orders.append(ChildOrder(
                        id=uuid5(block.id, f"{item.current.account_id}:{sleeve.sleeve_id}"),
                        account_id=item.current.account_id, sleeve_id=sleeve.sleeve_id, quantity=order.quantity,
                        remaining_lots=[ReservedLot(lot_id=lot.lot_id, quantity=lot.quantity) for lot in order.selected_lots],
                    ))
        if not blocks:
            raise Problem(422, "NO_PAPER_ORDERS", "The selected proposals contain no trades.")
        return list(blocks.values())

    def request(self, body: BatchRequest, key: str) -> OrderBatch:
        require_scope(self.principal, "orders:prepare")
        _enabled()

        def create() -> OrderBatch:
            proposals = self._proposals(body.proposal_ids, self.principal.subject)
            now = datetime.now(timezone.utc)
            expires = min(p.expires_at for p in proposals)
            if expires <= now or any(p.requires_posted_flow_and_fresh_preview or p.requested_net_cash_flow for p in proposals):
                raise Problem(422, "ORDER_PROPOSAL_INELIGIBLE", "Use unexpired proposals with no hypothetical cash flow.")
            batch_id = uuid4()
            batch = OrderBatch(
                id=batch_id, proposal_ids=body.proposal_ids, state="CREATED", created_at=now,
                expires_at=expires, history=[Transition(state="CREATED", at=now)], blocks=self._blocks(proposals, batch_id),
            )
            inserted = self.execute("""
                INSERT INTO core.paper_order_batch (tenant_id, id, created_by, created_at, state, proposal_ids, document)
                VALUES (:tenant, :id, :actor, :at, 'CREATED', CAST(:proposals AS uuid[]), CAST(:document AS jsonb))
                ON CONFLICT (tenant_id, created_by, proposal_ids) WHERE state IN ('CREATED', 'APPROVED')
                DO NOTHING RETURNING id
            """, id=batch_id, actor=self.principal.subject, at=now,
                proposals=batch.proposal_ids, document=batch.model_dump_json()).scalar_one_or_none()
            if inserted is None:
                raise Problem(409, "ORDER_APPROVAL_ALREADY_OPEN", "These proposals already have an open approval batch.")
            self.audit("PAPER_ORDER_BATCH", batch.id, "CREATED", after=batch.history[-1])
            return batch

        return self.post(f"{ORDERS_PATH}/approvals", key, body, OrderBatch, create)

    def _transition(self, batch: OrderBatch, state: OrderState, *, approved_by: str | None = None) -> OrderBatch:
        transition = Transition(state=state, at=datetime.now(timezone.utc))
        batch.state = state
        batch.history.append(transition)
        self.execute("""
            UPDATE core.paper_order_batch SET state = :state, document = CAST(:document AS jsonb),
                approved_by = COALESCE(:approver, approved_by)
            WHERE tenant_id = :tenant AND id = :id
        """, id=batch.id, state=state, document=batch.model_dump_json(), approver=approved_by)
        self.audit("PAPER_ORDER_BATCH", batch.id, state, after=transition)
        return batch

    def action(self, batch_id: UUID, body: OrderAction, key: str) -> OrderBatch:
        decision = body.action in {"APPROVE", "REJECT"}
        require_scope(self.principal, "orders:approve" if decision else "orders:submit")

        def change() -> OrderBatch:
            batch, owner, approver = self._batch(batch_id, lock=True)
            if decision:
                if owner == self.principal.subject:
                    raise Problem(403, "SEPARATE_APPROVER_REQUIRED", "The requester cannot approve or reject their own batch.")
                if batch.state != "CREATED":
                    raise Problem(409, "INVALID_ORDER_STATE", "This batch is no longer awaiting a review.")
                if body.action == "APPROVE":
                    self._validate_proposals(self._proposals(batch.proposal_ids, owner))
                    return self._transition(batch, "APPROVED", approved_by=self.principal.subject)
                return self._transition(batch, "REJECTED")
            if body.action == "ACKNOWLEDGE":
                if batch.state != "QUEUED":
                    raise Problem(409, "INVALID_ORDER_STATE", "Only a queued batch can be acknowledged.")
                if not approver or self.principal.subject == approver:
                    raise Problem(403, "SEPARATE_TRADER_REQUIRED", "The approver cannot acknowledge this batch.")
                self._validate_proposals(self._proposals(batch.proposal_ids, owner), batch_id)
                claimed = self.execute("""
                    UPDATE core.paper_order_outbox SET state = 'ACKNOWLEDGED', acknowledged_at = statement_timestamp()
                    WHERE tenant_id = :tenant AND batch_id = :id AND state = 'PENDING' RETURNING batch_id
                """, id=batch_id).scalar_one_or_none()
                if claimed is None:
                    raise Problem(409, "OUTBOX_STATE_CHANGED", "The local outbox has no pending submission.")
                return self._transition(batch, "SUBMITTED")
            if batch.state not in {"CREATED", "APPROVED", "QUEUED", "SUBMITTED", "PARTIALLY_FILLED"}:
                raise Problem(409, "INVALID_ORDER_STATE", "This batch cannot be cancelled.")
            self._transition(batch, "CANCEL_REQUESTED")
            self.execute("""
                UPDATE core.paper_order_outbox SET state = 'CANCELLED' WHERE tenant_id = :tenant AND batch_id = :id
            """, id=batch_id)
            self._release(batch_id)
            return self._transition(batch, "CANCELLED")

        return self.post(f"{ORDERS_PATH}/{batch_id}/actions", key, body, OrderBatch, change, status=200)

    def submit(self, body: BatchRequest, key: str) -> OrderBatch:
        require_scope(self.principal, "orders:submit")
        owner = self.principal.subject

        def queue() -> OrderBatch:
            batch_id = self.execute("""
                SELECT id FROM core.paper_order_batch
                WHERE tenant_id = :tenant AND created_by = :owner AND state = 'APPROVED'
                  AND proposal_ids = CAST(:ids AS uuid[]) FOR UPDATE
            """, owner=owner, ids=body.proposal_ids).scalar_one_or_none()
            if batch_id is None:
                raise Problem(409, "APPROVED_BATCH_REQUIRED", "No approved batch matches these proposal IDs for the caller.")
            batch, _, approver = self._batch(batch_id, lock=True)
            if not approver or approver == owner:
                raise Problem(403, "SEPARATE_APPROVER_REQUIRED", "A second person must approve the batch.")
            proposals = self._proposals(body.proposal_ids, owner)
            self._validate_proposals(proposals)
            for proposal in proposals:
                if self.execute("""
                    INSERT INTO core.paper_order_claim (tenant_id, proposal_id, batch_id)
                    VALUES (:tenant, :proposal, :batch) ON CONFLICT DO NOTHING RETURNING proposal_id
                """, proposal=proposal.id, batch=batch.id).scalar_one_or_none() is None:
                    raise Problem(409, "PROPOSAL_ALREADY_SUBMITTED", "Generate a new proposal after submitting or cancelling a batch.")
                self.execute("""
                    INSERT INTO core.paper_order_reservation (tenant_id, account_id, batch_id)
                    VALUES (:tenant, :account, :batch)
                """, account=proposal.current.account_id, batch=batch.id)
            self.execute("""
                INSERT INTO core.paper_order_outbox (tenant_id, batch_id, state) VALUES (:tenant, :batch, 'PENDING')
            """, batch=batch.id)
            return self._transition(batch, "QUEUED")

        return self.post(f"{ORDERS_PATH}/batch", key, body, OrderBatch, queue, status=200)

    def _release(self, batch_id: UUID) -> None:
        self.execute("""
            DELETE FROM core.paper_order_reservation WHERE tenant_id = :tenant AND batch_id = :id
        """, id=batch_id)

    def fill(self, batch_id: UUID, body: SimulatedFill, key: str) -> PaperFill:
        require_scope(self.principal, "orders:simulate")

        def simulate() -> PaperFill:
            batch, owner, _ = self._batch(batch_id, lock=True)
            if batch.state not in ("SUBMITTED", "PARTIALLY_FILLED"):
                raise Problem(409, "INVALID_ORDER_STATE", "The batch must be acknowledged before recording a fill.")
            proposals = self._proposals(batch.proposal_ids, owner)
            self._validate_proposals(proposals, batch_id, filling=True)
            block = next((b for b in batch.blocks if b.id == body.block_id), None)
            if block is None:
                raise Problem(404, "ORDER_BLOCK_NOT_FOUND", "Order block not found.")
            if (block.side == "BUY" and body.unit_price > block.limit_price) or (
                block.side == "SELL" and body.unit_price < block.limit_price
            ):
                raise Problem(422, "FILL_EXCEEDS_LIMIT", "The simulated fill cannot be worse than the approved price limit.")
            result = self._fill_block(batch, block, body, proposals)
            done = all(child.quantity == child.filled_quantity for b in batch.blocks for child in b.orders)
            self._transition(batch, "FILLED" if done else "PARTIALLY_FILLED")
            if done:
                self._release(batch.id)
            return result

        return self.post(f"{ORDERS_PATH}/{batch_id}/fills", key, body, PaperFill, simulate)

    def _fill_block(self, batch: OrderBatch, block: OrderBlock, body: SimulatedFill, proposals: list[Proposal]) -> PaperFill:
        today = datetime.now(timezone.utc).date()
        increment = Fraction(block.quantity_increment)
        units = Fraction(body.quantity) / increment
        orders = sorted(block.orders, key=lambda child: (child.account_id, child.sleeve_id, child.id))
        unfilled = [(child.id, (Fraction(child.quantity) - Fraction(child.filled_quantity)) / increment) for child in orders]
        if units.denominator != 1 or units > sum(weight for _, weight in unfilled):
            raise Problem(422, "INVALID_FILL_QUANTITY", "Fill quantity must use the approved increment and not exceed the remainder.")
        counts = apportion(int(units), [(child_id, weight) for child_id, weight in unfilled if weight])
        quantities = [(child_id, count * increment) for child_id, count in counts.items() if count]
        unit_price = Fraction(body.unit_price)
        gross = _money(Fraction(body.quantity) * unit_price)
        if body.fees > gross and block.side == "SELL":
            raise Problem(422, "EXCESS_SELL_FEES", "Fill fees exceed the total sale consideration.")
        consideration = round_shares(
            int(Fraction(gross) * MONEY_SCALE),
            [(child_id, quantity * unit_price * MONEY_SCALE) for child_id, quantity in quantities],
        )
        if any(consideration[child_id] == 0 for child_id, _ in quantities):
            raise Problem(422, "FILL_BELOW_PRECISION", "A child fill is smaller than the ledger's money precision.")
        fee_weights = (
            [(child_id, Fraction(consideration[child_id])) for child_id, _ in quantities]
            if block.side == "SELL" else quantities
        )
        fees = apportion(int(Fraction(body.fees) * MONEY_SCALE), fee_weights)
        settle_date = paper_settle_date(today)
        by_sleeve = {s.sleeve_id: s for item in proposals for s in item.sleeves}
        allocations = []
        for child in orders:
            count = counts.get(child.id, 0)
            if not count:
                continue
            quantity = Decimal(int(count * increment * 10**12)).scaleb(-12)
            value = Decimal(consideration[child.id]).scaleb(-8)
            fee = Decimal(fees[child.id]).scaleb(-8)
            if block.side == "BUY":
                available = self._settled_cash(child.account_id, child.sleeve_id, today)
                floor = Fraction(by_sleeve[child.sleeve_id].minimum_cash or 0)
                if available < floor + Fraction(value) + Fraction(fee):
                    raise Problem(409, "INSUFFICIENT_SETTLED_CASH", "The simulated fill and fees would breach the sleeve's settled cash floor.")
            lots = self._consume_lots(child, quantity) if block.side == "SELL" else []
            allocation = self._post_fill(batch.id, block, body, child, today, quantity, value, fee, lots)
            allocations.append(allocation)
            child.filled_quantity += quantity
        self._check_fill_weights(proposals, block, allocations)
        result = PaperFill(
            id=body.id, batch_id=batch.id, block_id=block.id, quantity=body.quantity, unit_price=body.unit_price,
            consideration=gross, fees=body.fees, trade_date=today, settle_date=settle_date, allocations=allocations,
        )
        new_fill = self.execute("""
            INSERT INTO core.paper_order_fill (tenant_id, id, batch_id, block_id, created_at, settle_date, document)
            VALUES (:tenant, :id, :batch, :block, statement_timestamp(), :settle, CAST(:document AS jsonb))
            ON CONFLICT DO NOTHING RETURNING id
        """, id=body.id, batch=batch.id, block=block.id, settle=settle_date,
            document=result.model_dump_json()).scalar_one_or_none()
        if new_fill is None:
            raise Problem(409, "FILL_ALREADY_RECORDED", "This fill ID is already recorded.")
        for allocation in allocations:
            self.execute("""
                INSERT INTO core.paper_order_posting (tenant_id, transaction_id, fill_id, settle_date)
                VALUES (:tenant, :transaction, :fill, :settle)
            """, transaction=allocation.transaction_id, fill=body.id, settle=settle_date)
        self.audit("PAPER_ORDER_FILL", result.id, "RECORD_PAPER_FILL", after=result)
        return result

    def _check_fill_weights(self, proposals: list[Proposal], block: OrderBlock, allocations: list[FillAllocation]) -> None:
        limit = _max_weight()
        by_account: dict[UUID, list[FillAllocation]] = {}
        for allocation in allocations:
            by_account.setdefault(allocation.account_id, []).append(allocation)
        for proposal in proposals:
            account_id = proposal.current.account_id
            if account_id not in by_account:
                continue
            marks = {price.security_id: Fraction(price.price) for price in proposal.current.snapshot.prices}
            positions = self.execute("""
                SELECT security_id, sum(quantity) AS quantity FROM core.holding
                WHERE tenant_id = :tenant AND account_id = :account AND quantity > 0
                GROUP BY security_id
            """, account=account_id).tuples().all()
            if any(security_id not in marks for security_id, _ in positions) or block.security_id not in marks:
                raise Problem(409, "PAPER_MARK_MISSING", "A holding is missing from the approved valuation snapshot.")
            values = {security_id: Fraction(quantity) * marks[security_id] for security_id, quantity in positions}
            cash = self.execute("""
                SELECT COALESCE(sum(balance), 0) FROM core.cash_balance WHERE tenant_id = :tenant AND account_id = :account
            """, account=account_id).scalar_one()
            sign = 1 if block.side == "BUY" else -1
            changes = by_account[account_id]
            asset_change = sign * sum((Fraction(a.quantity) for a in changes), Fraction()) * marks[block.security_id]
            cash_change = sum((-sign * Fraction(a.consideration) - Fraction(a.fees) for a in changes), Fraction())
            after_nav = Fraction(cash) + sum(values.values())
            before_nav = after_nav - asset_change - cash_change
            if after_nav <= 0 or before_nav <= 0:
                raise Problem(422, "PAPER_NAV_NOT_POSITIVE", "Concentration cannot be checked with non-positive paper NAV.")
            for security_id, after in values.items():
                before = after - asset_change if security_id == block.security_id else after
                # A staged fill may reduce an existing overweight, but cannot create or worsen one.
                if after / after_nav > max(limit, before / before_nav):
                    raise Problem(422, "CONCENTRATION_LIMIT", "This fill would create or worsen an overweight position at the approved marks.")

    @staticmethod
    def _consume_lots(child: ChildOrder, quantity: Decimal) -> list[ReservedLot]:
        remaining = quantity
        allocations = []
        for lot in child.remaining_lots:
            used = min(remaining, lot.quantity)
            if used:
                allocations.append(ReservedLot(lot_id=lot.lot_id, quantity=used))
                lot.quantity -= used
                remaining -= used
        if remaining:
            raise Problem(409, "ORDER_LOTS_INCOMPLETE", "The approved lot instructions do not cover the fill.")
        child.remaining_lots = [lot for lot in child.remaining_lots if lot.quantity]
        return allocations

    def _post_fill(
        self, batch_id: UUID, block: OrderBlock, body: SimulatedFill, child: ChildOrder, today: date,
        quantity: Decimal, value: Decimal, fee: Decimal, lots: list[ReservedLot],
    ) -> FillAllocation:
        data = {
            "type": block.side, "source": PAPER_SOURCE, "external_event_id": str(uuid5(body.id, str(child.id))),
            "sleeve_id": child.sleeve_id, "trade_date": today.isoformat(), "security_id": block.security_id,
            "quantity": format(quantity, ".12f"), "unit_price": format(body.unit_price, ".12f"), "fees": format(fee, ".8f"),
        }
        payload = Buy.model_validate(data) if block.side == "BUY" else Sell.model_validate({
            **data, "lot_method": "SPECIFIC_ID", "lots": [lot.model_dump(mode="json") for lot in lots],
        })
        with Session(bind=self.session.connection(), join_transaction_mode="create_savepoint") as action_session:
            ledger = LedgerService(action_session, self.principal, self.request_id, child.account_id, audit_context=self.audit_context)
            record = ledger.post_paper_fill(payload, batch_id, value)
        expected_cash = value - fee if block.side == "SELL" else -(value + fee)
        if sum((entry.signed_amount for entry in record.cash_entries), Decimal(0)) != expected_cash or (
            {(item.tax_lot_id, item.quantity) for item in record.disposals} != {(lot.lot_id, lot.quantity) for lot in lots}
        ):
            raise Problem(409, "FILL_RECONCILIATION_FAILED", "The allocation did not reconcile with the ledger; no fill was posted.")
        return FillAllocation(
            child_id=child.id, account_id=child.account_id, sleeve_id=child.sleeve_id, transaction_id=record.id,
            quantity=quantity, consideration=value, fees=fee, lots=lots,
        )

    def fills(self, batch_id: UUID, limit: int, cursor: str | None) -> Page[PaperFill]:
        self.detail(batch_id)
        items, marker = self.page(
            f"{ORDERS_PATH}/{batch_id}/fills", """
                SELECT id, created_at, document AS fill
                FROM core.paper_order_fill WHERE tenant_id = :tenant AND batch_id = :id
            """, _FillRow, limit, cursor, id=batch_id,
        )
        return Page(items=[item.fill for item in items], next_cursor=marker)

    def reconciliation(self, batch_id: UUID) -> Reconciliation:
        self.detail(batch_id)
        rows = self.execute("""
            SELECT f.id,
                NOT EXISTS (
                    SELECT 1 FROM jsonb_to_recordset(f.document->'allocations')
                        AS a(transaction_id uuid, account_id uuid, sleeve_id uuid, quantity numeric, fees numeric,
                             consideration numeric)
                    LEFT JOIN core.paper_order_posting p
                      ON (p.tenant_id, p.transaction_id, p.fill_id) = (f.tenant_id, a.transaction_id, f.id)
                    LEFT JOIN core.ledger_transaction t
                      ON (t.tenant_id, t.id) = (p.tenant_id, p.transaction_id)
                    WHERE t.id IS NULL OR t.account_id <> a.account_id OR t.sleeve_id <> a.sleeve_id
                       OR t.quantity IS DISTINCT FROM a.quantity OR t.fees <> a.fees
                       OR t.unit_price IS DISTINCT FROM (f.document->>'unit_price')::numeric
                       OR t.trade_date <> (f.document->>'trade_date')::date OR p.settle_date <> f.settle_date
                       OR (SELECT sum(c.signed_amount) FROM core.cash_entry c
                           WHERE c.tenant_id = t.tenant_id AND c.transaction_id = t.id
                             AND c.account_id = a.account_id AND c.sleeve_id = a.sleeve_id)
                          IS DISTINCT FROM (CASE WHEN t.type = 'SELL' THEN a.consideration ELSE -a.consideration END) - a.fees
                ) AS valid
            FROM core.paper_order_fill f
            WHERE f.tenant_id = :tenant AND f.batch_id = :id ORDER BY f.created_at, f.id
        """, id=batch_id).mappings().all()
        mismatches = [row["id"] for row in rows if not row["valid"]]
        return Reconciliation(
            status="MISMATCH" if mismatches else "RECONCILED", fill_count=len(rows), mismatched_fill_ids=mismatches,
        )


class _FillRow(BaseModel):
    fill: PaperFill
