#!/usr/bin/env bash
# Standby übernimmt: alten Server stilllegen, IP umhängen, Telefonie starten.
# Aufruf: failover.sh root@neuer-server <hcloud-server-name> [root@alter-server]
set -euo pipefail
TARGET="${1:?neuer Server fehlt}"
SERVER="${2:?Servername fehlt}"
OLD="${3:-}"
if [ -n "$OLD" ]; then
  ssh -o ConnectTimeout=10 "$OLD" "cd /opt/cofon && docker compose --profile active stop voice" \
    || echo "WARNUNG: alter Server nicht erreichbar. Vor seinem Neustart 'voice' dort stoppen!" >&2
fi
hcloud floating-ip assign cofon-ingress "$SERVER"
ssh "$TARGET" "cd /opt/cofon && docker compose --profile active up -d"
echo "Umgeschaltet. Jetzt prüfen: https://<domain>/health und ein Testanruf."
