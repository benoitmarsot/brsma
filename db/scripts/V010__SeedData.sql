-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

do $seed$
declare
    target record;
    skill_uuid uuid;
    active_revision integer;
    latest record;
    next_revision integer;
begin
    for target in
        -- Append a higher version for a changed skill; never edit a shipped definition.
        -- Keep a newline after each opening dollar quote so Database Creator does not substitute the JSON.
        with definitions(skill_key, seed_version, definition) as (values
            ('accounts.manage_account', 1, $definition$
            {
                "schema_version": 1,
                "description": "Find, create, update or archive an account or household.",
                "required_inputs": ["account_reference", "requested_action"],
                "tools": ["sma_list_accounts", "sma_get_account", "sma_list_households", "sma_get_household",
                          "sma_create_account", "sma_update_account", "sma_create_household", "sma_update_household"],
                "instructions": [
                    "Resolve accounts and households by an explicit ID or by an unambiguous lookup; ask about ambiguous matches.",
                    "Collect the name and tax status for a new account. Use the current version for any update or archival.",
                    "Propose only one change at a time; do not report an ID or version for an uncommitted write."
                ]
            }$definition$::jsonb),
            ('accounts.manage_sleeve', 1, $definition$
            {
                "schema_version": 1,
                "description": "Resolve an account and list, create, rename or archive its sleeves.",
                "required_inputs": ["account_reference", "requested_action"],
                "tools": ["sma_list_accounts", "sma_get_account", "sma_list_sleeves", "sma_get_sleeve",
                          "sma_create_sleeve", "sma_update_sleeve"],
                "instructions": [
                    "Use the selected account if the user refers to it; otherwise resolve the account, asking if ambiguous.",
                    "Ask for the sleeve name if missing. Retrieve the current version before applying an update.",
                    "A proposed change needs user confirmation and is not committed."
                ]
            }$definition$::jsonb),
            ('ledger.review_account', 1, $definition$
            {
                "schema_version": 1,
                "description": "Review holdings, tax lots, transaction activity or audit metadata.",
                "required_inputs": ["account_reference"],
                "tools": ["sma_list_accounts", "sma_get_account", "sma_get_holdings", "sma_list_transactions",
                          "sma_get_transaction", "sma_list_tax_lots", "sma_get_tax_lot", "sma_list_audit_events"],
                "instructions": [
                    "Use an explicit date range for activity summaries. State the range, ledger version, and any partial results.",
                    "Use holdings for trade-date cash and positions, and tax lots for book basis. Never call them market values."
                ]
            }$definition$::jsonb),
            ('ledger.lookup_equity_price', 1, $definition$
            {
                "schema_version": 1,
                "description": "Look up the latest Alpaca trade price for a US ticker, including as a reference for a mock sale.",
                "required_inputs": ["account_reference", "symbol"],
                "tools": ["sma_list_accounts", "sma_lookup_symbol_price"],
                "instructions": [
                    "Use the selected account if the user refers to it; otherwise resolve the account. Ask for the ticker if missing.",
                    "Report the returned USD price, IEX feed, and trade timestamp. It is not a guaranteed execution price.",
                    "For a mock sale, show the price separately as a reference, not as the price of a recorded fill."
                ]
            }$definition$::jsonb),
            ('ledger.suggest_sale', 1, $definition$
            {
                "schema_version": 1,
                "description": "Suggest or check a mock sale of a held equity without posting a transaction.",
                "required_inputs": ["account_reference", "sleeve_reference", "symbol", "quantity"],
                "tools": ["sma_list_accounts", "sma_list_sleeves", "sma_suggest_sale"],
                "instructions": [
                    "Resolve the account and sleeve, and ask for the ticker and share quantity if missing.",
                    "Call sma_suggest_sale with the quantity as a decimal string. State that it is an unpriced mock draft.",
                    "Do not post it or use a write tool for a sale suggestion. No market order is placed."
                ]
            }$definition$::jsonb),
            ('ledger.post_transaction', 1, $definition$
            {
                "schema_version": 1,
                "description": "Prepare a deposit, withdrawal, dividend, buy or sell ledger event only when asked to record it.",
                "required_inputs": ["account_reference", "sleeve_reference", "trade_date", "event_type", "terms"],
                "tools": ["sma_list_accounts", "sma_list_sleeves", "sma_get_sleeve", "sma_post_transaction"],
                "instructions": [
                    "Resolve the account and sleeve; collect all event-specific terms. Use decimal strings and require a known security ID.",
                    "Do not infer missing amounts or trade terms. A buy or sell is a ledger event and does not place an order."
                ]
            }$definition$::jsonb),
            ('ledger.post_transaction', 2, $definition$
            {
                "schema_version": 1,
                "description": "Add an equity security by ticker, or prepare a deposit, withdrawal, dividend, buy or sell ledger event. Handles 'buy shares', 'add the security' and 'continue the buy' follow-ups, with no broker orders.",
                "required_inputs": ["account_reference", "requested_action"],
                "tools": ["sma_list_accounts", "sma_list_sleeves", "sma_get_sleeve", "sma_find_securities",
                          "sma_lookup_equity_symbol", "sma_lookup_security_price", "sma_import_equity", "sma_post_transaction"],
                "instructions": [
                    "Resolve the named account and sleeve; verify they are active for a new posting. Keep terms the user already supplied, including in an earlier message if this is a follow-up. Do not repeat an older action the user did not ask to continue.",
                    "For a ticker, use sma_find_securities to resolve its ledger ID rather than asking the user for an ID. Ask which security if ambiguous. Do not use an archived security for a buy.",
                    "If a buy ticker is not registered, or the user requests adding an unregistered ticker, look up the exact ticker with sma_lookup_equity_symbol. For an active match, propose only sma_import_equity for confirmation. Never use an Alpaca asset ID as a ledger security ID.",
                    "If the user only asks to add a security that already exists, report that it is registered and do not propose a buy.",
                    "For a buy without actual fill terms, prepare a mock ledger buy for confirmation. Use today from context for an omitted date, zero for omitted fees, and sma_lookup_security_price for an omitted unit price. Use the returned decimal price exactly; ask for a manual price if unavailable. Never use the last trade as an actual fill or as the price for a past trade.",
                    "Always preserve explicit date, price, quantity and fees. For other event types or actual fills, collect missing required terms instead of guessing. A buy or sell records a ledger event; it does not place an order."
                ]
            }$definition$::jsonb),
            ('ledger.post_transaction', 3, $definition$
            {
                "schema_version": 1,
                "description": "Prepare a buy by ticker with today's date, zero fees, and the latest Alpaca price as mock defaults. Also add securities by ticker or prepare other ledger events. Handles 'buy shares', 'add the security', and 'continue the buy'. No broker orders.",
                "required_inputs": ["account_reference", "requested_action"],
                "tools": ["sma_list_accounts", "sma_list_sleeves", "sma_get_sleeve", "sma_find_securities",
                          "sma_lookup_equity_symbol", "sma_lookup_security_price", "sma_import_equity", "sma_post_transaction"],
                "instructions": [
                    "Resolve the account and sleeve; verify they are active for a new posting. Keep terms already supplied when the user asks to continue an earlier buy.",
                    "For a mock buy, use sma_propose_equity_buy with the account, sleeve, ticker and quantity. Omit date, price and fees unless the user supplied them. Let the server look up the security and fill in missing terms before confirmation.",
                    "If the buy tool reports security_not_registered, or the user explicitly asks to add a ticker, use exact ticker lookup and propose only the import of an active equity. If already registered and the user only asked to add it, report that without proposing a buy. Never use an Alpaca asset ID as a ledger security ID.",
                    "If the mock buy tool asks for a manual price, ask for a price rather than using an earlier quote from chat.",
                    "For other events and actual fills, collect missing required terms instead of guessing. For ticker-based postings, use sma_find_securities to resolve the ledger ID and ask if ambiguous. Do not post against an archived security. Posting never routes a broker order."
                ]
            }$definition$::jsonb),
            ('ledger.reverse_transaction', 1, $definition$
            {
                "schema_version": 1,
                "description": "Look up a ledger event and propose reversing it.",
                "required_inputs": ["account_reference", "transaction_reference", "reason"],
                "tools": ["sma_list_accounts", "sma_list_transactions", "sma_get_transaction", "sma_reverse_transaction"],
                "instructions": [
                    "Look up the original transaction and ask for the reason if missing.",
                    "A reversal does not delete the original transaction. Do not claim it committed before confirmation."
                ]
            }$definition$::jsonb),
            ('portfolio.manage_models', 1, $definition$
            {
                "schema_version": 1,
                "description": "Review model families and target allocations; create, edit, archive, or publish a model version.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_models", "sma_get_model", "sma_list_model_versions", "sma_get_model_version",
                          "sma_create_model", "sma_update_model", "sma_create_model_version",
                          "sma_update_model_version", "sma_publish_model_version",
                          "sma_list_accounts", "sma_find_securities"],
                "instructions": [
                    "Resolve model families and versions before proposing a change. Ask if a match is ambiguous.",
                    "Use a registered ledger security UUID, never a ticker or an Alpaca asset ID, in each security allocation. Resolve tickers within an account context.",
                    "Use decimal fractions for weights and tolerances. Publishing requires an explicit cash allocation and weights totaling 1. Do not invent missing allocations or tolerances.",
                    "Draft edits replace all allocations and need the current version. Publishing is a separate confirmation, does not assign a model and does not trade."
                ]
            }$definition$::jsonb),
            ('portfolio.manage_models', 2, $definition$
            {
                "schema_version": 1,
                "description": "Review, create, or archive target models; continue defining allocations on an existing model, edit its drafts, or publish a version.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_models", "sma_get_model", "sma_list_model_versions", "sma_get_model_version",
                          "sma_create_model", "sma_update_model", "sma_create_model_version",
                          "sma_update_model_version", "sma_publish_model_version",
                          "sma_list_accounts", "sma_find_securities_by_symbols"],
                "instructions": [
                    "When the user asks to continue defining a model, keep the name, weights, tolerance, and account the user supplied. Resolve the existing model by name; do not propose creating another model. If the model is missing or ambiguous, explain that before proposing anything.",
                    "Resolve all allocation tickers together with sma_find_securities_by_symbols using the selected or named account. Use only a verified registered ledger ID. If any ticker is missing, ambiguous, or has_more is true, stop and identify what must be resolved. Do not silently drop positions.",
                    "Use decimal fractions for weights and tolerances. If the user assigns the remainder to a named asset, apply it using the supplied weights. Publishing requires an explicit cash allocation and weights totaling 1.",
                    "Draft edits replace all allocations and need the current version. Propose only the requested draft change; publishing is a separate confirmation and does not assign the model or trade."
                ]
            }$definition$::jsonb),
            ('portfolio.manage_models', 3, $definition$
            {
                "schema_version": 1,
                "description": "Review, create, or archive target models; continue defining allocations on an existing model, edit its drafts, or publish a version. Resolve or import missing tickers directly through the securities catalog.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_models", "sma_get_model", "sma_list_model_versions", "sma_get_model_version",
                          "sma_create_model", "sma_update_model", "sma_create_model_version",
                          "sma_update_model_version", "sma_publish_model_version",
                          "sma_find_catalog_symbols", "sma_lookup_catalog_equity", "sma_import_catalog_equity"],
                "instructions": [
                    "When continuing a model, keep the name, weights, and tolerance the user supplied. Resolve the existing model; do not propose creating another one.",
                    "Resolve all allocation tickers together with sma_find_catalog_symbols. Do not ask for an account. Use only a verified active ledger security UUID. Ask about ambiguous results and never silently omit an allocation.",
                    "For a missing ticker, look up the exact symbol on Alpaca with sma_lookup_catalog_equity. For an active exact match, propose only sma_import_catalog_equity for confirmation. After confirmation, resolve the catalog IDs again when the user asks to continue. Never use an Alpaca asset ID as a model allocation ID.",
                    "Use decimal fractions for weights and tolerances. Apply a remainder only as directed by the user. Publishing requires an explicit cash allocation and weights totaling 1.",
                    "Draft edits replace all allocations and need the current version. Publishing is a separate confirmation and does not assign the model or trade."
                ]
            }$definition$::jsonb),
            ('portfolio.manage_catalog', 1, $definition$
            {
                "schema_version": 1,
                "description": "Browse the tenant securities catalog, look up or import an equity from Alpaca, edit security metadata, or archive and reactivate a catalog entry without an account.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_catalog_securities", "sma_find_catalog_symbols", "sma_get_catalog_security",
                          "sma_lookup_catalog_equity", "sma_import_catalog_equity", "sma_update_catalog_security"],
                "instructions": [
                    "Check the tenant catalog first. No account is needed. Ask about ambiguous ticker matches rather than guessing.",
                    "For a requested import of a missing ticker, look up the exact symbol on Alpaca and propose importing only an active exact match. Import does not trade.",
                    "For metadata updates or archival, read the current catalog version and preserve any fields the user did not ask to change. Archiving requires no open positions and never deletes past references.",
                    "Propose only one change at a time and wait for confirmation."
                ]
            }$definition$::jsonb),
            ('portfolio.configure_account', 1, $definition$
            {
                "schema_version": 1,
                "description": "Review a sleeve's model assignments and account buy restrictions; pin a published model or manage restrictions.",
                "required_inputs": ["account_reference", "requested_action"],
                "tools": ["sma_list_accounts", "sma_list_sleeves", "sma_list_models", "sma_list_model_versions",
                          "sma_list_model_assignments", "sma_assign_model", "sma_find_securities",
                          "sma_list_restrictions", "sma_get_restriction", "sma_create_restriction", "sma_update_restriction"],
                "instructions": [
                    "Use the selected account if requested, or resolve the account and sleeve by unambiguous records.",
                    "Pin only a published version of an active model. Explain that reassignment does not trade and does not follow future publications automatically.",
                    "Restrictions are account-wide and buy-only. Use a ledger security UUID for SECURITY; use a canonical code for SECTOR or ESG_TAG.",
                    "Read the current restriction version before proposing an edit or status change. Confirm only one change at a time."
                ]
            }$definition$::jsonb),
            ('portfolio.review_drift', 1, $definition$
            {
                "schema_version": 1,
                "description": "Read current priced account NAV, sleeve allocations, model drift, and the effect of buy restrictions.",
                "required_inputs": ["account_reference"],
                "tools": ["sma_list_accounts", "sma_get_drift"],
                "instructions": [
                    "Resolve the requested account and call sma_get_drift. Never substitute ledger cost basis or old quotes for NAV.",
                    "Distinguish pinned master weights from effective targets. Report the ledger version and price snapshot time, and call out unassigned, zero-NAV, restrgit push origin mainicted, and unmodeled positions."
                ]
            }$definition$::jsonb),
            ('portfolio.preview_rebalance', 1, $definition$
            {
                "schema_version": 1,
                "description": "Request a saved rebalance simulation, with optional hypothetical cash flows, or review an existing rebalance proposal. Does not route orders.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_accounts", "sma_preview_rebalance", "sma_get_rebalance_proposal"],
                "instructions": [
                    "Resolve requested accounts. Collect the lot method (FIFO, LIFO or HIFO) before proposing a new simulation. Only include explicitly requested hypothetical cash flows as signed decimal strings.",
                    "Saving a simulation requires confirmation. Never post cash, trade, or route orders to support a simulation.",
                    "When reviewing a saved proposal, use its exact ID from the user or a confirmed system message. Report expiry, unresolved constraints and compliance not evaluated. Never call it executable."
                ]
            }$definition$::jsonb),
            ('portfolio.paper_orders', 1, $definition$
            {
                "schema_version": 1,
                "description": "Review local paper order batches, request independent approval, submit or cancel an approved batch, and review or record simulated fills. No real orders.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_paper_batches", "sma_get_paper_batch", "sma_list_paper_fills", "sma_reconcile_paper_batch",
                          "sma_request_paper_approval", "sma_decide_paper_approval", "sma_submit_paper_batch",
                          "sma_acknowledge_paper_batch", "sma_cancel_paper_batch", "sma_record_paper_fill"],
                "instructions": [
                    "This is local paper trading only. Never describe a paper batch or fill as a real trade, and never invoke manual ledger posting as a substitute.",
                    "Accept exact saved proposal IDs for an approval request or submission. If the user has not already reviewed the batch, read it and show the trades in a read-only turn before proposing approval or rejection. The requester cannot approve their own batch.",
                    "One confirmed operation per turn. Do not combine approval, submission, simulator acknowledgement or a fill. Never invoke a write without an explicit user request.",
                    "For a fill, resolve its block and collect the exact quantity, unit price, and fees from the user; zero fees if omitted. Do not invent economics or replay a prior fill without a new request.",
                    "Read back uncertain statuses. Explain any reconciliation mismatch; do not make manual ledger corrections."
                ]
            }$definition$::jsonb),
            ('portfolio.paper_orders', 2, $definition$
            {
                "schema_version": 1,
                "description": "Review and act on local paper orders and simulated fills, with household checks for taxable trading. No real orders.",
                "required_inputs": ["requested_action"],
                "tools": ["sma_list_paper_batches", "sma_get_paper_batch", "sma_list_paper_fills", "sma_reconcile_paper_batch",
                          "sma_request_paper_approval", "sma_decide_paper_approval", "sma_submit_paper_batch",
                          "sma_acknowledge_paper_batch", "sma_cancel_paper_batch", "sma_record_paper_fill"],
                "instructions": [
                    "This is local paper trading only. Never describe a paper batch or fill as a real trade, and never invoke manual ledger posting as a substitute.",
                    "Accept exact saved proposal IDs for an approval request or submission. If the user has not already reviewed the batch, read it and show the trades in a read-only turn before proposing approval or rejection. The requester cannot approve their own batch.",
                    "One confirmed operation per turn. Do not combine approval, submission, simulator acknowledgement or a fill. Never invoke a write without an explicit user request.",
                    "For a fill, resolve its block and collect the exact quantity, unit price, and fees from the user; zero fees if omitted. Do not invent economics or replay a prior fill without a new request.",
                    "Taxable accounts must belong to a household and pass the configured cap on positive realized lot gains and same-security wash-sale checks across linked accounts. Report policy failures; never suggest bypassing a guard, changing tax status, or using manual ledger posting instead. These checks are not tax reporting and do not cover outside trades or equivalent securities.",
                    "Read back uncertain statuses. Explain any reconciliation mismatch; do not make manual ledger corrections."
                ]
            }$definition$::jsonb)
        ), shipped_definitions as (
            select skill_key, definition from definitions
            union all
            -- The original API installer also shipped v1 with this shorter description.
            select skill_key, jsonb_set(definition, '{description}',
                to_jsonb('Prepare a deposit, withdrawal, dividend, buy or sell ledger event.'::text))
            from definitions where skill_key = 'ledger.post_transaction' and seed_version = 1
        ), releases as (
            select distinct on (d.skill_key) d.*,
                   array(select k.definition from shipped_definitions k where k.skill_key = d.skill_key) as known_definitions
            from definitions d order by d.skill_key, d.seed_version desc
        ), tenants as (
            select tenant_id from core.account
            union select tenant_id from core.ai_discussion
            union select tenant_id from core.skill
        )
        select t.tenant_id, r.*
        from tenants t cross join releases r
        order by t.tenant_id, r.skill_key
    loop
        insert into core.skill (tenant_id, skill_key) values (target.tenant_id, target.skill_key)
        on conflict (tenant_id, skill_key) do nothing returning id into skill_uuid;
        next_revision := target.seed_version;
        if not found then
            select s.id, s.current_revision into skill_uuid, active_revision
            from core.skill s where s.tenant_id = target.tenant_id and s.skill_key = target.skill_key
            for update;
            if active_revision is null then
                continue;
            end if;

            select r.revision, r.seed_version into latest
            from core.skill_revision r where r.tenant_id = target.tenant_id and r.skill_id = skill_uuid
            order by r.revision desc limit 1;
            if latest.revision <> active_revision or latest.seed_version >= target.seed_version then
                continue;
            end if;

            -- Adopt old API-installed defaults only when the entire history matches shipped definitions.
            if latest.seed_version is null and exists (
                select 1 from core.skill_revision r where r.tenant_id = target.tenant_id and r.skill_id = skill_uuid
                and (r.seed_version is not null or not (r.definition = any (target.known_definitions)))
            ) then
                continue;
            end if;
            next_revision := greatest(latest.revision + 1, target.seed_version);
        end if;

        insert into core.skill_revision (tenant_id, skill_id, revision, definition, published_by, seed_version)
        values (target.tenant_id, skill_uuid, next_revision, target.definition, 'system:skills-seed', target.seed_version);
        update core.skill set current_revision = next_revision where tenant_id = target.tenant_id and id = skill_uuid;
    end loop;
end;
$seed$;
