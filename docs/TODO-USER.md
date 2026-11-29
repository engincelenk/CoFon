# Was du selbst erledigen musst

Zugangsdaten kommen in `.env` auf dem Server (Vorlage `.env.example`), **nie** ins Git und nicht
in den Chat. Reihenfolge einhalten; die Phasen stehen in [SPEC.md](SPEC.md).

## Jetzt (P1 und P1b)

- [x] Gepusht (29.11.2026), ohne die Teildokumente der Fachprüfung.
- [ ] **E7:** Gemeinsames Datenbankschema mit Zeilenschutz bestätigen (Briefing sagt „Schemas“).
- [ ] **E8:** Repository privat stellen. Vorher die Website auf kopierte Dateien umstellen, sonst
  bricht ihr Build.
- [ ] Probegespräche im Textmodus (`cofon chat`) und 10 bis 20 typische Bestellsätze liefern.
- [ ] In `legal.html` der Website: Testseite lädt nach Klick Programmteile von jsDelivr.

## P2 Testserver

- [ ] Hetzner-Konto (https://console.hetzner.cloud), AVV, API-Token → `HCLOUD_TOKEN` (nur lokal).
- [ ] Terraform installieren, SSH-Schlüssel, `terraform.tfvars` (siehe `example.tfvars`).
  Vor `apply` prüfen, ob die Servertypen noch angeboten werden. Ab dann entstehen Kosten.
- [ ] Bei Cloudflare A-Eintrag `cofon` → feste IP, „DNS only“. → `COFON_DOMAIN=cofon.itx-consulting.de`
- [ ] Schlüssel mit `cofon keygen`: `COFON_MASTER_KEY`, `COFON_SESSION_SECRET`,
  `COFON_DB_OWNER_PASSWORD`, `COFON_DB_APP_PASSWORD` (in den Passwörtern `+ / = $` entfernen),
  `DEMO_IMBISS_PRINTER_TOKEN` (mindestens 24 Zeichen).
- [ ] age-Schlüsselpaar (https://github.com/FiloSottile/age): öffentlich → `COFON_BACKUP_RECIPIENT`.
- [ ] `COFON_MASTER_KEY` und privaten age-Schlüssel offline sichern. Ohne sie sind Daten verloren.
- [ ] [RUNBOOK.md](RUNBOOK.md) Abschnitt A ausführen, Admin anlegen, Backup einmal zurückspielen.

## P3 Telefonie

- [ ] sipgate trunking mit Rufnummer (https://www.sipgate.de), AVV. Bestätigen lassen: TLS/SRTP,
  parallele Gespräche, zwei Anmeldungen. → `DEMO_IMBISS_SIP_USER`, `DEMO_IMBISS_SIP_PASSWORD`
- [ ] Optional LLM mit EU-Verarbeitung, AVV und Zero Data Retention (E4: IONOS AI Model Hub)
  → `COFON_LLM_BASE_URL`, `COFON_LLM_API_KEY`, `COFON_LLM_MODEL`
- [ ] 20 Testanrufe mit Lärm und Dialekt. Antwortzeiten stehen als `answer_latency` im Log.

## P5 Drucker und Ausgaben

- [ ] seven.io (https://www.seven.io), AVV, Guthaben → `COFON_SMS_API_KEY`, `COFON_SMS_SENDER`
- [ ] EU-Postfach mit SMTP, AVV → `COFON_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `COFON_MAIL_FROM`
- [ ] Deine Warnadresse → `COFON_ALERT_EMAIL`, `COFON_ALERT_SMS`
- [ ] Kontakte des Betriebs → `DEMO_IMBISS_OWNER_SMS`, `DEMO_IMBISS_OWNER_EMAIL`
- [ ] Star mC-Print3 kaufen (WLAN-Variante prüfen), phenolfreies Papier. CloudPRNT:
  `https://<domain>/cloudprnt/demo-imbiss`, Benutzer `demo-imbiss`, Passwort = Drucker-Token,
  Abfrage alle 5 s. Drucker-Weboberfläche mit eigenem Passwort. Bei richtigen Umlauten
  `printer.umlauts: true`.

## P6 Reif für echte Daten

- [ ] AVV und Zero Data Retention je Anbieter schriftlich, in `compliance/anbieter.md` eintragen.
- [ ] Anwalt: AVV, TOMs, DSFA, Datenschutzhinweis, Allergie-Einwilligung, 116117-Hinweis.
- [ ] Lizenz der Sprachausgabe Piper klären (E15).
- [ ] Produktionsaufbau (RUNBOOK B), externe Überwachung, Umschalten einmal üben.
- [ ] `STT_IMAGE` auf festen Digest setzen. MFA bei Hetzner, GitHub, sipgate, Cloudflare.
- [ ] Gewerbe, Versicherung, Marke und Domain „CoFon“ prüfen.

## P7 Pilot

- [ ] 3 bis 5 Betriebe. Je Betrieb Ordner `tenants/<kunde>/` mit echter Karte, Zeiten, FAQ,
  eigene Variablennamen, AVV unterschreiben, Rufumleitung mit Rückfall aufs Handy.
