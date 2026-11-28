# CoFon – Spezifikation für die Umsetzung

Stand: 28.11.2026. CoFon ist eine mandantenfähige Voice-Plattform für KMU im DACH-Raum.
Anwendungen (Bestellung, Reservierung, Auskunft …) sind Flows auf einem gemeinsamen Kern.
Erster Anwendungsfall: **Gastro / Imbiss**. Die Arztpraxis aus dem ersten Briefing folgt später.

## 1. Ziele und Nicht-Ziele

**Ziele (MVP)**
- Anrufe annehmen, KI-Hinweis zu Beginn (Art. 50 KI-VO).
- Abholbestellung mit Speisekarte, Varianten, Extras, Preisen aus Code.
- Tischreservierung, Stornierung, Auskunft aus hinterlegten Texten, Gruppenanfrage, Beschwerde.
- Rückruf-/Weiterleitungswunsch mit Zusammenfassung an den Betrieb.
- Bon auf Cloud-Drucker (Star CloudPRNT), Rückfall auf SMS/E-Mail.
- Der Betrieb muss im Normalfall nichts tun.
- Kleine Admin-Oberfläche nur für den Betreiber (dich).

**Nicht im MVP:** Tablet/App/WhatsApp, Flow-Baukasten, Kunden-Login, Lieferung, Zahlung am
Telefon, Kassenanbindung, ausgehende Anrufe.

## 2. Architektur

```
Anrufer -> sipgate trunking --TLS/SRTP--> voice (Pipecat + SIP)
                                            VAD -> STT -> Dialog-Engine -> TTS
                                                          |  \-- LLM (nur Slot-Erkennung, EU)
                                                          v
                          Postgres (RLS, verschlüsselte Felder, Audit-Log)
                                                          ^
Küchendrucker --HTTPS-Polling--> api (CloudPRNT, Admin, Health)
                                 worker (Druck-Überwachung, SMS/E-Mail, Löschfristen)
```

| Baustein | Technik | Ordner |
|---|---|---|
| Konfiguration | YAML je Mandant, geprüft mit Pydantic | `tenants/`, `flows/` |
| Dialog-Engine | Zustandsautomat, deterministisch | `src/cofon/engine/` |
| Spracherkennung der Inhalte (NLU) | Regeln, optional LLM | `src/cofon/nlu/` |
| Daten | Postgres 16, psycopg | `src/cofon/data/`, `db/` |
| Ausgaben | Bon, SMS, E-Mail | `src/cofon/outputs/` |
| HTTP | FastAPI | `src/cofon/api/` |
| Telefonie/Sprache | Pipecat | `src/cofon/voice/` |
| Betrieb | Docker, Terraform (Hetzner), Caddy | `deploy/` |

## 3. Konfiguration je Mandant

- `tenants/<id>/tenant.yaml`: Name, Öffnungszeiten, aktive Flows, Bestell- und
  Reservierungsregeln, FAQ, Benachrichtigung, Drucker, Löschfrist, Kostensätze.
- `tenants/<id>/menu.yaml`: Gerichte, Synonyme, Varianten, Extras, Allergene, Preise.
- `flows/<name>.yaml`: Zustände, Sprechtexte, Übergänge. Gilt für alle Mandanten.
- Geheimnisse und private Nummern stehen nie im YAML, nur der **Name** der Umgebungsvariable.
- `cofon validate` prüft alles; CI führt es bei jeder Änderung aus.
- Live-Schalter (Ausverkauft, Wartezeit, Pause) liegen in der Datenbank, nicht im Repo.

## 4. Dialogregeln (gelten immer, nicht per YAML abschaltbar)

1. Erster Satz jedes Anrufs enthält den KI-Hinweis.
2. Preise und Summen rechnet nur Code.
3. Das LLM führt den Dialog nicht. Es liefert nur Kandidaten (Gericht, Menge, Anliegen),
   die gegen die Speisekarte geprüft werden.
4. Notfallwörter -> Hinweis auf 112, Meldung an den Betrieb.
5. Wunsch nach einem Menschen oder wiederholtes Nichtverstehen -> Rückruf anbieten.
6. Allergiehinweise werden wörtlich notiert, nie bewertet.
7. Keine Zahlungsdaten.

## 5. Datenschutz und Sicherheit (Schutzklasse 3)

- Keine Audioaufzeichnung. Audio und Transkript bleiben im Arbeitsspeicher.
- Gespeichert wird nur das Ergebnis (Bestellung, Reservierung, Anliegen) plus technische Anrufdaten.
- Name, Telefonnummer, Freitext: AES-256-GCM mit einem Schlüssel je Mandant. Diese Schlüssel
  sind mit einem Hauptschlüssel verpackt, der nicht in der Datenbank liegt.
- Suche nach Telefonnummer nur über HMAC.
- Postgres Row-Level-Security, App-Rolle ohne `BYPASSRLS`.
- Audit-Log mit Hash-Kette; Ändern und Löschen sind per Trigger gesperrt.
- Logs nur mit technischen Feldern (Positivliste). Bibliotheks-Logs, die Transkripte
  enthalten könnten, sind abgeschaltet.
- Löschfrist Standard 30 Tage, je Mandant einstellbar; Worker löscht täglich.
- Admin: Passwort (Argon2) plus TOTP, CSRF-Schutz, Login-Bremse.
- Transit: TLS (HTTPS, SIP) und SRTP (Medien).

