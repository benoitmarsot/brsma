-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

-- Composite keys keep every reference within the same tenant (and account/sleeve where relevant).
-- No cascades: business rows are archived, never physically deleted.
DO $$
BEGIN
    raise notice 'Create Foreign keys:';

    if not exists (select 1 from pg_constraint where conname = 'ai_message_fk_discussion') then
        alter table core.ai_message add constraint ai_message_fk_discussion
            foreign key (tenant_id, owner_subject, discussion_id)
            references core.ai_discussion(tenant_id, owner_subject, id);
    end if;

    if not exists (select 1 from pg_constraint where conrelid = 'core.skill_revision'::regclass
                   and conname = 'skill_revision_fk_skill') then
        alter table core.skill_revision add constraint skill_revision_fk_skill
            foreign key (tenant_id, skill_id) references core.skill(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conrelid = 'core.skill'::regclass
                   and conname = 'skill_fk_current_revision') then
        alter table core.skill add constraint skill_fk_current_revision
            foreign key (tenant_id, id, current_revision)
            references core.skill_revision(tenant_id, skill_id, revision);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'account_fk_household') then
        alter table core.account add constraint account_fk_household
            foreign key (tenant_id, household_id) references core.household(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'sleeve_fk_account') then
        alter table core.sleeve add constraint sleeve_fk_account
            foreign key (tenant_id, account_id) references core.account(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'restriction_fk_account') then
        alter table core.restriction add constraint restriction_fk_account
            foreign key (tenant_id, account_id) references core.account(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'model_version_fk_model') then
        alter table core.model_version add constraint model_version_fk_model
            foreign key (tenant_id, model_id) references core.model(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'model_allocation_fk_model_version') then
        alter table core.model_allocation add constraint model_allocation_fk_model_version
            foreign key (tenant_id, model_version_id) references core.model_version(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'model_allocation_fk_security') then
        alter table core.model_allocation add constraint model_allocation_fk_security
            foreign key (tenant_id, security_id) references core.security(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'model_assignment_fk_sleeve') then
        alter table core.model_assignment add constraint model_assignment_fk_sleeve
            foreign key (tenant_id, account_id, sleeve_id) references core.sleeve(tenant_id, account_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'model_assignment_fk_model_version') then
        alter table core.model_assignment add constraint model_assignment_fk_model_version
            foreign key (tenant_id, model_version_id) references core.model_version(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'rebalance_proposal_fk_account') then
        alter table core.rebalance_proposal add constraint rebalance_proposal_fk_account
            foreign key (tenant_id, account_id) references core.account(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'paper_order_reservation_account_fk') then
        alter table core.paper_order_reservation add constraint paper_order_reservation_account_fk
            foreign key (tenant_id, account_id) references core.account(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'paper_order_claim_proposal_fk') then
        alter table core.paper_order_claim add constraint paper_order_claim_proposal_fk
            foreign key (tenant_id, proposal_id) references core.rebalance_proposal(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'paper_order_posting_transaction_fk') then
        alter table core.paper_order_posting add constraint paper_order_posting_transaction_fk
            foreign key (tenant_id, transaction_id) references core.ledger_transaction(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'ledger_transaction_fk_sleeve') then
        alter table core.ledger_transaction add constraint ledger_transaction_fk_sleeve
            foreign key (tenant_id, account_id, sleeve_id) references core.sleeve(tenant_id, account_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'ledger_transaction_fk_security') then
        alter table core.ledger_transaction add constraint ledger_transaction_fk_security
            foreign key (tenant_id, security_id) references core.security(tenant_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'ledger_transaction_fk_reverses') then
        alter table core.ledger_transaction add constraint ledger_transaction_fk_reverses
            foreign key (tenant_id, account_id, sleeve_id, reverses_id)
            references core.ledger_transaction(tenant_id, account_id, sleeve_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'cash_entry_fk_transaction') then
        alter table core.cash_entry add constraint cash_entry_fk_transaction
            foreign key (tenant_id, account_id, sleeve_id, transaction_id)
            references core.ledger_transaction(tenant_id, account_id, sleeve_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'cash_balance_fk_sleeve') then
        alter table core.cash_balance add constraint cash_balance_fk_sleeve
            foreign key (tenant_id, account_id, sleeve_id) references core.sleeve(tenant_id, account_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'holding_fk_sleeve') then
        alter table core.holding add constraint holding_fk_sleeve
            foreign key (tenant_id, account_id, sleeve_id) references core.sleeve(tenant_id, account_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'holding_fk_security') then
        alter table core.holding add constraint holding_fk_security
            foreign key (tenant_id, security_id) references core.security(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'tax_lot_fk_opening_transaction') then
        alter table core.tax_lot add constraint tax_lot_fk_opening_transaction
            foreign key (tenant_id, account_id, sleeve_id, opening_transaction_id)
            references core.ledger_transaction(tenant_id, account_id, sleeve_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'tax_lot_fk_security') then
        alter table core.tax_lot add constraint tax_lot_fk_security
            foreign key (tenant_id, security_id) references core.security(tenant_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'lot_disposal_fk_sell_transaction') then
        alter table core.lot_disposal add constraint lot_disposal_fk_sell_transaction
            foreign key (tenant_id, account_id, sleeve_id, sell_transaction_id)
            references core.ledger_transaction(tenant_id, account_id, sleeve_id, id);
    end if;
    if not exists (select 1 from pg_constraint where conname = 'lot_disposal_fk_tax_lot') then
        alter table core.lot_disposal add constraint lot_disposal_fk_tax_lot
            foreign key (tenant_id, account_id, sleeve_id, tax_lot_id)
            references core.tax_lot(tenant_id, account_id, sleeve_id, id);
    end if;

    if not exists (select 1 from pg_constraint where conname = 'audit_event_fk_account') then
        alter table core.audit_event add constraint audit_event_fk_account
            foreign key (tenant_id, account_id) references core.account(tenant_id, id);
    end if;
    -- Older installs reference the transaction ID alone. Replace that FK once.
    if exists (select 1 from pg_constraint
               where conrelid = 'core.audit_event'::regclass and conname = 'audit_event_fk_transaction'
                 and contype = 'f' and cardinality(conkey) = 1) then
        alter table core.audit_event drop constraint audit_event_fk_transaction;
    end if;
    if not exists (select 1 from pg_constraint
                   where conrelid = 'core.audit_event'::regclass and conname = 'audit_event_fk_transaction') then
        alter table core.audit_event add constraint audit_event_fk_transaction
            foreign key (tenant_id, account_id, transaction_id)
            references core.ledger_transaction(tenant_id, account_id, id);
    end if;
END $$;
