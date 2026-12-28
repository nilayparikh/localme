#!/usr/bin/env bash
# Idempotently provision one application inside the shared PostgreSQL server.
#
# The cluster is deliberately generic: it has no application schemas, roles, or
# extensions by default. Each application gets its own database, login role, and
# schema. The application role does not own the database and cannot write to
# public. Optional pgvector is installed inside the application's own schema,
# not in public.
#
# Required environment:
#   POSTGRES_PASSWORD    password for the PostgreSQL admin role (PGADMIN_ROLE)
#   APP_NAME             lowercase identifier, e.g. cognee
#   APP_PASSWORD         password for the new application role
#                        (DB_PASSWORD is accepted as a fallback so the Cognee
#                        env file does not need to duplicate it)
# Optional environment (defaults):
#   APP_DB=cognee_db, APP_ROLE=cognee_user, APP_SCHEMA=cognee
#   APP_VECTOR=1 (install pgvector; APP_VECTOR_SCHEMA defaults to app_schema)
#   APP_VECTOR_SCHEMA=public (optional shared-extension schema)
#   APP_SEARCH_PATH=app_schema (optional override, e.g. "cognee, public")
#   APP_ALLOW_CREATE_SCHEMA=0 (1 grants CREATE on this dedicated DB so
#                              Cognee's per-dataset handlers can make ds_* schemas)
#   APP_ROLE_CONNECTION_LIMIT=24, APP_DB_CONNECTION_LIMIT=32
#   PGHOST=postgres, PGPORT=5432, PGADMIN_ROLE=postgres
#
# This script is intentionally not mounted into docker-entrypoint-initdb.d:
# those hooks run once on an empty volume. Run it through the one-shot
# cognee-db-init service (or `docker compose run --rm cognee-db-init`) so it is
# safe on an existing cluster and reusable for future applications.

set -Eeuo pipefail

log() { printf 'provision-app: %s\n' "$*"; }
die() { printf 'provision-app: error: %s\n' "$*" >&2; exit 1; }

APP_NAME="${APP_NAME:-}"
[[ -n "$APP_NAME" ]] || die "APP_NAME is required"

APP_DB="${APP_DB:-${APP_NAME}_db}"
APP_ROLE="${APP_ROLE:-${APP_NAME}_user}"
APP_SCHEMA="${APP_SCHEMA:-$APP_NAME}"
APP_VECTOR="${APP_VECTOR:-1}"
APP_VECTOR_SCHEMA="${APP_VECTOR_SCHEMA:-$APP_SCHEMA}"
APP_SEARCH_PATH="${APP_SEARCH_PATH:-$APP_SCHEMA}"
APP_ALLOW_CREATE_SCHEMA="${APP_ALLOW_CREATE_SCHEMA:-0}"
APP_ROLE_CONNECTION_LIMIT="${APP_ROLE_CONNECTION_LIMIT:-24}"
APP_DB_CONNECTION_LIMIT="${APP_DB_CONNECTION_LIMIT:-32}"
PGADMIN_ROLE="${PGADMIN_ROLE:-postgres}"
export PGHOST="${PGHOST:-postgres}"
export PGPORT="${PGPORT:-5432}"
export PGUSER="$PGADMIN_ROLE"

export APP_PASSWORD="${APP_PASSWORD:-${DB_PASSWORD:-}}"
[[ -n "${POSTGRES_PASSWORD:-}" ]] || die "POSTGRES_PASSWORD is required (admin password)"
[[ -n "$APP_PASSWORD" ]] || die "APP_PASSWORD or DB_PASSWORD is required (application role password)"

for name in APP_DB APP_ROLE APP_SCHEMA APP_VECTOR_SCHEMA; do
  value="${!name}"
  [[ "$value" =~ ^[a-z_][a-z0-9_]*$ ]] || die "$name must match ^[a-z_][a-z0-9_]*$, got '$value'"
done
[[ "$APP_SEARCH_PATH" =~ ^[a-z_][a-z0-9_]*(,\ ?[a-z_][a-z0-9_]*)*$ ]] || die "APP_SEARCH_PATH must be a comma-separated schema list, got '$APP_SEARCH_PATH'"
for name in APP_ROLE_CONNECTION_LIMIT APP_DB_CONNECTION_LIMIT; do
  value="${!name}"
  [[ "$value" =~ ^[0-9]+$ ]] || die "$name must be a non-negative integer, got '$value'"
