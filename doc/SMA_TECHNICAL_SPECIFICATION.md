# SMA Portfolio Management REST API Technical Specification

## 1. Purpose and delivery scope

Build an account-level portfolio and tax-lot ledger that can reliably answer:

- What securities and cash does an account own?
- Which sleeve owns each position and tax lot?
- What is the remaining adjusted cost basis of each lot?
- What immutable transactions explain those balances?
- Which version of a target model applies to each sleeve?

The ledger is the foundation for drift monitoring, rebalancing, tax optimization,
execution, and reporting. This document specifies the API and implementation
contract; it does not implement a trading platform.

### Assumptions

- Initial release supports US securities, USD accounting, long-only positions,
  fractional shares, and nonnegative cash. No margin, shorts, derivatives, or FX.
- Accounts have tax status `TAXABLE` or `IRA`. Tax status does not by itself
  determine whether an account is eligible to hold a security.
- A household can own multiple accounts, but Phase 1 performs no household-level
  optimization.
- Every position, lot, and cash balance belongs to a sleeve. Account creation
  creates a default sleeve; a simple account needs no additional sleeves.
- Authentication and tenant isolation are mandatory, including for the MVP.
- Phase 1 is a trade-date book of record, not a source of settled or withdrawable
  cash. It must not be used for live routing until settlement controls exist.
- Transactions record financial events; posting a `BUY` does not place an order.
  Production trading posts ledger events from confirmed fills, not proposals.

### Delivery phases

| Phase | Deliverable | Exit condition |
| --- | --- | --- |
| 1 | Accounts, sleeves, versioned models, cash ledger, holdings, tax lots, transactions | Every balance reconciles to immutable ledger entries |
| 2 | Valuations, drift, restriction-aware rebalance previews | Reproducible, non-executing proposals using one price snapshot |
| 3 | Pre-trade compliance, orders, blocks, fills, settlement and reconciliation | Only approved orders route; fills post exactly once |
| Later | TLH, household optimization, corporate actions, reporting, billing | Separate specifications and domain review |

Phase 1 does not claim complete tax reporting or custodian statement parity.
Legacy position imports and corporate actions require dedicated audited workflows
before accounts needing those features can be onboarded.

## 2. Architecture

Use a modular monolith initially:

