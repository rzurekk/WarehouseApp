#!/bin/sh
set -eu

SCHEDULE="${BACKUP_CRON_SCHEDULE:-0 0 * * *}"
echo "==> Konfiguracja automatycznego backupu PostgreSQL (harmonogram: '${SCHEDULE}', TZ: ${TZ:-UTC})"

# Zapisz harmonogram do crontaba roota (0 0 * * * = codziennie o 24:00 / 00:00)
echo "${SCHEDULE} /scripts/backup.sh >> /proc/1/fd/1 2>&1" > /etc/crontabs/root

echo "==> Uruchamianie demona cron (crond -f -l 2)..."
exec crond -f -l 2
