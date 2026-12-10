#!/bin/sh
# Run after schema.sql. Service credentials never receive superuser or nonce/audit ownership.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v triage_pw="$OPSDB_TRIAGE_PW" -v remediation_pw="$OPSDB_REMEDIATOR_PW" <<'SQL'
SELECT 'CREATE ROLE pp_triage LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='pp_triage') \gexec
SELECT 'CREATE ROLE pp_remediation LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='pp_remediation') \gexec
ALTER ROLE pp_triage WITH PASSWORD :'triage_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE pp_remediation WITH PASSWORD :'remediation_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
REVOKE ALL ON DATABASE opsdb FROM PUBLIC;
GRANT CONNECT ON DATABASE opsdb TO pp_triage, pp_remediation;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO pp_triage, pp_remediation;
CREATE SCHEMA IF NOT EXISTS triage_state AUTHORIZATION pp_triage;
ALTER ROLE pp_triage IN DATABASE opsdb SET search_path TO triage_state, public;
ALTER ROLE pp_remediation IN DATABASE opsdb SET search_path TO public;
GRANT SELECT, INSERT, UPDATE, DELETE ON incidents, runbook_chunks, incident_runs, incident_events TO pp_triage;
GRANT USAGE ON SEQUENCE incident_events_id_seq TO pp_triage;
REVOKE ALL ON approval_nonces, remediation_audit FROM pp_triage;
GRANT SELECT, INSERT, DELETE ON approval_nonces TO pp_remediation;
GRANT INSERT ON remediation_audit TO pp_remediation;
GRANT USAGE ON SEQUENCE remediation_audit_id_seq TO pp_remediation;
SQL
