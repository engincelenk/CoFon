#!/bin/sh
# Rollt den aktuellen Git-Stand aus.  Aufruf: deploy.sh root@server [active|standby]
set -eu
TARGET="$1"
ROLE="${2:-standby}"
DIR=/opt/cofon
git rev-parse --verify HEAD >/dev/null
ssh "$TARGET" "mkdir -p $DIR"
git archive --format=tar HEAD | ssh "$TARGET" "tar -x -C $DIR"
if [ "$ROLE" = "active" ]; then
  PROFILE="--profile active"
  STOP=""
else
  PROFILE=""
  STOP="docker compose --profile active stop voice stt &&"
fi
ssh "$TARGET" "cd $DIR && test -f .env && test -f deploy/certs/ca.crt && $STOP docker compose $PROFILE up -d --build"
