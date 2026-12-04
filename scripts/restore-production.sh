#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
ENV_FILE="${ENV_FILE:-.env.production}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.production.yml}"
BACKUP_DIR="${BACKUP_DIR:-}"

cd "$ROOT_DIR"

if [[ "${RESTORE_CONFIRMATION:-}" != "YES" ]]; then
  echo "Refusing destructive restore. Set RESTORE_CONFIRMATION=YES after reviewing the target." >&2
  exit 1
fi
if [[ -z "$BACKUP_DIR" || ! -d "$BACKUP_DIR" ]]; then
  echo "Set BACKUP_DIR to an existing verified backup directory." >&2
  exit 1
fi
if [[ ! -f "$ENV_FILE" || ! -f "$COMPOSE_FILE" ]]; then
  echo "Missing production environment or Compose file." >&2
  exit 1
fi

BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd -P)"
for required_file in database.dump storage.tar.gz manifest.txt SHA256SUMS; do
  if [[ ! -f "$BACKUP_DIR/$required_file" ]]; then
    echo "Backup is incomplete; missing $required_file." >&2
    exit 1
  fi
done

(
  cd "$BACKUP_DIR"
  sha256sum --check SHA256SUMS
)

manifest_volume="$(sed -n 's/^storage_volume=//p' "$BACKUP_DIR/manifest.txt" | head -n 1)"
STORAGE_VOLUME="${STORAGE_VOLUME:-$manifest_volume}"
if [[ ! "$STORAGE_VOLUME" =~ ^[A-Za-z0-9_.-]+$ ]]; then
  echo "Invalid STORAGE_VOLUME name." >&2
  exit 1
fi

compose=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
"${compose[@]}" config --quiet

if ! docker volume inspect "$STORAGE_VOLUME" >/dev/null 2>&1; then
  echo "Uploaded-file storage volume not found: $STORAGE_VOLUME" >&2
  echo "Set STORAGE_VOLUME to the target volume name before restoring." >&2
  exit 1
fi

is_running() {
  "${compose[@]}" ps --status running --services | grep -Fxq "$1"
}

api_was_running=0
frontend_was_running=0
db_was_running=0
if is_running api; then api_was_running=1; fi
if is_running frontend; then frontend_was_running=1; fi
if is_running db; then db_was_running=1; fi

if (( db_was_running == 0 )); then
  echo "Starting the production database..."
  "${compose[@]}" up -d db
fi

db_ready=0
for attempt in {1..60}; do
  if "${compose[@]}" exec -T db sh -ec 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; then
    db_ready=1
    break
  fi
  sleep 2
done
if (( db_ready == 0 )); then
  echo "Database did not become ready; no restore was attempted." >&2
  exit 1
fi

# Validate both backup formats before stopping application services or deleting files.
tar -tzf "$BACKUP_DIR/storage.tar.gz" >/dev/null
"${compose[@]}" exec -T db sh -ec 'pg_restore --list >/dev/null' < "$BACKUP_DIR/database.dump"

echo "Stopping running frontend and API services before destructive restore..."
if (( frontend_was_running == 1 )); then "${compose[@]}" stop frontend; fi
if (( api_was_running == 1 )); then "${compose[@]}" stop api; fi

echo "Restoring PostgreSQL database from $BACKUP_DIR/database.dump..."
"${compose[@]}" exec -T db sh -ec \
  'pg_restore --exit-on-error --single-transaction --clean --if-exists --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < "$BACKUP_DIR/database.dump"

echo "Replacing uploaded-file storage contents from $BACKUP_DIR/storage.tar.gz..."
docker run --rm \
  --mount "type=volume,src=$STORAGE_VOLUME,dst=/target" \
  --mount "type=bind,src=$BACKUP_DIR,dst=/backup,readonly" \
  alpine:3.21 \
  sh -ec 'find /target -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; tar -xzf /backup/storage.tar.gz -C /target'

echo "Reapplying least-privilege application database grants..."
"${compose[@]}" run --rm db-privileges

if (( api_was_running == 1 )); then
  "${compose[@]}" start api
fi
if (( frontend_was_running == 1 )); then
  "${compose[@]}" start frontend
fi

echo "Restore completed from: $BACKUP_DIR"
echo "Verify API health, login, project access, uploaded files and a dataset profile before reopening traffic."
echo "If the API or frontend was stopped before restore, it remains stopped."
