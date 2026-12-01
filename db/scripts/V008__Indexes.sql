-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

CREATE INDEX IF NOT EXISTS paper_order_tenant_created ON core.paper_order_batch(tenant_id, created_at, id);
CREATE UNIQUE INDEX IF NOT EXISTS paper_order_open_approval ON core.paper_order_batch(tenant_id, created_by, proposal_ids)
    WHERE state IN ('CREATED', 'APPROVED');
CREATE INDEX IF NOT EXISTS paper_fill_batch_created ON core.paper_order_fill(tenant_id, batch_id, created_at, id);


-- Indexes should use IF NOT EXISTS to ensure idempotency
CREATE INDEX IF NOT EXISTS household_tenant_created ON core.household(tenant_id, created_at, id);

CREATE INDEX IF NOT EXISTS account_tenant_created ON core.account(tenant_id, created_at, id);
CREATE INDEX IF NOT EXISTS account_household ON core.account(tenant_id, household_id) WHERE household_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS account_external_reference ON core.account(tenant_id, external_reference)
    WHERE external_reference IS NOT NULL;

CREATE INDEX IF NOT EXISTS sleeve_account_created ON core.sleeve(tenant_id, account_id, created_at, id);
CREATE UNIQUE INDEX IF NOT EXISTS sleeve_account_default ON core.sleeve(account_id) WHERE is_default;

CREATE INDEX IF NOT EXISTS security_tenant_created ON core.security(tenant_id, created_at, id);
CREATE INDEX IF NOT EXISTS security_tenant_symbol ON core.security(tenant_id, symbol);
CREATE UNIQUE INDEX IF NOT EXISTS security_tenant_alpaca_asset ON core.security(tenant_id, alpaca_asset_id)
    WHERE alpaca_asset_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS restriction_account_created ON core.restriction(tenant_id, account_id, created_at, id);

CREATE INDEX IF NOT EXISTS model_tenant_created ON core.model(tenant_id, created_at, id);
CREATE INDEX IF NOT EXISTS model_version_model_created ON core.model_version(tenant_id, model_id, created_at, id);
CREATE INDEX IF NOT EXISTS model_allocation_version ON core.model_allocation(model_version_id);
CREATE UNIQUE INDEX IF NOT EXISTS model_allocation_cash ON core.model_allocation(model_version_id)
    WHERE asset_type = 'CASH';

CREATE INDEX IF NOT EXISTS model_assignment_sleeve_assigned ON core.model_assignment(tenant_id, sleeve_id, assigned_at);
CREATE INDEX IF NOT EXISTS model_assignment_model_version ON core.model_assignment(model_version_id);
CREATE UNIQUE INDEX IF NOT EXISTS model_assignment_current ON core.model_assignment(sleeve_id)
    WHERE superseded_at IS NULL;

CREATE INDEX IF NOT EXISTS ledger_transaction_account_created ON core.ledger_transaction(tenant_id, account_id, created_at, id);
CREATE INDEX IF NOT EXISTS ledger_transaction_account_trade_date ON core.ledger_transaction(tenant_id, account_id, trade_date);
CREATE INDEX IF NOT EXISTS ledger_transaction_sleeve_type ON core.ledger_transaction(tenant_id, account_id, sleeve_id, type);
CREATE INDEX IF NOT EXISTS ledger_transaction_security ON core.ledger_transaction(tenant_id, security_id)
    WHERE security_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ledger_transaction_wash_window
    ON core.ledger_transaction(tenant_id, security_id, trade_date) WHERE type IN ('BUY', 'SELL');
CREATE UNIQUE INDEX IF NOT EXISTS ledger_transaction_external_event ON core.ledger_transaction(tenant_id, source, external_event_id)
    WHERE external_event_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ledger_transaction_reverses ON core.ledger_transaction(reverses_id)
    WHERE reverses_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS cash_entry_transaction ON core.cash_entry(transaction_id);
CREATE INDEX IF NOT EXISTS cash_entry_sleeve ON core.cash_entry(tenant_id, account_id, sleeve_id);

