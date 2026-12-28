#!/usr/bin/env bash
# Back up everything Cognee owns. There is no Markdown archive: persistent
# state is PostgreSQL database cognee_db plus the cognee_data volume (raw
# uploaded source bytes and derived text). cognee_system is runtime state and
# is intentionally not part of the backup.
#
# Usage: scripts/cognee/backup.sh [BACKUP_ROOT]
# Default BACKUP_ROOT: ./backups

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKUP_ROOT="${1:-$ROOT/backups}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="$BACKUP_ROOT/cognee-$STAMP"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-localme-postgres}"
COGNEE_VOLUME="${COGNEE_VOLUME:-localme_cognee_data}"
ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:3.21}"

die() { printf 'backup: error: %s\n' "$*" >&2; exit 1; }
log() { printf 'backup: %s\n' "$*"; }

[[ -f "$ROOT/.env.postgres" ]] || die "missing $ROOT/.env.postgres"
[[ -f "$ROOT/.env.cognee" ]] || die "missing $ROOT/.env.cognee"
docker inspect "$POSTGRES_CONTAINER" >/dev/null 2>&1 || die "PostgreSQL container $POSTGRES_CONTAINER is not present"
docker volume inspect "$COGNEE_VOLUME" >/dev/null 2>&1 || die "Cognee data volume $COGNEE_VOLUME is not present"

umask 077
mkdir -p "$DEST"
cleanup_on_error() {
  if [[ "${BACKUP_DONE:-0}" != "1" ]]; then
    printf 'backup: failed; partial output left in %s\n' "$DEST" >&2
  fi
}
trap cleanup_on_error EXIT

log "dumping cognee_db to $DEST/cognee_db.dump"
docker exec "$POSTGRES_CONTAINER" pg_dump -U postgres -d cognee_db -Fc > "$DEST/cognee_db.dump"
[[ -s "$DEST/cognee_db.dump" ]] || die "pg_dump produced an empty file"

log "archiving volume $COGNEE_VOLUME to $DEST/cognee_data.tgz"
docker run --rm \
  -v "$COGNEE_VOLUME:/data:ro" \
  -v "$DEST:/backup" \
  "$ALPINE_IMAGE" \
  tar czf /backup/cognee_data.tgz -C /data .
[[ -s "$DEST/cognee_data.tgz" ]] || die "volume archive is empty"

(
  cd "$DEST"
  sha256sum cognee_db.dump cognee_data.tgz > SHA256SUMS
)

BACKUP_DONE=1
log "created $DEST"
log "files: cognee_db.dump, cognee_data.tgz, SHA256SUMS"
