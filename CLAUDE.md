# KI-Telefonassistent – Projektbriefing für Claude Code

## Ziel
Mandantenfähiger KI-Telefonassistent für KMU im DACH-Raum (erster Ziel-Use-Case: Arztpraxis).
Ein gemeinsamer Kern, der pro Kunde über Konfiguration angepasst wird (Begrüßung, FAQ, Öffnungszeiten,
Eskalationsregeln, Kalender, Benachrichtigungen) – kein kundenspezifischer Code.

## Funktionen (MVP)
1. Eingehende Anrufe 24/7 annehmen, KI-Hinweis zu Beginn des Gesprächs (EU AI Act, Transparenz)
2. Anliegen erfassen: Name, Rückrufnummer, Kategorie, Kurzbeschreibung
3. Terminbuchung mit Kalenderabgleich (feste Dialogführung, nicht frei generativ)
4. Notfallerkennung -> sofortige Benachrichtigung (E-Mail, optional SMS) + Hinweis auf 112 / 116117
5. Weiterleitung an Menschen mit Zusammenfassung
6. Gesprächszusammenfassung per Webhook/E-Mail an den Kunden
7. Admin-Dashboard pro Mandant: Konfiguration, Anrufliste, Löschfristen
8. Später: ausgehende Terminerinnerungen (bevorzugt E-Mail/WhatsApp statt Anruf)

## Architektur-Leitlinien
- **Provider-agnostisch:** STT, LLM, TTS und Telefonie hinter austauschbaren Adaptern.
  Start optional über Voice-Plattform, Zielbild Eigenbau (Pipecat + SIP-Trunk, z. B. sipgate).
- Python (Pipecat) für die Voice-Pipeline, TypeScript für Backend/Dashboard möglich – Vorschlag machen.
- Mandantentrennung strikt (eigene Schlüssel/Schemas pro Mandant).
- Infrastruktur als Code, Deployment reproduzierbar, 2 Instanzen (Ausfallsicherheit).

## Sicherheit: Schutzklasse 3 (sehr hoher Schutzbedarf)
Gilt verbindlich für alle Designentscheidungen (Gesundheitsdaten, Art. 9 DSGVO, § 203 StGB).
- Datenminimierung: standardmäßig keine Audioaufzeichnung; Transkript nur flüchtig im Speicher;
  persistiert wird nur das strukturierte Ergebnis. Automatische Löschung (Default 30 Tage, pro Mandant konfigurierbar).
- Verarbeitung ausschließlich in EU/DE; nur Anbieter mit AVV, EU-Datenresidenz und Zero Data Retention.
  Für jede Komponente die Konformität dokumentieren (Anbieter, Region, ZDR, AVV).
- Verschlüsselung: TLS 1.2+/SRTP im Transit, AES-256 at rest, Schlüssel pro Mandant.
- Zugriff: MFA, RBAC, Least Privilege, Break-Glass-Zugang für Inhalte, unveränderliches Audit-Log.
- Logs ohne Gesprächsinhalte (nur technische Metadaten, pseudonymisiert).
- Verschlüsselte Backups, Incident-Prozess (Meldung binnen 72 h).
- Mitliefern: TOMs, AVV-Vorlage inkl. Verschwiegenheitsverpflichtung, Input für DSFA.

## Kostenrahmen (Planungswerte)
- Variable Kosten: Ziel 0,04–0,06 €/Gesprächsminute (Eigenbau, EU-konform)
- Fixkosten Technik + Betrieb: ca. 100–360 €/Monat
- Telemetrie muss Minuten und Kosten pro Mandant erfassen (Abrechnung, Deckungsbeitrag).

## Erste Schritte
1. Architekturvorschlag mit Komponenten, Datenflüssen und Schutzmaßnahmen pro Datenfluss
2. Anbieterauswahl je Komponente mit Begründung (EU/ZDR/AVV, Latenz, Kosten)
3. Repo-Gerüst, Konfigurationsschema pro Mandant, lokaler Testmodus ohne echte Telefonie
4. Arztpraxis als erste Beispielkonfiguration

## Arbeitsweise
- Vor größeren Entscheidungen kurz Optionen + Empfehlung vorlegen.
- Keine echten Patientendaten in Tests; nur synthetische Daten.
- Secrets nie ins Repo; .env.example pflegen.