done

case "${APP_VECTOR,,}" in
  1|true|yes|on) APP_VECTOR=1 ;;
  0|false|no|off) APP_VECTOR=0 ;;
  *) die "APP_VECTOR must be 1/0, true/false, yes/no, or on/off" ;;
esac
case "${APP_ALLOW_CREATE_SCHEMA,,}" in
  1|true|yes|on) APP_ALLOW_CREATE_SCHEMA=1 ;;
  0|false|no|off) APP_ALLOW_CREATE_SCHEMA=0 ;;
  *) die "APP_ALLOW_CREATE_SCHEMA must be 1/0, true/false, yes/no, or on/off" ;;
esac

export PGPASSWORD="$POSTGRES_PASSWORD"
PSQL=(psql -X -q --no-psqlrc -v ON_ERROR_STOP=1)

vector_in_public=0
if [[ "$APP_VECTOR" == "1" && "$APP_VECTOR_SCHEMA" == "public" ]]; then
  vector_in_public=1
fi

common_vars=(
  -v "app_db=$APP_DB"
  -v "app_role=$APP_ROLE"
  -v "app_schema=$APP_SCHEMA"
  -v "vector_schema=$APP_VECTOR_SCHEMA"
  -v "vector_in_public=$vector_in_public"
  -v "search_path=$APP_SEARCH_PATH"
  -v "allow_create=$APP_ALLOW_CREATE_SCHEMA"
  -v "role_limit=$APP_ROLE_CONNECTION_LIMIT"
  -v "db_limit=$APP_DB_CONNECTION_LIMIT"
)

log "provisioning app '$APP_NAME' (db=$APP_DB role=$APP_ROLE schema=$APP_SCHEMA vector=$APP_VECTOR vector_schema=$APP_VECTOR_SCHEMA search_path=$APP_SEARCH_PATH allow_create_schema=$APP_ALLOW_CREATE_SCHEMA)"

# Cluster-scoped objects. ALTER/CREATE DATABASE cannot run inside a transaction;
# psql \gexec executes each generated statement on its own.
"${PSQL[@]}" -d postgres "${common_vars[@]}" <<'SQL'
\getenv app_password APP_PASSWORD

SELECT format(
  'ALTER ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT %s',
  :'app_role', :'app_password', :'role_limit'::int
)
WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_role') \gexec

SELECT format(
  'CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT %s',
  :'app_role', :'app_password', :'role_limit'::int
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_role') \gexec

SELECT format(
  'CREATE DATABASE %I OWNER %I CONNECTION LIMIT %s ENCODING ''UTF8'' TEMPLATE template0',
  :'app_db', current_user, :'db_limit'::int
)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'app_db') \gexec

SELECT format('ALTER DATABASE %I OWNER TO %I', :'app_db', current_user) \gexec
SELECT format('ALTER DATABASE %I CONNECTION LIMIT %s', :'app_db', :'db_limit'::int) \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'app_db') \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', :'app_db', :'app_role') \gexec
SELECT format('GRANT CREATE ON DATABASE %I TO %I', :'app_db', :'app_role') WHERE :allow_create = 1 \gexec
SELECT format('REVOKE CREATE ON DATABASE %I FROM %I', :'app_db', :'app_role') WHERE :allow_create = 0 \gexec

-- Pin every application session to its own schema. The database-level default
-- is defence in depth for tooling that connects without the application role.
SELECT format('ALTER ROLE %I IN DATABASE %I SET search_path = %s', :'app_role', :'app_db', :'search_path') \gexec
SELECT format('ALTER DATABASE %I SET search_path = %s', :'app_db', :'search_path') \gexec
SQL