- **API ([`api/`](../api/)):** Python, FastAPI, Pydantic request/response validation, OpenAPI.
- **Web UI ([`web/`](../web/)):** React, TypeScript, and Vite.
  The shared app shell hosts the [AI discussion panel](AI_TECHNICAL_SPECIFICATION.md#4-web-assistant-panel-and-chat-contract).
- **Persistence:** PostgreSQL, SQLAlchemy, and rerunnable SQL schema scripts
  under [`db/scripts`](../db/scripts/). Organize them by database object type,
  not by feature. Use a separate table-alteration script only when an existing
  table needs a change the regular scripts cannot apply.
- **Domain modules:** accounts, securities, models, ledger, valuation, rebalancing,
  compliance, execution, and audit. Implement the first four in Phase 1.
- **Ledger service:** the sole writer of transaction-derived balances and lots.
- **Market data adapter:** reads an external pricing service/cache. Prices are
  never maintained through account CRUD.
- **Background processing:** introduced for batch calculations and integrations
  when needed; no distributed services or queue required for Phase 1.

HTTP handlers validate and authorize requests, then call domain services.
Services own database transaction boundaries. Database constraints enforce
ownership, uniqueness, references, and financial invariants.

The relational database is authoritative. Immutable ledger entries and synchronous
balance projections are committed together; no separate event store is required.
Multiple API instances must coordinate through database locks, not process memory.

### Database connection

Install the dependencies in [`api/requirements.txt`](../api/requirements.txt). The database module loads
[`db/db-config.properties`](../db/db-config.properties) on import. Existing
environment variables take precedence so CI/CD can override any setting.

| Variable | Setting |
| --- | --- |
| `DB_SMA_USERNAME` | Required PostgreSQL role |
| `DB_SMA_PASSWORD` | Required PostgreSQL password; keep it outside source control |
| `DB_SMA_NAME` | Required database name |
| `DB_HOST` | PostgreSQL host; defaults to `localhost` |
| `DB_PORT` | PostgreSQL port; defaults to `5432` |

Set `DB_SMA_PASSWORD` using a local environment variable or a CI/CD secret. The
properties file contains only a reference to that variable, not the password.
The database and application role must already exist. `DB_ADMIN_USER` and
`DB_ADMIN_PASSWORD` are for database creation and are not used by application
connections. The `database` module exposes `engine` and `SessionLocal`; connections
are opened when needed, and services own session transaction boundaries.

## 3. Shared conventions

### Identifiers, time, and exact arithmetic

- Public identifiers are UUIDs. Symbols are display attributes, not primary keys.
- Every business row contains `tenant_id`; references must remain in one tenant.
- Timestamps are UTC RFC 3339; acquisition and trade dates are ISO `YYYY-MM-DD`.
- Money, basis, and persisted valuations use `NUMERIC(28, 8)`.
- Quantities and unit prices use `NUMERIC(28, 12)`.
- Weights and tolerances use `NUMERIC(18, 12)` fractions: `"0.60"` means 60%.
- JSON decimal values are strings. Reject floating-point JSON numbers for decimal
  fields, non-finite values, overflow, and excess input precision.
- Use decimal arithmetic throughout. Round monetary postings once to eight
  decimals using round-half-even. Round display dollars to two decimals only.
- Intermediate multiplication/division uses sufficient decimal precision to
  avoid implicit rounding before explicit quantization.
- Lot allocations reconcile exactly to the posted monetary total. Allocate any
  rounding remainder to the final selected lot; never lose it.
- Return quantities, prices, money, and weights at their declared fixed scale.
- Reject unknown request fields. Bound text, collection sizes, and page sizes.

### Lifecycle and concurrency

- Accounts, sleeves, securities, and models are archived, not physically deleted.
- References and history remain available after archival.
- Archive a sleeve only when its cash and position quantities are zero; archive
  an account only when all its sleeves are empty and no active orders remain.
- An active account must keep its default sleeve. Archive the account instead
  if it is empty and no longer needed.
- Each account has a monotonically increasing `ledger_version`.
- Mutable resources expose a version/ETag. `PATCH` requires `If-Match`;
  a stale version returns `412`, and a missing precondition returns `428`.
- Serialize ledger mutations by locking the owning account row. Increment its
  ledger version on every successful financial mutation.
- Use database uniqueness and composite ownership constraints, not just API checks.

## 4. Domain model

All tables use UUID primary keys and tenant-scoped access. Mutable entities carry
creation/update timestamps and versions; immutable entries carry creation time.

### Households and accounts

**Household:** `id`, `tenant_id`, `name`, `status`.

**Account:** `id`, `tenant_id`, `household_id` (optional), `external_reference`
(optional), `name`, `tax_status`, `base_currency=USD`, `status`, `ledger_version`.
External references, when supplied, are unique within the tenant.

Do not store custodian credentials or unnecessary client identity data on accounts.
Changing tax status is prohibited after the first ledger transaction; it requires
a separate reviewed migration workflow.

### Sleeves and assignments

**Sleeve:** `id`, `account_id`, `name`, `status`.

**Model assignment:** `id`, `sleeve_id`, `model_version_id`, `assigned_at`,
`superseded_at`, `minimum_cash_amount`, `minimum_cash_weight`.

Only one current assignment exists per sleeve. Assignments reference published,
immutable model versions and never automatically follow model edits.
Reassignment creates a new history record; it does not trade.

Account totals are sums across sleeves. Account-level model assignment is
convenience behavior expressed through its default sleeve, not a second model.
Transfers between sleeves are deferred; changing a lot's sleeve through CRUD is
prohibited.

### Security reference data and restrictions

**Security:** `id`, `symbol`, `name`, `asset_class`, `sector`, `esg_tags`,
`quantity_increment`, `status`. Security metadata is tenant-managed in Phase 1;
future integrations can map it to a shared security master.

**Restriction:** `id`, `account_id`, `type`, `value`, `scope`, `reason`, `status`.

- `type`: `SECURITY`, `SECTOR`, or `ESG_TAG`.
- `value`: security UUID or a canonical sector/tag code, depending on type.
- `scope`: initially `BUY_ONLY`.
- Restrictions apply to every sleeve in the account.
- Existing restricted positions may be held or sold; restricted purchases fail.
- Unresolvable security metadata blocks automated recommendations and purchases
  whenever it is needed to evaluate an active restriction.

Return restrictions as typed objects, not an ambiguous array mixing tickers and
sector names. Restriction overrides are outside the initial release.

### Target models

**Model:** `id`, `name`, `description`, `status`.

**Model version:** `id`, `model_id`, `version_number`, `state`, `published_at`.
State is `DRAFT` or `PUBLISHED`.

**Model allocation:** `model_version_id`, `security_id` (null for cash),
`asset_type` (`SECURITY` or `CASH`), `target_weight`, `tolerance`.

- Allocations are unique by security; at most one explicit cash allocation.
- Published weights total exactly `"1.000000000000"` and are nonnegative.
- Every allocation has `0 <= tolerance <= 1`.
- Cash is explicit; do not silently infer an unallocated residual.
- Publication validates the entire version atomically and makes it immutable.
- Editing a strategy creates a new draft version.
- Tolerance is an absolute portfolio-weight difference, not a relative percentage.
  Target 60% with tolerance 2% permits weights from 58% to 62%.

### Holdings and tax lots

**Holding projection:** unique `(tenant_id, account_id, sleeve_id, security_id)`,
`quantity`, `adjusted_cost_basis`.

**Tax lot:** `id`, `account_id`, `sleeve_id`, `security_id`,
`opening_transaction_id`, `acquired_date`, `original_quantity`,
`remaining_quantity`, `original_cost_basis`, `remaining_cost_basis`.

**Lot disposal:** `id`, `sell_transaction_id`, `tax_lot_id`, `quantity`,
`basis_removed`, `net_proceeds`, `realized_gain_loss`, `holding_period_class`.

- Cost basis means total lot basis, not unit price; derive per-unit basis.
- Buys create lots. Sells create immutable disposals and update lot projections.
- Closed lots remain readable with zero remaining quantity and basis.
- Holdings are sums of remaining lots, never independently writable.
- Market value and unrealized gain/loss are calculated fields, never stored
  on the authoritative lot record.
- Unrealized gain/loss = remaining quantity times snapshot price minus remaining
  adjusted basis. Return it only with price timestamp and snapshot provenance.
- Holding-period tax classification must follow a documented US tax-calendar
  rule, not a hardcoded 365-day approximation. Unclassified cases are explicit.
- Lot quantities and basis remain tracked in IRAs, but realized P&L is not
  presented as taxable capital gains.

### Transactions and monetary entries

**Transaction:** `id`, `account_id`, `sleeve_id`, `type`, `trade_date`,
`recorded_at`, `security_id` (conditional), `quantity` (conditional),
`unit_price` (conditional), `amount` (conditional), `fees`, `lot_method`
(conditional), `source`, `external_event_id` (conditional), `reverses_id`
(conditional), `actor_id`, `ledger_version`.

**Cash entry:** `id`, `transaction_id`, `account_id`, `sleeve_id`,
`signed_amount`, `currency=USD`.

**Cash balance projection:** unique `(tenant_id, account_id, sleeve_id)`, `balance`.

Transaction types and effects:

| Type | Required business inputs | Cash effect | Lot effect |
| --- | --- | --- | --- |
| `DEPOSIT` | positive amount | +amount | None |
| `WITHDRAWAL` | positive amount | -amount | None |
| `DIVIDEND` | security, positive gross amount | +amount | None |
| `BUY` | security, positive quantity and price, nonnegative fees | -(quantity x price + fees) | New lot; basis includes fees |
| `SELL` | security, positive quantity and price, nonnegative fees, lot selection | +(quantity x price - fees) | Dispose selected quantities and basis |
| `REVERSAL` | original transaction reference and reason | Exact opposite of original entries | Exact inverse using original lot effects |

Fees default to zero and are supported only on buys/sells initially. Sell fees
cannot exceed gross proceeds. Dividend withholding, reinvestment, return of
capital, and other corporate actions require additional event types and are not
silently treated as ordinary dividends.

Transactions and their cash/disposal entries cannot be edited or deleted.
Corrections append a reversal and, if necessary, a replacement transaction.

### Lot selection

- Support `FIFO`, `LIFO`, `HIFO`, and `SPECIFIC_ID` for sells.
- FIFO/LIFO order by acquisition date, then recorded creation time and lot UUID.
- HIFO orders by remaining adjusted basis per share descending, then FIFO ties.
  Compare exact ratios without rounding unit basis before sorting.
- Specific ID supplies unique lot IDs and positive quantities totaling the sale.
- Lots must belong to the same account, sleeve, and security; reject closed,
  insufficient, future-acquired, duplicate, or foreign lots.
- For a partial disposal, remove proportional remaining basis. For a final
  disposal, remove the entire residual basis.
- Net proceeds less removed basis equals realized gain/loss per disposal.

## 5. Ledger posting and correction rules

Within one database transaction:

1. Authenticate, authorize tenant/account access, and validate the event schema.
2. Reserve/check the idempotency key and lock the account.
3. Reject archived resources, insufficient cash/shares, forbidden purchases, and
   invalid dates or lot selections.
4. Persist the immutable transaction, cash entries, and lot/disposal effects.
5. Update all affected projections and increment `ledger_version`.
6. Append the audit event and persist the idempotent response.
7. Commit once; a failure rolls back every financial and audit effect.

MVP posting order is nondecreasing by trade date within an account. Reject future
trade dates and historical insertion before the latest posted trade date.
Same-day events use ledger version as the authoritative ordering.
Backdated imports/replays require a later dedicated workflow.

Phase 1 reversal is deliberately conservative: only the latest unreversed
financial transaction may be reversed. Reversal entries are not themselves
reversible. Multiple corrections unwind original transactions in reverse posting
order, ignoring the intervening reversal records when locating the next candidate.
An original transaction has at most one reversal.

Reversals reference and invert original quantities, cash, basis, and disposals;
they never recompute historical lot selection. All resulting balances must satisfy
the same nonnegative invariants. A correction cannot insert replacement history
before later financial events without first unwinding those events.
It preserves the original effective trade date while recording its actual
correction timestamp; ordinary posting-date validation excludes reversal records.
Live execution introduces additional restrictions: an executed trade cannot be
undone merely by reversing the internal ledger.

### Required reconciliations

- Sleeve cash equals the sum of its signed cash entries.
- Holding quantity and basis equal sums across its remaining lots.
- Original lot quantity equals remaining quantity plus effective disposals.
- Original lot basis equals remaining basis plus effective disposed basis.
- Account quantities, basis, and cash equal sleeve aggregates.
- Reversed buys have no effective position; reversed sells have no effective
  disposal. Original records remain visible.
- Ledger cash and remaining quantities/basis never become negative.

Reconciliation failures raise operational alerts and block further automated
financial activity on the affected account; they must not be silently repaired.

## 6. REST API

Base path: `/api/v1`. JSON requests/responses use `snake_case`.
Create returns `201` and `Location`; reads and updates return `200`.
Archival is an explicit version-checked `PATCH`, not destructive `DELETE`.

### Phase 1 resources

| Method | Path | Purpose |
| --- | --- | --- |
| POST / GET | `/households` | Create/list households |
| GET / PATCH | `/households/{household_id}` | Read/update/archive household |
| POST / GET | `/accounts` | Create/list accounts |
| GET / PATCH | `/accounts/{account_id}` | Read/update/archive account |
| POST / GET | `/accounts/{account_id}/sleeves` | Create/list sleeves |
| GET / PATCH | `/accounts/{account_id}/sleeves/{sleeve_id}` | Read/update/archive sleeve |
| POST / GET | `/accounts/{account_id}/restrictions` | Create/list restrictions |
| PATCH | `/accounts/{account_id}/restrictions/{restriction_id}` | Update/deactivate restriction |
| GET | `/securities` | List the tenant security catalog, optionally by exact ticker |
| GET | `/securities/lookup` | Look up an exact ticker on Alpaca without an account |
| POST | `/securities/import` | Import a verified active equity without trading |
| GET / PATCH | `/securities/{security_id}` | Read/update/archive security |
| POST / GET | `/models` | Create/list model families |
| GET / PATCH | `/models/{model_id}` | Read/update/archive model metadata |
| POST / GET | `/models/{model_id}/versions` | Create/list model versions |
| GET / PATCH | `/models/{model_id}/versions/{version_id}` | Read/edit complete draft allocation |
| POST | `/models/{model_id}/versions/{version_id}/publish` | Validate/publish draft |
| POST | `/accounts/{account_id}/sleeves/{sleeve_id}/model-assignments` | Assign pinned model version and cash buffer |
| GET | `/accounts/{account_id}/sleeves/{sleeve_id}/model-assignments` | Read current and historical assignments |
| GET | `/accounts/{account_id}/holdings` | Read cash and positions with security and sleeve labels |
| GET | `/accounts/{account_id}/tax-lots` | List open or closed lots |
| GET | `/accounts/{account_id}/tax-lots/{lot_id}` | Read lot and disposals |
| POST / GET | `/accounts/{account_id}/transactions` | Post/list immutable events |
| GET | `/accounts/{account_id}/transactions/{transaction_id}` | Read event and allocated effects |
| POST | `/accounts/{account_id}/transactions/{transaction_id}/reverse` | Append controlled reversal |
| GET | `/accounts/{account_id}/audit-events` | Read authorized account audit history |

Households cannot be archived while active accounts reference them. Draft edits
replace the complete allocation list atomically. Archived models cannot receive
new assignments; existing pinned assignments remain readable.

Direct tax-lot/holding CRUD is intentionally absent: it would bypass the ledger.
Opening accounts starts at zero; existing positions require the later import
workflow rather than fictitious buys or invented cash deposits.

### Setup

See the [setup guide](./SETUP.md) for the API, web UI, and Keycloak.

### Buy request example

`POST /api/v1/accounts/{account_id}/transactions`

```json
{
  "type": "BUY",
  "sleeve_id": "d59601ce-ac37-4a2d-b7c5-48a12db6d974",
  "security_id": "bb34e90a-e581-483a-99e2-a844d7bca326",
  "trade_date": "2026-11-23",
  "quantity": "10.000000000000",
  "unit_price": "125.430000000000",
  "fees": "1.00000000"
}
```

Given sufficient cash, this records a cash debit of `"1255.30000000"` and creates
a lot with the same total original basis. The response includes the transaction
ID, resulting `ledger_version`, cash entries, and created lot IDs.

### Queries and response envelopes

- Lists use `{ "items": [...], "next_cursor": null }`.
- Cursor pagination uses stable `(created_at, id)` ordering, default limit 50,
  maximum 200. Cursors are opaque and bound to tenant and query filters.
- Lots filter by sleeve, security, and open/closed state.
- Transactions filter by sleeve, type, trade-date interval, and external event ID.
- Holdings and lots return their account `ledger_version`; clients must not merge
  pages from differing ledger versions. A changed version returns
  `409 SNAPSHOT_CHANGED`, requiring a fresh traversal.
- Multi-query financial reads execute against one database snapshot.
- Phase 1 provides current projections plus full transaction history, not arbitrary
  historical holdings. Historical valuation needs a later replay/snapshot contract.

### Idempotency

Require `Idempotency-Key` on every POST, including publication, assignments,
reversals, previews, transactions, and order submission.

- Scope keys by tenant, authenticated principal, HTTP method, and concrete path.
- Hash the validated canonical body; equivalent decimal spellings normalize.
- Same key and payload returns the original status, body, and resource identifiers.
- Same key with different payload returns `409 IDEMPOTENCY_CONFLICT`.
- Concurrent duplicates cannot both execute; the second waits for the committed
  result or receives retryable `409 REQUEST_IN_PROGRESS`.
- Pre-commit failures roll back the key reservation and may be retried.
- Financial keys and payload fingerprints are retained for the ledger retention
  period. Other POST keys are retained for at least 24 hours, with expiry documented.
- Independently enforce unique `(tenant_id, source, external_event_id)` for imported
  fills/events so a new HTTP key cannot duplicate an external financial event.

### Errors

Use `application/problem+json` with `type`, `title`, `status`, `detail`,
`instance`, stable `code`, `request_id`, and optional field errors.

| Status | Examples |
| --- | --- |
| 401 / 403 | Missing authentication / insufficient role |
| 404 | Unknown resource or resource outside caller's tenant |
| 409 | Insufficient balance, stale proposal, archival conflict, idempotency conflict |
| 412 / 428 | Stale / missing update precondition |
| 422 | Invalid decimals, allocations, lot selections, dates, restrictions |
| 429 | Rate limit or batch limit exceeded; return `Retry-After` |
| 503 | Required pricing/compliance dependency unavailable |

Never substitute zero prices, empty holdings, or successful empty proposals for
dependency failures.

## 7. Phase 2: valuation, drift, and preview

### Pricing contract

Obtain one immutable snapshot containing `snapshot_id`, security IDs, USD prices,
per-price `as_of`, source, and retrieval time. All prices must be positive and
within a configured maximum age; the configured age is returned in calculation
metadata. Missing, stale, or mixed-currency prices fail the affected calculation.
Cash is valued at par. Persist proposal price inputs for reproducibility without
turning the ledger into a live pricing service.

The API uses the latest USD IEX trade prices from Alpaca. It requires prices for
held securities and positive permitted targets; an unheld excluded target
does not need pricing. See [Phase 2 setup](SETUP.md#phase-2-valuation-and-rebalance-previews).

### `GET /accounts/{account_id}/drift`

Return account NAV and sleeve-level drift against each pinned model. Account
aggregates do not imply an account-level target when sleeves have different models.

For each sleeve:

- `NAV = cash + sum(quantity x price)`.
- `actual_weight = asset_value / NAV`.
- `drift = actual_weight - target_weight`.
- `outside_tolerance = abs(drift) > tolerance`; equality is within tolerance.
- Include modeled but unheld assets and held but unmodeled securities.
- Unmodeled holdings have target and tolerance zero and are explicitly flagged.
- A zero-NAV sleeve returns `NOT_CALCULABLE` with null weights, never a division
  result or a misleading zero drift. Configured target weights remain visible.
- An unassigned sleeve returns `UNASSIGNED_MODEL`, not an invented target.

Return model version, ledger version, snapshot provenance, active restriction
effects, and both master-model and effective permitted target weights.

### `POST /rebalance/preview`

Input: 1-100 unique `account_ids`, `lot_method` (`FIFO`, `LIFO`, or `HIFO`), and
optional `net_cash_flows` keyed by account UUID. Positive flow represents a
proposed deposit, negative a proposed withdrawal. The simulation allocates it
across active sleeves in proportion to pre-flow NAV, assigning rounding
remainders at the ledger's cash precision by descending fractional remainder
and then sleeve UUID. In an account with zero NAV, a deposit goes to the active
default sleeve. Unassigned sleeves do not trade. Simulated flows never post cash
or transfer balances between sleeves.

Initial deterministic policy:

1. Resolve each account's holdings, restrictions, model versions, and one shared
   price snapshot.
2. Exclude buy-restricted securities from the permitted model and proportionally
   redistribute their target weights across remaining positive noncash targets.
   Preserve the explicit model cash target.
3. If no eligible noncash target remains, move its target weight to cash and
   return a visible `ALL_NONCASH_TARGETS_RESTRICTED` warning.
4. Use a cash floor equal to the maximum of model cash target dollars, minimum
   cash amount, and minimum cash weight times post-flow NAV. Scale noncash targets
   proportionally if the floor exceeds model cash.
5. Reject a withdrawal exceeding NAV or an infeasible cash floor. Propose sales
   from overweight holdings, then purchases of underweights using available cash.
   Evaluate actionability against effective, not excluded master, targets.
6. Select sell lots explicitly and obey each security's quantity increment,
   rounding trade quantities down. Preserve residual cash and report residual
   drift, estimated gain/loss, and unresolved constraints.

If rounded sales cannot fund a withdrawal and meet the cash floor, the account
fails instead of assuming fractional fills outside the permitted increments.

No automatic tax-budget, wash-sale, transaction-cost, household, or asset-location
optimization is claimed in this phase. Responses explicitly report these as
`NOT_EVALUATED`; preview availability does not imply execution eligibility.

Persist an immutable proposal with account ledger/configuration versions, model
versions, restriction/security metadata versions, price snapshot, requested flows,
selected lots, proposed orders, warnings, creation time, and expiry.
Order submission must reject simulated flows unless their corresponding real cash
events have been posted and a fresh proposal generated.

Batch accounts succeed or fail independently. A completed batch returns HTTP
200 with an explicit status (and error for failures) per account. The same
snapshot ID is used across successful results; each result returns the prices
relevant to that account. The creator can retrieve the proposal from
`GET /rebalance/proposals/{proposal_id}`; proposals expire after 15 minutes.
No orders are routed and no ledger balances change.

## 8. Phase 3: execution and compliance contract

### Local paper implementation

The local simulator exposes `/api/v1/orders`. It does not route orders to any
broker or implement a broker callback, live settlement calendar, or custodian
reconciliation. It uses the installation's normal ledger; use synthetic data.
See [setup](SETUP.md#phase-3-local-paper-orders) for permissions and flags.

| Endpoint (relative to `/api/v1`) | Purpose |
| --- | --- |
| `GET /orders`, `GET /orders/{batch_id}` | List and inspect local batches |
| `POST /orders/approvals` | Create a review batch from the caller's saved `proposal_ids` |
| `POST /orders/{batch_id}/actions` | `APPROVE`, `REJECT`, `ACKNOWLEDGE`, or `CANCEL` |
| `POST /orders/batch` | Queue the caller's independently approved proposal IDs and reserve the affected accounts |
| `GET /orders/{batch_id}/fills`, `POST /orders/{batch_id}/fills` | List or record immutable simulated fills |
| `GET /orders/{batch_id}/reconciliation` | Compare recorded fill allocations with local cash, ledger and settlement links |

All writes require `Idempotency-Key` (24-hour replay). A REST fill also takes
a stable `id` UUID, `block_id`, `quantity`, `unit_price`, and optional `fees`.
Keep the same key and UUID on retry; a recorded fill ID cannot post again.
Approval, queueing, and acknowledgement revalidate expiry,
price freshness, versions, selected sale lots, projected concentration, and
settled buy funding. Acknowledgement consumes the local outbox and posts no
trades. Account reservations run from queueing until completion or cancellation.

- Taxable accounts need a household and an explicit annual gains cap. Proposals
  with hypothetical cash flows are ineligible. Phase 2's immutable
  `execution_eligible: false` is not overwritten by simulator validation.
- Simulated settlement is the next weekday (no market holidays). Deposits
  count as settled; buys and withdrawals debit settled cash; paper-sale proceeds
  count on their simulated settlement date. Ordinary sale proceeds and dividends
  do not count as settled funding. Sales in the same batch do not fund its buys at
  submission. Actual fill consideration and fees count against the settled-cash
  floor for a buy.
- Fills respect approved limit prices, increments, and sale lots. Concentration
  during fills uses the approved snapshot as fixed marks, actual cash and holdings
  after each allocation, and rejects new or worsened breaches. This is not a
  live market check.
- Partial fills allocate proportionally to remaining quantities in tradable
  increments, with stable account and sleeve tie-breaking. No order changes
  holdings before a fill; fills, ledger allocations, and state updates commit
  together. Paper fills cannot be reversed through the ordinary ledger route.

#### Household tax guards for paper trading

- The annual cap counts positive realized gains per lot from unreversed
  taxable sales in the household ledger, including manual sales. Losses do not
  offset gains; IRAs do not contribute gains. It resets January 1 based on trade
  dates. Approval, queueing, and acknowledgement check estimated gains; fills
  check actual lot proceeds, fees, and basis before posting. The cap applies
  to paper fills, not manual sales. Batches do not reserve budget: a later fill
  can be rejected if another sale uses the remaining budget.
- The wash-sale guard uses the same catalog security and an inclusive window
  of 30 calendar days on either side of a taxable loss sale. Any unreversed
  purchase in a linked account, including an IRA, can block a loss sale. A
  taxable loss sale can block subsequent purchases; purchases are also checked
  against later sales when posting a backdated event. The guard blocks the
  entire conflicting trade, not just matching shares, and may block a sale
  of recently acquired shares even without a separate replacement purchase.
  When taxable paper trading is configured, manual trades in linked accounts
  use the same guard. Recorded paper losses still block replacement purchases
  after the feature is disabled.
- Trading and relevant membership changes are serialized per tenant. Active
  loss windows block household moves; recent purchases and current-year taxable
  sales also prevent moving an already linked account while the tax policy is
  configured. Checks only use current household membership and data in this
  ledger. They do not detect outside trades or substantially identical securities
  with different catalog IDs, adjust basis, or determine tax treatment. See
  [IRS Publication 550](https://www.irs.gov/publications/p550) for the actual
  wash-sale rules.

### Live routing requirements (not implemented)

### `POST /orders/batch`

Accept approved proposal IDs, not client-rewritten trades. Revalidate:

- Approval role, ownership, proposal expiry, and one-time submission.
- Current ledger/configuration/model/restriction versions and selected lot balances.
- Price freshness, execution eligibility, cash, settlement availability, and
  concentration limits.
- Required tax-budget and wash-sale controls for any enabled tax-sensitive strategy.

Unconfigured mandatory compliance rules block routing; they are not assumed passed.
Any relevant state change invalidates the proposal and requires another preview.
Validation and order reservations must be serialized so concurrent batches cannot
spend the same cash or dispose the same shares.

Group compatible child orders by security, side, order type, limit price, venue,
and settlement requirements. Never net across accounts in a way that changes
approved account quantities or lot instructions.

Suggested states: `CREATED -> APPROVED -> SUBMITTED -> PARTIALLY_FILLED -> FILLED`,
with explicit rejection, cancellation request, and cancellation outcomes.
Persist state transitions and broker acknowledgments. Submission uses a
transactional outbox plus stable external client-order IDs; timeout recovery
queries the custodian before retrying.

Allocate each partial fill pro rata to approved unfilled quantities, round down
to tradable increments, then distribute remaining increments by largest fractional
remainder with deterministic account-ID ties. Cap allocations at approved
quantities and carry deficits into subsequent fills. Allocation must conserve
executed quantity, fees, and total consideration exactly.

Confirmed fills create ledger transactions using actual execution economics,
not preview estimates. Persist explicit lot instructions and reconcile fills,
allocations, positions, cash, and settlement with the custodian.
Custodian callbacks are authenticated and deduplicated.

## 9. Future modules and required extension points

- **Tax overlay:** annual realized-gain budgets, short-/long-term classification,
  replacement security policies, and account/household ownership links.
- **TLH:** evaluate purchases in the 30 calendar days before and after a loss sale,
  including same-day transactions, partial quantities, related accounts, and IRA
  interactions. Future purchases require monitoring; a preview cannot guarantee
  that a later wash sale will not occur. Substantially identical securities and
  applicable tax treatment require specialist-approved rules.
- **Corporate actions:** splits, mergers, spin-offs, reinvestment, basis adjustments,
  transfers, and corrected custodian imports, with provenance and replay semantics.
- **Performance:** daily valuation history, external cash-flow classification,
  time-weighted and money-weighted returns with disclosed valuation conventions.
- **After-tax reporting:** explicit tax-rate assumptions and attribution; do not
  equate harvested losses with realized tax savings or guaranteed tax alpha.
- **Billing:** effective-dated tier schedules, household aggregation, billable
  assets, accrual conventions, proration, and immutable invoices.
- **Connectivity:** custodian-specific adapters, credentials from secret storage,
  settlement calendars, corporate-action feeds, and reconciliation exceptions.

## 10. Security, audit, and operations

- Validate OIDC/OAuth bearer tokens, issuer, audience, expiry, and scopes.
- Roles: viewer, portfolio manager, ledger operator, trader, compliance officer,
  and tenant administrator. Apply least privilege; approvals and routing have
  separate permissions from ledger correction.
- Tenant scope comes from validated authorization context, never a trusted body
  field. Enforce it on reads, writes, nested IDs, exports, and idempotent replays.
- Audit model publication/assignment, account changes, restrictions, security
  metadata changes, transactions, reversals, approvals, allocations, and exports.
- Audit events include actor, tenant, request ID, resource, action, timestamp,
  reason when required, and before/after changes or immutable event references.
- Financial changes fail if their audit event cannot commit.
- Database permissions prevent application mutation/deletion of immutable history.
  Regulated production deployment also requires an approved retention schedule,
  tamper-evident archival, backup restoration, and legal/compliance review.
- Do not log bearer tokens, secrets, or full sensitive request bodies.
- Structured logs and metrics cover posting failures, lock contention, duplicate
  events, reconciliation differences, pricing freshness, and routing failures.
- Provide separate liveness and dependency-aware readiness endpoints.
- Use bounded batches, cursor pagination, tenant rate limits, and indexed account,
  sleeve, security, date, and external-event lookups.

## 11. Acceptance criteria

These are implementation requirements, not generated test files or scripts.

1. Replaying a successful POST returns the same resource and causes no new balance,
   lot, disposal, or audit mutation.
2. A buy with fees creates the exact cash debit and lot basis; a partial/final sale
   conserves quantities, proceeds, fees, and basis to the declared precision.
3. All lot methods select deterministically; Specific ID cannot consume another
   account's or sleeve's lots.
4. Concurrent withdrawals/sells cannot produce negative cash or oversold lots.
5. Failure at any posting step leaves no partial ledger/projection/audit state.
6. Corrections preserve original entries and restore exact original economics
   within the documented reversal restrictions.
7. Published model versions cannot change; assigned accounts do not drift onto
   newly published versions without an explicit assignment.
8. Every financial read identifies its ledger version; paginated reads cannot
   silently combine different states.
9. Restricted purchases fail, while existing restricted holdings remain visible.
10. Cross-tenant IDs never expose or mutate data, including through nested routes
    and idempotency replay.
11. Drift and proposals never use missing/stale prices or hide unmodeled holdings,
    zero-NAV cases, infeasible constraints, or unsupported compliance evaluations.
12. Orders do not change holdings until confirmed fills are posted, and duplicate
    fills cannot create duplicate transactions.

Runtime validation, debugging, and creation/execution of tests remain with the
project owner. Phase 1 implementation should begin with database invariants and
the atomic posting service, then expose the resource endpoints.
