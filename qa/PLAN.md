# BRSMA test plan

This plan covers every user-facing BRSMA capability. Each case has a stable ID. That ID is the
title prefix of the Playwright test that executes it, so the plan, the scripts and the
[results grid](results/RESULTS.md) all line up. Run instructions are in [README.md](README.md).

## Scope and approach

- **System under test:** the React workspace (`web/`) and the FastAPI service (`api/`) with
  Keycloak SSO, PostgreSQL and Alpaca IEX prices, all running locally.
- **Users:** `benoit` and `piotr`. They share one tenant and hold every scope (accounts, ledger,
  orders, `ai:chat`, `audit:read`). Two users are required for the paper-order separation-of-duties
  checks.
- **How:** Playwright drives Chromium through the real Keycloak login. Most cases act through the
  UI and then verify the persisted state through the REST API with the same bearer token. Money
  and quantities are compared as exact fixed-point decimals, not floats. Business rules that the
  UI hides or prevents (concurrency, idempotency, authorization) are exercised directly against
  the API.
- **Test data:** every record is created by the test that uses it and named
  `QA <run-id> <label> <n>`. Nothing pre-existing is modified. The ledger is append-only, so
  cleanup uses the product's own archive and reversal paths. Runs never depend on earlier runs.
- **Priority:** P1 cases are tagged `@smoke` (`npm run test:smoke`, about 25 cases). P2 cases cover
  rules, validation and negative paths.
- **Exit criteria:** every P1 and P2 case passes. A skipped case must state its reason in the grid.

## Environment preconditions

| Item | Requirement |
|---|---|
| Keycloak | `https://localhost:8443`, realm `brsma`, users `benoit` and `piotr` |
| API | `http://127.0.0.1:8000`, `SMA_PAPER_ORDERS_ENABLED=1`, Alpaca market-data credentials configured |
| UI | `http://localhost:5173` (Vite dev server) |
| Prices | IBM must have an Alpaca last trade no older than `SMA_PRICE_MAX_AGE_SECONDS`. On weekends or holidays, start the API with `SMA_PRICE_MAX_AGE_SECONDS=604800` |
| Catalog | IBM present and ACTIVE. At least one ticker of `IMPORT_CANDIDATES` not yet imported (TC-SEC-04) |

## Test cases

Type: **UI** means the case is driven through the browser and verified through the API as well.
**API** means a contract or rule check that has no UI path, or one the UI deliberately prevents.

### Authentication & session — `01-auth.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-AUTH-01 | P1 | UI | A signed-out visitor sees "Sign in with Keycloak", with no workspace data shown. |
| TC-AUTH-02 | P1 | UI | benoit signs in through the Keycloak form → lands on the "Portfolio workspace" and their name is shown. |
| TC-AUTH-03 | P1 | UI | Same as TC-AUTH-02 for piotr. |
| TC-AUTH-04 | P2 | UI | A wrong password → Keycloak shows an error and the user stays on the login page. |
| TC-AUTH-05 | P2 | UI | Sign out → the sign-in screen returns, and signing in again prompts for credentials (SSO session ended). |
| TC-AUTH-06 | P1 | API | A missing or forged bearer token → 401 problem+json with `request_id`. |
| TC-AUTH-07 | P2 | UI | The theme toggle switches light/dark and the choice survives a reload. |

### Navigation — `02-navigation.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-NAV-01 | P1 | UI | Each of the 6 sections (Households, Securities, Models, Rebalance, Orders, Accounts) opens its main panel. |
| TC-NAV-02 | P1 | UI | An opened account exposes all 8 tabs (Holdings, Transactions, Tax lots, Sleeves, Assignments, Restrictions, Drift, Audit), and back navigation returns to the list. |
| TC-NAV-03 | P2 | UI | The assistant panel ("Portfolio assistant", "New discussion") is present beside the workspace. |

### Households — `03-households.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-HH-01 | P1 | UI | Create a household → "saved" notice and the household is listed. |
| TC-HH-02 | P2 | UI | Rename it → the new name is persisted and `version` increments. |
| TC-HH-03 | P2 | UI | Archiving a household linked to an active account is rejected, and it stays ACTIVE. |
| TC-HH-04 | P2 | UI | Archiving an unlinked household → ARCHIVED. |

### Accounts & sleeves — `04-accounts-sleeves.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-ACC-01 | P1 | UI | Create a taxable account → it is listed with exactly one default sleeve. |
| TC-ACC-02 | P2 | UI | Edit the name and link a household → persisted. |
| TC-ACC-03 | P2 | API | A duplicate external reference within the tenant → 409. |
| TC-ACC-04 | P2 | UI | After a ledger event, tax status can no longer be changed. |
| TC-ACC-05 | P2 | UI | Archiving an account holding cash is rejected. |
| TC-ACC-06 | P2 | UI | An empty account archives and becomes read-only. |
| TC-SLV-01 | P1 | UI | Add a second sleeve → listed, and the default flag is unchanged. |
| TC-SLV-02 | P2 | UI | The default sleeve's archive action is unavailable, and the API rejects it. |
| TC-SLV-03 | P2 | UI | Archiving a sleeve holding cash → 409. An empty sleeve archives. |

