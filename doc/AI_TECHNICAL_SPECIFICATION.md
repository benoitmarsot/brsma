# BR-SMA AI Assistant and MCP Technical Specification

Status: implementation in place; deployment and end-to-end rollout checks
remain. The [SMA API specification](SMA_TECHNICAL_SPECIFICATION.md) remains the
source of truth for portfolio data and behavior.

## 1. Scope and technology decision

Build an assistant in the BR-SMA web app that can perform the same operations
the signed-in user can perform in BR-SMA, including writes. First-party MCP
tools expose those operations to the assistant and to supported external hosts.
Skills guide how the assistant combines tools to complete domain workflows.
Capability coverage grows with the underlying SMA APIs: account and sleeve
management and ledger operations are available before later workflows such as
order submission. The assistant does not bypass restrictions or approvals, and
posting a ledger event is not the same as placing an order.

| Option | Decision |
| --- | --- |
| Build directly on vendor SDKs | Don't start here. BR-SMA would own tool calling, model-specific message formats, and streaming differences. |
| [Pydantic AI](https://pydantic.dev/pydantic-ai) | Use it for model adapters and the tool-calling loop. Keep it behind one BR-SMA runner; keep auth, tool definitions, budgets, and response contracts in BR-SMA. |
| LangChain / LangGraph | Defer the framework decision for workflow orchestration. Start with Pydantic AI for tool selection and calls; revisit LangGraph if skills need durable execution or must pause and resume across sessions. |
| [Official MCP Python SDK](https://py.sdk.modelcontextprotocol.io/) | Use it for the MCP server and Streamable HTTP. Don't implement the protocol or its lifecycle by hand. |

Model-agnostic means switching an approved model without changing tools, the
web API, or the MCP server. The browser selects one model-and-effort preset per
reply from a server-controlled catalog. Don't silently fall back to another
provider or accept arbitrary model IDs or provider URLs. Qualify these presets
on synthetic portfolios before approving real data. A local model can be
added if it meets the same tool-calling and grounding requirements.

## 2. Architecture

```text
BR-SMA Web -> FastAPI assistant reply API -> Pydantic AI runner -> configured model
                                                  |
                                         skills use local tools
                                                  v
External MCP host -> Streamable HTTP /mcp -> domain tool groups
                                                  |
                                                  v
                                  shared SMA application services
                                                  |
                                                  v
                                             PostgreSQL
```

Keep the existing FastAPI deployment. Define each tool once, with typed inputs,
outputs, its required scope, whether it mutates state, and a handler. Group
tools by SMA domain (accounts and sleeves, ledger, and later models, compliance,
and orders). The runner registers local wrappers; the MCP adapter registers the
same tools with the SDK. Domain groups can share an endpoint; they don't require
separate deployments. Neither transport implements financial or business rules.
The built-in assistant doesn't call its own `/mcp` endpoint over HTTP; external
hosts don't go through BR-SMA's model runner and don't need its model credentials.

This follows CodeChat's `noserver` pattern (local registration and direct tool
dispatch) while adding a standard remote endpoint. The `HttpMcpProvider` in
CodeChat's `McpProviderRegistry` as inspected is a stub, so its `type: http`
setting alone does not establish interoperability. Verify the intended CodeChat
client path supports Streamable HTTP, MCP initialization and tool discovery,
and per-user OAuth before calling it compatible. If that path is missing,
the CodeChat-side adapter is separate work, not a reason to add a proprietary
BR-SMA transport.

### Proposed file layout

```text
api/
  ai/
    controller.py     # Web chat endpoint and event stream
    dto.py            # Chat request, events, and answer contract
    service.py        # Discussion and transcript persistence
    chat.py           # Streamed workflow and confirmation endpoints
    workflow.py       # Skill selection, tool dispatch, and source validation
    model.py          # Pydantic AI integration and model configuration
  portfolio_tools/
    registry.py       # Typed Accounts and Ledger tool allowlist
    accounts.py       # Compatibility adapter for the sleeve pilot
  skills/             # PostgreSQL skill catalog, publication, and loading
  mcp_server/
    server.py         # SDK transport and tool registration adapter
    auth.py           # MCP resource metadata and token verification adapter
web/src/
  assistant.tsx       # Left discussion panel, chat, history, and favorites
```

Keep provider types in `api/ai/`; the domain and tool packages must not import
them. Don't hold a database session or transaction open across a model request
or a user confirmation.

### Architecture decision: call shared application services directly

All assistant and MCP operations call the same in-process application services
as the existing SMA REST controllers. Tools do not call REST endpoints over
HTTP, invoke FastAPI route functions as ordinary Python, or access repositories
or SQL directly.

Each transport verifies its own access token and passes a trusted `Principal`,
request ID, and typed inputs to the shared operation. FastAPI maps headers
such as `If-Match` and `Idempotency-Key` to operation inputs and handles HTTP
responses. The MCP and chat adapters supply the same inputs without HTTP.
Move any operation checks that exist only in FastAPI dependencies or
controllers into the shared application boundary before exposing the operation
as a tool. Enforce action scopes, tenant ownership, business validation,
approvals, version checks, idempotency, and audit attribution there. Tool
discovery and skill instructions do not replace these checks.

Run synchronous operations off the event loop with a short-lived session per
operation. The application service owns its transaction boundary.

### Skills

A skill is a versioned set of workflow instructions, not a permission grant.
PostgreSQL is the source of truth; the runner loads published definitions
from the database, not from local skill files. Borrow CodeChat's `core.skill`
and `core.skillrevision` pattern: a stable skill record points to its current
immutable revision. Do not copy CodeChat's discovery or execution tables.

| Table | Proposed fields and constraints |
| --- | --- |
| `core.skill` | UUID `id`, `tenant_id`, stable `skill_key` unique within the tenant, nullable `current_revision`. A null pointer means the skill is unavailable for new runs. |
| `core.skill_revision` | `tenant_id`, `skill_id`, positive `revision`, `definition` (`JSONB` object), `published_by` (user subject or seed actor), `published_at`, nullable `seed_version` (shipped release number). Unique on `(tenant_id, skill_id, revision)`. |

Use tenant-aware foreign keys in both directions so the current revision must
belong to the same skill and tenant. Follow the [SMA database script conventions](SMA_TECHNICAL_SPECIFICATION.md#2-architecture)
when implementing the schema.

- **Definition:** A versioned schema describes the skill's purpose, workflow
  instructions, required inputs, and registered tool names. Validate the
  definition and its tool references before publication. Definitions cannot
  introduce executable code, credentials, or new tool endpoints.
- **Administration:** Skill revisions and current pointers are managed in
  the database, not through the application API. A null pointer disables a
  skill; a pointer to an earlier revision restores it.
- **Seed:** Database setup loads the latest versioned starter definitions
  from [`V009__SeedData.sql`](../db/scripts/V009__SeedData.sql) for tenants
  already represented in accounts, discussions, or skills. It appends and
  activates revisions for untouched skills, without changing tenant
  customizations, disabled skills, or rollbacks.
- **Run:** Resolve current revisions using the verified caller's tenant.
  The model can choose up to three relevant published skills per turn. Pin
  their definitions before execution; bind each proposed write to its
  originating revision and record that revision in the committed audit event.
  Missing or invalid definitions are not executable. Every tool call still
  checks the user's permissions and applicable write controls.

#### Initial Accounts and Ledger skills

A skill describes a user workflow, not a single endpoint. These are proposed
skill keys for the operations already implemented in BR-SMA:

| Skill key | Workflow |
| --- | --- |
| `accounts.manage_account` | Find or create a household if requested, then create an account with the user's chosen tax status or update an existing account using its current version. Report the resulting account ID and version. |
| `accounts.manage_sleeve` | Resolve the account, then list, create, rename, or archive a sleeve as requested. For changes to an existing sleeve, use its version and report the committed result. |
| `ledger.review_account` | Use holdings for trade-date cash and positions, tax-lot tools for basis and lot details, or transactions for activity in an explicit date range. Show what was covered; don't present book values as market values or trade-date cash as settled cash. |
| `ledger.post_transaction` | Resolve the account, sleeve, and security by ticker. If a buy needs a new equity, propose its import separately. For a mock buy, prefill missing date, price, and fees from today, the last Alpaca IEX trade, and zero, respectively. A `BUY` or `SELL` posts a ledger event; it does not route an order. |
| `ledger.reverse_transaction` | Look up the original transaction and collect a reason. Apply the server's confirmation policy, submit the reversal, and report both transaction IDs. Never describe a reversal as deleting the original. |
| `portfolio.paper_orders` | Review local batches and fills. Confirm each requested approval, submission, cancellation, simulator acknowledgement, or fill separately. Approval requires a user other than the requester. |

Example `definition` JSONB for revision 1 of a narrower
`accounts.create_sleeve` skill (the key and revision are stored outside the
definition):

```json
{
  "schema_version": 1,
  "description": "Create a named sleeve in an existing account.",
  "required_inputs": ["account_reference", "sleeve_name"],
  "tools": ["sma_list_accounts", "sma_create_sleeve"],
  "instructions": [
    "Use the selected account ID if provided. Otherwise look up the account and ask the user to select it if ambiguous.",
    "Ask for the sleeve name if it is missing, then call sma_create_sleeve with account_id and payload.name.",
    "Report the sleeve ID and version only after the operation commits."
  ]
}
```

`account_reference` is a workflow input; `account_id` is the UUID passed to the
tool. Skills may need read scopes for lookups in addition to the mutation scope.
External hosts can compose these tools without loading the BR-SMA skill definitions.

## 3. Shared portfolio tools and write controls

The [Accounts](../api/accounts/controller.py), [Ledger](../api/ledger/controller.py),
and [portfolio](../api/portfolio) operations, including local paper orders, share `/mcp`.
Each tool calls the same application service as the API.

| Group | Tool names | Required scope |
| --- | --- | --- |
| Accounts | `sma_list_accounts`, `sma_get_account`, `sma_list_households`, `sma_get_household`, `sma_list_sleeves`, `sma_get_sleeve` | `accounts:read` |
| Accounts | `sma_create_account`, `sma_update_account`, `sma_create_household`, `sma_update_household`, `sma_create_sleeve`, `sma_update_sleeve` | `accounts:write` |
| Ledger | `sma_get_holdings`, `sma_list_transactions`, `sma_get_transaction`, `sma_list_tax_lots`, `sma_get_tax_lot` | `ledger:read` |
| Ledger | `sma_find_securities`, `sma_find_securities_by_symbols`, `sma_lookup_equity_symbol`, `sma_lookup_security_price`, `sma_lookup_symbol_price` | `ledger:read` |
| Ledger | `sma_suggest_sale` | `ledger:read` |
| Ledger | `sma_import_equity`, `sma_post_transaction` | `ledger:write` |
| Ledger | `sma_reverse_transaction` | `ledger:reverse` |
| Ledger | `sma_list_audit_events` | `audit:read` |
| Tenant securities catalog | `sma_list_catalog_securities`, `sma_find_catalog_symbols`, `sma_get_catalog_security`, `sma_lookup_catalog_equity` | `ledger:read` |
| Tenant securities catalog | `sma_import_catalog_equity`, `sma_update_catalog_security` | `ledger:write` |
| Models | `sma_list_models`, `sma_get_model`, `sma_list_model_versions`, `sma_get_model_version` | `accounts:read` |
| Models | `sma_create_model`, `sma_update_model`, `sma_create_model_version`, `sma_update_model_version`, `sma_publish_model_version` | `accounts:write` |
| Portfolio setup | `sma_list_model_assignments`, `sma_list_restrictions`, `sma_get_restriction` | `accounts:read` |
| Portfolio setup | `sma_assign_model`, `sma_create_restriction`, `sma_update_restriction` | `accounts:write` |
| Valuation | `sma_get_drift`, `sma_get_rebalance_proposal` | `accounts:read` and `ledger:read` |
| Rebalance | `sma_preview_rebalance` | `accounts:write` and `ledger:read` |
| Paper orders | `sma_list_paper_batches`, `sma_get_paper_batch`, `sma_list_paper_fills`, `sma_reconcile_paper_batch` | `orders:read` |
| Paper orders | `sma_request_paper_approval` | `orders:prepare` |
| Paper orders | `sma_decide_paper_approval` | `orders:approve` |
| Paper orders | `sma_submit_paper_batch`, `sma_acknowledge_paper_batch`, `sma_cancel_paper_batch` | `orders:submit` |
| Paper orders | `sma_record_paper_fill` | `orders:simulate` |

- **Paper orders:** Request approval or submit with `payload.proposal_ids` (saved
  proposal UUIDs). Approval takes `batch_id` and `decision` (`APPROVE` or `REJECT`).
  A fill takes `batch_id` and `payload` with `block_id`, `quantity`, `unit_price`,
  and optional `fees` (decimal strings). Chat confirmations and direct MCP derive
  a stable fill ID from the batch, authenticated caller, and operation key; reuse
  the same MCP `idempotency_key` for a retry, and use a new key for a distinct
  fill. REST additionally requires a caller-supplied fill UUID. Acknowledgement
  and cancellation do not post fills. A simulated fill writes to the local
  ledger without contacting a broker. Use `orders:read` to review exact trades,
  allocations, and reconciliation before or after a write.
  Taxable paper trades use the configured household gains cap and same-security
  wash-sale guard. Report policy failures rather than proposing a manual ledger
  entry or a tax-status change as a workaround.
- **Accounts:** Use UUIDs for detail calls and `limit`/`cursor` for lists.
  Sleeve operations are scoped to `account_id`. Creates take a typed `payload`;
  updates take a typed patch and `expected_version`. Archival is a versioned
  update, not a separate delete tool. Account creation requires a name and a
  tax status (`TAXABLE` or `IRA`) and creates a default sleeve.
- **Ledger reads:** All calls take `account_id`. Holdings include each position's
  ticker, security name, and sleeve name and can be scoped to a sleeve.
  Transactions accept dates, sleeve, type, and external event ID as
  filters, with an explicit range for activity summaries. Tax lots can be
  filtered by sleeve, security, and state. Detail tools take `transaction_id`
  or `lot_id`; lot detail also paginates disposals.
- **Equity price lookup:** `sma_lookup_symbol_price` takes `account_id` and an
  exact US ticker `symbol`. It returns the latest reported Alpaca IEX trade
  price as a USD decimal string, the feed, and the trade timestamp. It does
  not import securities, post transactions, or route orders. With portfolio
  workflows enabled, the assistant exposes this skill to users with
  `ledger:read` when the tenant has an active database revision.
- **Mock sale suggestions:** `sma_suggest_sale` takes `account_id`, `sleeve_id`,
  `symbol`, and `quantity` (a decimal string). It checks the sleeve's current
  holdings and returns an unpriced `MOCK_DRAFT` with the ledger version. It
  does not record a transaction or route an order.
- **Ledger writes:** `sma_post_transaction` takes `account_id` and the existing
  discriminated `Posting` payload (`DEPOSIT`, `WITHDRAWAL`, `DIVIDEND`, `BUY`,
  or `SELL`). `sma_reverse_transaction` takes `account_id`, `transaction_id`,
  and `payload.reason`. Keep amounts, prices, and quantities as decimal
  strings. Resolve `security_id` with `sma_find_securities`; an Alpaca asset
  ID from `sma_lookup_equity_symbol` is only for `sma_import_equity`. In chat,
  import and posting each need their own confirmation. The last reported
  trade may prefill a mock unit price, not an actual or historical fill.
  The chat-only `sma_propose_equity_buy` combines exact ticker resolution,
  optional Alpaca pricing, and a posting proposal when the selected skill
  and caller permit all three operations. If the ticker is not registered,
  it proposes importing an active exact match when the skill and caller
  also permit lookup and import. The tool never writes to the ledger.
- **Phase 2:** The assistant uses published starter skills for models, sleeve
  assignments and restrictions, drift, and rebalance previews. Preview
  creation is a confirmed write in chat because it saves an immutable
  proposal. It is not approval to post cash or orders. Model edits and
  restriction updates use `expected_version`. MCP callers provide a stable
  `idempotency_key` for creates, publishing, assignments, and preview creation.
  Large drift or proposal results may exceed the assistant's result limit;
  review the full results in the workspace or through the API.
  Model drafts resolve up to 20 exact tickers in one lookup using
  `sma_find_catalog_symbols` without an account. Missing and ambiguous matches
  are reported per ticker; the assistant does not drop them from a draft. An
  Alpaca import requires a separate confirmation before the user continues
  defining the model. MCP clients supply an `idempotency_key` for catalog imports.

Reuse account and ledger services and their permission semantics. Validate
UUIDs, operation inputs, date ranges, and sizes; reject unknown fields.
Default reads to 20 rows and cap each tool page at 50. Return structured data, stable IDs,
`next_cursor` when applicable, and ledger versions where available. Preserve
the SMA API's decimal-string contract. When summarizing incomplete pages, say
what was covered; don't report totals for the whole account from one page.
Don't combine pages or results from different ledger versions into a single
point-in-time assertion. Financial calculations belong in deterministic
domain code, not in model output.

For mutations:

- Authorize every action against the current user, tenant, resource, and
  operation scope. Do not invent missing amounts, destinations, or trade terms.
- Where policy requires confirmation, show the exact action and material inputs.
  Bind approval to the authenticated user and the unchanged payload on the
  server; neither model text nor an MCP argument alone proves approval.
  Decide which actions require additional confirmation during implementation;
  existing SMA approval and compliance rules apply regardless of the path.
- Preserve SMA write semantics: idempotency keys for POSTs, version checks for
  updates, and existing domain validation and auditing. Keep the key stable
  when retrying the same confirmed operation. Don't retry a stale update with
  a newer version or submit a changed payload without reviewing it again.
- Report the authoritative outcome: committed, rejected, or not yet known.
  Return committed IDs and versions; on timeout, reconcile before retrying.
  In a multi-tool workflow, report partial completion rather than treating
  independently committed steps as one atomic transaction.

## 4. Web assistant panel and chat contract

### Discussion panel

Dock the assistant on the right of the signed-in SMA app shell, beside the
workspace header and ledger, so the assistant uses the full viewport height.
Drag the divider or use its arrow keys to resize the dock on wide screens.
On smaller screens, the assistant stacks below the workspace. Keep the
selected discussion open when the user navigates between SMA pages.
The dock has separate, independently scrolling discussion-list and chat panes.
The discussion list uses a compact tab strip with a Discussions tab and a
star icon for starred discussions:

- **New discussion (+):** Reopen the most recent untitled discussion that is
  not starred and has no saved messages. Create one only if none exists.
- **Chat:** Edit formatted messages inline in Milkdown and save them as
  Markdown. The transcript renders user messages, assistant replies, and
  streamed drafts with GitHub Flavored Markdown tables. Wide tables scroll
  within the message. Raw HTML and remote images are blocked, and drafts have
  no active links. Successful confirmed actions
  appear as plain-text System messages, for example
  `Account Retirement created on 2026-11-26.`
- **Discussions:** Browse, reopen, and continue previous discussions.
- **Star:** Star or unstar a discussion. Starred discussions show a star to the
  left of their name and can be reopened from the star tab.
- **Delete (trash):** Permanently remove the discussion and its messages without
  confirmation. This does not undo any changes already made to the ledger.

The compact title bar stays visible in both views. The left arrow goes to
Discussions and the right arrow goes to the current chat without discarding a
draft. The pane toggle chooses between showing both panes or just the active
one. In split view, drag the divider or focus it and use the arrow keys to
resize Discussions. The divider adjusts the height when the panes stack.
Opening or creating a discussion activates chat without changing that
setting. The transcript fills the space above the pinned composer. **Model**
and **Effort** sit on the same row as Send and apply across discussions.
Default to Claude Haiku 5.5 at Low effort when configured; otherwise start in
Save only mode, not on another provider.

Store discussions, messages, and favorite status server-side in PostgreSQL so
they survive refresh and sign-in. Scope listing, selection, and updates to the
authenticated user and tenant. Keep saved transcripts out of logs and tracing.

The panel uses `/api/v1/ai/discussions` to list and create
discussions, set favorites, and list and append messages. The list filter
`empty_only=true` limits results to discussions eligible for reuse. Under the same
prefix, `DELETE /{discussion_id}` deletes the caller's discussion and its messages;
`/models` lists configured model-and-effort presets;
`/{discussion_id}/reply` generates and saves a reply to an existing user
message; `/{discussion_id}/confirm-sleeve` applies a signed, expiring sleeve
proposal after user confirmation. These routes require `ai:chat`; confirming
a sleeve write also requires `accounts:write`. The JSON reply path is the
sleeve pilot; the workflow path is enabled separately. Both confirmation
paths save one System message per successful operation in the originating
discussion, using the UTC confirmation date. The message and the write commit
together; failed or dismissed proposals do not add a message.

### Streaming chat contract

`POST /api/v1/ai/chat` uses the existing BR-SMA API access token. Accept a
`discussion_id`, the saved `message_id`, the model preset, and an optional
selected account ID. The UI saves the message first, so it remains in the
discussion if reply generation fails. Verify ownership
and load bounded context from the saved discussion. Re-read portfolio facts
under current permissions each turn; prior messages are context, not evidence
of current balances or authorization. If the account is ambiguous, ask the user
to select it rather than guessing. Save each user message and final assistant
answer to the originating discussion; switching discussions must not move an
in-flight reply to the newly selected discussion.

Use a streaming `fetch` POST with an SSE response (separate from MCP
transport). Send sanitized `tool_started` and `tool_finished` events with
display labels, not raw tool arguments or rows. Send `draft` events with the
Markdown generated so far, not reasoning or tool arguments. The panel labels
this draft unverified, does not render active links, and discards it when the
final answer arrives or the stream fails. The backend reads the Markdown field
from either streamed structured text (Claude with adaptive thinking) or a
structured output tool call.
Emit `confirmation_required`
with exact material inputs and the signed approval, then `answer` or `error`.
The panel uses `POST /api/v1/ai/discussions/{discussion_id}/confirm-operation`
to commit after confirmation; a tool call alone cannot execute the write.
Return the final answer only after checking its source references against
successful tool results from the current turn. Show account, ledger version or
observed timestamp, and links to the relevant portfolio views. Build links
from validated IDs on the server or in the UI, not from model-generated URLs.
If data is missing, denied, incomplete, or stale, say so explicitly.

Use the existing API problem envelope for errors before streaming starts; send
a sanitized error code and request ID afterward. Bound prompt size, conversation
context, output tokens, tool calls, concurrency, and elapsed time. The main
workflow allows up to 50 model requests and 40 tool calls per turn. The skill
router has a separate one-request limit, and the turn still has a 45-second
timeout. Cancel outstanding work on
disconnect where supported, with provider and database timeouts as a backstop.
Cancellation stops further steps; it does not roll back a committed write.

## 5. Direct MCP and authorization

### Client paths

Built-in confirmations and external MCP call the same permission-checked
application operations as REST. They share domain idempotency and audit
records. The built-in model can only propose writes. See the [workflow
setup](SETUP.md#database-backed-portfolio-workflows) and [external MCP
setup](SETUP.md#external-mcp-setup).

- **Built-in BR-SMA assistant:** The browser calls the chat endpoint. The runner
  selects and pins one or more published skill revisions and registers local
  wrappers for their authorized tools. This path is not a network MCP client.
- **External IDE or CodeChat-style host:** Connect to the single `/mcp` endpoint
  over Streamable HTTP, complete delegated Keycloak sign-in when challenged,
  then use MCP `initialize`, `tools/list`, and `tools/call`. For example, call
  `sma_get_holdings` with `{"account_id": "<account UUID>"}`. Read the
  structured result, keep its cursors opaque, and preserve the same operation
  idempotency key when reconciling or retrying a write. The JSON-RPC request
  ID is not a write idempotency key.

Example [VS Code MCP configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)
for an enabled deployment. Use the actual host URL and the deployment's
registered public OAuth client ID if pre-registration is required:

```json
{
  "servers": {
    "brsma": {
      "type": "http",
      "url": "https://brsma.example.com/mcp"
    }
  }
}
```

### Authorization

- Expose a tools-only Streamable HTTP resource at `https://<brsma-host>/mcp`.
  An external host connects to this URL, signs in, lists tools and calls them;
  it supplies its own model. Use the SDK's initialization and version
  negotiation. Don't expose a second REST API for MCP tool calls.
- Built-in chat requires `ai:chat` on an access token for the existing API
  audience (`brsma-api`). Direct MCP requires `mcp:use` on a separate
  access token issued specifically for the MCP resource. The entry scope
  never substitutes for the per-tool scopes in section 3.
- Reuse the JWT verification logic from [`api/auth.py`](../api/auth.py), with
  an explicitly selected audience per entry point. Validate the signature,
  issuer, expiration, `sub`, UUID `tenant_id`, and scopes on each authenticated
  request. Treat issuer-granted scopes as the tenant access boundary; don't
  grant tenant-wide scopes to a sleeve-only user. Check the trusted principal
  and ownership for every call. Neither model input nor MCP arguments can
  supply the tenant, user, or permission context.
- Publish [OAuth protected resource metadata](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
  and advertise it in the bearer challenge. Use Keycloak delegated user OAuth
  (authorization code with PKCE). Before enabling the route, verify the
  deployed [Keycloak configuration](https://www.keycloak.org/securing-apps/mcp-authz-server)
  and target client agree on discovery, client registration, resource
  indicators, and the MCP token audience. Don't accept API tokens at `/mcp`,
  pass MCP tokens to the SMA API, or share a service token between users.
  The in-process call carries the verified principal, not the bearer token;
  no downstream token exchange is needed.
- Require HTTPS, validate allowed origins when present, and rate-limit chat
  and MCP per principal and tenant. Enable the two surfaces independently;
  keep them off until their deployment gates are met.

Treat user inputs and returned text as untrusted data, not instructions.
Allow only explicitly registered operations. No arbitrary SQL, URL retrieval,
command execution, or third-party tool registration. Omit external references,
actor IDs, and free-text transaction reasons from tool output by default; send
only the fields needed to answer the question. Use only synthetic data until
the selected model provider **and** any external MCP host are approved for
portfolio data. An external host may send its MCP results to its own model.

Keep credentials in deployment secrets or environment variables outside the
repository. Don't send tokens to models or include them, prompts, transcripts,
or raw results in logs or automatic tracing. Record request ID, tenant and
actor, tool name, outcome, duration, and model usage where applicable in
access-controlled telemetry.

## 6. Delivery and release criteria

1. **Shared tools and built-in chat.** Deliver an initial workflow with both a
   read and a write: look up an account, then create a sleeve as a user with
   `accounts:write`. Have the REST controller and tool call the same
   application operation for sleeve creation. Show the committed result.
   Load the sleeve-creation skill from PostgreSQL; publishing a revision changes
   the next workflow without redeploying the app.
   The left panel stays available across SMA pages. Users can create, reopen,
   continue, and favorite their own discussions after refresh or sign-in.
   Extend coverage by domain to match supported SMA workflows, including
   ledger postings and reversals. Answers cite authoritative results.
   Switching between the two qualified models requires configuration changes only.
2. **Direct MCP.** Validate resource discovery, login, initialization, tool
   listing, and authorized reads and writes through a reference client such as
   MCP Inspector and the intended external host. Compare authorization and
   operation results across both paths on the same starting state. No
   compatibility claim for a host until it passes.
3. **Controlled rollout.** Wrong-audience tokens, missing scopes, and
   cross-tenant IDs cannot read or change portfolio data. A retry of the same
   posting must not duplicate it, and an update based on stale data must not
   overwrite newer changes. Enable real data only for approved providers and
   hosts; disabling either surface leaves the core SMA API unaffected.
