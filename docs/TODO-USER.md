# Was du selbst erledigen musst

Der Code ist fertig vorbereitet. Es fehlen nur Dinge, die ein Konto, Geld, Hardware oder eine
rechtliche Entscheidung brauchen. Reihenfolge einhalten. Zugangsdaten kommen in die Datei `.env`
auf dem Server (Vorlage: `.env.example`), **nie** ins Git und nicht in den Chat.

## 1. Code auf GitHub

- [x] Gepusht (28.11.2026).
- [ ] Repository auf **privat** stellen (https://github.com/engincelenk/CoFon/settings, ganz unten). Es ist derzeit öffentlich.
- [ ] Pull Request von `phase-6-betrieb` nach `main` öffnen und mergen (enthält alle Phasen):
  https://github.com/engincelenk/CoFon/compare/main...phase-6-betrieb
- Danach automatisch: Tests, Konfigurationsprüfung, Terraform-Prüfung und Docker-Build bei jeder Änderung.

## 1b. Testseite unter www.itx-consulting.de/cofon

- [ ] Die Dateien aus `web/demo/` ins Website-Repo `itx-consulting` nach `public/cofon/` kopieren und pushen.
- [ ] In `legal.html` ergänzen: Die Testseite lädt nach Klick Programmteile von jsDelivr.
- Die Testseite ist eine Textsimulation im Browser, ohne Telefon und ohne Server. Ihr Programmcode ist für Besucher lesbar.
- Nach Änderungen an Flows oder Engine: `python scripts/build_web_demo.py` und neu kopieren.

## 2. Server bei Hetzner

- [ ] Konto anlegen: https://console.hetzner.cloud
- [ ] Im Konto den Vertrag zur Auftragsverarbeitung (AVV) abschließen.
- [ ] Projekt anlegen, API-Token erzeugen (Lesen und Schreiben).
- [ ] Vor `apply` prüfen, ob die Servertypen in `variables.tf` noch angeboten werden.
- [ ] Eigenen SSH-Schlüssel bereithalten; Terraform installieren.
- Variable: `HCLOUD_TOKEN` (nur in deiner PowerShell, nicht in `.env`), Werte aus `deploy/terraform/example.tfvars` in `terraform.tfvars`.
- Danach: `terraform apply` legt 2 App-Server, 1 Datenbankserver, Netz, Firewall und feste IP an.
- Kosten entstehen ab dem Anlegen.

## 3. Domain

- [ ] Keine neue Domain nötig: bei Cloudflare für `itx-consulting.de` einen A-Eintrag `cofon` auf die ausgegebene feste IP anlegen, Proxy aus („DNS only“).
- Variable: `COFON_DOMAIN=cofon.itx-consulting.de`
- Danach: Caddy holt selbst ein TLS-Zertifikat. Admin unter `https://cofon.itx-consulting.de/admin`.
- Der Pfad `www.itx-consulting.de/cofon` liegt auf GitHub Pages und kann nur die statische Testseite zeigen.

## 4. Schlüssel erzeugen

- [ ] `cofon keygen` je einmal für `COFON_MASTER_KEY`, `COFON_SESSION_SECRET`, `COFON_DB_OWNER_PASSWORD`, `COFON_DB_APP_PASSWORD`, `DEMO_IMBISS_PRINTER_TOKEN`.
  Für die zwei Datenbankpasswörter Zeichen wie `+`, `/` und `=` entfernen, weil sie in einer URL stehen.
- [ ] Für Backups ein age-Schlüsselpaar erzeugen (https://github.com/FiloSottile/age): öffentlich in `COFON_BACKUP_RECIPIENT`, privat nur bei dir.
- [ ] `COFON_MASTER_KEY` zusätzlich offline sichern. **Ohne ihn sind alle gespeicherten Daten verloren.**

## 5. Telefonie: sipgate trunking

- [ ] Konto und Anschluss bestellen: https://www.sipgate.de (Produkt „sipgate trunking“), Rufnummer wählen.
- [ ] AVV abschließen. Bestätigen lassen: TLS und SRTP, gleichzeitige Gespräche, Verhalten bei zwei Registrierungen.
- Variablen: `DEMO_IMBISS_SIP_USER` (SIP-ID), `DEMO_IMBISS_SIP_PASSWORD`
- Danach: Der Dienst `voice` meldet sich an und nimmt Anrufe an.

## 6. SMS: seven.io

- [ ] Konto: https://www.seven.io , AVV abschließen, Guthaben laden, API-Schlüssel erzeugen, Absender prüfen.
- Variablen: `COFON_SMS_API_KEY`, `COFON_SMS_SENDER`
- Danach: Bestellbestätigungen, Rückrufmeldungen und Ersatz-Bons gehen per SMS raus.

## 7. E-Mail

- [ ] Postfach mit SMTP bei einem EU-Anbieter anlegen (Port 587 mit STARTTLS oder 465), AVV abschließen.
- Variablen: `COFON_SMTP_HOST`, `COFON_SMTP_PORT`, `COFON_SMTP_USER`, `COFON_SMTP_PASSWORD`, `COFON_MAIL_FROM`
- Danach: Anliegen-Details und Warnungen kommen per E-Mail.

## 8. LLM (optional, kann später kommen)

- [ ] Ein Anbieter mit EU-Verarbeitung, AVV und Zero Data Retention, z. B. IONOS AI Model Hub (https://cloud.ionos.de), STACKIT oder Mistral (https://console.mistral.ai, ZDR beim Support beantragen).
- [ ] Zusagen schriftlich holen und in `docs/compliance/anbieter.md` eintragen.
- Variablen: `COFON_LLM_BASE_URL`, `COFON_LLM_API_KEY`, `COFON_LLM_MODEL`
- Ohne diese Werte arbeitet nur die eingebaute Regel-Erkennung. Mit ihnen werden freie Formulierungen besser verstanden.

## 9. Kontakte

- Variablen: `COFON_ALERT_EMAIL`, `COFON_ALERT_SMS` (du), `DEMO_IMBISS_OWNER_SMS`, `DEMO_IMBISS_OWNER_EMAIL` (Betrieb). Nummern im Format `+49…`.

## 10. Küchendrucker (Hardware)

- [ ] Star mC-Print3 kaufen. **Vor dem Kauf prüfen**, ob die Variante WLAN eingebaut hat; LAN-Kabel ist zuverlässiger. Phenolfreies Papier.
- [ ] Im Drucker einstellen (CloudPRNT): URL `https://<domain>/cloudprnt/demo-imbiss`, Benutzer `demo-imbiss`, Passwort = `DEMO_IMBISS_PRINTER_TOKEN`, Abfrage alle 5 Sekunden.
- [ ] Testbon drucken. Wenn Umlaute korrekt sind, in `tenant.yaml` `printer.umlauts: true` setzen.
- Danach: Bons drucken automatisch; Ausfälle melden sich per SMS/E-Mail.

## 11. Echte Daten des ersten Betriebs

- [ ] Ordner `tenants/<kunde>/` aus dem Beispiel kopieren: Name, Öffnungszeiten, Feiertage, Speisekarte mit Preisen, Allergenen, FAQ.
- [ ] Neue Variablennamen je Betrieb vergeben und in `.env` eintragen.
- [ ] `cofon validate`, Textmodus testen, ausrollen.

## 12. Rufumleitung beim Betrieb

- [ ] Umleitung der Betriebsnummer auf die neue Nummer (bei besetzt, nach Zeit oder immer).
- [ ] Rückfall festlegen: Wenn CoFon nicht erreichbar ist, klingelt das Handy des Chefs (Einstellung bei sipgate).

## 13. Ausrollen und Testen

- [ ] Schritte in [RUNBOOK.md](RUNBOOK.md) ausführen, Admin-Benutzer anlegen.
- [ ] 20 Testanrufe mit Küchenlärm, Dialekt, Handy. Notieren: Antwortzeit, falsch erkannte Gerichte und Namen.
- Das ist der größte offene Punkt: Sprachqualität und Antwortzeit wurden **noch nicht** mit echtem Telefon gemessen.

## 14. Recht und Geschäft

- [ ] Vorlagen in `docs/compliance/` anwaltlich prüfen lassen (AVV, TOMs, DSFA).
- [ ] Mit jedem Betrieb den AVV unterschreiben; Datenschutzhinweis für Anrufer veröffentlichen.
- [ ] Gewerbe, Versicherung (inkl. Vermögensschäden).
- [ ] Marke und Domain für „CoFon“ prüfen (noch nicht geprüft).
