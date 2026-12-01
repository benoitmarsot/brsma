# Author: benoitmarsot

import inspect
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Annotated, Literal, get_type_hints
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic import create_model as create_pydantic_model
from sqlalchemy.orm import Session

from accounts.dto import AccountCreate, AccountPatch, NamedResourceCreate, NamedResourcePatch
from accounts.service import AccountService
from api_errors import Problem
from auth import Principal, require_scope
from ledger.alpaca import EquityImport, Symbol
from ledger.dto import HoldingsQuery, PageQuery, Posting, ReversalRequest, TaxLotsQuery, TransactionFilters
from ledger.service import LedgerService
from portfolio.catalog import CatalogPatch, SecurityCatalog
from portfolio.config_dto import AssignmentCreate, Draft, ModelCreate, ModelPatch, Publish, RestrictionCreate, RestrictionPatch
from portfolio.config_service import PortfolioConfig
from portfolio.orders_dto import BatchRequest, FillTerms, OrderAction, SimulatedFill
from portfolio.orders_service import PaperOrders
from portfolio.valuation_dto import PreviewRequest
from portfolio.valuation_service import ValuationService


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

    @property
    def portfolio(self) -> PortfolioConfig:
        return PortfolioConfig(self.session, self.principal, self.request_id, audit_context=self.audit_context)

    @property
    def valuation(self) -> ValuationService:
        return ValuationService(self.session, self.principal, self.request_id)

    @property
    def catalog(self) -> SecurityCatalog:
        return SecurityCatalog(self.session, self.principal, self.request_id, audit_context=self.audit_context)

    @property
    def paper_orders(self) -> PaperOrders:
        return PaperOrders(self.session, self.principal, self.request_id, audit_context=self.audit_context)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    scope: str
    additional_scopes: tuple[str, ...]
    mutation: bool
    idempotency: bool
    signature: inspect.Signature
    arguments: type[BaseModel]
    handler: Callable[..., BaseModel]

    def allows(self, principal: Principal) -> bool:
        return self.scope in principal.scopes and all(scope in principal.scopes for scope in self.additional_scopes)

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
        for scope in self.additional_scopes:
            require_scope(principal, scope)
        if self.idempotency and not key:
            raise Problem(422, "IDEMPOTENCY_KEY_REQUIRED", "A stable idempotency key is required.")
        values = self.validate(arguments)
        with (SessionLocal() if session is None else nullcontext(session)) as operation_session:
            result = self.handler(Operation(operation_session, principal, request_id, key, audit_context), **dict(values))
        redacted = _redact(result.model_dump(mode="json"))
        assert isinstance(redacted, dict)
        return redacted


TOOLS: dict[str, ToolSpec] = {}


