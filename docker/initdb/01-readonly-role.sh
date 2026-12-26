#!/bin/sh
# Create the read-only role that every agent SQL query runs as.
#
# Runs once, on first initialisation of the postgres volume, as $POSTGRES_USER
# (the database owner). Warehouse tables are created later by `python -m app.data.seed`,
# so table privileges are granted explicitly by the seed script (`apply_readonly_grants`):
#   * SELECT on the 7 warehouse tables without PII columns
#   * column-level SELECT on `customers` — full_name and email are never granted, so
#     PostgreSQL itself refuses whole-row reads and the PII columns
#   * nothing else: tables created later (e.g. copilot_runs, which stores the question
#     history) are NOT readable by the role
# No ALTER DEFAULT PRIVILEGES is set here — that would auto-grant SELECT on every table
# the owner creates in the future.
#
# The role is read-only at three levels:
#   * no write privileges on any warehouse table (SELECT only)
#   * default_transaction_read_only = on  -> even a granted write fails
#   * statement_timeout = 3s              -> runaway queries are cancelled
(
  set -eu

  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v ro_password="$READONLY_PASSWORD" \
    -v dbname="$POSTGRES_DB" <<-'EOSQL'
    CREATE ROLE nexus_readonly LOGIN PASSWORD :'ro_password'
        NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

    ALTER ROLE nexus_readonly SET default_transaction_read_only = on;
    ALTER ROLE nexus_readonly SET statement_timeout = '3s';

    GRANT CONNECT ON DATABASE :"dbname" TO nexus_readonly;
    GRANT USAGE ON SCHEMA public TO nexus_readonly;
    REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
)
