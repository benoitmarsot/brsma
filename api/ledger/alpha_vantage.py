# Author: benoitmarsot

import json
import os
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from api_errors import Problem


def lookup_sector(symbol: str) -> str | None:
    key = os.environ.get("ALPHA_VANTAGE_API_KEY")
    if not key:
        return None

    query = urlencode({"function": "OVERVIEW", "symbol": symbol, "apikey": key})
    try:
        # Avoid HTTPX's request logging: Alpha Vantage requires the key in the URL.
        with urlopen(f"https://www.alphavantage.co/query?{query}", timeout=5.0) as response:
            data = json.load(response)
    except (OSError, HTTPException) as exc:
        if isinstance(exc, HTTPError) and exc.code in (403, 429):
            raise Problem(503, "ALPHA_VANTAGE_ACCESS_LIMITED", "Alpha Vantage blocked or throttled the lookup.") from None
        raise Problem(502, "ALPHA_VANTAGE_UNAVAILABLE", "Could not reach Alpha Vantage.") from None
    except ValueError:
        raise Problem(502, "INVALID_ALPHA_VANTAGE_RESPONSE", "Alpha Vantage returned invalid data.") from None

    if isinstance(data, dict):
        if not data:
            return None
        if "Note" in data or "Information" in data:
            raise Problem(503, "ALPHA_VANTAGE_ACCESS_LIMITED", "Alpha Vantage restricted access to the company overview.")
        if "Error Message" in data:
            raise Problem(502, "ALPHA_VANTAGE_LOOKUP_REJECTED", "Alpha Vantage did not return a company overview.")
        if data.get("Symbol") == symbol:
            sector = data.get("Sector")
            if sector is None:
                return None
            if isinstance(sector, str):
                sector = sector.strip().upper()
                if sector in {"", "-", "N/A", "NONE", "NULL"}:
                    return None
                if len(sector) <= 64 and "\x00" not in sector:
                    return sector
    raise Problem(502, "INVALID_ALPHA_VANTAGE_RESPONSE", "Alpha Vantage returned invalid sector data.")
