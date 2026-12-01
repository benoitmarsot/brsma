# Author: benoitmarsot

import os
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from api_errors import Problem
from ledger.dto import Fees
from ledger.paper import PAPER_SOURCE


_CAP_SETTING = "SMA_PAPER_MAX_ANNUAL_REALIZED_GAINS"
_USD = TypeAdapter(Fees)
_WINDOW = timedelta(days=30)
_UNREVERSED = """
    AND NOT EXISTS (
        SELECT 1 FROM core.ledger_transaction r
        WHERE r.tenant_id = t.tenant_id AND r.account_id = t.account_id AND r.reverses_id = t.id
    )
"""
_HOUSEHOLD_TRADE = """
    FROM core.account a
    JOIN core.ledger_transaction t ON (t.tenant_id, t.account_id) = (a.tenant_id, a.id)
    WHERE a.tenant_id = :tenant AND a.household_id = :household
"""
_LOT_LOSS = """
    AND EXISTS (
        SELECT 1 FROM core.lot_disposal d
        WHERE (d.tenant_id, d.account_id, d.sell_transaction_id) = (t.tenant_id, t.account_id, t.id)
          AND d.realized_gain_loss < 0
    )
"""


def _configured() -> bool:
    return os.getenv("SMA_PAPER_ORDERS_ENABLED") == "1" and _CAP_SETTING in os.environ


class HouseholdTaxPolicy:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id

    def _scalar(self, query: str, **params: object) -> object:
        return self.session.execute(text(query), {**params, "tenant": self.tenant_id}).scalar_one()

    def lock(self) -> None:
        # Household checks, ledger writes and membership changes take this before locking accounts.
        self._scalar("SELECT pg_advisory_xact_lock(hashtextextended('brsma:household-tax:' || CAST(:tenant AS text), 0))")

    @staticmethod
    def require_taxable_household(household: UUID | None) -> UUID:
        if household is None:
            raise Problem(422, "PAPER_TAX_HOUSEHOLD_REQUIRED", "Link the taxable account to a household, then generate a fresh proposal.")
        return household

    @staticmethod
    def annual_cap() -> Fraction:
        try:
            return Fraction(_USD.validate_python(os.getenv(_CAP_SETTING)))
        except ValidationError as exc:
            raise Problem(503, "TAX_COMPLIANCE_NOT_CONFIGURED", f"Set {_CAP_SETTING} to a nonnegative USD amount.") from exc

    def remaining_budget(self, household: UUID, day: date, cap: Fraction) -> Fraction:
        used = self._scalar("""
            SELECT COALESCE(sum(d.realized_gain_loss), 0)
            FROM core.account a
            JOIN core.ledger_transaction t ON (t.tenant_id, t.account_id) = (a.tenant_id, a.id)
            JOIN core.lot_disposal d
              ON (d.tenant_id, d.account_id, d.sell_transaction_id) = (t.tenant_id, t.account_id, t.id)
            WHERE a.tenant_id = :tenant AND a.household_id = :household AND a.tax_status = 'TAXABLE'
              AND t.type = 'SELL' AND t.trade_date >= :year_start AND t.trade_date <= :day
              AND d.realized_gain_loss > 0
        """ + _UNREVERSED, household=household, year_start=day.replace(month=1, day=1), day=day)
        assert isinstance(used, Decimal)
        return max(Fraction(), cap - Fraction(used))

    def check_buy(self, household: UUID, security: UUID, day: date) -> None:
        if self._scalar("SELECT EXISTS (SELECT 1 " + _HOUSEHOLD_TRADE + """
            AND t.type = 'SELL' AND a.tax_status = 'TAXABLE' AND t.security_id = :security
            AND t.trade_date BETWEEN :start AND :end AND (:configured OR t.source = :paper)
        """ + _LOT_LOSS + _UNREVERSED + ")", household=household, security=security,
                        start=day - _WINDOW, end=day + _WINDOW, configured=_configured(), paper=PAPER_SOURCE):
            raise Problem(409, "PAPER_WASH_SALE_BUY_BLOCKED", "A household taxable loss sale blocks purchases of this security within 30 calendar days of the sale.")

    def check_loss_sale(self, household: UUID, security: UUID, day: date) -> None:
        if self._scalar("SELECT EXISTS (SELECT 1 " + _HOUSEHOLD_TRADE + """
            AND t.type = 'BUY' AND t.security_id = :security AND t.trade_date BETWEEN :start AND :end
        """ + _UNREVERSED + ")", household=household, security=security, start=day - _WINDOW, end=day + _WINDOW):
            raise Problem(409, "PAPER_WASH_SALE_LOSS_BLOCKED", "A household purchase of this security within 30 calendar days blocks the taxable loss sale.")

    def check_trade(
        self, household: UUID | None, security: UUID, day: date, *,
        buy: bool, taxable: bool, paper: bool, lot_results: list[Decimal],
    ) -> None:
        if paper and taxable:
            household = self.require_taxable_household(household)
            cap = self.annual_cap()
            gains = sum((Fraction(value) for value in lot_results if value > 0), Fraction())
            if gains and gains > self.remaining_budget(household, day, cap):
                raise Problem(409, "PAPER_TAX_BUDGET_EXCEEDED", "This fill would exceed the household's annual paper gains cap.")
        if household is not None:
            if buy:
                self.check_buy(household, security, day)
            elif taxable and (paper or _configured()) and any(value < 0 for value in lot_results):
                self.check_loss_sale(household, security, day)

    def check_membership_change(
        self, account: UUID, previous: UUID | None, next_household: UUID | None, day: date, *, taxable: bool,
    ) -> None:
        if previous is not None and _configured() and self._scalar("""
            SELECT EXISTS (
                SELECT 1 FROM core.ledger_transaction t
                WHERE t.tenant_id = :tenant AND t.account_id = :account
                  AND ((t.type = 'BUY' AND t.trade_date >= :wash_start)
                       OR (:taxable AND t.type = 'SELL' AND t.trade_date >= :year_start))
        """ + _UNREVERSED + ")", account=account, wash_start=day - _WINDOW, taxable=taxable,
                            year_start=day.replace(month=1, day=1)):
            raise Problem(409, "PAPER_TAX_HOUSEHOLD_LOCKED", "Recent purchases or current-year sales prevent moving this account to a different household.")
        for household in (previous, next_household):
            if household is not None and self._scalar("SELECT EXISTS (SELECT 1 " + _HOUSEHOLD_TRADE + """
                AND t.type = 'SELL' AND a.tax_status = 'TAXABLE' AND t.trade_date >= :start
                AND (:configured OR t.source = :paper)
            """ + _LOT_LOSS + _UNREVERSED + ")", household=household, start=day - _WINDOW,
                            configured=_configured(), paper=PAPER_SOURCE):
                raise Problem(409, "PAPER_TAX_HOUSEHOLD_LOCKED", "Household membership cannot change during an active loss-sale window.")
