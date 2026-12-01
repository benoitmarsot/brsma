-- Author: benoitmarsot

-- Create user only if it doesn't exist
\ifnot SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '${DB_SMA_USERNAME}';
    CREATE USER ${DB_SMA_USERNAME} WITH ENCRYPTED PASSWORD '${DB_SMA_PASSWORD}';

ALTER ROLE ${DB_SMA_USERNAME} SET timezone TO 'UTC';

\ifnot select 1 from pg_database where datname = '${DB_SMA_NAME}';
    CREATE DATABASE ${DB_SMA_NAME} WITH OWNER = ${DB_ADMIN_USER} ENCODING = 'UTF8' CONNECTION LIMIT = -1;

GRANT ALL PRIVILEGES ON DATABASE ${DB_SMA_NAME} TO ${DB_SMA_USERNAME};
\c ${DB_SMA_NAME};

create extension if not exists pgcrypto;

\ifnot SELECT nspname FROM pg_catalog.pg_namespace where nspname = 'core';
    CREATE SCHEMA core;

GRANT ALL PRIVILEGES on schema core to ${DB_SMA_USERNAME};
GRANT USAGE ON SCHEMA public TO ${DB_SMA_USERNAME};
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO ${DB_SMA_USERNAME};
ALTER ROLE ${DB_SMA_USERNAME} SET search_path TO core, public;
