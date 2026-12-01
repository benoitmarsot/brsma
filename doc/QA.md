# Quality assurance method and coverage

BR-SMA's automated end-to-end QA suite uses Playwright and Chromium to exercise
the React workspace and FastAPI service together. The detailed, case-by-case
test plan is in [qa/PLAN.md](../qa/PLAN.md); setup instructions and commands
are in the [QA guide](../qa/README.md).

## Method

- **Use the running application:** tests sign in through Keycloak and interact
  with the browser UI. Most UI workflows are then checked through the REST API
  using the same user's bearer token. API-only cases cover contracts and
  business rules that the UI cannot trigger or deliberately prevents.
- **Check persisted outcomes:** assertions verify results such as ledger
  balances, tax lots, audit history, model assignments, and order states—not
  just that a screen or notification appeared.
- **Keep financial checks exact:** money and quantities are compared as
  fixed-point decimals rather than binary floating-point values.
- **Isolate test data:** cases create records named with a run-specific
  `QA <run-id>` prefix and do not modify pre-existing records. The ledger is
  append-only, so any cleanup uses archive or reversal operations. Runs are
  serial because the paper-order workflow is shared across two users.
- **Separate routine from opt-in integrations:** P1 cases are tagged
  `@smoke`. The full suite includes P2 validation and negative-path cases.
  Live-model checks and authenticated external MCP checks require explicit
  environment configuration and may be skipped otherwise.

The suite requires a configured local Keycloak, PostgreSQL, API and web app.
Market-data-dependent cases require Alpaca configuration and a sufficiently
recent price. See the [QA guide](../qa/README.md) for prerequisites, test-data
considerations, and commands.

## Coverage

The automated plan covers:

- Authentication, sign-out, session behavior, themes, and workspace navigation.
- Households, accounts, sleeves, the securities catalog, and their validation
  and archive rules.
- Ledger deposits, withdrawals, dividends, buys and sells; tax-lot selection,
  reversals, transaction history, and audit records.
- Target models, publishing, assignments, restrictions, valuation, drift, and
  non-executing rebalance previews.
- Paper-order approval, separation of duties, submission, simulated fills,
  reconciliation, and cancellation.
- Assistant discussions and message limits, API idempotency and concurrency
  preconditions, error response contracts, and optional external MCP access.

The plan also records work not covered by automated cases, including
cross-tenant isolation, additional permission profiles, some taxable-order
checks, outage/fault-injection scenarios, accessibility, responsive layouts,
and performance. These require additional test users, environment controls,
or dedicated manual and future testing.

## Sample result

The checked-in results snapshot for run `20261129-182601` completed on
2026-11-29 in 84.1 seconds:

| Total cases | Passed | Failed | Flaky | Skipped |
|---:|---:|---:|---:|---:|
| 79 | 76 | 0 | 0 | 3 |

For example, all 12 ledger cases passed, covering ledger activity, lot
disposition, reversal, and audit behavior. The three skips were opt-in checks:
the live AI provider and two external MCP checks that were not configured for
that run. The report includes the reason for each skip.

This is a sample from the checked-in [QA results grid](../qa/results/RESULTS.md),
not a guarantee about later runs. That grid contains the per-case result,
area summaries, and recent run history; the generated HTML report and archived
raw reports provide additional run details.
