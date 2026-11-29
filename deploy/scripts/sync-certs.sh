#!/usr/bin/env bash
# Kopiert die TLS-Zertifikate vom aktiven auf den Standby-Server (nach jeder Erneuerung,
# z. B. wöchentlich), damit nach dem Umschalten sofort HTTPS geht.
# Aufruf: sync-certs.sh root@aktiv root@standby
set -euo pipefail
FROM="${1:?aktiver Server fehlt}"
TO="${2:?Standby fehlt}"
ssh "$FROM" "docker run --rm -v cofon_caddy-data:/data alpine tar -C /data -cf - ." \
  | ssh "$TO" "docker run --rm -i -v cofon_caddy-data:/data alpine tar -C /data -xf -"
echo "Zertifikate übertragen."
