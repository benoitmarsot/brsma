# Author: benoitmarsot

import json
import os
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from api_errors import Problem
from ledger.dto import Units


Symbol = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z][A-Za-z0-9.-]{0,31}$")
]
_SYMBOL = TypeAdapter(Symbol)


class EquityImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: Symbol
    asset_id: UUID


class EquityMatch(BaseModel):
    asset_id: UUID = Field(validation_alias="id")
    asset_class: Literal["us_equity"] = Field(validation_alias="class")
    symbol: Symbol
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    exchange: str
    status: Literal["active", "inactive"]
    fractionable: bool


class EquityPrice(BaseModel):
    symbol: Symbol
    price: Annotated[Units, Field(gt=0, max_digits=28, decimal_places=12)]
    as_of: AwareDatetime
    feed: Literal["iex"] = "iex"


def _get(url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
    key = os.environ.get("ALPACA_API_KEY")
    secret = os.environ.get("ALPACA_API_SECRET")
    if not key or not secret:
        raise Problem(503, "ALPACA_NOT_CONFIGURED", "Alpaca paper API credentials are not configured.")
    try:
        response = httpx.get(
            url,
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
            params=params, timeout=5.0,
        )
    except httpx.TimeoutException:
        raise Problem(504, "ALPACA_TIMEOUT", "Alpaca did not respond in time.") from None
    except httpx.RequestError:
        raise Problem(502, "ALPACA_UNAVAILABLE", "Could not reach Alpaca.") from None
    if response.status_code == 429:
        raise Problem(503, "ALPACA_RATE_LIMIT", "Alpaca rate limited symbol lookup. Try again later.")
    if not response.is_success and response.status_code != 404:
        raise Problem(502, "ALPACA_LOOKUP_FAILED", "Alpaca rejected the lookup. Check the paper API configuration.")
    return response


def lookup_equity(symbol: str) -> EquityMatch:
    response = _get(f"https://paper-api.alpaca.markets/v2/assets/{symbol}")
    if response.status_code == 404:
        raise Problem(404, "SYMBOL_NOT_FOUND", "Alpaca did not find this symbol.")
    try:
        data = response.json()
        asset_class = data.get("class") if isinstance(data, dict) else None
        if isinstance(asset_class, str) and asset_class != "us_equity":
            raise Problem(422, "UNSUPPORTED_ASSET_CLASS", "Only US equities are supported.")
        return EquityMatch.model_validate(data)
    except ValueError:
        raise Problem(502, "INVALID_ALPACA_RESPONSE", "Alpaca returned invalid equity metadata.") from None


def latest_equity_price(symbol: str) -> EquityPrice:
    try:
        symbol = _SYMBOL.validate_python(symbol)
    except ValidationError:
        raise Problem(422, "UNSUPPORTED_PRICE_SYMBOL", "This ticker is not supported for price lookup.") from None
    response = _get(f"https://data.alpaca.markets/v2/stocks/{symbol}/trades/latest", params={"feed": "iex"})
    if response.status_code == 404:
        raise Problem(404, "PRICE_NOT_FOUND", "Alpaca did not find a trade price for this symbol.")
    try:
        data = json.loads(response.content, parse_float=Decimal)
        trade = data.get("trade") if isinstance(data, dict) else None
        if not isinstance(trade, dict) or data["symbol"] != symbol:
            raise ValueError("Invalid trade or symbol.")
        return EquityPrice(symbol=symbol, price=trade["p"], as_of=trade["t"])
    except (ValueError, KeyError):
        raise Problem(502, "INVALID_ALPACA_PRICE", "Alpaca returned an invalid trade price.") from None


def latest_equity_prices(symbols: list[str]) -> dict[str, EquityPrice]:
    """Fetch one batch of USD IEX trades; omitted or invalid quotes are not usable."""
    response = _get(
        "https://data.alpaca.markets/v2/stocks/trades/latest",
        params={"feed": "iex", "symbols": ",".join(symbols)},
    )
    try:
        body = json.loads(response.content, parse_float=Decimal)
        trades = body["trades"]
        if not isinstance(trades, dict):
            raise ValueError("Invalid trades.")
    except (ValueError, KeyError, TypeError) as exc:
        raise Problem(503, "PRICING_UNAVAILABLE", "Alpaca returned an invalid batch of prices.") from exc
    quotes: dict[str, EquityPrice] = {}
    for symbol in symbols:
        trade = trades.get(symbol)
        if not isinstance(trade, dict) or trade.get("currency", "USD") != "USD":
            continue
        try:
            quotes[symbol] = EquityPrice.model_validate({"symbol": symbol, "price": trade["p"], "as_of": trade["t"]})
        except (ValueError, KeyError):
            continue
    return quotes
