#!/bin/sh
# appdb bootstrap: shop schema + least-privilege roles (G8). Passwords come from the environment.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname shop \
  -v shop_pw="$PG_SHOP_PW" -v observer_pw="$PG_OBSERVER_PW" -v remediator_pw="$PG_REMEDIATOR_PW" <<'SQL'
CREATE ROLE shop LOGIN PASSWORD :'shop_pw';
CREATE TABLE orders (
    id         SERIAL PRIMARY KEY,
    sku        TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'new',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON orders TO shop;
GRANT USAGE ON SEQUENCE orders_id_seq TO shop;

-- observer: read pg_stat_activity / pg_locks, nothing else. The reserved slot lets it still log in and
-- report WHICH client filled the server during F05 (otherwise it is locked out like everyone else).
CREATE ROLE observer LOGIN PASSWORD :'observer_pw';
GRANT pg_monitor, pg_use_reserved_connections TO observer;

-- remediation: may end other sessions (never a superuser's: Postgres forbids it for pg_signal_backend),
-- may see who is connected, and keeps a reserved slot so it can still log in when F05 fills the server.
CREATE ROLE ops_remediator LOGIN PASSWORD :'remediator_pw';
GRANT pg_signal_backend, pg_read_all_stats, pg_use_reserved_connections TO ops_remediator;

-- chaos only: the "rogue BI client" of F05
CREATE ROLE report LOGIN PASSWORD 'reportpw';
SQL
