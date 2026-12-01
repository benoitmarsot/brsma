-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'household_pkey') THEN
        ALTER TABLE core.household ADD CONSTRAINT household_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'account_pkey') THEN
        ALTER TABLE core.account ADD CONSTRAINT account_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sleeve_pkey') THEN
        ALTER TABLE core.sleeve ADD CONSTRAINT sleeve_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'security_pkey') THEN
        ALTER TABLE core.security ADD CONSTRAINT security_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'restriction_pkey') THEN
        ALTER TABLE core.restriction ADD CONSTRAINT restriction_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_pkey') THEN
        ALTER TABLE core.model ADD CONSTRAINT model_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_version_pkey') THEN
        ALTER TABLE core.model_version ADD CONSTRAINT model_version_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_allocation_pkey') THEN
        ALTER TABLE core.model_allocation ADD CONSTRAINT model_allocation_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_assignment_pkey') THEN
        ALTER TABLE core.model_assignment ADD CONSTRAINT model_assignment_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'rebalance_proposal_pkey') THEN
        ALTER TABLE core.rebalance_proposal ADD CONSTRAINT rebalance_proposal_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'rebalance_proposal_tenant_uk') THEN
        ALTER TABLE core.rebalance_proposal ADD CONSTRAINT rebalance_proposal_tenant_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'paper_order_transaction_uk') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT paper_order_transaction_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ledger_transaction_pkey') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cash_entry_pkey') THEN
        ALTER TABLE core.cash_entry ADD CONSTRAINT cash_entry_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cash_balance_pkey') THEN
        ALTER TABLE core.cash_balance ADD CONSTRAINT cash_balance_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'holding_pkey') THEN
        ALTER TABLE core.holding ADD CONSTRAINT holding_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tax_lot_pkey') THEN
        ALTER TABLE core.tax_lot ADD CONSTRAINT tax_lot_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lot_disposal_pkey') THEN
        ALTER TABLE core.lot_disposal ADD CONSTRAINT lot_disposal_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'idempotency_key_pkey') THEN
        ALTER TABLE core.idempotency_key ADD CONSTRAINT idempotency_key_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'audit_event_pkey') THEN
        ALTER TABLE core.audit_event ADD CONSTRAINT audit_event_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ai_discussion_pkey') THEN
        ALTER TABLE core.ai_discussion ADD CONSTRAINT ai_discussion_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ai_message_pkey') THEN
        ALTER TABLE core.ai_message ADD CONSTRAINT ai_message_pkey PRIMARY KEY (id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'core.skill'::regclass
                   AND conname = 'skill_pkey') THEN
        ALTER TABLE core.skill ADD CONSTRAINT skill_pkey PRIMARY KEY (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'core.skill'::regclass
                   AND conname = 'skill_key_uk') THEN
        ALTER TABLE core.skill ADD CONSTRAINT skill_key_uk UNIQUE (tenant_id, skill_key);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'core.skill_revision'::regclass
                   AND conname = 'skill_revision_pkey') THEN
        ALTER TABLE core.skill_revision ADD CONSTRAINT skill_revision_pkey PRIMARY KEY (tenant_id, skill_id, revision);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ai_discussion_owner_uk') THEN
        ALTER TABLE core.ai_discussion ADD CONSTRAINT ai_discussion_owner_uk
            UNIQUE (tenant_id, owner_subject, id);
    END IF;

    -- Composite ownership keys: targets for tenant/account/sleeve-scoped foreign keys
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'household_tenant_uk') THEN
        ALTER TABLE core.household ADD CONSTRAINT household_tenant_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'account_tenant_uk') THEN
        ALTER TABLE core.account ADD CONSTRAINT account_tenant_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sleeve_owner_uk') THEN
        ALTER TABLE core.sleeve ADD CONSTRAINT sleeve_owner_uk UNIQUE (tenant_id, account_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'security_tenant_uk') THEN
        ALTER TABLE core.security ADD CONSTRAINT security_tenant_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_tenant_uk') THEN
        ALTER TABLE core.model ADD CONSTRAINT model_tenant_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_version_tenant_uk') THEN
        ALTER TABLE core.model_version ADD CONSTRAINT model_version_tenant_uk UNIQUE (tenant_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ledger_transaction_owner_uk') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_owner_uk
            UNIQUE (tenant_id, account_id, sleeve_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.ledger_transaction'::regclass
                     AND conname = 'ledger_transaction_account_uk') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_account_uk
            UNIQUE (tenant_id, account_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tax_lot_owner_uk') THEN
        ALTER TABLE core.tax_lot ADD CONSTRAINT tax_lot_owner_uk
            UNIQUE (tenant_id, account_id, sleeve_id, id);
    END IF;
END $$;
