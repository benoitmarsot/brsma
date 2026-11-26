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
