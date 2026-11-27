import inspect
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Annotated, Literal, get_type_hints
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model
from sqlalchemy.orm import Session

from accounts.dto import AccountCreate, AccountPatch, NamedResourceCreate, NamedResourcePatch
from accounts.service import AccountService
from api_errors import Problem
from auth import Principal, require_scope
from ledger.alpaca import EquityImport, Symbol
from ledger.dto import HoldingsQuery, PageQuery, Posting, ReversalRequest, TaxLotsQuery, TransactionFilters
from ledger.service import LedgerService


Limit = Annotated[int, Field(ge=1, le=50)]
Cursor = Annotated[str, Field(min_length=1, max_length=1000)] | None
Version = Annotated[int, Field(strict=True, ge=1, le=9999999999)]
_PRIVATE = frozenset({"actor_id", "external_event_id", "external_reference", "reason", "changes", "request_id"})


def _redact(value: object) -> object:
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items() if key not in _PRIVATE}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


@dataclass(frozen=True)
class Operation:
    session: Session
    principal: Principal
    request_id: str
    key: str
    audit_context: dict[str, object] | None

    @property
    def accounts(self) -> AccountService:
        return AccountService(self.session, self.principal, self.request_id, audit_context=self.audit_context)

    def ledger(self, account_id: UUID) -> LedgerService:
        return LedgerService(self.session, self.principal, self.request_id, account_id, audit_context=self.audit_context)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    scope: str
    mutation: bool
    idempotency: bool
    signature: inspect.Signature
    arguments: type[BaseModel]
    handler: Callable[..., BaseModel]

    def validate(self, arguments: Mapping[str, object]) -> BaseModel:
        try:
            return self.arguments.model_validate(arguments)
        except ValidationError:
            raise Problem(422, "INVALID_TOOL_ARGUMENTS", "Invalid arguments for this portfolio operation.") from None

    def execute(
        self, principal: Principal, request_id: str, arguments: Mapping[str, object], key: str = "", *,
        audit_context: dict[str, object] | None = None, session: Session | None = None,
    ) -> dict[str, object]:
        from database import SessionLocal

        require_scope(principal, self.scope)
        if self.idempotency and not key:
            raise Problem(422, "IDEMPOTENCY_KEY_REQUIRED", "A stable idempotency key is required.")
        values = self.validate(arguments)
        with (SessionLocal() if session is None else nullcontext(session)) as operation_session:
            result = self.handler(Operation(operation_session, principal, request_id, key, audit_context), **dict(values))
        redacted = _redact(result.model_dump(mode="json"))
        assert isinstance(redacted, dict)
        return redacted


TOOLS: dict[str, ToolSpec] = {}


def tool(scope: str, description: str, *, idempotency: bool = False):
    def register(handler: Callable[..., BaseModel]) -> Callable[..., BaseModel]:
        name = f"sma_{handler.__name__}"
        signature = inspect.signature(handler)
        hints = get_type_hints(handler, include_extras=True)
        parameters = [parameter.replace(annotation=hints[parameter.name])
                      for parameter in list(signature.parameters.values())[1:]]
        arguments = create_model(
            name, __config__=ConfigDict(extra="forbid"),
            **{parameter.name: (parameter.annotation, ... if parameter.default is inspect.Parameter.empty
                                else parameter.default) for parameter in parameters},
        )
        TOOLS[name] = ToolSpec(
            name, description, scope, scope in {"accounts:write", "ledger:write", "ledger:reverse"},
            idempotency, inspect.Signature(parameters), arguments, handler,
        )
        return handler
    return register


