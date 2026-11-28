# Betrieb

## Erstinstallation

Auf deinem Rechner:

```powershell
terraform -chdir=deploy/terraform init
terraform -chdir=deploy/terraform apply
```

Datenbankserver (`ssh root@<db_ip>`), Gerät aus `terraform output db_volume_device`:

```sh
cryptsetup luksFormat /dev/disk/by-id/scsi-0HC_Volume_XXXX     # Passphrase sicher verwahren
cryptsetup open /dev/disk/by-id/scsi-0HC_Volume_XXXX cofondb
mkfs.ext4 /dev/mapper/cofondb
mkdir -p /mnt/cofon-db && mount /dev/mapper/cofondb /mnt/cofon-db
```

Nach jedem Neustart des DB-Servers müssen `cryptsetup open` und `mount` wiederholt werden
(bewusst von Hand, damit der Schlüssel nicht auf dem Server liegt). Danach den Code nach
`/opt/cofon` bringen (`git archive` wie in `deploy.sh`), `.env` anlegen und:

```sh
cd /opt/cofon
sh deploy/scripts/gen-db-certs.sh 10.0.1.10
docker compose -f compose.db.yaml up -d
```

Die Datei `deploy/certs/ca.crt` auf beide App-Server nach `/opt/cofon/deploy/certs/` kopieren,
`ca.key` an einen sicheren Ort verschieben.

App-Server: `.env` nach `/opt/cofon/.env` (Rechte `chmod 600`), dann von deinem Rechner:

```sh
sh deploy/scripts/deploy.sh root@<app1> active
sh deploy/scripts/deploy.sh root@<app2> standby
```

Admin anlegen (auf App-Server 1):

```sh
cd /opt/cofon && docker compose run --rm migrate admin <name>
```

### Alles auf einem Server (Pilot)

`.env` ausfüllen, dann:

```sh
sh deploy/scripts/gen-db-certs.sh 127.0.0.1
docker compose -f compose.yaml -f compose.db.yaml --profile active up -d --build
```

## Neuer Betrieb / Änderung an Karte oder Flows

1. Dateien ändern, `cofon validate`, `cofon chat --tenant <id>`.
2. Committen, CI abwarten.
3. `deploy.sh` für beide Server. `migrate` legt für neue Mandanten automatisch den Schlüssel an.

Schnelle Dinge (ausverkauft, Wartezeit, Pause) gehen ohne Ausrollen im Admin.

## Regelmäßig

| Wann | Was |
|---|---|
| täglich (Cron, DB-Server) | `sh deploy/scripts/backup.sh`; Datei zusätzlich auf einen zweiten EU-Speicher kopieren |
| monatlich | `docker compose run --rm migrate usage JJJJ-MM` für die Abrechnung |
| monatlich | Updates einspielen, Images neu bauen |
| vierteljährlich | Wiederherstellung eines Backups testen, Zugriffsrechte prüfen |

Vor dem Livegang `STT_IMAGE` auf einen festen Digest setzen:
`docker inspect --format='{{index .RepoDigests 0}}' ghcr.io/speaches-ai/speaches:latest-cpu`

## Störungen

| Meldung / Symptom | Maßnahme |
|---|---|
| Drucker meldet sich nicht | Strom, Netz, Router beim Betrieb. Bons gehen solange per SMS/E-Mail. |
| Papier leer / Deckel offen | Betrieb anrufen. |
| Keine Anrufe kommen an | `docker compose logs voice`; sipgate-Status; notfalls Umleitung aufs Handy. |
| App-Server 1 ausgefallen | `sh deploy/scripts/failover.sh root@<app2> cofon-app-2` |
| Datenbank ausgefallen | Server und Volume prüfen; Wiederherstellung mit `restore.sh`. |
| Verdacht auf Datenschutzvorfall | [compliance/incident.md](compliance/incident.md), Frist 72 Stunden. |

## Grenzen des Aufbaus

- Der Standby übernimmt nur durch den Befehl oben, nicht automatisch.
- Der Datenbankserver ist ein Einzelpunkt.
- Es gibt noch keine externe Überwachung: einen Dienst einrichten, der `https://<domain>/health` prüft.
- Der Worker meldet Druckerprobleme; fällt der Worker selbst aus, warnt nur die externe Überwachung.