## 6. Entscheidungen (ADR, kurz)

| Nr. | Entscheidung | Grund | Folge / Risiko |
|---|---|---|---|
| 1 | Alles in Python, kein TypeScript | Eine Sprache, wenige Seiten | Kein Single-Page-Frontend |
| 2 | Pipecat mit eingebautem SIP-Transport, kein Asterisk | Ein Dienst weniger | SIP-Transport ist neu; Ersatz wäre Asterisk |
| 3 | sipgate trunking mit TLS und SRTP | Deutscher Anbieter, Verschlüsselung laut Hilfe | Mit echtem Konto prüfen |
| 4 | Sprachausgabe Piper lokal | Kostenlos, nichts verlässt den Server | Stimme einfacher als Cloud-TTS |
| 5 | Spracherkennung über OpenAI-kompatible Schnittstelle, Standard: eigener Whisper-Server | Datenschutz, Fixkosten | Latenz auf CPU messen; sonst EU-API |
| 6 | LLM optional, OpenAI-kompatibel (IONOS, STACKIT, Mistral) | Anbieter tauschbar | Ohne LLM arbeitet die Regel-Erkennung |
| 7 | Schlüssel: Hauptschlüssel als Server-Secret, Mandantenschlüssel in der DB | Einfach, ohne eigenen Dienst | OpenBao später |
| 8 | Admin mit FastAPI-Seiten statt Admin-Baukasten | Nur 3 Seiten; ein generischer Baukasten würde alle Tabellen zeigen | Weicht vom ersten Vorschlag ab |
| 9 | Bon als `text/plain` | Läuft ohne Star-Befehlssatz | Kein Fett/Großdruck; später `starprnt` |
| 10 | Weiterleitung = Rückruf mit Zusammenfassung; SIP REFER nur zuschaltbar | REFER wird von Carrier-Trunks oft nicht unterstützt | Kein Live-Durchstellen im MVP |
| 11 | Hosting Hetzner: 2 App-Server, 1 DB-Server | Günstig, EU | DB ist Einzelpunkt; Backups und Wiederanlauf |
| 12 | Zweiter App-Server als Standby mit umhängbarer IP, Telefonie nur auf dem aktiven | Vermeidet doppelte SIP-Anmeldung und Zertifikate | Umschalten von Hand |

## 7. Phasen und Abnahmekriterien

| Phase | Inhalt | Abnahme |
|---|---|---|
| 0 | Repo, Paket, Konfigurationsschema, Beispielmandant, CI | `cofon validate` und CI grün |
| 1 | Dialog-Engine, Regel-/LLM-Erkennung, Textmodus | Simulierte Gespräche für alle Flows als Tests; `cofon chat` |
| 2 | Postgres, RLS, Verschlüsselung, Audit, Löschfristen, Nutzung/CSV | Test beweist: Mandant A sieht B nicht; DB enthält keine Klartext-Namen |
| 3 | Sprachpipeline und SIP | Pipeline-Test mit simulierten Sprach-Ereignissen; Testanruf (braucht deine Zugänge) |
| 4 | CloudPRNT, SMS, E-Mail, Drucker-Überwachung | Protokolltest Poll/Get/Delete; Ausfall löst SMS aus |
| 5 | Admin: Kundenliste, Anrufliste, Schalter, MFA | Login nur mit TOTP; Schalter wirkt im nächsten Anruf |
| 6 | Docker, Terraform, Backups, Monitoring, Compliance-Dokumente | Reproduzierbares Deployment; TOMs, AVV, DSFA-Input, Anbietermatrix |

## 8. Kosten (Schätzung, nicht gemessen)

Ziel variabel 0,04–0,08 €/Min. Annahme je Imbiss: ca. 1.300 Min/Monat. Telemetrie erfasst
Minuten, SMS und LLM-Token je Anruf, damit die Schätzung ersetzt werden kann.
Kostensätze stehen in `tenant.yaml` (`rates`).

## 9. Offene Risiken

- Erkennungsqualität bei Dialekt, Küchenlärm, Namen: nur mit echten Testanrufen messbar.
- Latenz der eigenen Spracherkennung ohne GPU.
- sipgate: Verhalten bei zwei registrierten Instanzen ist ungeklärt.
- Auftragsverarbeitung und Zero Data Retention je Anbieter müssen schriftlich vorliegen.
- Name „CoFon": Marke und Domain ungeprüft.

## 10. Stand der Umsetzung

| Phase | Stand | Noch nicht geprüft |
|---|---|---|
| 0 bis 2 | umgesetzt, automatische Tests (auch gegen echtes Postgres 16) | – |
| 3 | umgesetzt, Pipeline mit simulierten Sprach-Ereignissen getestet | echter Anruf, SIP-Anmeldung, Spracherkennung, Antwortzeit |
| 4 | umgesetzt, CloudPRNT-Ablauf nach Star-Dokumentation getestet | echter Drucker, echter SMS- und E-Mail-Versand |
| 5 | umgesetzt, getestet | Ansicht auf dem iPhone |
| 6 | geschrieben | Docker-Build und Terraform (erst in der CI bzw. beim Ausrollen), Backup-Wiederherstellung |