# Database-scoped objects: schema, public-schema lockdown, and optional vector.
"${PSQL[@]}" -d "$APP_DB" "${common_vars[@]}" <<'SQL'
SELECT format('CREATE SCHEMA IF NOT EXISTS %I AUTHORIZATION %I', :'app_schema', :'app_role') \gexec
SELECT format('ALTER SCHEMA %I OWNER TO %I', :'app_schema', :'app_role') \gexec
SELECT format('REVOKE ALL ON SCHEMA %I FROM PUBLIC', :'app_schema') \gexec
SELECT format('GRANT USAGE, CREATE ON SCHEMA %I TO %I', :'app_schema', :'app_role') \gexec

-- public is shared with extensions in many guides; this cluster keeps each
-- application's objects in its own schema. Nobody but the admin may write there.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SELECT format('REVOKE CREATE ON SCHEMA public FROM %I', :'app_role') \gexec
-- When pgvector is installed in public (Cognee's shared dataset handlers pin
-- search_path to ds_<id>, public), the application role needs USAGE on public
-- to resolve the vector/halfvec types. CREATE is still denied.
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'app_role') WHERE :vector_in_public = 1 \gexec
SELECT format('REVOKE USAGE ON SCHEMA public FROM %I', :'app_role') WHERE :vector_in_public = 0 \gexec
SQL

if [[ "$APP_VECTOR" == "1" ]]; then
  "${PSQL[@]}" -d "$APP_DB" "${common_vars[@]}" <<'SQL'
SELECT format('CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA %I', :'vector_schema') \gexec
SQL

  ext_schema="$("${PSQL[@]}" -d "$APP_DB" -At -c \
    "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'")"
  [[ "$ext_schema" == "$APP_VECTOR_SCHEMA" ]] || die "extension vector is in schema '${ext_schema:-<missing>}', expected '$APP_VECTOR_SCHEMA'"
fi

# Verify privileges as the admin, without relying on application code.
role_attrs="$("${PSQL[@]}" -d postgres -At -c \
  "SELECT rolsuper::text || ' ' || rolcreatedb::text || ' ' || rolcreaterole::text || ' ' || rolconnlimit::text FROM pg_roles WHERE rolname = '$APP_ROLE'")"
[[ "$role_attrs" == "false false false $APP_ROLE_CONNECTION_LIMIT" ]] || die "unexpected role attributes for $APP_ROLE: '$role_attrs'"

can_create_db="$("${PSQL[@]}" -d postgres -At -c "SELECT has_database_privilege('$APP_ROLE', '$APP_DB', 'CREATE')")"
can_create_public="$("${PSQL[@]}" -d "$APP_DB" -At -c "SELECT has_schema_privilege('$APP_ROLE', 'public', 'CREATE')")"
can_use_public="$("${PSQL[@]}" -d "$APP_DB" -At -c "SELECT has_schema_privilege('$APP_ROLE', 'public', 'USAGE')")"
expected_db_create="f"
if [[ "$APP_ALLOW_CREATE_SCHEMA" == "1" ]]; then expected_db_create="t"; fi
[[ "$can_create_db" == "$expected_db_create" ]] || die "unexpected CREATE privilege for $APP_ROLE on $APP_DB: '$can_create_db', expected '$expected_db_create'"
[[ "$can_create_public" == "f" ]] || die "$APP_ROLE can CREATE in schema public of $APP_DB"
expected_public_usage="f"
if [[ "$vector_in_public" == "1" ]]; then expected_public_usage="t"; fi
[[ "$can_use_public" == "$expected_public_usage" ]] || die "unexpected USAGE privilege on public for $APP_ROLE: '$can_use_public', expected '$expected_public_usage'"

# Verify the application's own connection lands in its schema.
app_search_path="$(PGPASSWORD="$APP_PASSWORD" psql -X -q --no-psqlrc -At -U "$APP_ROLE" -d "$APP_DB" -c 'SHOW search_path')"
[[ "$app_search_path" == "$APP_SEARCH_PATH" ]] || die "$APP_ROLE search_path is '$app_search_path', expected '$APP_SEARCH_PATH'"

log "ready: app=$APP_NAME db=$APP_DB role=$APP_ROLE schema=$APP_SCHEMA vector=$APP_VECTOR vector_schema=$APP_VECTOR_SCHEMA search_path=$APP_SEARCH_PATH allow_create_schema=$APP_ALLOW_CREATE_SCHEMA"
