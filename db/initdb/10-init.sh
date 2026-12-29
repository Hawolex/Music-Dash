#!/bin/sh
# First-start initialisation of the catalogue database (run once by the postgres
# image's entrypoint on an empty data volume). Applies the schema and creates the
# web app's read-only role. The indexer applies the same files again on every
# start, so this only makes the database usable before the indexer is up.
set -e

psql -v ON_ERROR_STOP=1 -q --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v web_role="${WEB_DB_USER:-musicweb_ro}" -v web_password="${WEB_DB_PASSWORD:-}" <<'SQL'
\i /md-sql/schema.sql
\i /md-sql/ipod_models.sql
SET md.web_role = :'web_role';
SET md.web_password = :'web_password';
\i /md-sql/web_role.sql
SQL
