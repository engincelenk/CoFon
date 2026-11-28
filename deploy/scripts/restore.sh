#!/bin/sh
# Wiederherstellen:  restore.sh backup.dump.age /pfad/zum/age-privatschluessel.txt
set -eu
FILE="$1"
IDENTITY="$2"
echo "Dies überschreibt die Datenbank cofon. Zum Bestätigen 'JA' eingeben:"
read -r answer
[ "$answer" = "JA" ] || exit 1
age -d -i "$IDENTITY" "$FILE" \
  | docker compose -f compose.db.yaml exec -T db pg_restore -U cofon_owner -d cofon --clean --if-exists
