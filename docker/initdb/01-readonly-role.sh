#!/bin/sh
# Create the read-only role that every agent SQL query runs as.
#
# Runs once, on first initialisation of the postgres volume, as $POSTGRES_USER
# (the database owner). Tables are created later by `python -m app.data.seed`,
# so privileges for them are granted both by ALTER DEFAULT PRIVILEGES (here)
# and explicitly by the seed script.
#
# The role is read-only at three levels:
#   * no write privileges on any warehouse table (SELECT only)
#   * default_transaction_read_only = on  -> even a granted write fails
#   * statement_timeout = 3s              -> runaway queries are cancelled
(
  set -eu

  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v ro_password="$READONLY_PASSWORD" \
    -v owner="$POSTGRES_USER" \
    -v dbname="$POSTGRES_DB" <<-'EOSQL'
    CREATE ROLE nexus_readonly LOGIN PASSWORD :'ro_password'
        NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

    ALTER ROLE nexus_readonly SET default_transaction_read_only = on;
    ALTER ROLE nexus_readonly SET statement_timeout = '3s';

    GRANT CONNECT ON DATABASE :"dbname" TO nexus_readonly;
    GRANT USAGE ON SCHEMA public TO nexus_readonly;
    REVOKE CREATE ON SCHEMA public FROM PUBLIC;

    -- Tables created later by the owner (the seed script) are readable by the role.
    ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
        GRANT SELECT ON TABLES TO nexus_readonly;
EOSQL
)
