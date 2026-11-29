#!/usr/bin/env bash
# Verschlüsseltes Datenbank-Backup mit age (öffentlicher Schlüssel genügt auf dem Server).
# Cron auf dem DB-Server: 15 3 * * * cd /opt/cofon && bash deploy/scripts/backup.sh
set -euo pipefail

# Cron lädt keine .env: nur die drei Backup-Werte daraus lesen, nichts ausführen.
for name in COFON_BACKUP_RECIPIENT COFON_BACKUP_DIR COFON_BACKUP_KEEP_DAYS; do
  if [ -z "${!name:-}" ] && [ -f .env ]; then
    value="$(sed -n "s/^${name}=//p" .env | tail -n 1)"
    if [ -n "$value" ]; then export "$name=$value"; fi
  fi
done
: "${COFON_BACKUP_RECIPIENT:?age-Empfänger (age1...) in .env setzen}"
DEST="${COFON_BACKUP_DIR:-/var/backups/cofon}"
KEEP_DAYS="${COFON_BACKUP_KEEP_DAYS:-14}"
umask 077
mkdir -p "$DEST"
FILE="$DEST/cofon-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
TMP="$FILE.part"
trap 'rm -f "$TMP"' EXIT
# pipefail: ein abgebrochener Dump gilt nicht als Erfolg.
docker compose -f compose.db.yaml exec -T db pg_dump -U cofon_owner -Fc cofon \
  | age -r "$COFON_BACKUP_RECIPIENT" > "$TMP"
mv "$TMP" "$FILE"
find "$DEST" -name 'cofon-*.dump.age' -mtime +"$KEEP_DAYS" -delete
echo "$FILE"
