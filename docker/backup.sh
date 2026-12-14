#!/bin/sh
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
PGHOST="${POSTGRES_HOST:-db}"
PGPORT="${POSTGRES_PORT:-5432}"
PGUSER="${POSTGRES_USER:-warehouse}"
PGDATABASE="${POSTGRES_DB:-warehouse_db}"
export PGPASSWORD="${POSTGRES_PASSWORD:-warehouse_secret}"

mkdir -p "$BACKUP_DIR"

TIMESTAMP=$(date +"%Y-%m-%d_%H-%M-%S")
OUT_FILE="${BACKUP_DIR}/${PGDATABASE}_${TIMESTAMP}.sql.gz"
TMP_FILE="${OUT_FILE}.tmp"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Rozpoczynam backup bazy ${PGDATABASE} -> ${OUT_FILE}"
pg_dump -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" --no-owner --no-acl | gzip -9 > "$TMP_FILE"
mv "$TMP_FILE" "$OUT_FILE"

SIZE=$(du -h "$OUT_FILE" | cut -f1)
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Backup zakończony pomyślnie (${SIZE})."

# Retencja: usuń kopie starsze niż RETENTION_DAYS dni
find "$BACKUP_DIR" -type f -name "${PGDATABASE}_*.sql.gz" -mtime "+${RETENTION_DAYS}" -delete
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Retencja wykonana (przechowywane ostatnie ${RETENTION_DAYS} dni)."
