# Author: benoitmarsot

import logging
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from sqlalchemy import text

from api_errors import Problem
from ledger.dto import TaxLot
from portfolio.calculation import AccountState, Position, SleeveState, account_drift, proposal, required_prices, targets
from portfolio.common import PortfolioStore
from portfolio.config_dto import Allocation, Assignment, Restriction
from portfolio.pricing import collect_prices
from portfolio.valuation_dto import (
    AccountDrift, PreviewFailure, PreviewRequest, PreviewResult, PreviewSuccess, Proposal, Security,
)


_LOG = logging.getLogger(__name__)
PREVIEW_PATH = "/api/v1/rebalance/preview"
PROPOSAL_PATH = "/api/v1/rebalance/proposals/{proposal_id}"


class ValuationService(PortfolioStore):
    def _states(
        self, ids: list[UUID], *, preview: bool,
    ) -> tuple[dict[UUID, AccountState], dict[UUID, Security], dict[UUID, Problem]]:
        failures: dict[UUID, Problem] = {}
        accounts: dict[UUID, AccountState] = {}
        for row in self.execute("""
            SELECT id, version, ledger_version, status, base_currency FROM core.account
            WHERE tenant_id = :tenant AND id = ANY(CAST(:ids AS uuid[]))
        """, ids=ids).mappings():
            account_id = row["id"]
            if preview and row["status"] != "ACTIVE":
                failures[account_id] = Problem(409, "ACCOUNT_ARCHIVED", "The account is archived.")
            elif row["base_currency"] != "USD":
                failures[account_id] = Problem(503, "UNSUPPORTED_CURRENCY", "Only USD accounts can be valued.")
            else:
                accounts[account_id] = AccountState(account_id, row["version"], row["ledger_version"], [], [])
        for account_id in ids:
            if account_id not in accounts and account_id not in failures:
                failures[account_id] = Problem(404, "ACCOUNT_NOT_FOUND", "Account not found.")
        if not accounts:
            return accounts, {}, failures
        visible_ids = list(accounts)

        assignments: dict[UUID, Assignment] = {}
        for row in self.execute("""
            SELECT a.*, v.state, v.model_id, v.version_number AS model_version_number, m.name AS model_name
            FROM core.model_assignment AS a
            JOIN core.model_version AS v ON v.tenant_id = a.tenant_id AND v.id = a.model_version_id
            JOIN core.model AS m ON m.tenant_id = v.tenant_id AND m.id = v.model_id
            JOIN core.sleeve AS s ON (s.tenant_id, s.account_id, s.id) = (a.tenant_id, a.account_id, a.sleeve_id)
            WHERE a.tenant_id = :tenant AND a.account_id = ANY(CAST(:ids AS uuid[]))
              AND a.superseded_at IS NULL AND s.status = 'ACTIVE'
        """, ids=visible_ids).mappings():
            if row["state"] != "PUBLISHED":
                failures[row["account_id"]] = Problem(409, "INVALID_PINNED_MODEL", "The pinned model is not published.")
            assignments[row["sleeve_id"]] = Assignment.model_validate(dict(row))

        allocations: dict[UUID, dict[UUID | None, Allocation]] = {}
        security_ids: set[UUID] = set()
        for row in self.execute("""
            SELECT model_version_id, asset_type, security_id, target_weight, tolerance
            FROM core.model_allocation WHERE tenant_id = :tenant AND model_version_id = ANY(CAST(:versions AS uuid[]))
        """, versions=list({a.model_version_id for a in assignments.values()})).mappings():
            allocation = Allocation.model_validate(dict(row))
            allocations.setdefault(row["model_version_id"], {})[allocation.security_id] = allocation
            if allocation.security_id is not None:
                security_ids.add(allocation.security_id)

        sleeves: dict[UUID, SleeveState] = {}
        for row in self.execute("""
            SELECT s.id, s.account_id, s.name, s.version, s.is_default, COALESCE(c.balance, 0) AS cash
            FROM core.sleeve AS s
            LEFT JOIN core.cash_balance AS c
              ON (c.tenant_id, c.account_id, c.sleeve_id) = (s.tenant_id, s.account_id, s.id)
            WHERE s.tenant_id = :tenant AND s.account_id = ANY(CAST(:ids AS uuid[])) AND s.status = 'ACTIVE'
            ORDER BY s.created_at, s.id
        """, ids=visible_ids).mappings():
            assignment = assignments.get(row["id"])
            sleeve = SleeveState(
                row["id"], row["name"], row["version"], row["is_default"], row["cash"], assignment,
                allocations.get(assignment.model_version_id, {}) if assignment else {},
            )
            sleeves[sleeve.id] = sleeve
            accounts[row["account_id"]].sleeves.append(sleeve)
        holdings = self.execute("""
            SELECT sleeve_id, security_id, quantity, adjusted_cost_basis FROM core.holding
            WHERE tenant_id = :tenant AND account_id = ANY(CAST(:ids AS uuid[]))
              AND sleeve_id = ANY(CAST(:sleeves AS uuid[])) AND quantity > 0
        """, ids=visible_ids, sleeves=list(sleeves)).mappings().all()
        security_ids.update(row["security_id"] for row in holdings)
        securities: dict[UUID, Security] = {}
        for row in self.execute("""
            SELECT id, symbol, name, asset_class, sector, esg_tags, quantity_increment, status, version
            FROM core.security WHERE tenant_id = :tenant AND id = ANY(CAST(:ids AS uuid[]))
        """, ids=list(security_ids)).mappings():
            security = Security.model_validate(dict(row))
            securities[security.id] = security
        for row in holdings:
            asset = row["security_id"]
            sleeves[row["sleeve_id"]].positions[asset] = Position(row["quantity"], row["adjusted_cost_basis"])

        for row in self.execute("""
            SELECT * FROM core.restriction
            WHERE tenant_id = :tenant AND account_id = ANY(CAST(:ids AS uuid[])) AND status = 'ACTIVE'
            ORDER BY created_at, id
        """, ids=visible_ids).mappings():
            accounts[row["account_id"]].restrictions.append(Restriction.model_validate(dict(row)))
        if preview:
            self._check_projections(accounts, sleeves, failures)
        return accounts, securities, failures

    def _check_projections(
        self, accounts: dict[UUID, AccountState], sleeves: dict[UUID, SleeveState], failures: dict[UUID, Problem],
    ) -> None:
        for row in self.execute("""
            SELECT id, sleeve_id, security_id, acquired_date, remaining_quantity, remaining_cost_basis, created_at
            FROM core.tax_lot WHERE tenant_id = :tenant AND account_id = ANY(CAST(:ids AS uuid[]))
              AND sleeve_id = ANY(CAST(:sleeves AS uuid[])) AND remaining_quantity > 0
        """, ids=list(accounts), sleeves=list(sleeves)).mappings():
            sleeves[row["sleeve_id"]].lots.setdefault(row["security_id"], []).append(TaxLot.model_validate(dict(row)))
        posted_cash = dict(self.execute("""
            SELECT sleeve_id, SUM(signed_amount) FROM core.cash_entry
            WHERE tenant_id = :tenant AND account_id = ANY(CAST(:ids AS uuid[]))
              AND sleeve_id = ANY(CAST(:sleeves AS uuid[])) GROUP BY sleeve_id
        """, ids=list(accounts), sleeves=list(sleeves)).tuples().all())
        for account in accounts.values():
            for sleeve in account.sleeves:
                if sleeve.cash != posted_cash.get(sleeve.id, 0) or (
                    sleeve.positions.keys() != sleeve.lots.keys()
                    or any(
                        Fraction(pos.quantity) != sum(Fraction(lot.remaining_quantity) for lot in sleeve.lots[asset])
                        or Fraction(pos.basis) != sum(Fraction(lot.remaining_cost_basis) for lot in sleeve.lots[asset])
                        for asset, pos in sleeve.positions.items()
                    )
                ):
                    _LOG.error("Preview blocked by unreconciled ledger: account=%s sleeve=%s", account.id, sleeve.id)
                    failures[account.id] = Problem(409, "RECONCILIATION_REQUIRED", "Ledger projections need reconciliation.")
                    break

    def drift(self, account_id: UUID) -> AccountDrift:
        with self.session.begin():
            self.session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            accounts, securities, failures = self._states([account_id], preview=False)
        if account_id in failures:
            raise failures[account_id]
        account = accounts[account_id]
        by_sleeve = {s.id: targets(s, securities, account.restrictions) for s in account.sleeves}
        required = {asset: securities[asset] for s in account.sleeves for asset in required_prices(s, by_sleeve[s.id])}
        snapshot = collect_prices(required).snapshot(required)
        return account_drift(account, by_sleeve, securities, snapshot)

    def preview(self, body: PreviewRequest, key: str) -> PreviewResult:
        from database import SessionLocal

        def create() -> PreviewResult:
            # A chat confirmation already has an outer transaction. Read a separate committed snapshot
            # so the proposal can still be saved atomically with the confirmation message.
            with SessionLocal() as snapshot_session, snapshot_session.begin():
                snapshot_session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                reader = ValuationService(snapshot_session, self.principal, self.request_id)
                accounts, securities, failures = reader._states(body.account_ids, preview=True)
            eligible = {}
            needed: dict[UUID, Security] = {}
            for account_id, account in accounts.items():
                if account_id in failures:
                    continue
                try:
                    by_sleeve = {s.id: targets(s, securities, account.restrictions) for s in account.sleeves}
                    required = {asset: securities[asset] for s in account.sleeves for asset in required_prices(s, by_sleeve[s.id])}
                    relevant = {asset: securities[asset] for s in account.sleeves
                                for asset in set(s.positions) | {a for a in s.allocations if a is not None}}
                    needed.update(required)
                    eligible[account_id] = (by_sleeve, required, relevant)
                except Problem as exc:
                    failures[account_id] = exc

            book = None
            if eligible:
                try:
                    book = collect_prices(needed)
                except Problem as exc:
                    failures.update({account_id: exc for account_id in eligible})
            results: list[PreviewSuccess | PreviewFailure] = []
            for account_id in body.account_ids:
                if account_id not in failures and book is not None:
                    by_sleeve, required, relevant = eligible[account_id]
                    try:
                        calculation = proposal(
                            accounts[account_id], by_sleeve, relevant, book.snapshot(required),
                            body.net_cash_flows.get(account_id, Decimal(0)), body.lot_method,
                        )
                    except Problem as exc:
                        failures[account_id] = exc
                    else:
                        self._persist(account_id, calculation)
                        results.append(PreviewSuccess(account_id=account_id, proposal=calculation))
                        continue
                failure = failures[account_id]
                results.append(PreviewFailure(
                    account_id=account_id, http_status=failure.status, code=failure.code, detail=str(failure),
                ))
            return PreviewResult(results=results)

        return self.post(PREVIEW_PATH, key, body, PreviewResult, create, status=200)

    def _persist(self, account_id: UUID, snapshot: Proposal) -> None:
        self.execute("""
            INSERT INTO core.rebalance_proposal (id, tenant_id, account_id, created_by, created_at, expires_at, proposal)
            VALUES (:id, :tenant, :account, :actor, :created, :expires, CAST(:proposal AS jsonb))
        """, id=snapshot.id, account=account_id, actor=self.principal.subject,
            created=snapshot.created_at, expires=snapshot.expires_at, proposal=snapshot.model_dump_json())

    def get_proposal(self, proposal_id: UUID) -> Proposal:
        payload = self.execute("""
            SELECT proposal FROM core.rebalance_proposal
            WHERE tenant_id = :tenant AND id = :id AND created_by = :actor
        """, id=proposal_id, actor=self.principal.subject).scalar_one_or_none()
        if payload is None:
            raise Problem(404, "PROPOSAL_NOT_FOUND", "Rebalance proposal not found.")
        return Proposal.model_validate(payload)
