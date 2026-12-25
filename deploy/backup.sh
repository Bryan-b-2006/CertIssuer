#!/usr/bin/env bash
# ============================================================================
# backup.sh — nightly PostgreSQL dump + certificate storage archive
# ============================================================================
# Installed by setup.sh as a daily cron job (/etc/cron.d/certissuer-backup).
# Keeps BACKUP_RETENTION_DAYS days of backups in BACKUP_DIR.
#
# Copy backups off the server too (e.g. `aws s3 sync "$BACKUP_DIR" s3://bucket/`):
# a backup on the same disk does not survive losing the instance.
# ============================================================================
set -euo pipefail

ENV_FILE="${ENV_FILE:-/etc/certissuer/certissuer.env}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/certissuer}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"

# shellcheck disable=SC1090
set -a; source "$ENV_FILE"; set +a

stamp="$(date -u +%Y%m%d-%H%M%S)"
install -d -m 700 "$BACKUP_DIR"

pg_dump --format=custom --file="$BACKUP_DIR/db-$stamp.dump" "$DATABASE_URL"
tar -czf "$BACKUP_DIR/storage-$stamp.tar.gz" -C "$(dirname "$STORAGE_DIR")" "$(basename "$STORAGE_DIR")"
chmod 600 "$BACKUP_DIR"/*-"$stamp".*

find "$BACKUP_DIR" -type f -mtime +"$BACKUP_RETENTION_DAYS" -delete
echo "Backup complete: $BACKUP_DIR (*-$stamp.*)"
