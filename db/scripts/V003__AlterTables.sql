-- Author: benoitmarsot

SET ROLE ${DB_SMA_USERNAME};
SET search_path TO public;

alter table core.security add column if not exists alpaca_asset_id uuid;

alter table core.skill_revision add column if not exists seed_version integer check (seed_version > 0);

alter table core.ai_message
    drop constraint if exists ai_message_role_check,
    add constraint ai_message_role_check check (role in ('user', 'assistant', 'system'));
