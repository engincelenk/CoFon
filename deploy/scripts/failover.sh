#!/bin/sh
# Standby übernimmt: IP umhängen, Telefonie dort starten.
# Aufruf: failover.sh root@neuer-server <hcloud-server-name>
set -eu
TARGET="$1"
SERVER="$2"
hcloud floating-ip assign cofon-ingress "$SERVER"
ssh "$TARGET" "cd /opt/cofon && docker compose --profile active up -d"
echo "Umgeschaltet. Alten Server prüfen und dort 'docker compose --profile active stop voice' ausführen."
