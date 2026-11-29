# Zuarbeit zur Datenschutz-Folgenabschätzung (Art. 35 DSGVO)

Entwurf für den Verantwortlichen. Für den Imbiss ist eine DSFA vermutlich nicht zwingend,
für die spätere Arztpraxis schon (Gesundheitsdaten, neue Technik). Rechtlich prüfen lassen.

## Verarbeitung
Anruf -> Spracherkennung (flüchtig) -> fester Dialog -> strukturiertes Ergebnis -> Bon/SMS/E-Mail.

## Notwendigkeit und Verhältnismäßigkeit
- Zweck: Anrufe annehmen, wenn das Personal beschäftigt ist.
- Rechtsgrundlage: Art. 6 Abs. 1 b (Bestellung, Reservierung), f (Beschwerden, Auskunft); Einwilligung für die Bestätigungs-SMS; Allergiehinweise: ausdrückliche Einwilligung prüfen (Art. 9 Abs. 2 a).
- Alternative für Anrufer: Wunsch nach einem Menschen führt zum Rückruf.
- Speicherdauer: 30 Tage.

## Risiken und Maßnahmen

| Risiko | Maßnahme | Rest |
|---|---|---|
| Unbefugter Zugriff auf Datenbank | Verschlüsselung je Mandant, RLS, TLS, Firewall | niedrig bis mittel |
| Kompromittierter App-Server | Härtung, nur SSH-Schlüssel, Updates | mittel |
| Mandanten sehen fremde Daten | RLS, getrennte Schlüssel, Tests | niedrig |
| Falsch verstandene Bestellung oder Allergie | Rückbestätigung der Bestellung; Allergien wörtlich notiert, nicht zurückgelesen, nie bewertet | mittel |
| Anrufer weiß nicht, dass es eine KI ist | Hinweis am Anfang, nicht unterbrechbar | niedrig |
| Missbrauch (Scherzbestellungen) | Tageslimit je Nummer, Rückruf bei großen Bestellungen | mittel |
| Transkript gerät in Logs | Positivliste, Bibliotheks-Logs aus, Tests | niedrig |
| LLM-Anbieter speichert Eingaben | nur mit AVV und ZDR; sonst abgeschaltet lassen | offen bis bestätigt |
| SMS/E-Mail mitlesbar | nur Nötiges senden | mittel |
| Prompt-Injection durch Anrufer | LLM steuert nichts; Ausgaben gegen Speisekarte geprüft | niedrig |
| Biometrie | keine Sprechererkennung, keine Speicherung der Stimme | niedrig |

## Offen
Beratung durch Datenschutzbeauftragte, Konsultation der Betroffenen (Betriebe, Beschäftigte),
Entscheidung des Verantwortlichen.

## Datenschutzhinweis für Anrufer (Textvorschlag für Webseite/Aushang)
„Unsere Anrufe nimmt ein KI-Assistent an. Es wird nichts aufgezeichnet. Wir speichern nur Ihre
Bestellung oder Ihr Anliegen mit Name und Rückrufnummer und löschen die Daten nach 30 Tagen.
Verantwortlich: [Betrieb, Kontakt]. Ihre Rechte: Auskunft, Berichtigung, Löschung, Beschwerde bei
der Aufsichtsbehörde.“
