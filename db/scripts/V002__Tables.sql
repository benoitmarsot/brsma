-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

create table if not exists core.household (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    name varchar(200) not null,
    status core.record_status not null default 'ACTIVE',
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.account (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    household_id uuid null,
    external_reference varchar(100) null,
    name varchar(200) not null,
    tax_status core.tax_status not null,
    base_currency char(3) not null default 'USD',
    status core.record_status not null default 'ACTIVE',
    ledger_version bigint not null default 0,
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.sleeve (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    name varchar(200) not null,
    is_default boolean not null default false,
    status core.record_status not null default 'ACTIVE',
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.security (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    alpaca_asset_id uuid null,
    symbol varchar(32) not null,
    name varchar(200) not null,
    asset_class varchar(64) null,
    sector varchar(64) null,
    esg_tags varchar(64)[] not null default '{}',
    quantity_increment numeric(28, 12) not null,
    status core.record_status not null default 'ACTIVE',
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.restriction (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    type core.restriction_type not null,
    value varchar(64) not null,
    scope core.restriction_scope not null default 'BUY_ONLY',
    reason varchar(500) null,
    status core.restriction_status not null default 'ACTIVE',
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.model (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    name varchar(200) not null,
    description varchar(2000) null,
    status core.record_status not null default 'ACTIVE',
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.model_version (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    model_id uuid not null,
    version_number int not null,
    state core.model_version_state not null default 'DRAFT',
    published_at timestamptz null,
    version int not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.model_allocation (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    model_version_id uuid not null,
    asset_type core.allocation_asset_type not null,
    security_id uuid null,
    target_weight numeric(18, 12) not null,
    tolerance numeric(18, 12) not null,
    created_at timestamptz not null default now()
);

create table if not exists core.model_assignment (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    model_version_id uuid not null,
    assigned_at timestamptz not null default now(),
    superseded_at timestamptz null,
    minimum_cash_amount numeric(28, 8) not null default 0,
    minimum_cash_weight numeric(18, 12) not null default 0,
    created_at timestamptz not null default now()
);

create table if not exists core.rebalance_proposal (
    id uuid not null,
    tenant_id uuid not null,
    account_id uuid not null,
    created_by varchar(255) not null,
    created_at timestamptz not null,
    expires_at timestamptz not null,
    proposal jsonb not null
);

create table if not exists core.paper_order_batch (
    tenant_id uuid not null,
    id uuid not null,
    created_by varchar(255) not null,
    approved_by varchar(255),
    created_at timestamptz not null,
    state varchar(24) not null check (state in ('CREATED', 'APPROVED', 'QUEUED', 'SUBMITTED',
        'PARTIALLY_FILLED', 'FILLED', 'REJECTED', 'CANCEL_REQUESTED', 'CANCELLED')),
    proposal_ids uuid[] not null,
    document jsonb not null,
    primary key (tenant_id, id)
);

create table if not exists core.paper_order_claim (
    tenant_id uuid not null,
    proposal_id uuid not null,
    batch_id uuid not null,
    primary key (tenant_id, proposal_id),
    foreign key (tenant_id, batch_id) references core.paper_order_batch(tenant_id, id)
);

create table if not exists core.paper_order_reservation (
    tenant_id uuid not null,
    account_id uuid not null,
    batch_id uuid not null,
    primary key (tenant_id, account_id),
    foreign key (tenant_id, batch_id) references core.paper_order_batch(tenant_id, id)
);

create table if not exists core.paper_order_outbox (
    tenant_id uuid not null,
    batch_id uuid not null,
    state varchar(16) not null check (state in ('PENDING', 'ACKNOWLEDGED', 'CANCELLED')),
    created_at timestamptz not null default now(),
    acknowledged_at timestamptz,
    primary key (tenant_id, batch_id),
    foreign key (tenant_id, batch_id) references core.paper_order_batch(tenant_id, id)
);

create table if not exists core.paper_order_fill (
    tenant_id uuid not null,
    id uuid not null,
    batch_id uuid not null,
    block_id uuid not null,
    created_at timestamptz not null,
    settle_date date not null,
    document jsonb not null,
    primary key (tenant_id, id),
    foreign key (tenant_id, batch_id) references core.paper_order_batch(tenant_id, id)
);

create table if not exists core.paper_order_posting (
    tenant_id uuid not null,
    transaction_id uuid not null,
    fill_id uuid not null,
    settle_date date not null,
    primary key (tenant_id, transaction_id),
    foreign key (tenant_id, fill_id) references core.paper_order_fill(tenant_id, id)
);

create table if not exists core.ledger_transaction (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    type core.transaction_type not null,
    trade_date date not null,
    recorded_at timestamptz not null default now(),
    security_id uuid null,
    quantity numeric(28, 12) null,
    unit_price numeric(28, 12) null,
    amount numeric(28, 8) null,
    fees numeric(28, 8) not null default 0,
    lot_method core.lot_method null,
    source varchar(64) not null default 'API',
    external_event_id varchar(200) null,
    reverses_id uuid null,
    reason varchar(500) null,
    actor_id varchar(200) not null,
    ledger_version bigint not null,
    created_at timestamptz not null default now()
);

create table if not exists core.cash_entry (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    transaction_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    signed_amount numeric(28, 8) not null,
    currency char(3) not null default 'USD',
    created_at timestamptz not null default now()
);

create table if not exists core.cash_balance (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    balance numeric(28, 8) not null default 0,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.holding (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    security_id uuid not null,
    quantity numeric(28, 12) not null default 0,
    adjusted_cost_basis numeric(28, 8) not null default 0,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.tax_lot (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    security_id uuid not null,
    opening_transaction_id uuid not null,
    acquired_date date not null,
    original_quantity numeric(28, 12) not null,
    remaining_quantity numeric(28, 12) not null,
    original_cost_basis numeric(28, 8) not null,
    remaining_cost_basis numeric(28, 8) not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists core.lot_disposal (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    account_id uuid not null,
    sleeve_id uuid not null,
    sell_transaction_id uuid not null,
    tax_lot_id uuid not null,
    quantity numeric(28, 12) not null,
    basis_removed numeric(28, 8) not null,
    net_proceeds numeric(28, 8) not null,
    realized_gain_loss numeric(28, 8) not null,
    holding_period_class core.holding_period_class not null,
    created_at timestamptz not null default now()
);

create table if not exists core.idempotency_key (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    principal_id varchar(200) not null,
    http_method varchar(10) not null,
    request_path varchar(500) not null,
    idempotency_key varchar(200) not null,
    request_hash char(64) not null,
    status core.idempotency_status not null default 'IN_PROGRESS',
    response_status int null,
    response_body jsonb null,
    is_financial boolean not null default false,
    created_at timestamptz not null default now(),
    completed_at timestamptz null,
    expires_at timestamptz null
);

create table if not exists core.audit_event (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    actor_id varchar(200) not null,
    request_id varchar(100) not null,
    resource_type varchar(64) not null,
    resource_id uuid not null,
    account_id uuid null,
    transaction_id uuid null,
    action varchar(64) not null,
    reason varchar(500) null,
    changes jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table if not exists core.ai_discussion (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    owner_subject varchar(200) not null,
    title varchar(80) null,
    favorite boolean not null default false,
    created_at timestamptz not null default now()
);

create table if not exists core.ai_message (
    id uuid not null default gen_random_uuid(),
    tenant_id uuid not null,
    owner_subject varchar(200) not null,
    discussion_id uuid not null,
    role varchar(9) not null constraint ai_message_role_check check (role in ('user', 'assistant', 'system')),
    content text not null check (char_length(content) between 1 and 4000),
    created_at timestamptz not null default clock_timestamp()
);

create table if not exists core.skill (
    tenant_id uuid not null,
    id uuid not null default gen_random_uuid(),
    skill_key varchar(64) not null check (skill_key ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$'),
    current_revision integer null
);

create table if not exists core.skill_revision (
    tenant_id uuid not null,
    skill_id uuid not null,
    revision integer not null check (revision > 0),
    seed_version integer check (seed_version > 0),
    definition jsonb not null check (jsonb_typeof(definition) = 'object'),
    published_by varchar(200) not null,
    published_at timestamptz not null default clock_timestamp()
);
