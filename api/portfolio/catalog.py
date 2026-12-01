# Author: benoitmarsot

import logging
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from api_errors import Problem
from ledger.alpaca import EquityImport, EquityMatch, Symbol, lookup_equity
from ledger.alpha_vantage import lookup_sector
from ledger.dto import PageQuery, SecurityLabel, SecurityLookup, SymbolMatches, Units
from portfolio.common import PortfolioStore
from portfolio.config_dto import Input, Name, Page, Status


CATALOG_PATH = "/api/v1/securities"
IMPORT_PATH = f"{CATALOG_PATH}/import"
_LOG = logging.getLogger(__name__)
_COLUMNS = "id, symbol, name, status, asset_class, sector, esg_tags, quantity_increment, version, created_at, updated_at"

def _upper_code(value: str) -> str:
    value = value.upper()
    if len(value) > 64:
        raise ValueError("The uppercase code must be at most 64 characters.")
    return value


Code = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00\r\n]+$"),
    AfterValidator(_upper_code),
]


class CatalogQuery(PageQuery):
    symbol: Symbol | None = None


class CatalogSecurity(BaseModel):
    id: UUID
    symbol: str
    name: str
    status: Status
    asset_class: str | None
    sector: str | None
    esg_tags: list[str]
    quantity_increment: Units
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


class CatalogPatch(Input):
    name: Name | None = None
    sector: Code | None = None
    esg_tags: Annotated[list[Code], Field(max_length=100)] | None = None
    status: Literal["ACTIVE", "ARCHIVED"] | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "CatalogPatch":
        if not self.model_fields_set or any(
            name in self.model_fields_set and getattr(self, name) is None for name in ("name", "esg_tags", "status")
        ):
            raise ValueError("Provide changes; only sector can be null.")
        if self.esg_tags is not None and len(set(self.esg_tags)) != len(self.esg_tags):
            raise ValueError("ESG tags must be unique.")
        return self