### Securities catalog — `05-securities.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-SEC-01 | P1 | UI | Filtering by ticker shows only that security. |
| TC-SEC-02 | P2 | UI | Looking up an already cataloged ticker offers to open the existing record. |
| TC-SEC-03 | P2 | UI | Looking up an unknown ticker → an alert, and nothing is created. |
| TC-SEC-04 | P1 | UI | Look up and import a new ticker from Alpaca → "saved in the catalog" and it is ACTIVE. |
| TC-SEC-05 | P2 | UI | Edit sector and ESG tags → persisted, with tags normalized to uppercase. |
| TC-SEC-06 | P2 | API | An update with a stale If-Match → 412. |
| TC-SEC-07 | P2 | API | Archiving a security that has open holdings → 409 `SECURITY_HAS_HOLDINGS`. |

### Ledger — `06-ledger.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-LED-01 | P1 | UI | Post a 1000.00 deposit → notice, transaction details, and holdings cash of exactly 1000. |
| TC-LED-02 | P2 | UI | A withdrawal above cash is rejected with no change. A 40.25 withdrawal leaves exactly 59.75. |
| TC-LED-03 | P2 | UI | A 3.33 dividend on a held security credits cash by exactly 3.33. |
| TC-LED-04 | P1 | UI | A buy auto-fills the Alpaca IEX price. Cash and lot basis both equal qty × price + fees, exactly. |
| TC-LED-05 | P2 | API | With lots at 100, 120 and 110: FIFO sells the 100 lot (gain 30, SHORT_TERM), LIFO sells 110, and HIFO sells 120 (loss 21 with fee). Final cash is exactly 1029. |
| TC-LED-06 | P2 | UI | A Specific ID sale of the 120 lot at 125 → that lot is closed with gain 5. |
| TC-LED-07 | P2 | API | Selling more than is held → 4xx, with the ledger version and cash unchanged. |
| TC-LED-08 | P2 | API | IRA disposals have `holding_period_class` UNCLASSIFIED. |
| TC-LED-09 | P1 | UI | Reverse the latest transaction (with reason and confirmation) → a REVERSAL is linked to it and cash is restored. Reversing a non-latest or already-reversed transaction → 409. |
| TC-LED-10 | P2 | UI | The transaction filter by event type shows only BUY rows, and clearing restores all rows. |
| TC-LED-11 | P2 | UI | The tax lots tab lists lots, the CLOSED filter shows the sold lot, and lot details show its basis. |
| TC-LED-12 | P2 | UI | Audit history lists every change with actor, request id and transaction link, and the details view opens. |

### Target models, assignments, restrictions — `07-portfolio-config.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-MOD-01 | P1 | UI | Create a model, add an IBM allocation (cash 0.4 / IBM 0.6), save the draft, publish and confirm → "Version 1 published" with read-only allocations. |
| TC-MOD-02 | P2 | API | Publishing weights that do not total 1, or that lack a cash row → 422 `INVALID_ALLOCATIONS`. |
| TC-MOD-03 | P2 | API | Editing a published version → 409 `MODEL_VERSION_PUBLISHED`. |
| TC-MOD-04 | P2 | UI | Archive a model → ARCHIVED, "New draft" is hidden, and the API rejects new drafts (409 `MODEL_ARCHIVED`). |
| TC-ASG-01 | P1 | UI | Pin a published version with a cash floor → "No trades were placed". The previous assignment shows as Superseded. |
| TC-ASG-02 | P2 | API | Assigning a draft version → 404 `PUBLISHED_MODEL_VERSION_NOT_FOUND`. |
| TC-RST-01 | P1 | UI | Add a SECTOR restriction, then set it to Inactive → the status is persisted. |
| TC-RST-02 | P2 | UI | A SECURITY restriction needs a registered security: the API returns 404 for an unknown id, and the UI keeps Save disabled until one is picked. |

### Valuation, drift, rebalance — `08-valuation.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-DRF-01 | P1 | UI | Drift NAV equals cash + qty × snapshot price (within 1 cent rounding), the target weight is 0.5, and the UI shows NAV and refreshes. |
| TC-DRF-02 | P2 | API | A sleeve with no pinned model → `UNASSIGNED_MODEL`. |
| TC-RBL-01 | P1 | UI | Preview from the UI → succeeds and proposes BUY IBM, lists the checks it did not evaluate, and the ledger is unchanged. |
| TC-RBL-02 | P2 | UI | A simulated +500 flow is not posted, and the proposal opened by UUID says so and offers no paper approval. |
| TC-RBL-03 | P2 | API | Another user cannot read the proposal → 404 `PROPOSAL_NOT_FOUND`. |
| TC-RBL-04 | P2 | API | An active security restriction → no buy of that security is proposed. |
| TC-RBL-05 | P2 | API | In a batch, an unknown account fails (404) while the other account succeeds. |

