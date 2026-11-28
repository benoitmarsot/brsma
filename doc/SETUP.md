# BRSMA setup

Design references: [SMA API](SMA_TECHNICAL_SPECIFICATION.md) and
[AI assistant and MCP](AI_TECHNICAL_SPECIFICATION.md) (proposed, not installed).

## Account API setup

Install the dependencies from [`api/requirements.txt`](../api/requirements.txt),
and apply the existing PostgreSQL schema.
In VS Code, press F5 and select **Run SMA API** to start Uvicorn with the project's
`.venv`. Uvicorn loads variables from `~/.config/brsma/api.env` using `--env-file`.
Keep that file outside the workspace and use `NAME=value` entries.
To start the API from a terminal instead, run this from [`api/`](../api/):

```bash
../.venv/bin/python -m uvicorn main:app --env-file "$HOME/.config/brsma/api.env"
```

Swagger UI is available at `/docs`.

Scroll down in record lists to load more rows. In an assistant conversation,
scroll up to load older messages without leaving your current place.

Install the React UI dependencies with `npm install` from [`web/`](../web/).
In VS Code, select **Run SMA UI + API** in Run and Debug and press F5 to start
both servers. Stopping either debug session stops both. To start only the UI,
select **Run SMA UI** or run `npm run dev` from [`web/`](../web/). Open the URL
printed by Vite (normally `http://localhost:5173`). Vite proxies `/api` requests
to FastAPI at `http://127.0.0.1:8000` during development.

### Mock equity transactions

Set `ALPACA_API_KEY` and `ALPACA_API_SECRET` to your Alpaca **paper** API
credentials in `~/.config/brsma/api.env`, then restart the API. On an existing
database, run `V003__AlterTables.sql` before reapplying `V006__Indexes.sql`
to enable lookup and import.

On the **Transactions** tab, choose **BUY**, enter an exact ticker, and select
**Look up ticker**. If no security is already selected, the form fills in
Alpaca's latest reported IEX trade price before you click **Add security**.
Selecting an existing security for a mock buy or sell also fills in its price.
The form shows the price timestamp; it is not the price for the selected trade
date. You can edit it or enter a price manually if the lookup fails. Posting
uses the value in the form and only updates the local ledger; no orders are
sent to Alpaca.

To populate the sector of newly imported securities, set
`ALPHA_VANTAGE_API_KEY` in the same API environment file and restart the API.
Alpha Vantage's Company Overview supplies the sector, which is stored in
uppercase. If Alpha Vantage blocks or rate-limits the lookup, the import stores
`UNKNOWN`, which does not satisfy sector restrictions. A missing key, missing
sector, or other lookup failure still leaves the sector unset. This does not
backfill existing securities or populate ESG tags.

Seed the starter skills to enable mock sale suggestions in the built-in
assistant. External MCP clients can call `sma_suggest_sale` with `ledger:read`.
It checks the requested share count against the selected sleeve and returns an
unpriced draft without posting it.

Alpaca price lookup in the built-in assistant requires the seeded
`ledger.lookup_equity_price` skill, portfolio workflows enabled, `ledger:read`,
and an account context. External MCP clients can call
`sma_lookup_symbol_price` with `ledger:read` without seeding the skill.

### Database and authentication

- Database settings come from [`db/db-config.properties`](../db/db-config.properties).
  Environment variables can override them. `DB_HOST` and `DB_PORT` default to
  `localhost` and `5432` if not set.
- Set `OIDC_ISSUER`, `OIDC_AUDIENCE`, and `OIDC_JWKS_URL` in the environment. The
  issuer must issue RS256 access tokens with `kid`, `iss`, `aud`, `exp`, `sub`,
  a UUID `tenant_id`, and a space-separated `scope` claim. Use a dedicated API
  audience and have the issuer grant scopes only after checking tenant membership
  and role. `accounts:read` allows reads; `accounts:write` allows changes within
  that tenant. Tokens with sleeve-only access must not receive these scopes.
- Set `ACCOUNT_CURSOR_SECRET` to a shared random secret of at least 32 bytes.
  If the entry is missing, run this once to generate it without printing it:

  ```bash
  if BRSMA_CURSOR_SECRET="$(openssl rand -hex 32)"; then
    printf '\nACCOUNT_CURSOR_SECRET=%s\n' "$BRSMA_CURSOR_SECRET" >> "$HOME/.config/brsma/api.env"
    unset BRSMA_CURSOR_SECRET
  fi
  ```

  Account, household, and sleeve list cursors are specific to the caller's tenant
  and, for sleeves, to the account. Restart the API after updating the env file.
