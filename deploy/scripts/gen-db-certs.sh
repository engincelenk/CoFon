#!/bin/sh
# Eigene kleine CA und Serverzertifikat für Postgres.
# Neu:        gen-db-certs.sh 10.0.1.10
# Erneuern:   gen-db-certs.sh 10.0.1.10 --renew   (gleiche CA, App-Server bleiben unverändert)
set -eu
HOST="${1:-127.0.0.1}"
MODE="${2:-}"
DIR="$(dirname "$0")/../certs"
mkdir -p "$DIR"
chmod 755 "$DIR"
cd "$DIR"
if [ -f ca.crt ] && [ "$MODE" != "--renew" ]; then
  echo "Zertifikate existieren schon in $DIR. Nichts geändert (--renew zum Erneuern)."
  exit 0
fi
case "$HOST" in
  *[!0-9.]*) SAN="DNS:$HOST,DNS:localhost,IP:127.0.0.1" ;;
  *) SAN="IP:$HOST,DNS:localhost,IP:127.0.0.1" ;;
esac
umask 077
if [ ! -f ca.crt ]; then
  openssl req -x509 -newkey rsa:3072 -nodes -days 1825 -subj "/CN=CoFon DB CA" \
    -keyout ca.key -out ca.crt
fi
[ -f ca.key ] || { echo "ca.key fehlt: zum Erneuern zurückkopieren." >&2; exit 1; }
openssl req -newkey rsa:3072 -nodes -subj "/CN=$HOST" -keyout server.key -out server.csr
printf 'subjectAltName=%s\n' "$SAN" > san.cnf
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 \
  -extfile san.cnf -out server.crt
rm server.csr san.cnf
chmod 644 ca.crt server.crt
# Postgres im offiziellen Image läuft als Benutzer 999.
chown 999:999 server.key 2>/dev/null || echo "Hinweis: als root ausführen oder: chown 999:999 $DIR/server.key"
echo "Fertig. Läuft ab: $(openssl x509 -in server.crt -noout -enddate | cut -d= -f2)"
echo "ca.key sicher verwahren und nicht auf den Servern liegen lassen."