class SecurityCatalog(PortfolioStore):
    def securities(self, limit: int, cursor: str | None, *, symbol: str | None = None) -> Page[CatalogSecurity]:
        items, next_cursor = self.page(
            f"{CATALOG_PATH}?symbol={symbol or ''}", f"""
                SELECT {_COLUMNS} FROM core.security WHERE tenant_id = :tenant
                AND (CAST(:symbol AS text) IS NULL OR upper(symbol) = :symbol)
            """, CatalogSecurity, limit, cursor, symbol=symbol,
        )
        return Page(items=items, next_cursor=next_cursor)

    def security(self, security_id: UUID, *, lock: bool = False) -> CatalogSecurity:
        row = self.execute(f"""
            SELECT {_COLUMNS} FROM core.security WHERE tenant_id = :tenant AND id = :id
        """ + (" FOR UPDATE" if lock else ""), id=security_id).mappings().one_or_none()
        if row is None:
            raise Problem(404, "SECURITY_NOT_FOUND", "Security not found.")
        return CatalogSecurity.model_validate(dict(row))

    def find_symbols(self, symbols: list[str]) -> SecurityLookup:
        requested = list(dict.fromkeys(symbols))
        matches: dict[str, list[SecurityLabel]] = {symbol: [] for symbol in requested}
        for row in self.execute("""
            SELECT requested.symbol AS requested_symbol, s.*
            FROM unnest(CAST(:symbols AS text[])) AS requested(symbol)
            CROSS JOIN LATERAL (
                SELECT id, symbol, name, status FROM core.security
                WHERE tenant_id = :tenant AND upper(symbol) = requested.symbol
                ORDER BY id LIMIT 3
            ) AS s
            ORDER BY requested.symbol, s.id
        """, symbols=requested).mappings():
            matches[row["requested_symbol"]].append(SecurityLabel.model_validate(dict(row)))
        return SecurityLookup(results=[
            SymbolMatches(symbol=symbol, items=items[:2], has_more=len(items) > 2)
            for symbol, items in matches.items()
        ])

    @staticmethod
    def lookup(symbol: str) -> EquityMatch:
        return lookup_equity(symbol)

    def import_equity(self, body: EquityImport, key: str | None = None) -> CatalogSecurity:
        if key is not None:
            return self.post(IMPORT_PATH, key, body, CatalogSecurity, lambda: self._import(body))
        with self.session.begin():
            return self._import(body)

    def _import(self, body: EquityImport) -> CatalogSecurity:
        def find_existing() -> CatalogSecurity | None:
            row = self.execute(f"""
                SELECT {_COLUMNS} FROM core.security WHERE tenant_id = :tenant AND alpaca_asset_id = :asset
            """, asset=body.asset_id).mappings().one_or_none()
            if row is None:
                return None
            existing = CatalogSecurity.model_validate(dict(row))
            if existing.symbol != body.symbol:
                raise Problem(409, "SYMBOL_CHANGED", "This Alpaca asset is already registered under another symbol.")
            if existing.status != "ACTIVE":
                raise Problem(409, "SECURITY_ARCHIVED", "The imported security is archived.")
            return existing

        if (existing := find_existing()) is not None:
            return existing
        match = self.lookup(body.symbol)
        if (match.symbol, match.asset_id) != (body.symbol, body.asset_id):
            raise Problem(409, "SYMBOL_CHANGED", "The symbol match changed. Look up the symbol again.")
        if match.status != "active":
            raise Problem(409, "INACTIVE_EQUITY", "Only active Alpaca equities can be imported.")
        increment = Decimal("0.000000000001") if match.fractionable else Decimal(1)
        try:
            sector = lookup_sector(match.symbol)
        except Problem as exc:
            _LOG.warning("Equity sector enrichment failed: symbol=%s code=%s", match.symbol, exc.code)
            sector = "UNKNOWN" if exc.code == "ALPHA_VANTAGE_ACCESS_LIMITED" else None
        row = self.execute(f"""
            INSERT INTO core.security (tenant_id, alpaca_asset_id, symbol, name, asset_class, quantity_increment, sector)
            VALUES (:tenant, :asset, :symbol, :name, 'us_equity', :increment, :sector)
            ON CONFLICT (tenant_id, alpaca_asset_id) WHERE alpaca_asset_id IS NOT NULL DO NOTHING
            RETURNING {_COLUMNS}
        """, asset=match.asset_id, symbol=match.symbol, name=match.name, increment=increment, sector=sector).mappings().one_or_none()
        if row is None:
            existing = find_existing()
            assert existing is not None
            return existing
        result = CatalogSecurity.model_validate(dict(row))
        self.audit("SECURITY", result.id, "IMPORT_SECURITY", after=result)
        return result

    def patch(self, security_id: UUID, body: CatalogPatch, expected: int) -> CatalogSecurity:
        with self.session.begin():
            before = self.security(security_id, lock=True)
            if before.version != expected:
                raise Problem(412, "VERSION_MISMATCH", "The security has changed. Fetch its current ETag.")
            fields = before.model_copy(update=body.model_dump(exclude_unset=True))
            if fields.status == "ARCHIVED" and before.status != "ARCHIVED" and self.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM core.holding WHERE tenant_id = :tenant AND security_id = :id AND quantity > 0
                )
            """, id=security_id).scalar_one():
                raise Problem(409, "SECURITY_HAS_HOLDINGS", "A security with open holdings cannot be archived.")
            row = self.execute(f"""
                UPDATE core.security
                SET name = :name, sector = :sector, esg_tags = CAST(:tags AS varchar(64)[]),
                    status = CAST(:status AS core.record_status),
                    version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND id = :id RETURNING {_COLUMNS}
            """, name=fields.name, sector=fields.sector, tags=fields.esg_tags,
                status=fields.status, id=security_id).mappings().one()
            result = CatalogSecurity.model_validate(dict(row))
            self.audit("SECURITY", security_id, "UPDATE_SECURITY", before=before, after=result)
            return result
