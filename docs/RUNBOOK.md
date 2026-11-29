# Betrieb

Alle Schritte sind **noch nie auf echten Servern gelaufen**. Beim ersten Mal Schritt für Schritt
vorgehen und diese Datei korrigieren. `sh`/`bash`-Befehle laufen auf dem Server bzw. in Git Bash.

## A. Testserver (ein Server, nur erfundene Daten) – Phase P2

Auf deinem Rechner:

```powershell
terraform -chdir=deploy/terraform init
terraform -chdir=deploy/terraform apply
```

Standard ist ein Server (`app_count = 1`, `separate_db = false`).

Auf dem Server (`ssh root@<ip>`), erst warten bis die Einrichtung fertig ist:

```sh
cloud-init status --wait
mkdir -p /opt/cofon/deploy/certs
```

`.env` aus `.env.example` ausfüllen und nach `/opt/cofon/.env` kopieren (`chmod 600`).
Dann vom eigenen Rechner den Code übertragen und starten:

```sh
git archive --format=tar HEAD | ssh root@<ip> "tar -x -C /opt/cofon"
ssh root@<ip> "cd /opt/cofon && sh deploy/scripts/gen-db-certs.sh 127.0.0.1"
ssh root@<ip> "cd /opt/cofon && docker compose -f compose.yaml -f compose.db.yaml up -d --build"
```

Admin anlegen (auf dem Server):

```sh
cd /opt/cofon && docker compose -f compose.yaml -f compose.db.yaml run --rm migrate admin <name>
```

Prüfen: `https://<domain>/health` zeigt `ok`, Anmeldung unter `/admin` vom iPhone.

Telefonie dazu (Phase P3), wenn die sipgate-Daten in `.env` stehen:

```sh
docker compose -f compose.yaml -f compose.db.yaml --profile active up -d --build
```

## B. Produktion (2 App-Server, 1 Datenbankserver) – ab Phase P6

`terraform apply` mit `app_count = 2` und `separate_db = true`.

Datenbankserver, Gerät aus `terraform output db_volume_device`:

```sh
cryptsetup luksFormat /dev/disk/by-id/scsi-0HC_Volume_XXXX     # Passphrase sicher verwahren
cryptsetup open /dev/disk/by-id/scsi-0HC_Volume_XXXX cofondb
mkfs.ext4 /dev/mapper/cofondb
mkdir -p /mnt/cofon-db && mount /dev/mapper/cofondb /mnt/cofon-db
mkdir -p /mnt/cofon-db/pgdata /opt/cofon/deploy/certs
```

Code und eine eigene kleine `.env` (nur `COFON_DB_OWNER_PASSWORD`, `COFON_DB_BIND=10.0.1.10`,
`COFON_BACKUP_*`) nach `/opt/cofon`, dann:

```sh
cd /opt/cofon
sh deploy/scripts/gen-db-certs.sh 10.0.1.10
docker compose -f compose.db.yaml -f compose.db-encrypted.yaml up -d
```

`deploy/certs/ca.crt` auf beide App-Server nach `/opt/cofon/deploy/certs/` kopieren,
`ca.key` an einen sicheren Ort verschieben. In der `.env` der App-Server stehen die
Datenbank-URLs mit `10.0.1.10`.

```sh
bash deploy/scripts/deploy.sh root@<app1> active
bash deploy/scripts/deploy.sh root@<app2> standby
bash deploy/scripts/sync-certs.sh root@<app1> root@<app2>
```

Nach jedem Neustart des Datenbankservers: `cryptsetup open`, `mount`, dann `up -d`. Solange das
Volume fehlt, startet die Datenbank absichtlich nicht.

## Neuer Betrieb / Änderung an Karte oder Abläufen

1. Dateien ändern, `cofon validate`, `cofon chat --tenant <id>`.
2. Committen, CI abwarten.
3. Ausrollen **außerhalb der Öffnungszeiten** (laufende Anrufe brechen ab).
4. Für neue Mandanten die neuen Variablen in `.env` und in `compose.yaml` bei den
   Diensten ausblenden, die sie nicht brauchen.

Schnelle Dinge (ausverkauft, Wartezeit, Pause) gehen ohne Ausrollen im Admin. Sie gelten bis
Ladenschluss, außer „dauerhaft“ ist angehakt.

## Regelmäßig

| Wann | Was |
|---|---|
| täglich (Cron, DB-Server) | `cd /opt/cofon && bash deploy/scripts/backup.sh` |
| nach jedem Backup | Datei auf einen zweiten EU-Speicher kopieren |
| wöchentlich | `sync-certs.sh` (nur Produktion) |
| monatlich | `docker compose run --rm migrate usage JJJJ-MM`, Updates, `build --pull --no-cache` |
| vierteljährlich | Wiederherstellung testen (`restore.sh`), Zugriffe prüfen |
| vor Ablauf (825 Tage) | `gen-db-certs.sh <adresse> --renew` |

Externe Überwachung einrichten für `https://<domain>/health` und
`https://<domain>/health/services` (503, wenn Worker oder Telefon schweigen).

## Störungen

| Meldung / Symptom | Maßnahme |
|---|---|
| Drucker meldet sich nicht | Strom, Netz, Router beim Betrieb. Bons gehen solange per SMS/E-Mail. |
| Papier leer / Deckel offen | Betrieb anrufen. |
| „Nachricht endgültig nicht zugestellt“ | Betrieb anrufen; SMS-Guthaben und E-Mail-Zugang prüfen. |
| „Telefondienst meldet sich nicht“ | `docker compose logs voice`; sipgate-Status; Umleitung aufs Handy. |
| App-Server 1 ausgefallen | `bash deploy/scripts/failover.sh root@<app2> cofon-app-2 root@<app1>` |
| Datenbank ausgefallen | Server und Volume prüfen; sonst `restore.sh`. |
| Inhalte im Notfall einsehen | `docker compose run --rm migrate break-glass <mandant> --reason "…"` |
| Verdacht auf Datenschutzvorfall | [compliance/incident.md](compliance/incident.md), Frist 72 Stunden. |

## Grenzen

- Umschalten auf den Standby nur durch den Befehl, nicht automatisch.
- Der Datenbankserver ist ein Einzelpunkt.
- Kein Wechsel des Haupt- oder Mandantenschlüssels eingebaut.
- Fällt der Worker aus, werden keine Nachrichten zugestellt; nur die externe Überwachung merkt es.