CREATE INDEX IF NOT EXISTS holding_security ON core.holding(tenant_id, security_id);
CREATE INDEX IF NOT EXISTS holding_account_created ON core.holding(tenant_id, account_id, created_at, id)
    WHERE quantity > 0;

CREATE INDEX IF NOT EXISTS tax_lot_account_created ON core.tax_lot(tenant_id, account_id, created_at, id);
CREATE INDEX IF NOT EXISTS tax_lot_open ON core.tax_lot(tenant_id, account_id, sleeve_id, security_id, acquired_date, created_at, id)
    WHERE remaining_quantity > 0;
CREATE INDEX IF NOT EXISTS tax_lot_opening_transaction ON core.tax_lot(opening_transaction_id);

CREATE INDEX IF NOT EXISTS lot_disposal_tax_lot ON core.lot_disposal(tax_lot_id);
CREATE INDEX IF NOT EXISTS lot_disposal_lot_created
    ON core.lot_disposal(tenant_id, account_id, tax_lot_id, created_at, id);
CREATE INDEX IF NOT EXISTS lot_disposal_sell_transaction ON core.lot_disposal(sell_transaction_id);

CREATE INDEX IF NOT EXISTS idempotency_key_expires ON core.idempotency_key(expires_at) WHERE expires_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS audit_event_account_created ON core.audit_event(tenant_id, account_id, created_at, id)
    WHERE account_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS audit_event_resource ON core.audit_event(tenant_id, resource_type, resource_id);

CREATE INDEX IF NOT EXISTS ai_discussion_owner_created
    ON core.ai_discussion(tenant_id, owner_subject, created_at, id);
CREATE INDEX IF NOT EXISTS ai_discussion_owner_favorites
    ON core.ai_discussion(tenant_id, owner_subject, created_at, id) WHERE favorite;
CREATE INDEX IF NOT EXISTS ai_message_discussion_created
    ON core.ai_message(tenant_id, owner_subject, discussion_id, created_at, id);

