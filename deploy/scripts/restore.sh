#!/usr/bin/env bash
# Wiederherstellen auf dem DB-Server:  restore.sh backup.dump.age /pfad/zum/age-schluessel.txt
# Vorher auf allen App-Servern:  docker compose --profile active stop
# Auf einem neuen Server vorher einmal "docker compose run --rm migrate" (legt die Rolle an).
set -euo pipefail
FILE="${1:?Backup-Datei fehlt}"
IDENTITY="${2:?age-Schlüsseldatei fehlt}"
echo "Dies überschreibt die Datenbank cofon. Zum Bestätigen 'JA' eingeben:"
read -r answer
[ "$answer" = "JA" ] || exit 1
age -d -i "$IDENTITY" "$FILE" \
  | docker compose -f compose.db.yaml exec -T db \
    pg_restore -U cofon_owner -d cofon --clean --if-exists --exit-on-error
echo "Fertig. Danach: Stichprobe prüfen, 'migrate' starten, Löschlauf abwarten."
