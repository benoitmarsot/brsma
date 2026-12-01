# Author: benoitmarsot

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from api_errors import Problem
from ledger.alpaca import EquityPrice, latest_equity_prices
from portfolio.valuation_dto import Price, Security, Snapshot


def _priced_symbol(security: Security) -> str | None:
    if security.asset_class == "us_equity" and re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]{0,31}", security.symbol):
        return security.symbol.upper()
    return None


@dataclass(frozen=True)
class PriceBook:
    id: UUID
    retrieved_at: datetime
    max_age: int
    quotes: dict[str, EquityPrice]
    unavailable: dict[str, Problem]

    def snapshot(self, securities: dict[UUID, Security]) -> Snapshot:
        prices = []
        for security in sorted(securities.values(), key=lambda item: item.id):
            symbol = _priced_symbol(security)
            if symbol is None:
                raise Problem(503, "PRICING_UNAVAILABLE", f"No USD IEX pricing is available for {security.symbol}.")
            if symbol in self.unavailable:
                raise self.unavailable[symbol]
            quote = self.quotes.get(symbol)
            if quote is None:
                raise Problem(503, "PRICE_MISSING", f"A valid USD price is missing for {symbol}.")
            if not timedelta(0) <= self.retrieved_at - quote.as_of <= timedelta(seconds=self.max_age):
                raise Problem(503, "PRICE_STALE", f"The quote timestamp for {symbol} is outside the freshness window.")
            prices.append(Price(security_id=security.id, price=quote.price, as_of=quote.as_of))
        return Snapshot(
            snapshot_id=self.id, retrieved_at=self.retrieved_at, max_age_seconds=self.max_age, prices=prices,
        )


def collect_prices(securities: dict[UUID, Security]) -> PriceBook:
    try:
        max_age = int(os.getenv("SMA_PRICE_MAX_AGE_SECONDS", "86400"))
        if not 1 <= max_age <= 2_147_483_647:
            raise ValueError("Price max age out of range.")
    except ValueError as exc:
        raise Problem(503, "INVALID_PRICING_CONFIGURATION", "Configure a positive SMA_PRICE_MAX_AGE_SECONDS.") from exc

    symbols = sorted({symbol for security in securities.values() if (symbol := _priced_symbol(security)) is not None})
    quotes: dict[str, EquityPrice] = {}
    unavailable: dict[str, Problem] = {}
    for offset in range(0, len(symbols), 100):
        batch = symbols[offset:offset + 100]
        try:
            quotes.update(latest_equity_prices(batch))
        except Problem as exc:
            unavailable.update({symbol: Problem(503, exc.code, str(exc)) for symbol in batch})
    return PriceBook(uuid4(), datetime.now(timezone.utc), max_age, quotes, unavailable)
