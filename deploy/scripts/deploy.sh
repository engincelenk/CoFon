#!/usr/bin/env bash
# Rollt den aktuellen Git-Stand aus.  Aufruf: deploy.sh root@server [active|standby]
set -euo pipefail
TARGET="${1:?Ziel fehlt, z. B. root@1.2.3.4}"
ROLE="${2:-standby}"
DIR=/opt/cofon
git rev-parse --verify HEAD >/dev/null
# In einen frischen Ordner entpacken, damit gelöschte Dateien (z. B. Mandanten) verschwinden.
ssh "$TARGET" "rm -rf $DIR.new && mkdir -p $DIR.new $DIR/deploy/certs"
git archive --format=tar HEAD | ssh "$TARGET" "tar -x -C $DIR.new"
ssh "$TARGET" "set -e
  test -f $DIR/.env || { echo 'FEHLT: $DIR/.env' >&2; exit 1; }
  test -f $DIR/deploy/certs/ca.crt || { echo 'FEHLT: $DIR/deploy/certs/ca.crt' >&2; exit 1; }
  cp -p $DIR/.env $DIR.new/.env
  mkdir -p $DIR.new/deploy/certs && cp -p $DIR/deploy/certs/* $DIR.new/deploy/certs/
  rm -rf $DIR.old && mv $DIR $DIR.old && mv $DIR.new $DIR"
if [ "$ROLE" = "active" ]; then
  ssh "$TARGET" "cd $DIR && docker compose --profile active up -d --build"
else
  # Standby warm halten: Images laden und bauen, Telefonie aber nicht starten.
  ssh "$TARGET" "cd $DIR && docker compose --profile active pull --ignore-buildable \
    && docker compose --profile active build \
    && docker compose --profile active stop voice stt && docker compose up -d"
fi
