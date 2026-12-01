# BR-SMA

BR-SMA is a portfolio management application for separately managed accounts
(SMAs). Its trade-date ledger tracks what each account and sleeve owns, the
remaining cost basis of each tax lot, and the transactions behind those balances.
The [built-in AI assistant](#ai-assistant) lets you work with that same ledger
from a conversation.

![BR-SMA portfolio workspace with the AI assistant](doc/images/interface.png)

**Stack:** React, TypeScript, and Vite frontend; Python and FastAPI backend;
PostgreSQL persistence; Keycloak authentication. The assistant and REST API use
the same portfolio services.

**Quality:** Playwright end-to-end QA covers browser workflows and API contracts,
and verifies persisted outcomes. See the [QA method and coverage](doc/QA.md),
[test plan](qa/PLAN.md), and [run instructions](qa/README.md).

## What you can do today

- **Manage portfolios:** Create households, taxable and IRA accounts, and
  sleeves. Each new account gets a default sleeve.
- **Record and review activity:** Post deposits, withdrawals, dividends, buys,
  and sells. Review cash, holdings, tax lots, transaction history, and audit
  events. Reverse transactions without deleting the original record.
- **Manage the securities catalog:** Look up missing US equities on Alpaca,
  import them for use in models and accounts, and update sector and ESG
  metadata without touching holdings or placing trades.
- **Evaluate model drift and preview rebalances:** Use the workspace to publish
  models, pin a model version to a sleeve, and simulate trades against a fresh
  price snapshot. The same operations are available through the API, assistant,
  and MCP. Previews never post cash or orders. See
  [Phase 2 setup](doc/SETUP.md#phase-2-valuation-and-rebalance-previews).

**Posting a buy or sell records a ledger event; it does not place a broker order.**
Trade-date cash is not necessarily settled or withdrawable cash, and the ledger
is not a complete tax-reporting system.

## AI assistant

The assistant sits beside the portfolio workspace after sign-in. Start a
discussion, reopen or star one, and compose formatted messages in Markdown.
Discussions and favorites are saved per user and tenant. Deleting a discussion
does not undo a change already made to the portfolio.

Choose a model and effort level from the server-configured Claude, OpenAI, or
Gemini presets. The assistant starts with Claude Haiku 5.5 at Low effort when
configured; otherwise it starts in **Save only** mode, which saves messages
without sending them to a model.

### Portfolio workflows

With portfolio workflows enabled, the assistant uses versioned skills published
in PostgreSQL to select tools. It reads current portfolio data through the same
services as the REST API, using your tenant and permissions. Replies link to
relevant portfolio views and identify the ledger version or price timestamp
where applicable.

Use the selected account or name it explicitly. Here are some prompts to try
with a synthetic portfolio:

| Workflow | Example prompt |
| --- | --- |
| Review cash, holdings, and tax lots | "Show trade-date cash, holdings, and remaining tax-lot basis in my Retirement account." |
| Review account activity | "List the transactions in my Retirement account from November 1 through November 15, 2026." |
| Manage accounts and sleeves | "Create an Income sleeve in my Retirement account." |
| Draft a mock trade | "Propose a mock buy of 5 shares of VTI in my Income sleeve." A mock sell can also be drafted without posting it. |
| Correct the ledger | "Propose a reversal of transaction `<transaction UUID>` because it was entered twice." |
| Review NAV and drift | "Which sleeves in my Retirement account are outside their effective target tolerance?" |
| Simulate a rebalance | "Preview a HIFO rebalance for my Retirement account with a hypothetical $5,000 deposit." |

The model can propose a write, but it cannot commit one on its own. Review the
exact inputs and confirm in the panel. If a mock buy needs a new security,
importing the equity and posting the buy require separate confirmations.
Successful confirmations appear as system messages in the originating
discussion.

### Enable the assistant

1. Follow [Assistant discussions](doc/SETUP.md#assistant-discussions) to apply
   the database schema and grant authorized users the `ai:chat` scope.
2. [Configure a model provider](doc/SETUP.md#built-in-models-and-sleeve-creation)
   in the API environment, not in the browser. Without portfolio workflows,
   the assistant can still propose sleeve creation given an account UUID and
   sleeve name; confirmation requires `accounts:write`.
3. For the full set of [portfolio workflows](doc/SETUP.md#database-backed-portfolio-workflows),
   seed the skills, set `AI_PORTFOLIO_WORKFLOWS=1`, and grant only the account,
   ledger, or audit scopes needed. Use synthetic data until the provider is
   approved to receive portfolio data.

## External MCP clients

The built-in assistant does not need MCP enabled. An external host can instead
connect to the optional `/mcp` endpoint over Streamable HTTP. It supplies its
own model and signs in through Keycloak with a separate token for the MCP
resource. `mcp:use` allows access to the endpoint; each tool also requires its
own account, ledger, or audit permissions.

Follow [External MCP setup](doc/SETUP.md#external-mcp-setup) to enable the endpoint
and configure a client. Verify compatibility with the intended host and use
synthetic data until the host is approved for portfolio data.

## Architecture

- [`web/`](web/) is the React, TypeScript, and Vite interface with Keycloak sign-in.
- [`api/`](api/) is the Python and FastAPI backend. REST, the Pydantic AI
  assistant, and MCP call the same application services and use the signed-in
  user's tenant and permissions.
- [`db/scripts/`](db/scripts/) contains the PostgreSQL schema and seed scripts.
  PostgreSQL is the source of truth for ledger entries and balances.

## Run locally

1. Follow the [setup guide](doc/SETUP.md) to create the Python environment,
   install dependencies, apply the PostgreSQL schema, and configure Keycloak.
   The guide also covers optional market data, AI providers, and external MCP.
2. In VS Code, select **Run SMA UI + API** in Run and Debug. For terminal commands,
   see [Account API setup](doc/SETUP.md#account-api-setup).
3. Open the [web app](http://localhost:5173) or the
   [interactive API docs](http://127.0.0.1:8000/docs).

The web app follows your system appearance by default. After signing in, open
your username menu in the top-right corner to switch themes or **Sign out**.
The theme button offers **Light mode** when the current theme is dark and
**Dark mode** when it is light. Your browser remembers the choice. Before
signing in, the same button is available in the top bar.

Financial values in the web interface are rounded to two decimal places for
display. Calculations, editable inputs, and raw technical records keep their
existing precision.

## Quality assurance

The Playwright QA suite exercises the application through the browser and API.
See the [QA method and coverage](doc/QA.md) for how the suite works, what it
covers, and a sample results summary. The [QA guide](qa/README.md) explains
prerequisites and how to run it; the [latest results grid](qa/results/RESULTS.md)
shows case-by-case outcomes.

## Specifications and roadmap

- [SMA API specification](doc/SMA_TECHNICAL_SPECIFICATION.md): Portfolio and
  ledger rules, model and valuation APIs, and non-executing rebalance previews.
  Compliance, order routing, and settlement remain on the roadmap.
- [AI assistant and MCP specification](doc/AI_TECHNICAL_SPECIFICATION.md):
  Shared tools, assistant workflows, write confirmations, and external client
  authorization. Deployment and end-to-end rollout checks are still pending.
