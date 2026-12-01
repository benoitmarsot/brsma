-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

do $$
begin
    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'record_status' and n.nspname = 'core') then
        create type core.record_status as enum ('ACTIVE', 'ARCHIVED');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'tax_status' and n.nspname = 'core') then
        create type core.tax_status as enum ('TAXABLE', 'IRA');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'restriction_type' and n.nspname = 'core') then
        create type core.restriction_type as enum ('SECURITY', 'SECTOR', 'ESG_TAG');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'restriction_scope' and n.nspname = 'core') then
        create type core.restriction_scope as enum ('BUY_ONLY');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'restriction_status' and n.nspname = 'core') then
        create type core.restriction_status as enum ('ACTIVE', 'INACTIVE');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'model_version_state' and n.nspname = 'core') then
        create type core.model_version_state as enum ('DRAFT', 'PUBLISHED');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'allocation_asset_type' and n.nspname = 'core') then
        create type core.allocation_asset_type as enum ('SECURITY', 'CASH');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'transaction_type' and n.nspname = 'core') then
        create type core.transaction_type as enum (
            'DEPOSIT',
            'WITHDRAWAL',
            'DIVIDEND',
            'BUY',
            'SELL',
            'REVERSAL'
        );
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'lot_method' and n.nspname = 'core') then
        create type core.lot_method as enum ('FIFO', 'LIFO', 'HIFO', 'SPECIFIC_ID');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'holding_period_class' and n.nspname = 'core') then
        create type core.holding_period_class as enum ('SHORT_TERM', 'LONG_TERM', 'UNCLASSIFIED');
    end if;

    if not exists (select 1 from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where t.typname = 'idempotency_status' and n.nspname = 'core') then
        create type core.idempotency_status as enum ('IN_PROGRESS', 'COMPLETED');
    end if;
end
$$;