- Account, household, and sleeve creates require `Idempotency-Key`, with a
  24-hour replay window after successful creation. Creating an account also
  creates its default sleeve in the same transaction. Creating an additional
  sleeve does not change the default.
- Read and update households and sleeves using the same account scopes.
  Update requires `If-Match` with the exact quoted version from `ETag`.
  Archive with `{"status": "ARCHIVED"}` via PATCH. A household cannot be archived
  while any active account references it; a nondefault sleeve must be empty
  before it can be archived.
- The account endpoints do not implement sleeve delegation or order routing.
  Once orders are supported, archival must also check for active orders.

### Phase 2 valuation and rebalance previews

1. Reapply the database scripts with **Run Database Creator** to install the
   proposal table and the guards that protect published model weights.
2. Configure the Alpaca paper credentials described under
   [Mock equity transactions](#mock-equity-transactions). Phase 2 uses USD
   prices from Alpaca's latest IEX trades. Set `SMA_PRICE_MAX_AGE_SECONDS` in
   the API environment to a positive integer (default `86400`). Prices older
   than this limit, including after a long market closure, fail the affected
   calculation rather than falling back to zero or cost basis.
3. Use **Securities** to browse the tenant catalog, look up missing tickers on
   Alpaca, import them, and edit names, sectors, ESG tags, or archival status.
   The catalog doesn't require an account. **Models** uses it directly and
   offers the same lookup and import from the draft editor. Importing adds a
   security only; save the draft separately. Catalog reads need `ledger:read`;
   imports and metadata changes need `ledger:write`. A security with open
   holdings cannot be archived.
4. Use **Models** in the workspace or `/api/v1/models` in `/docs` to create a
   model and a draft version.
   Include an explicit `CASH` allocation, even for a zero cash target, and
   weights that total `"1.000000000000"`. Reference the UUIDs of imported
   securities. Publish the draft, then pin it via the sleeve's
   **Assignments** tab (`model-assignments`). Use **Restrictions** to set
   account-wide buy restrictions.
   All Phase 2 POSTs require `Idempotency-Key` (24-hour replay); PATCH requires
   `If-Match` using the current `ETag`. Model and restriction setup uses
   `accounts:read` for reads and `accounts:write` for changes.
5. Open **Drift** on an account, or read `/api/v1/accounts/{account_id}/drift`
   with `accounts:read` and `ledger:read`. Use **Rebalance** in the workspace
   or submit `/api/v1/rebalance/preview` with `accounts:write` and
   `ledger:read`. Send `account_ids` and `lot_method` (`FIFO`, `LIFO`, or `HIFO`).
   Optionally send `net_cash_flows` as a map from account UUIDs to signed
   dollar strings. The response has a success or error per account. Read a
   saved proposal at `/api/v1/rebalance/proposals/{proposal_id}` as its creator
   with `accounts:read` and `ledger:read`.

Rebalance proposals expire after 15 minutes; neither creating nor reading one
changes the ledger or places a trade. A saved proposal can be opened by UUID.
After a chat confirmation, use **Open proposal** to see it in the workspace.

The built-in assistant needs the [database-backed starter skills](#database-backed-portfolio-workflows)
and the same scopes as the corresponding API operations. It asks for confirmation
before saving a preview or changing configuration. External MCP clients use the
same tools with `mcp:use`, the operation's scopes, and an `idempotency_key` for
POST-equivalent operations. MCP does not depend on the built-in skill seed.

### Phase 3 local paper orders

1. Run **Run Database Creator** before restarting the updated API, even if
   paper trading stays disabled: ledger writes check the new reservation table.
   To enable paper orders, set `SMA_PAPER_ORDERS_ENABLED=1` and
   `SMA_PAPER_MAX_SECURITY_WEIGHT` to your chosen account-level limit as a
   decimal fraction (greater than zero and at most one). Use synthetic accounts.
   To allow paper orders in taxable accounts, also set
   `SMA_PAPER_MAX_ANNUAL_REALIZED_GAINS` to a nonnegative USD amount (for
   example, `1000.00`) and restart the API. This is the annual cap **per
   household**, not per account. Link taxable accounts and any related IRAs
   in **Accounts** before generating a proposal. A cap of `0` permits no new
   positive realized gains; leaving the setting unset keeps taxable paper orders
   disabled. The setting also activates the same-security guard for manual
   trades in linked households on this installation.
2. Grant `orders:read` to paper order reviewers. The proposal owner needs
   `orders:prepare` to request approval and `orders:submit` to queue it. Grant
   `orders:approve` to a separate user. Local acknowledgement requires
   `orders:submit` and a user other than the approver; fill entry requires
   `orders:simulate`. `orders:submit` also permits cancellation. These are
   tenant-wide permissions; grant only those needed for each role.
3. Generate an unexpired Rebalance proposal with no hypothetical cash flow.
   Choose **Review for paper approval** or open **Orders** and paste the proposal
   IDs. The other user reviews the exact batch and approves or rejects it. The
   owner queues the approved proposal IDs, then a non-approver acknowledges
   the batch in the simulator. Complete approval, queueing, and acknowledgement
   before the proposal expires. If a queued batch expires, cancel it to release
   its account reservations and generate a new preview.
4. In **Orders**, enter a block, quantity, unit price, and total fees for each
   simulated fill. Review the ledger allocations and local reconciliation.
   Cancelling releases the unfilled remainder; it never reverses existing fills.
   Active reservations block manual ledger postings and reversals on the affected
   accounts. Use a separate database from any real-money ledger.

Acknowledgement does not execute or post trades. The only fills are ones you
enter. A fill posts to this installation's ledger; it never contacts a broker.
The [paper execution rules](SMA_TECHNICAL_SPECIFICATION.md#local-paper-implementation)
describe simulated settled cash, concentration, and weekday-only T+1.

For chat, enable the [database-backed workflows](#database-backed-portfolio-workflows)
and assign `ai:chat` plus the appropriate order scopes. The `portfolio.paper_orders`
skill asks for a separate confirmation per write. For direct MCP use the
[paper tools and scopes](AI_TECHNICAL_SPECIFICATION.md#3-shared-portfolio-tools-and-write-controls).

## Start local Keycloak (macOS)

Open Docker Desktop and wait for Docker to start. Then restart the existing
Keycloak container:

```bash
docker start keycloak-dev
```

Open the [local admin console](http://localhost:8080/admin) and sign in as
`admin` with the password you chose during setup. If the console is not ready,
check `docker logs --tail 50 keycloak-dev`.

When you're done, run `docker stop keycloak-dev`. Restarting the same container
keeps your realm, users, and clients. You don't need to run `docker run` again.

**First time only:** If Docker reports `No such container`, create it from your
macOS terminal. The named volume stores the Keycloak data.

```bash
printf 'Choose a local Keycloak admin password: '
read -rs KC_BOOTSTRAP_ADMIN_PASSWORD
printf '\n'
export KC_BOOTSTRAP_ADMIN_PASSWORD

docker run -d --name keycloak-dev \
  -p 127.0.0.1:8080:8080 \
  -v keycloak-dev-data:/opt/keycloak/data \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin \
  -e KC_BOOTSTRAP_ADMIN_PASSWORD \
  quay.io/keycloak/keycloak:26.8.2 start-dev

unset KC_BOOTSTRAP_ADMIN_PASSWORD
```

The HTTP setup above is for local administration only. Before using Keycloak
with the Account API, [configure HTTPS](https://www.keycloak.org/server/enabletls)
with a certificate trusted by the API runtime. Both `OIDC_ISSUER` and
`OIDC_JWKS_URL` must be HTTPS URLs.

For the local `brsma` realm on HTTPS port `8443`, set these entries in
`~/.config/brsma/api.env`:

```dotenv
OIDC_ISSUER=https://localhost:8443/realms/brsma
OIDC_JWKS_URL=https://localhost:8443/realms/brsma/protocol/openid-connect/certs
OIDC_AUDIENCE=brsma-api
```

The issuer must exactly match the `issuer` published at
`https://localhost:8443/realms/brsma/.well-known/openid-configuration`. If you
configured a different API audience, use that value instead of `brsma-api`.
Restart **Run SMA API** after editing the file.

See [Keycloak device sign-in and access tokens](./KEYCLOAK_DEVICE_SIGN_IN.md)
for the sign-in, token exchange, and refresh commands.

## Configure Keycloak web sign-in

In the `brsma` realm, go to **Clients > Import client** and import
[`keycloak-brsma-web-client.json`](./keycloak-brsma-web-client.json) if `brsma-web`
does not already exist. This public OpenID Connect client uses Standard Flow
(Authorization Code) with required S256 PKCE and no client secret. It does not
use `brsma-cli` or grant API permissions.

Start Vite with `npm run dev` from [`web/`](../web/) and open
`http://localhost:5173/` exactly. Click **Sign in with Keycloak** and use a `brsma`
realm user, not the admin account from the `master` realm. The web UI keeps
tokens in memory; after a reload, click sign in again to reuse an active Keycloak
session. The workspace header displays the signed-in Keycloak username when
`preferred_username` is present in the ID or access token. **Sign out** ends
that session and returns to the web UI.

After sign-in, the Phase 1 workspace supports households, accounts, sleeves,
transactions and reversals, holdings, tax lots, and audit history. Restrictions,
security administration, models, and model assignments are not available in
the current API. Trade forms select existing securities by symbol and name,
and lot-specific sales select open lots by acquisition date, units, and basis.
The API still uses UUIDs; technical audit records and exact Assistant operation
inputs remain available in expandable details. Security labels require
`ledger:read`.
Use **?** for contextual help. **Fill demo data** only edits a draft; saving or
posting writes to the live tenant. Use demo data only in a development tenant.

Sign-in alone does not grant API permission. Configure `brsma-web` access tokens
with the API's configured audience and a UUID `tenant_id` derived from trusted
tenant membership. Grant only the role-restricted scopes the user needs:
`accounts:read` for navigation and `accounts:write` for account changes,
`ledger:read` for ledger views, `ledger:write` for posting, `ledger:reverse` for
reversals, and `audit:read` for audit history. Make authorized scopes available
by default to this client since the UI does not request optional scopes.
Do not grant all users tenant access just to enable the demo forms.

For the isolated local development tenant, create `accounts:read` with
**Include in token scope** enabled. Under **Scope**, restrict it to the
existing `brsma-dev-account-writer` realm role. Add an **Audience** mapper for
`brsma-api` and a **Hardcoded claim** mapper for `tenant_id` using the UUID
already configured on the local `accounts:write` scope. Include both claims in
the access token. Add `accounts:read` as a default scope on `brsma-web` only.
To create or update households, accounts, and sleeves from the UI, also add
the existing role-restricted `accounts:write` scope as a default on `brsma-web`.
Do not make either scope a realm-wide default. Use **Client scopes > Evaluate**
for `brsma-dev` to verify the audience, tenant, and expected scopes, then sign
out and back in.

For local paper trading, give `brsma-dev-full-access` all five order scopes:
`orders:read`, `orders:prepare`, `orders:approve`, `orders:submit`, and
`orders:simulate`. In the `brsma` realm, create each as an OpenID Connect
client scope with **Include in token scope** enabled. Under each scope's
**Scope** tab, assign the `brsma-dev-full-access` realm role. Add the five
scopes as **Default** client scopes on `brsma-web`, not as realm-wide defaults.
Use **Client scopes > Evaluate** to check that a full-access user's token
has all five and that a user without the role does not inherit them. Sign out
and back in. Even with all five scopes, a user cannot approve their own batch.

Vite development defaults to `https://localhost:8443` for Keycloak. Use a
certificate trusted by the browser. For other environments, set
`VITE_KEYCLOAK_URL` to the HTTPS Keycloak base URL before starting Vite or building
the UI, and route `/api` on the web origin to FastAPI.
Set the client's valid redirect URI and valid post-logout redirect URI
to the exact web UI root URL (including the trailing slash), and set its Web
Origin to the matching origin (no trailing slash). Replace the local entries
when deploying; do not use wildcards.

## Assistant discussions

- Rerun the [schema scripts](../db/scripts/) in numeric order to create the
  discussion and message tables and their constraints. Existing installations
  need to rerun [V003__AlterTables.sql](../db/scripts/V003__AlterTables.sql)
  before using confirmed-action messages in the updated API.
- In the `brsma` realm, create an `ai:chat` client scope with **Include in token
  scope** enabled. Under its **Scope** tab, map it to a realm role for
  Assistant users (`brsma-ai-user`). Add `ai:chat` as a **Default** client
  scope on `brsma-web` only, not as a realm-wide default.
- For local development, add `brsma-ai-user` under **Realm roles >
  brsma-dev-full-access > Associated roles** so full-access users inherit it.
  Assign `brsma-ai-user` directly only to approved users who need Assistant
  access without the full-access role.
- If the panel says **The ai:chat scope is required**, use **Clients >
  brsma-web > Client scopes > Evaluate** for the affected user. Verify the
  access token has `ai:chat` in its `scope` claim, plus the API audience and
  trusted `tenant_id`. Sign out and back in after changes.
- On wide screens, the Assistant is capped at 32rem and the main content fills
  the remaining window width. Assistant controls fit within the panel, with
  button rows wrapping as needed. On narrow screens, the Assistant stacks
  above the main content. It saves discussions, messages, and favorites for the
  current user and tenant. Opening a discussion brings the latest message and
  composer into view once the messages load. The transcript follows new replies
  while you stay near the bottom. Scroll up to read earlier messages without
  being pulled back down.

### Built-in models and sleeve creation

Set the keys for the providers you want in the API environment
(`~/.config/brsma/api.env` for the local launch configuration), then restart the
API. Do not put keys in web configuration or source control.

| API environment variable | Model and effort selector |
| --- | --- |
| `OPENAI_API_KEY` | OpenAI GPT-5 mini (Low, Medium, High reasoning effort) |
| `GEMINI_API_KEY` | Gemini 3.1 Flash-Lite (Low, Medium, High thinking level) |
| `ANTHROPIC_BENOIT_KEY` | Claude Haiku 5.5 (Low, Medium, High adaptive effort) |

The **Model** and **Effort** dropdowns under the Assistant heading apply
across discussions. The default is **Claude Haiku 5.5 / Low** when configured.
Only providers with a configured key appear. If Haiku is unavailable, the panel
starts in **Save only** mode until you choose another model. The inline Milkdown
composer shows formatting as you type and saves messages as Markdown. Saved
messages and replies render as Markdown. The selected provider receives up to
six recent user messages from the discussion. Use synthetic data until it is
approved for portfolio data.

If a model reply fails with `502`, match its request ID to the assistant
warning in the API logs. The warning records the preset, failure type, and
upstream HTTP status if available. Connection failures also log the exception
types and whether certificate verification failed, without logging exception
messages, prompts, provider response bodies, or keys.

If `SSL_CERT_FILE` points only to the local Keycloak CA, Python may reject
public model providers' certificates. Use a PEM bundle containing both the
public roots and the local CA, point `SSL_CERT_FILE` at it, and restart the API.
Keep TLS verification enabled. An inherited `SSL_CERT_FILE` takes precedence
over the env file, so clear any stale override before launching the API.

Without portfolio workflows enabled, the assistant can still propose sleeve
creation from an explicit account UUID and sleeve name. Users with `ai:chat`
and `accounts:write` can confirm the proposed write in the panel.

### Database-backed portfolio workflows

1. Update the API code, then run **Run Database Creator** in VS Code. It applies the
   [schema scripts](../db/scripts/) in numeric order, including
   [the skill seed](../db/scripts/V010__SeedData.sql). Skill management is
   database-only. The seed covers tenants with an existing account,
   discussion, or skill; for a new tenant, run it again after creating its
   first account or discussion. Existing discussions are unchanged.
2. To release a starter skill change, append the complete definition with a
   higher seed version and run **Run Database Creator** again. The database
   uses that revision number or the next available higher number and makes
   it current for untouched skills. Rerunning the same release does not add
   revisions. The seed also upgrades exact matches for older API-installed
   starter definitions. Customized, disabled, and rolled-back skills are left
   unchanged.
3. Set `AI_PORTFOLIO_WORKFLOWS=1` in the API environment and restart the API.
   Start with synthetic portfolios. This flag allows the selected provider to
   receive scoped, redacted tool results; leave it unset on deployments where
   this data transfer is not approved.
4. Sign in with `ai:chat` and only the appropriate account, ledger, or audit
   scopes. The assistant selects relevant published skills. For a write it
   displays the exact inputs and waits for confirmation.
   For a mock buy, the server resolves the ticker and fills missing terms
   with the browser's date, zero fees, and the last Alpaca IEX trade. If the
   price lookup fails or the trade date isn't today, supply a price manually.
   If the ticker isn't registered, the assistant offers a separate **Import
   equity** confirmation. Confirm it, then say **continue the buy**. You
   don't need to approve the defaults separately; review them in the buy
   confirmation. Confirming a buy records a ledger event; it never places
   a broker order.

The built-in path needs no MCP network listener. Leave `MCP_RESOURCE_URL`
unset for built-in-only operation. Configure database statement timeouts and
shared ingress rate limits before running multiple API workers; the API
limits here are per process.

## External MCP setup

The optional Streamable HTTP endpoint exposes the shared Accounts, Ledger,
portfolio, and local paper order tools. It does not use BR-SMA's model keys or
select skills for the host.

1. Install the updated [API requirements](../api/requirements.txt).
2. Register the intended MCP host as a separate Keycloak OAuth client using
   authorization code with PKCE and its exact redirect URI. Use the existing
   trusted tenant mapping and configure the client to issue a delegated
   user token with `mcp:use` and only the application scopes
   needed for the intended tools.
   The token's only audience must be the canonical public `/mcp` URL, not
   `brsma-api`. Do not add this audience or `mcp:use` to `brsma-web`.
   If `accounts:write` currently carries a `brsma-api` audience mapper,
   keep that mapper on the REST clients instead of sharing it with the MCP
   client. Use **Client scopes > Evaluate** to check the resulting claims.
3. Set `MCP_RESOURCE_URL` in the API environment to that exact HTTPS URL
   (for example, `https://brsma.example.com/mcp`) and restart the API.
   Forward `/mcp` and `/.well-known/oauth-protected-resource/mcp` through the
   TLS ingress with the public Host header intact. Rate-limit `/mcp` at
   ingress before exposing it beyond development. Keep `MCP_RESOURCE_URL`
   unset to disable the endpoint.

For example, `sma_create_sleeve` accepts `account_id`, `payload` with a `name`, and an
`idempotency_key`. Keep the same key on retries of the same request; use a
new key for a new operation. The tool returns the saved sleeve. The shared
operation enforces `accounts:write`, tenant ownership, and active account
status and records the user in the audit trail.

## Ledger API setup

- Rerun the [schema scripts](../db/scripts/) in numeric order. The ledger
  constraints are in `V005__PrimaryKeys.sql`, `V006__Indexes.sql`, and
  `V007__ForeignKeys.sql`. Adding a constraint validates existing rows, so
  resolve any violations reported by PostgreSQL before rerunning.
- Grant `ledger:read` for transactions, holdings, and tax lots; `ledger:write`
  for posting; `ledger:reverse` for corrections; and `audit:read` for audit
  history. These are separate from the account scopes and should only be
  granted to tenant roles that need them.
- `GET /api/v1/accounts/{account_id}/sleeves` (with `accounts:read`) returns
  sleeve IDs and marks the default sleeve with `is_default`. Supply that ID when
  posting to the default sleeve.
- Transaction POSTs and reversals require `Idempotency-Key`. Financial keys do
  not expire automatically. `SPECIFIC_ID` sells supply
  `lots: [{"lot_id": "...", "quantity": "..."}]`. A reversal request takes only
  `reason`; the event references the original and does not repeat its disposals.
- Transaction lists accept `sleeve_id`, `type`, `from_date`, `to_date`, and
  `external_event_id`, plus `limit` and `cursor`. A changed `ledger_version`
  invalidates the cursor; restart the list from its first page.
- Holdings return nonzero positions per sleeve and the total USD `cash_balance`
  for the account or the requested `sleeve_id`. The cash balance is repeated on
  each page; it is not a subtotal for that page.
- Tax-lot lists accept `sleeve_id`, `security_id`, and `state` (`OPEN` or
  `CLOSED`). Lot detail includes paginated disposals. Original lot and disposal
  records remain visible when reversed, with the corresponding reversal ID.
  Holdings, lot lists, and lot detail use `ledger_version` to prevent mixing
  pages from different ledger states.
- Audit history is account-scoped and paginated independently of the ledger.
- For taxable lots, the holding period starts the day after acquisition and a
  sale is long-term only after the acquisition anniversary. Use February 28
  as the anniversary of February 29 in a non-leap year. IRA disposals track
  economic gain or loss but are `UNCLASSIFIED` for tax purposes.
- The posting service checks cash for the affected sleeve and holdings for the
  affected security against their underlying rows. A mismatch is logged and
  blocks the write. Account-wide reconciliation is not yet implemented.
