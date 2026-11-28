#!/bin/sh
# Verschlüsseltes Datenbank-Backup mit age (öffentlicher Schlüssel genügt auf dem Server).
# Cron auf dem DB-Server: 15 3 * * * cd /opt/cofon && sh deploy/scripts/backup.sh
set -eu
: "${COFON_BACKUP_RECIPIENT:?age-Empfänger (age1...) setzen}"
DEST="${COFON_BACKUP_DIR:-/var/backups/cofon}"
KEEP_DAYS="${COFON_BACKUP_KEEP_DAYS:-14}"
umask 077
mkdir -p "$DEST"
FILE="$DEST/cofon-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
TMP="$FILE.part"
docker compose -f compose.db.yaml exec -T db pg_dump -U cofon_owner -Fc cofon \
  | age -r "$COFON_BACKUP_RECIPIENT" > "$TMP"
# pg_dump-Fehler in der Pipe erkennen: ein gültiges Backup ist nie winzig.
[ "$(wc -c < "$TMP")" -gt 1000 ] || { echo "Backup fehlgeschlagen" >&2; rm -f "$TMP"; exit 1; }
mv "$TMP" "$FILE"
find "$DEST" -name 'cofon-*.dump.age' -mtime +"$KEEP_DAYS" -delete
echo "$FILE"
