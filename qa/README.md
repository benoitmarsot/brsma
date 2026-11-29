# BRSMA QA

This directory holds automated end-to-end QA for BRSMA, built on [Playwright](https://playwright.dev):

- [PLAN.md](PLAN.md): the test plan. It lists every case ID, its priority, the scenario, the expected result and the spec file.
- [tests/](tests/): the Playwright specs. Each test title starts with its plan ID (`TC-…`).
- [scripts/build-grid.mjs](scripts/build-grid.mjs): turns the Playwright JSON report into the results grid. It is plain Node with no AI.
- [results/RESULTS.md](results/RESULTS.md): the latest grid, a summary per area and a pass/fail history matrix across runs.

## Prerequisites

1. Start Keycloak, PostgreSQL, the API and the UI as described in the main [README](../README.md).
   The suite expects the UI at `http://localhost:5173` and the API at `http://127.0.0.1:8000`.
   Paper orders must be enabled (`SMA_PAPER_ORDERS_ENABLED=1`).
   On weekends and market holidays, Alpaca's last trade is older than the default 1-day limit,
   so valuation returns 503 `PRICE_STALE`. Start the API with a wider window:
   ```sh
   cd api && SMA_PRICE_MAX_AGE_SECONDS=604800 ../.venv/bin/python -m uvicorn main:app \
     --host 127.0.0.1 --port 8000 --env-file ~/.config/brsma/api.env
   ```
2. Install the QA tooling once:
   ```sh
   cd qa && npm ci && npx playwright install chromium
   ```
3. Provide the Keycloak password for the QA users (`benoit`, `piotr`) through the environment.
   It is never stored in the repository. The suite reads `LA_BENOIT_PW` for both users; to override it, set
   `BRSMA_QA_PASSWORD`, or `BRSMA_QA_PASSWORD_BENOIT` / `BRSMA_QA_PASSWORD_PIOTR` for a single user:
   ```sh
   echo "${LA_BENOIT_PW:?set LA_BENOIT_PW first}" >/dev/null
   ```

## Running

| Command | What it does |
|---|---|
| `npm run qa` | Runs the full suite, then rebuilds the grid. Exits non-zero if any case failed. |
| `npm run test:smoke` | Runs only the P1 `@smoke` cases (about 25, under 30 s). |
| `npx playwright test -g TC-LED-05` | Reruns one case (or a pattern such as `-g "TC-ORD"`). Follow it with `npm run report`. |
| `npx playwright test tests/06-ledger.spec.ts` | Runs one area. |
| `npm run test:headed` | Watches the browser while the tests run. |
| `npm run report` | Rebuilds the grid from `results/latest/results.json`, for example after a partial run. |
| `npm run show-report` | Opens the Playwright HTML report, with traces and screenshots for failures. |

These optional environment variables control the target and opt-in cases:

| Variable | Default | Purpose |
|---|---|---|
| `QA_WEB_URL` | `http://localhost:5173` | UI under test |
| `QA_API_URL` | `http://127.0.0.1:8000` | API under test |
| `QA_LIVE_AI=1` | off | Enables TC-AI-05, which calls a real model provider. It costs tokens and its output is non-deterministic. |
| `QA_MCP_URL`, `QA_MCP_TOKEN` | unset | Enable TC-MCP-02/03 against an enabled `/mcp` endpoint. |
| `QA_RUN_ID` | timestamp | Prefix for created records and the run folder name. |

## Results layout

```
results/
  RESULTS.md            latest grid + per-area summary + history matrix (generated)
  results.csv           latest run, one row per case (generated)
  history.csv           every run appended: run_id, commit, case, status, duration
  runs/<run-id>/        archived results.json, junit.xml, results.csv, environment.json (local only, git-ignored)
  latest/               raw output of the last run: HTML report, traces, screenshots (git-ignored)
```

The JUnit file (`runs/<run-id>/junit.xml`) can be imported into CI dashboards or test-management
tools. `history.csv` is the input for trend reporting.

## Test data and safety

- Tests run against the configured database and create their own records, named `QA <run-id> …`.
  They never modify pre-existing data. The ledger is append-only, so QA records stay behind and
  any cleanup uses archive or reversal. Use a dedicated QA database if this clutter matters.
- Runs are independent. Rerunning creates fresh records and does not depend on earlier runs.
  One exception: TC-SEC-04 imports a new ticker from the `IMPORT_CANDIDATES` list in
  `05-securities.spec.ts`. That list supports about 50 runs against one database; after that the
  case is skipped with a message.
- Every run adds about 15 models and 40 accounts. UI pickers load 50 options per page and only
  fetch more while scrolled into view. The tests scroll pickers to load, but runs slow down
  gradually on a heavily reused database.
- Tests run serially (`workers: 1`) because the paper-order flow is an ordered, two-user workflow
  on a shared ledger.

## Writing new cases

Add the case to [PLAN.md](PLAN.md) with the next free ID, then add a test whose title starts with
that ID. Tag it `{ tag: "@smoke" }` if it is P1. Use the helpers in
[tests/fixtures.ts](tests/fixtures.ts):

- the `benoit` and `piotr` fixtures, which give you a signed-in `page` plus `api`;
- `createAccount`, `post`, `publishedModel` and `assign`;
- `panel`, `section`, `accountTab` and `openAccount`;
- `dec`, for exact decimal assertions.

The grid picks up new IDs automatically.
