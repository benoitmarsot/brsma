-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

-- Immutable history: ledger transactions, cash entries, lot disposals and audit events are append-only.
create or replace function core.reject_immutable_change()
returns trigger
language plpgsql
as $$
begin
    raise exception '% rows are immutable; % is not allowed', TG_TABLE_NAME, TG_OP
        using errcode = 'restrict_violation';
end
$$;

drop trigger if exists skill_revision_immutable on core.skill_revision;
create trigger skill_revision_immutable
    before update or delete on core.skill_revision
    for each row execute function core.reject_immutable_change();

drop trigger if exists ledger_transaction_immutable on core.ledger_transaction;
create trigger ledger_transaction_immutable
    before update or delete on core.ledger_transaction
    for each row execute function core.reject_immutable_change();

drop trigger if exists cash_entry_immutable on core.cash_entry;
create trigger cash_entry_immutable
    before update or delete on core.cash_entry
    for each row execute function core.reject_immutable_change();

drop trigger if exists lot_disposal_immutable on core.lot_disposal;
create trigger lot_disposal_immutable
    before update or delete on core.lot_disposal
    for each row execute function core.reject_immutable_change();

drop trigger if exists audit_event_immutable on core.audit_event;
create trigger audit_event_immutable
    before update or delete on core.audit_event
    for each row execute function core.reject_immutable_change();

drop trigger if exists rebalance_proposal_immutable on core.rebalance_proposal;
create trigger rebalance_proposal_immutable
    before update or delete on core.rebalance_proposal
    for each row execute function core.reject_immutable_change();

drop trigger if exists paper_fill_immutable on core.paper_order_fill;
create trigger paper_fill_immutable before update or delete on core.paper_order_fill
    for each row execute function core.reject_immutable_change();
drop trigger if exists paper_posting_immutable on core.paper_order_posting;
create trigger paper_posting_immutable before update or delete on core.paper_order_posting
    for each row execute function core.reject_immutable_change();

create or replace function core.guard_model_version()
returns trigger
language plpgsql
as $$
begin
    if TG_OP <> 'INSERT' and OLD.state = 'PUBLISHED' then
        raise exception 'Published model versions are immutable' using errcode = 'restrict_violation';
    end if;
    if TG_OP = 'DELETE' then
        return OLD;
    end if;
    if NEW.state = 'PUBLISHED' then
        if TG_OP = 'INSERT' or not (
            select count(*) filter (where asset_type = 'CASH') = 1 and sum(target_weight) = 1
            from core.model_allocation
            where tenant_id = NEW.tenant_id and model_version_id = NEW.id
        ) then
            raise exception 'Published models need an explicit cash target and weights totaling 1'
                using errcode = 'check_violation';
        end if;
    end if;
    return NEW;
end
$$;

drop trigger if exists model_version_publication_guard on core.model_version;
create trigger model_version_publication_guard
    before insert or update or delete on core.model_version
    for each row execute function core.guard_model_version();

create or replace function core.guard_model_allocation()
returns trigger
language plpgsql
as $$
declare
    owner_tenant uuid;
    owner_version uuid;
begin
    if TG_OP = 'INSERT' then
        owner_tenant := NEW.tenant_id;
        owner_version := NEW.model_version_id;
    else
        owner_tenant := OLD.tenant_id;
        owner_version := OLD.model_version_id;
        if TG_OP = 'UPDATE' and (NEW.tenant_id, NEW.model_version_id) <> (owner_tenant, owner_version) then
            raise exception 'Allocations cannot move between model versions' using errcode = 'restrict_violation';
        end if;
    end if;
    perform 1 from core.model_version where tenant_id = owner_tenant and id = owner_version
        and state = 'DRAFT' for update;
    if not found then
        raise exception 'Allocations require an editable draft' using errcode = 'restrict_violation';
    end if;
    if TG_OP = 'DELETE' then
        return OLD;
    end if;
    return NEW;
end
$$;

drop trigger if exists model_allocation_publication_guard on core.model_allocation;
create trigger model_allocation_publication_guard
    before insert or update or delete on core.model_allocation
    for each row execute function core.guard_model_allocation();