@tool("accounts:read", "List accounts with an opaque cursor.")
def list_accounts(op: Operation, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.accounts.list(limit, cursor)


@tool("accounts:read", "Get an account and its current version by ID.")
def get_account(op: Operation, account_id: UUID) -> BaseModel:
    return op.accounts.get(account_id)


@tool("accounts:read", "List households with an opaque cursor.")
def list_households(op: Operation, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.accounts.list_households(limit, cursor)


@tool("accounts:read", "Get a household and its current version by ID.")
def get_household(op: Operation, household_id: UUID) -> BaseModel:
    return op.accounts.get_household(household_id)


@tool("accounts:read", "List sleeves in an account with an opaque cursor.")
def list_sleeves(op: Operation, account_id: UUID, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.accounts.list_sleeves(account_id, limit, cursor)


@tool("accounts:read", "Get a sleeve and its current version by ID.")
def get_sleeve(op: Operation, account_id: UUID, sleeve_id: UUID) -> BaseModel:
    return op.accounts.get_sleeve(account_id, sleeve_id)


@tool("accounts:write", "Create a USD account with a default sleeve.", idempotency=True)
def create_account(op: Operation, payload: AccountCreate) -> BaseModel:
    return op.accounts.create(payload, op.key)


@tool("accounts:write", "Patch or archive an account using its current version.")
def update_account(op: Operation, account_id: UUID, payload: AccountPatch, expected_version: Version) -> BaseModel:
    return op.accounts.update(account_id, payload, expected_version)


@tool("accounts:write", "Create a named household.", idempotency=True)
def create_household(op: Operation, payload: NamedResourceCreate) -> BaseModel:
    return op.accounts.create_household(payload, op.key)


@tool("accounts:write", "Patch or archive a household using its current version.")
def update_household(op: Operation, household_id: UUID, payload: NamedResourcePatch, expected_version: Version) -> BaseModel:
    return op.accounts.update_household(household_id, payload, expected_version)


@tool("accounts:write", "Create a named sleeve on an active account.", idempotency=True)
def create_sleeve(op: Operation, account_id: UUID, payload: NamedResourceCreate) -> BaseModel:
    return op.accounts.create_sleeve(account_id, payload, op.key)


@tool("accounts:write", "Patch or archive a sleeve using its current version.")
def update_sleeve(
    op: Operation, account_id: UUID, sleeve_id: UUID, payload: NamedResourcePatch, expected_version: Version,
) -> BaseModel:
    return op.accounts.update_sleeve(account_id, sleeve_id, payload, expected_version)


@tool("ledger:read", "Get trade-date cash and positions with ticker, security name, and sleeve name, not settled cash or market values.")
def get_holdings(
    op: Operation, account_id: UUID, sleeve_id: UUID | None = None, limit: Limit = 20, cursor: Cursor = None,
) -> BaseModel:
    return op.ledger(account_id).list_holdings(HoldingsQuery(sleeve_id=sleeve_id, limit=limit, cursor=cursor))


@tool("ledger:read", "List transaction activity. Specify an explicit date range for activity summaries.")
def list_transactions(
    op: Operation, account_id: UUID, filters: TransactionFilters | None = None, limit: Limit = 20,
    cursor: Cursor = None,
) -> BaseModel:
    return op.ledger(account_id).list(filters or TransactionFilters(), limit, cursor)


@tool("ledger:read", "Look up the latest reported Alpaca IEX trade price and timestamp for an exact US ticker.")
def lookup_symbol_price(op: Operation, account_id: UUID, symbol: Symbol) -> BaseModel:
    return op.ledger(account_id).lookup_symbol_price(symbol)


@tool("ledger:read", "Find registered securities by exact ticker. Returns ledger security IDs and statuses.")
def find_securities(
    op: Operation, account_id: UUID, symbol: Symbol, limit: Limit = 20, cursor: UUID | None = None,
) -> BaseModel:
    return op.ledger(account_id).list_security_labels(limit, cursor, None, symbol=symbol)


@tool("ledger:read", "Find an exact US ticker on Alpaca. Its asset ID is used for import, not ledger posting.")
def lookup_equity_symbol(op: Operation, account_id: UUID, symbol: Symbol) -> BaseModel:
    return op.ledger(account_id).lookup_equity_symbol(symbol)


@tool("ledger:read", "Get the latest Alpaca IEX trade price and timestamp for a registered security ID.")
def lookup_security_price(op: Operation, account_id: UUID, security_id: UUID) -> BaseModel:
    return op.ledger(account_id).lookup_security_price(security_id)


@tool("ledger:write", "Register an active Alpaca equity by verified ticker and Alpaca asset ID. Does not post a buy.")
def import_equity(op: Operation, account_id: UUID, payload: EquityImport) -> BaseModel:
    return op.ledger(account_id).import_equity(payload)


@tool("ledger:read", "Check a user-specified mock sale against sleeve holdings. Does not price, post or route it.")
def suggest_sale(
    op: Operation, account_id: UUID, sleeve_id: UUID, symbol: Symbol,
    quantity: Annotated[str, Field(max_length=29)],
) -> BaseModel:
    return op.ledger(account_id).suggest_sale(sleeve_id, symbol, quantity)


@tool("ledger:read", "Get a ledger transaction and its effects by ID.")
def get_transaction(op: Operation, account_id: UUID, transaction_id: UUID) -> BaseModel:
    return op.ledger(account_id).get(transaction_id)


@tool("ledger:read", "List book tax lots, optionally filtered by sleeve, security or state.")
def list_tax_lots(
    op: Operation, account_id: UUID, sleeve_id: UUID | None = None, security_id: UUID | None = None,
    state: Literal["OPEN", "CLOSED"] | None = None,
    limit: Limit = 20, cursor: Cursor = None,
) -> BaseModel:
    query = TaxLotsQuery(sleeve_id=sleeve_id, security_id=security_id, state=state, limit=limit, cursor=cursor)
    return op.ledger(account_id).list_tax_lots(query)


@tool("ledger:read", "Get a tax lot and a page of its disposals.")
def get_tax_lot(op: Operation, account_id: UUID, lot_id: UUID, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.ledger(account_id).get_tax_lot(lot_id, PageQuery(limit=limit, cursor=cursor))


@tool("audit:read", "List audit event metadata, without actor, reason or raw changes.")
def list_audit_events(op: Operation, account_id: UUID, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.ledger(account_id).list_audit_events(PageQuery(limit=limit, cursor=cursor))


@tool("ledger:write", "Post a ledger event. A buy or sell here is not an order.", idempotency=True)
def post_transaction(op: Operation, account_id: UUID, payload: Posting) -> BaseModel:
    return op.ledger(account_id).post(payload, op.key)


@tool("ledger:reverse", "Reverse the latest eligible transaction; do not delete the original.", idempotency=True)
def reverse_transaction(op: Operation, account_id: UUID, transaction_id: UUID, payload: ReversalRequest) -> BaseModel:
    return op.ledger(account_id).reverse(transaction_id, payload, op.key)
