#!/usr/bin/env bash
# Destructively restore a Cognee backup created by scripts/cognee/backup.sh.
# This drops and recreates cognee_db, restores the database dump, reprovisions
# the database settings/grants, replaces the cognee_data volume, and restarts
# the Cognee backend.
#
# Usage: scripts/cognee/restore.sh BACKUP_DIR --yes
#
# WARNING: all current Cognee data in cognee_db and the cognee_data volume is
# replaced. Stop any local UI/MCP writes before running this.

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKUP_DIR="${1:-}"
CONFIRM="${2:-}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-localme-postgres}"
COGNEE_VOLUME="${COGNEE_VOLUME:-localme_cognee_data}"
ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:3.21}"

die() { printf 'restore: error: %s\n' "$*" >&2; exit 1; }
log() { printf 'restore: %s\n' "$*"; }

[[ -n "$BACKUP_DIR" ]] || die "usage: $0 BACKUP_DIR --yes"
[[ "$CONFIRM" == "--yes" ]] || die "restore is destructive; pass --yes to confirm"
[[ -d "$BACKUP_DIR" ]] || die "backup directory not found: $BACKUP_DIR"
BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd)"
[[ -f "$BACKUP_DIR/SHA256SUMS" ]] || die "missing SHA256SUMS in $BACKUP_DIR"

log "verifying backup checksums"
(cd "$BACKUP_DIR" && sha256sum -c SHA256SUMS)

[[ -f "$ROOT/.env.postgres" ]] || die "missing $ROOT/.env.postgres"
[[ -f "$ROOT/.env.cognee" ]] || die "missing $ROOT/.env.cognee"
docker inspect "$POSTGRES_CONTAINER" >/dev/null 2>&1 || die "PostgreSQL container $POSTGRES_CONTAINER is not present"
docker volume inspect "$COGNEE_VOLUME" >/dev/null 2>&1 || die "Cognee data volume $COGNEE_VOLUME is not present"

log "stopping cognee backend"
docker compose --project-directory "$ROOT" stop cognee >/dev/null

log "dropping and recreating cognee_db"
docker exec -i "$POSTGRES_CONTAINER" psql -X -q -U postgres -d postgres -v ON_ERROR_STOP=1 <<'SQL'
DROP DATABASE IF EXISTS cognee_db WITH (FORCE);
CREATE DATABASE cognee_db OWNER postgres ENCODING 'UTF8' TEMPLATE template0;
SQL

log "ensuring the application role and database settings exist"
docker compose --project-directory "$ROOT" run --rm --no-deps cognee-db-init >/dev/null

log "clearing the empty provisioned schema before restore"
# Keep the role and database settings, but let pg_restore recreate the schema,
# vector extension, tables, and data from the dump without --clean (whose
# drops of partitioned-table constraints are not reliable on a fresh DB).
docker exec -i "$POSTGRES_CONTAINER" psql -X -q -U postgres -d cognee_db -v ON_ERROR_STOP=1 <<'SQL'
DROP EXTENSION IF EXISTS vector;
DROP SCHEMA IF EXISTS cognee CASCADE;
SQL

log "restoring cognee_db"
docker exec -i "$POSTGRES_CONTAINER" \
  pg_restore -U postgres -d cognee_db --exit-on-error < "$BACKUP_DIR/cognee_db.dump"

log "reapplying ownership, search_path, grants, and connection limits"
# The dump contains schema objects and data; database-level grants, settings,
# and limits are reapplied by the idempotent provisioner.
docker compose --project-directory "$ROOT" run --rm --no-deps cognee-db-init >/dev/null

log "restoring the cognee_data volume"
docker run --rm \
  -v "$COGNEE_VOLUME:/data" \
  -v "$BACKUP_DIR:/backup:ro" \
  "$ALPINE_IMAGE" \
  sh -c 'find /data -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + && tar xzf /backup/cognee_data.tgz -C /data'

log "starting cognee backend"
docker compose --project-directory "$ROOT" up -d --no-deps cognee >/dev/null

log "waiting for Cognee to become healthy"
for _ in $(seq 1 90); do
  status="$(docker inspect --format '{{.State.Health.Status}}' localme-cognee 2>/dev/null || true)"
  if [[ "$status" == "healthy" ]]; then
    log "restore completed"
    exit 0
  fi
  sleep 2
done
die "Cognee did not become healthy after restore; inspect 'docker compose logs cognee'"