### Paper orders (two-person control) — `09-paper-orders.spec.ts`

TC-ORD-01..06 run serially on one batch: benoit requests, piotr approves, then benoit submits, acknowledges, fills and cancels.

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-ORD-01 | P1 | UI | From a saved proposal, "Review for paper approval" leads to "Request independent approval" → status "Awaiting independent approval". A second request → 409 `ORDER_APPROVAL_ALREADY_OPEN`. |
| TC-ORD-02 | P2 | API | The requester approving their own batch → 403 `SEPARATE_APPROVER_REQUIRED`. |
| TC-ORD-03 | P1 | UI | piotr approves in the UI → "Approved". |
| TC-ORD-04 | P2 | UI | The approver cannot submit (409 `APPROVED_BATCH_REQUIRED`). The requester submits → Queued. The approver cannot acknowledge (403 `SEPARATE_TRADER_REQUIRED`). The requester acknowledges → Acknowledged. |
| TC-ORD-05 | P1 | UI | A fill worse than the limit → 422 `FILL_EXCEEDS_LIMIT`. A 0.5-unit fill from the UI → "Partially filled", reconciliation RECONCILED with 1 fill, and the position rises by exactly 0.5. |
| TC-ORD-06 | P2 | UI | Cancel remaining → "Cancelled". Cancelling again → 409. |
| TC-ORD-07 | P2 | UI | piotr rejects a new batch → "Rejected". A later approve → 409. |
| TC-ORD-08 | P2 | API | A proposal with a simulated cash flow → 422 `ORDER_PROPOSAL_INELIGIBLE`. |

### Assistant — `10-assistant.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-AI-01 | P1 | UI | New discussion in "Save only" mode → the message is saved with no assistant reply. Star it → it appears under Starred. Delete it → gone (404). |
| TC-AI-02 | P2 | UI | Configured models are listed after "Save only (no model)". |
| TC-AI-03 | P2 | UI | 4,001 characters → alert and Save disabled. The API returns 422 at 4,001 and accepts 4,000. |
| TC-AI-04 | P2 | API | Another user cannot read, list or delete the discussion (404). |
| TC-AI-05 | P2 | UI | **Opt-in (`QA_LIVE_AI=1`):** a real model answers a read-only question. |

### API contracts — `11-api-contracts.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-API-01 | P1 | API | The same Idempotency-Key and body → the same transaction, posted once. The same key with a different body → 409 `IDEMPOTENCY_CONFLICT`. |
| TC-API-02 | P2 | API | A ledger write without an Idempotency-Key → 422 and nothing posted. |
| TC-API-03 | P2 | API | A PATCH without If-Match → 428 `PRECONDITION_REQUIRED`. A stale If-Match → 412. GET returns the ETag. |
| TC-API-04 | P2 | API | Amounts `abc`, `-5.00`, `1e3` and `0` → 422 and nothing posted. |
| TC-API-05 | P2 | API | Errors are `application/problem+json` with `code` and a UUID `request_id`. A bad limit or id → 422. |
| TC-API-06 | P2 | API | Cursor pages concatenate to the same order as one larger page. |

### External MCP — `12-mcp.spec.ts`

| ID | P | Type | Scenario → expected result |
|---|---|---|---|
| TC-MCP-01 | P2 | API | With MCP disabled (the default), `/mcp` is not exposed (404). |
| TC-MCP-02 | P2 | API | **Needs `QA_MCP_URL`:** an unauthenticated call → 401 with `resource_metadata`, and protected-resource metadata is published. |
| TC-MCP-03 | P2 | API | **Needs `QA_MCP_URL` and `QA_MCP_TOKEN`:** `initialize` then `tools/list` returns tools. |

## Not automated (manual or future)

| Area | Reason |
|---|---|
| Cross-tenant isolation | Both QA users share one tenant, so this needs a second-tenant Keycloak user. |
| Restricted scopes (read-only user, no `orders:approve`, no `ai:chat`) | Needs extra Keycloak users or roles. The UI hides actions by scope (see `phase-one.tsx`). |
| Taxable paper orders (tax budget, wash sale, household checks) | Needs household tax configuration. The suite uses IRA accounts for the order flow. |
| Proposal and batch expiry (15 min) | Would need a clock override or long waits. |
| Alpaca or Keycloak outage handling, stale-price 503 | Needs fault injection. Observed manually: drift returns 503 `PRICE_STALE` on weekends with the default 1-day window. |
| Assistant tool workflows (sleeve creation and operation confirmation) | Non-deterministic live model behavior. Partly covered by TC-AI-05 when enabled. |
| Accessibility audit, responsive and mobile layout, performance | Out of scope for this functional pass. |