def tool(scope: str, description: str, *, idempotency: bool = False, additional_scopes: tuple[str, ...] = ()):
    def register(handler: Callable[..., BaseModel]) -> Callable[..., BaseModel]:
        name = f"sma_{handler.__name__}"
        signature = inspect.signature(handler)
        hints = get_type_hints(handler, include_extras=True)
        parameters = [parameter.replace(annotation=hints[parameter.name])
                      for parameter in list(signature.parameters.values())[1:]]
        arguments = create_pydantic_model(
            name, __config__=ConfigDict(extra="forbid"),
            **{parameter.name: (parameter.annotation, ... if parameter.default is inspect.Parameter.empty
                                else parameter.default) for parameter in parameters},
        )
        TOOLS[name] = ToolSpec(
            name, description, scope, additional_scopes,
            scope in {"accounts:write", "ledger:write", "ledger:reverse"} or scope.startswith("orders:") and scope != "orders:read",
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


@tool("ledger:read", "Find registered securities by up to 20 exact tickers in one call. Empty results mean no match.")
def find_securities_by_symbols(
    op: Operation, account_id: UUID, symbols: Annotated[list[Symbol], Field(min_length=1, max_length=20)],
) -> BaseModel:
    return op.ledger(account_id).find_security_symbols(symbols)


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


@tool("accounts:read", "List tenant model families with an opaque cursor.")
def list_models(op: Operation, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.portfolio.models(limit, cursor)


@tool("accounts:read", "Get a model family and its current version for metadata changes.")
def get_model(op: Operation, model_id: UUID) -> BaseModel:
    return op.portfolio.model(model_id)


@tool("accounts:write", "Create a model family, without publishing or assigning targets.", idempotency=True)
def create_model(op: Operation, payload: ModelCreate) -> BaseModel:
    return op.portfolio.create_model(payload, op.key)


@tool("accounts:write", "Update model family metadata using its current version.")
def update_model(op: Operation, model_id: UUID, payload: ModelPatch, expected_version: Version) -> BaseModel:
    return op.portfolio.patch_model(model_id, payload, expected_version)


@tool("accounts:read", "List draft and published versions belonging to a model.")
def list_model_versions(op: Operation, model_id: UUID, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.portfolio.versions(model_id, limit, cursor)


@tool("accounts:read", "Get model allocations and the version needed to update a draft.")
def get_model_version(op: Operation, model_id: UUID, version_id: UUID) -> BaseModel:
    return op.portfolio.detail(model_id, version_id)


@tool("accounts:write", "Create a draft model version with explicit allocation inputs.", idempotency=True)
def create_model_version(op: Operation, model_id: UUID, payload: Draft) -> BaseModel:
    return op.portfolio.create_version(model_id, payload, op.key)


@tool("accounts:write", "Replace all allocations on an unpublished draft using its current version.")
def update_model_version(
    op: Operation, model_id: UUID, version_id: UUID, payload: Draft, expected_version: Version,
) -> BaseModel:
    return op.portfolio.patch_version(model_id, version_id, payload, expected_version)


@tool("accounts:write", "Publish a draft as an immutable version. Does not assign it or trade.", idempotency=True)
def publish_model_version(op: Operation, model_id: UUID, version_id: UUID) -> BaseModel:
    return op.portfolio.publish(model_id, version_id, Publish(), op.key)


@tool("accounts:read", "List current and superseded model assignments for a sleeve.")
def list_model_assignments(
    op: Operation, account_id: UUID, sleeve_id: UUID, limit: Limit = 20, cursor: Cursor = None,
) -> BaseModel:
    return op.portfolio.assignments(account_id, sleeve_id, limit, cursor)


@tool("accounts:write", "Pin a published version and minimum cash to a sleeve without trading.", idempotency=True)
def assign_model(op: Operation, account_id: UUID, sleeve_id: UUID, payload: AssignmentCreate) -> BaseModel:
    return op.portfolio.assign(account_id, sleeve_id, payload, op.key)


@tool("accounts:read", "List an account's active and inactive buy restrictions.")
def list_restrictions(op: Operation, account_id: UUID, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.portfolio.restrictions(account_id, limit, cursor)


@tool("accounts:read", "Get a restriction and its current version before proposing an edit.")
def get_restriction(op: Operation, account_id: UUID, restriction_id: UUID) -> BaseModel:
    return op.portfolio.restriction(account_id, restriction_id)


@tool("accounts:write", "Create a buy restriction by security UUID, sector, or ESG tag.", idempotency=True)
def create_restriction(op: Operation, account_id: UUID, payload: RestrictionCreate) -> BaseModel:
    return op.portfolio.create_restriction(account_id, payload, op.key)


@tool("accounts:write", "Edit or deactivate an account buy restriction using its current version.")
def update_restriction(
    op: Operation, account_id: UUID, restriction_id: UUID, payload: RestrictionPatch, expected_version: Version,
) -> BaseModel:
    return op.portfolio.patch_restriction(account_id, restriction_id, payload, expected_version)


@tool("accounts:read", "Get priced account NAV and sleeve drift against pinned models.", additional_scopes=("ledger:read",))
def get_drift(op: Operation, account_id: UUID) -> BaseModel:
    return op.valuation.drift(account_id)


@tool(
    "accounts:write", "Save a non-executing rebalance simulation. Never posts cash or routes orders.",
    idempotency=True, additional_scopes=("ledger:read",),
)
def preview_rebalance(op: Operation, payload: PreviewRequest) -> BaseModel:
    return op.valuation.preview(payload, op.key)


@tool(
    "accounts:read", "Get a saved rebalance simulation owned by the caller.", additional_scopes=("ledger:read",),
)
def get_rebalance_proposal(op: Operation, proposal_id: UUID) -> BaseModel:
    return op.valuation.get_proposal(proposal_id)


@tool("ledger:read", "List securities in the tenant catalog, optionally by exact ticker. No account is needed.")
def list_catalog_securities(op: Operation, limit: Limit = 20, cursor: Cursor = None, symbol: Symbol | None = None) -> BaseModel:
    return op.catalog.securities(limit, cursor, symbol=symbol)


@tool("ledger:read", "Find registered securities by up to 20 exact tickers in the tenant catalog. No account is needed.")
def find_catalog_symbols(
    op: Operation, symbols: Annotated[list[Symbol], Field(min_length=1, max_length=20)],
) -> BaseModel:
    return op.catalog.find_symbols(symbols)


@tool("ledger:read", "Get a tenant catalog security and its current version by ledger security UUID.")
def get_catalog_security(op: Operation, security_id: UUID) -> BaseModel:
    return op.catalog.security(security_id)


@tool("ledger:read", "Look up an exact ticker on Alpaca for possible import. No account is needed.")
def lookup_catalog_equity(op: Operation, symbol: Symbol) -> BaseModel:
    return op.catalog.lookup(symbol)


@tool("ledger:write", "Import a verified active Alpaca equity into the tenant catalog without trading.", idempotency=True)
def import_catalog_equity(op: Operation, payload: EquityImport) -> BaseModel:
    return op.catalog.import_equity(payload, op.key)


@tool("ledger:write", "Edit security name, sector, ESG tags, or archival status using its current version.")
def update_catalog_security(op: Operation, security_id: UUID, payload: CatalogPatch, expected_version: Version) -> BaseModel:
    return op.catalog.patch(security_id, payload, expected_version)


@tool("orders:read", "List local paper order batches. No broker receives these orders.")
def list_paper_batches(op: Operation, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.paper_orders.batches(limit, cursor)


@tool("orders:read", "Read a local paper batch and its order blocks, outstanding quantities and approval state.")
def get_paper_batch(op: Operation, batch_id: UUID) -> BaseModel:
    return op.paper_orders.detail(batch_id)


@tool("orders:read", "List immutable simulated fills and child allocations for a paper batch.")
def list_paper_fills(op: Operation, batch_id: UUID, limit: Limit = 20, cursor: Cursor = None) -> BaseModel:
    return op.paper_orders.fills(batch_id, limit, cursor)


@tool("orders:read", "Check whether a local paper batch's fills match their ledger postings.")
def reconcile_paper_batch(op: Operation, batch_id: UUID) -> BaseModel:
    return op.paper_orders.reconciliation(batch_id)


@tool("orders:prepare", "Request an independent approval of exact immutable proposal IDs for local paper trading.", idempotency=True)
def request_paper_approval(op: Operation, payload: BatchRequest) -> BaseModel:
    return op.paper_orders.request(payload, op.key)


@tool("orders:approve", "Approve or reject another user's paper batch. Approval checks the household gains cap and wash-sale rules for eligible trades.", idempotency=True)
def decide_paper_approval(op: Operation, batch_id: UUID, decision: Literal["APPROVE", "REJECT"]) -> BaseModel:
    return op.paper_orders.action(batch_id, OrderAction(action=decision), op.key)


@tool("orders:submit", "Queue the caller's independently approved proposal IDs for local paper execution.", idempotency=True)
def submit_paper_batch(op: Operation, payload: BatchRequest) -> BaseModel:
    return op.paper_orders.submit(payload, op.key)


@tool("orders:submit", "Acknowledge a queued batch in the local simulator. Does not post any fill.", idempotency=True)
def acknowledge_paper_batch(op: Operation, batch_id: UUID) -> BaseModel:
    return op.paper_orders.action(batch_id, OrderAction(action="ACKNOWLEDGE"), op.key)


@tool("orders:submit", "Cancel the outstanding remainder of a local paper batch. Already posted fills stay posted.", idempotency=True)
def cancel_paper_batch(op: Operation, batch_id: UUID) -> BaseModel:
    return op.paper_orders.action(batch_id, OrderAction(action="CANCEL"), op.key)


@tool("orders:simulate", "Record an explicitly specified local simulated fill and post its paper ledger allocations.", idempotency=True)
def record_paper_fill(op: Operation, batch_id: UUID, payload: FillTerms) -> BaseModel:
    event_id = uuid5(batch_id, f"{op.principal.subject}:{op.key}")
    return op.paper_orders.fill(batch_id, SimulatedFill.model_validate({
        **payload.model_dump(mode="json"), "id": event_id,
    }), op.key)