-- For constraints, we should check if they exist before adding
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'household_version_ck') THEN
        ALTER TABLE core.household ADD CONSTRAINT household_version_ck CHECK (version > 0);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'account_ck') THEN
        ALTER TABLE core.account ADD CONSTRAINT account_ck
            CHECK (base_currency = 'USD' AND ledger_version >= 0 AND version > 0);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sleeve_version_ck') THEN
        ALTER TABLE core.sleeve ADD CONSTRAINT sleeve_version_ck CHECK (version > 0);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'security_ck') THEN
        ALTER TABLE core.security ADD CONSTRAINT security_ck
            CHECK (quantity_increment > 0 AND version > 0);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'restriction_version_ck') THEN
        ALTER TABLE core.restriction ADD CONSTRAINT restriction_version_ck CHECK (version > 0);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_version_ck') THEN
        ALTER TABLE core.model ADD CONSTRAINT model_version_ck CHECK (version > 0);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_version_number_uk') THEN
        ALTER TABLE core.model_version ADD CONSTRAINT model_version_number_uk UNIQUE (model_id, version_number);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_version_state_ck') THEN
        ALTER TABLE core.model_version ADD CONSTRAINT model_version_state_ck
            CHECK (
                version_number > 0
                AND version > 0
                AND ((state = 'PUBLISHED') = (published_at IS NOT NULL))
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_allocation_security_uk') THEN
        ALTER TABLE core.model_allocation ADD CONSTRAINT model_allocation_security_uk
            UNIQUE (model_version_id, security_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_allocation_ck') THEN
        ALTER TABLE core.model_allocation ADD CONSTRAINT model_allocation_ck
            CHECK (
                target_weight BETWEEN 0 AND 1
                AND tolerance BETWEEN 0 AND 1
                AND ((asset_type = 'CASH' AND security_id IS NULL)
                  OR (asset_type = 'SECURITY' AND security_id IS NOT NULL))
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'model_assignment_ck') THEN
        ALTER TABLE core.model_assignment ADD CONSTRAINT model_assignment_ck
            CHECK (
                minimum_cash_amount >= 0
                AND minimum_cash_weight BETWEEN 0 AND 1
                AND (superseded_at IS NULL OR superseded_at >= assigned_at)
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.security'::regclass AND conname = 'security_increment_finite_ck') THEN
        ALTER TABLE core.security ADD CONSTRAINT security_increment_finite_ck
            CHECK (quantity_increment < 'NaN'::numeric);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ledger_transaction_ledger_version_uk') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_ledger_version_uk
            UNIQUE (tenant_id, account_id, ledger_version);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ledger_transaction_values_ck') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_values_ck
            CHECK (
                ledger_version > 0
                AND fees >= 0
                AND (quantity IS NULL OR quantity > 0)
                AND (unit_price IS NULL OR unit_price > 0)
                AND (amount IS NULL OR amount > 0)
                AND (external_event_id IS NULL OR source IS NOT NULL)
            );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ledger_transaction_type_ck') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_type_ck
            CHECK (
                ((type = 'REVERSAL') = (reverses_id IS NOT NULL))
                AND (type IN ('BUY', 'SELL') OR fees = 0)
                AND (type = 'SELL' OR lot_method IS NULL)
                AND CASE type
                    WHEN 'DEPOSIT' THEN amount IS NOT NULL AND security_id IS NULL
                        AND quantity IS NULL AND unit_price IS NULL
                    WHEN 'WITHDRAWAL' THEN amount IS NOT NULL AND security_id IS NULL
                        AND quantity IS NULL AND unit_price IS NULL
                    WHEN 'DIVIDEND' THEN amount IS NOT NULL AND security_id IS NOT NULL
                        AND quantity IS NULL AND unit_price IS NULL
                    WHEN 'BUY' THEN security_id IS NOT NULL AND quantity IS NOT NULL
                        AND unit_price IS NOT NULL
                    WHEN 'SELL' THEN security_id IS NOT NULL AND quantity IS NOT NULL
                        AND unit_price IS NOT NULL AND lot_method IS NOT NULL
                        AND fees <= quantity * unit_price
                    WHEN 'REVERSAL' THEN reason IS NOT NULL
                END
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.ledger_transaction'::regclass AND conname = 'ledger_transaction_finite_ck') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_finite_ck
            CHECK (
                fees < 'NaN'::numeric
                AND (quantity IS NULL OR quantity < 'NaN'::numeric)
                AND (unit_price IS NULL OR unit_price < 'NaN'::numeric)
                AND (amount IS NULL OR amount < 'NaN'::numeric)
            );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.ledger_transaction'::regclass
                     AND conname = 'ledger_transaction_optional_fields_ck') THEN
        ALTER TABLE core.ledger_transaction ADD CONSTRAINT ledger_transaction_optional_fields_ck
            CHECK (
                (type NOT IN ('BUY', 'SELL', 'REVERSAL') OR amount IS NULL)
                AND (type <> 'REVERSAL' OR (
                    quantity IS NULL AND unit_price IS NULL AND external_event_id IS NULL
                    AND length(btrim(reason)) > 0 AND reverses_id <> id
                ))
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cash_entry_ck') THEN
        ALTER TABLE core.cash_entry ADD CONSTRAINT cash_entry_ck
            CHECK (signed_amount <> 0 AND currency = 'USD');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.cash_entry'::regclass AND conname = 'cash_entry_finite_ck') THEN
        ALTER TABLE core.cash_entry ADD CONSTRAINT cash_entry_finite_ck CHECK (signed_amount < 'NaN'::numeric);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cash_balance_sleeve_uk') THEN
        ALTER TABLE core.cash_balance ADD CONSTRAINT cash_balance_sleeve_uk
            UNIQUE (tenant_id, account_id, sleeve_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cash_balance_ck') THEN
        ALTER TABLE core.cash_balance ADD CONSTRAINT cash_balance_ck CHECK (balance >= 0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.cash_balance'::regclass AND conname = 'cash_balance_finite_ck') THEN
        ALTER TABLE core.cash_balance ADD CONSTRAINT cash_balance_finite_ck CHECK (balance < 'NaN'::numeric);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'holding_security_uk') THEN
        ALTER TABLE core.holding ADD CONSTRAINT holding_security_uk
            UNIQUE (tenant_id, account_id, sleeve_id, security_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'holding_ck') THEN
        ALTER TABLE core.holding ADD CONSTRAINT holding_ck
            CHECK (quantity >= 0 AND adjusted_cost_basis >= 0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.holding'::regclass AND conname = 'holding_finite_ck') THEN
        ALTER TABLE core.holding ADD CONSTRAINT holding_finite_ck
            CHECK (
                quantity < 'NaN'::numeric AND adjusted_cost_basis < 'NaN'::numeric
                AND (quantity > 0 OR adjusted_cost_basis = 0)
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tax_lot_ck') THEN
        ALTER TABLE core.tax_lot ADD CONSTRAINT tax_lot_ck
            CHECK (
                original_quantity > 0
                AND remaining_quantity BETWEEN 0 AND original_quantity
                AND original_cost_basis >= 0
                AND remaining_cost_basis BETWEEN 0 AND original_cost_basis
                AND (remaining_quantity > 0 OR remaining_cost_basis = 0)
            );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.tax_lot'::regclass AND conname = 'tax_lot_finite_ck') THEN
        ALTER TABLE core.tax_lot ADD CONSTRAINT tax_lot_finite_ck
            CHECK (
                original_quantity < 'NaN'::numeric AND remaining_quantity < 'NaN'::numeric
                AND original_cost_basis < 'NaN'::numeric AND remaining_cost_basis < 'NaN'::numeric
            );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.tax_lot'::regclass AND conname = 'tax_lot_buy_uk') THEN
        ALTER TABLE core.tax_lot ADD CONSTRAINT tax_lot_buy_uk UNIQUE (opening_transaction_id);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lot_disposal_lot_uk') THEN
        ALTER TABLE core.lot_disposal ADD CONSTRAINT lot_disposal_lot_uk
            UNIQUE (sell_transaction_id, tax_lot_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lot_disposal_ck') THEN
        ALTER TABLE core.lot_disposal ADD CONSTRAINT lot_disposal_ck
            CHECK (
                quantity > 0
                AND basis_removed >= 0
                AND net_proceeds >= 0
                AND realized_gain_loss = net_proceeds - basis_removed
            );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.lot_disposal'::regclass AND conname = 'lot_disposal_finite_ck') THEN
        ALTER TABLE core.lot_disposal ADD CONSTRAINT lot_disposal_finite_ck
            CHECK (
                quantity < 'NaN'::numeric AND basis_removed < 'NaN'::numeric
                AND net_proceeds < 'NaN'::numeric AND realized_gain_loss < 'NaN'::numeric
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'idempotency_key_scope_uk') THEN
        ALTER TABLE core.idempotency_key ADD CONSTRAINT idempotency_key_scope_uk
            UNIQUE (tenant_id, principal_id, http_method, request_path, idempotency_key);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'idempotency_key_ck') THEN
        ALTER TABLE core.idempotency_key ADD CONSTRAINT idempotency_key_ck
            CHECK (
                (status = 'COMPLETED') = (completed_at IS NOT NULL AND response_status IS NOT NULL)
                AND (is_financial OR expires_at IS NOT NULL)
            );
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'audit_event_changes_ck') THEN
        ALTER TABLE core.audit_event ADD CONSTRAINT audit_event_changes_ck
            CHECK (jsonb_typeof(changes) = 'object');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'core.audit_event'::regclass AND conname = 'audit_event_transaction_has_account_ck') THEN
        ALTER TABLE core.audit_event ADD CONSTRAINT audit_event_transaction_has_account_ck
            CHECK (transaction_id IS NULL OR account_id IS NOT NULL);
    END IF;
END $$;
