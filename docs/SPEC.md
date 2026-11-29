# CoFon – Spezifikation, Version 2

Stand: 29.11.2026. **Freigegeben am 29.11.2026** („Setze alles um“). Bis dahin wird nichts weiter gebaut und
nichts gepusht. Version 1 entstand zusammen mit dem Code; Version 2 gleicht das mit der
Konzeptphase und den Regeln aus `CLAUDE.md` ab.

Statuszeichen: **[gebaut]** vorhanden und automatisch getestet · **[ungeprüft]** vorhanden, aber
nie in echt gelaufen · **[fehlt]** nicht gebaut · **[Fehler]** vorhanden, aber fehlerhaft.

**Stand 29.11.2026, nach der Umsetzung:** Die Fehler aus der Fachprüfung sind weitgehend
behoben (Abschnitt 0). Alles ist automatisch getestet, aber **nichts davon lief je mit echtem
Telefon, Drucker, SMS oder Server**. 

Die ausführlichen Teildokumente der Fachprüfung (Anforderungen, Architektur, Sicherheit, Test,
Betrieb, UI, Datenmodell, Kosten) werden nicht veröffentlicht, solange dieses Repository
öffentlich ist.

## 0. Befunde der Fachprüfung und ihr Stand

Die Statusangaben weiter unten und in den Teildokumenten beschreiben den Stand **vor** der
Umsetzung. Maßgeblich ist diese Liste.

**Behoben, mit Test**
- Ergebnis und Ausgaben werden gemeinsam gespeichert; Zustellung mit Wiederholung und Warnung.
- Korrekturen („den Dürüm ohne Zwiebeln“, „statt“, „nur einen“), zwei Größen in einem Satz.
- Mehr Allergie- und Notfallformulierungen; Notfallmeldung mit Rückrufnummer, 112 und 116117.
- Storno und Ändern nur für die Anrufernummer; keine Überbuchung; SMS nur an die Anrufernummer.
- Datenbankfunktion gehärtet; Sitzungen, Rollen, Login-Bremse.
- Neu: Bestellung/Reservierung ändern, Bestellstand, Reservierungs-SMS, Tagesliste, Webhook,
  Konfigurationsansicht, Branchenpaket-Ordner, Anliegen nach 7 Tagen gelöscht.

**Geschrieben, aber erst nach Push (CI) oder auf dem Server prüfbar**
- Backup und Wiederherstellung, Erstinstallation, Ein-Server-Variante, Zugänge je Dienst,
  verschlüsseltes Volume, Umschalten auf den Standby.

**Offen**
- Echte Telefonie, Spracherkennung, Antwortzeit, Drucker, SMS, E-Mail (P3, P5).
- Wechsel von Haupt- und Mandantenschlüssel; externer Schlüsseldienst.
- Web-Demo selbst hosten (E16, braucht Änderung an der Website).
- Branchenlogik ist noch im Kern (vor dem zweiten Paket trennen).
- Allergie-Einwilligung, Datenschutzhinweis im Anruf, Anwaltsprüfung (P6).
- Dialog: kein gestuftes Nachfragen, keine Ansage bei langer Denkpause, Anrufer außerhalb
  Deutschlands werden bei Nummern mit führender 0 wie deutsche behandelt.
- Die Regel-Erkennung versteht nur typische Formulierungen. Das zeigt erst der echte Betrieb.

## 1. Produkt

CoFon ist eine mandantenfähige Voice-Plattform für KMU im DACH-Raum.

- **Kern** (einmal): Telefonie, Sprache, Dialog-Engine, Daten, Ausgaben, Admin.
- **Branchenpakete** (je Branche): Flows, Texte, Regeln, Ausgaben.
- **Betrieb** (je Kunde): nur Konfigurationsdateien. Kein kundenspezifischer Code.
- Du erstellst die Flows als Dateien im Repo. Der Kunde konfiguriert nichts.

Reihenfolge der Branchen: **Gastro zuerst** (Imbiss), später Arztpraxis, Handwerk und weitere
(Hausverwaltung, Kanzlei, Physio, Friseur). `CLAUDE.md` nennt noch die Arztpraxis als ersten
Fall; im Gespräch wurde auf Gastro umgestellt. `CLAUDE.md` wurde nicht geändert.

Stand der Plattformidee: Kern und Flows sind getrennt, aber es gibt **noch kein Paketkonzept**.
Alle Flows liegen in einem Ordner und die Bausteine enthalten Gastro-Logik. [fehlt]

## 2. Wer benutzt was

| Rolle | Bekommt | Muss tun |
|---|---|---|
| Anrufer (Gast) | Telefonat, auf Wunsch SMS | nichts installieren |
| Betrieb (Besitzer) | Bon aus dem Drucker, Meldungen per SMS/E-Mail | **im Normalfall nichts** |
| Betreiber (du) | Admin, Warnungen, Abrechnung | Einrichtung, Speisekarte, Betreuung |

Änderungswünsche des Besitzers („Pommes sind aus“) gehen an dich; du stellst sie im Admin um.

## 3. Gastro-Anwendungen

| Anwendung | Inhalt | Stand |
|---|---|---|
| Abholbestellung | Gerichte, Größe, Extras, Weglassen, Summe aus Code, Abholzeit, Name, Nummer | [Fehler]: Korrekturen verfälschen den Korb |
| Wartezeit | steigt mit offenen Bestellungen, Obergrenze, manuell überschreibbar | [gebaut] |
| Vorbestellung bei Ladenschluss | für die nächste Öffnung | [gebaut] |
| Reservierung | Tag, Uhrzeit, Personen, Kapazität, Alternativzeit | [Fehler]: Überbuchung, Korrektur der Personenzahl |
| Storno | Bestellung oder Reservierung über die Nummer | [Fehler]: fremde Buchungen stornierbar |
| **Ändern** einer bestehenden Bestellung/Reservierung | in einem neuen Anruf | **[fehlt]** (nur Storno und neu) |
| Auskunft | Öffnungszeiten, Preise, FAQ aus hinterlegten Texten | [gebaut] |
| Gruppen/Feiern | Anfrage, Rückruf durch den Chef | [gebaut] |
| Beschwerde/Fundsache | Anliegen aufnehmen, Rückruf | [gebaut] |
| Wunsch nach Mensch | Rückruf mit Zusammenfassung (**entschieden**: kein Live-Durchstellen) | [gebaut] |
| Allergiehinweis | wörtlich notieren, nie bewerten | [Fehler]: nicht alle Formulierungen erkannt |
| Notfall | Hinweis 112, Meldung an den Betrieb | [Fehler]: ohne Rückrufnummer; **116117 fehlt** |
| Große Bestellung | Rückruf zur Bestätigung | [gebaut] |
| Missbrauchsschutz | höchstens 3 Bestellungen je Nummer und Tag | [Fehler]: umgehbar |
| Reservierungsbestätigung an den Gast | SMS | **[fehlt]** |
| Tagesangebot, Tagesabschluss, Auswertung | | [fehlt], später |

Immer: KI-Hinweis zu Beginn, keine Zahlungsdaten, Dialogführung fest (das LLM erkennt nur
Inhalte).

## 4. Beim Kunden: nur ein Drucker

- Vorkonfigurierter **Star mC-Print3 mit CloudPRNT**; er holt Aufträge per HTTPS von deinem Server.
  Keine Router-Einstellung, keine Star-Cloud.
- Eigenes Token je Betrieb. [gebaut]
- Meldet Papier leer / Deckel offen; Ausfall wird erkannt. [gebaut, ungeprüft am Gerät]
- Rückfall: Bon per SMS/E-Mail an den Betrieb, Warnung an dich. [Fehler]: Bon kann verloren gehen
- Kein Tablet, keine App, kein WhatsApp im MVP (**entschieden**).
- Rufnummer: Der Betrieb behält seine Nummer und leitet um; bei Ausfall klingelt sein Handy.
  (Einstellung beim Anbieter, [ungeprüft]).

## 5. Admin (nur für dich)

| Funktion | Stand |
|---|---|
| Login mit Passwort und zweitem Faktor | [gebaut] |
| Kundenliste mit Ampel, Minuten, Kosten | [gebaut] |
| Anrufliste ohne Inhalte | [gebaut] |
| Schalter Ausverkauft, Wartezeit, Pause | [gebaut] |
| Abrechnung als CSV (Befehl) | [gebaut] |
| Konfiguration und Löschfrist ansehen (`CLAUDE.md` MVP 7) | **[fehlt]** |
| Rollen (RBAC) | **[fehlt]** |
| Erreichbar im Netz | **[fehlt]**, braucht einen Server |

Unter www.itx-consulting.de/cofon läuft nur eine **Textsimulation** des Anrufs im Browser
(kein Telefon, kein Server, kein Admin). Die Website holt sie aus dem Branch `main` von CoFon:
**Was nach `main` gepusht wird, geht beim nächsten Website-Build online.**

## 6. Architektur und Datenflüsse

```
Anrufer -> sipgate -> voice (Pipecat) : Sprache->Text, Dialog-Engine, Text->Sprache
                                  |-> LLM (optional, nur Erkennung)
                                  v
                          Postgres  <- api (Drucker, Admin) <- worker (Wächter, Löschen)
                                  v
                     Bon (Drucker) · SMS · E-Mail
```

| # | Datenfluss | Daten | Schutz |
|---|---|---|---|
| 1 | Anrufer → sipgate → Server | Sprache, Rufnummer | SIP über TLS, SRTP erzwungen [ungeprüft] |
| 2 | Audio → Spracherkennung | Sprache | auf dem eigenen Server, nichts gespeichert [ungeprüft] |
| 3 | Aussage → LLM | Text, kann Namen enthalten; keine Rufnummer | TLS; nur mit AVV und ZDR; abschaltbar |
| 4 | Engine → Datenbank | Ergebnis | TLS, Mandantentrennung, Felder je Mandant verschlüsselt [gebaut] |
| 5 | Drucker ← Server | Bon mit Name, Nummer | HTTPS, Token; Inhalt nach Druck gelöscht [gebaut] |
| 6 | Server → SMS | Nummer, Bestelltext | TLS zum Anbieter; SMS selbst unverschlüsselt |
| 7 | Server → E-Mail | Anliegen | TLS erzwungen zum Postfach |
| 8 | Du → Admin | Betriebsdaten ohne Inhalte | HTTPS, 2 Faktoren, CSRF-Schutz [gebaut] |
| 9 | Backups | Datenbankabzug | verschlüsselt (age) [ungeprüft] |
| 10 | Logs | nur technische Felder | Positivliste, Bibliotheks-Logs aus [gebaut] |

## 7. Abgleich mit den Regeln aus CLAUDE.md

| Regel | Stand |
|---|---|
| Keine Audioaufzeichnung, Transkript nur flüchtig | erfüllt |
| Nur strukturiertes Ergebnis speichern | **teilweise**: bei Beschwerde, Rückruf, Notfall und Allergie wird der gesprochene Satz verschlüsselt gespeichert (Entscheidung E6) |
| Löschung automatisch, je Mandant | erfüllt |
| Nur EU, AVV, ZDR, je Komponente dokumentiert | **offen**: dokumentiert, aber keine Zusage liegt vor |
| TLS 1.2+/SRTP | vorgesehen, SIP ungeprüft |
| AES-256 at rest, Schlüssel je Mandant | Felder erfüllt; Platte (LUKS) ist Handarbeit; Backups nutzen ChaCha20 statt AES |
| Eigene Schlüssel/Schemas je Mandant | eigene Schlüssel; **gemeinsames Schema** mit Row-Level-Security (E7) |
| MFA, RBAC, Least Privilege | MFA ja, **RBAC fehlt** |
| Break-Glass für Inhalte | Befehl vorhanden, **zeigt nur Bestellungen** |
| Unveränderliches Audit-Log | ja, ein Datenbank-Superuser könnte es abschalten |
| Backups, Incident-Prozess | Skripte und Ablauf vorhanden, Wiederherstellung ungeprüft |
| TOMs, AVV-Vorlage mit Verschwiegenheit, DSFA-Input | Entwürfe vorhanden, nicht anwaltlich geprüft |
| Provider-Adapter | LLM und Spracherkennung austauschbar; Sprachausgabe, Telefonie, SMS nur teilweise |
| IaC, reproduzierbar | Terraform und Docker, in der CI geprüft; **nie ausgerollt** |
| 2 Instanzen | zweiter Server als Standby, **Umschalten von Hand**; Datenbank einfach |
| Telemetrie Minuten und Kosten je Mandant | erfüllt, Kostensätze sind Annahmen |
| Lokaler Testmodus, synthetische Daten | erfüllt |
| Secrets nie im Repo, `.env.example` | erfüllt |
| Webhook/E-Mail-Zusammenfassung je Gespräch (MVP 6) | **teilweise**: E-Mail nur bei Anliegen; **Webhook fehlt** |
| Terminbuchung mit Kalender (MVP 3) | **fehlt**; für Gastro nur Kapazität |
| Anbieterwahl mit Latenz und Kosten begründet | **fehlt**, nichts gemessen |
| Vor größeren Entscheidungen Optionen vorlegen | bisher nicht eingehalten, deshalb Abschnitt 12 |

## 8. Anbieter je Komponente

| Komponente | Vorschlag | Alternative | AVV / ZDR | Latenz / Kosten |
|---|---|---|---|---|
| Telefonie | sipgate trunking (DE) | anderer deutscher SIP-Trunk | offen / – | nicht gemessen |
| Spracherkennung | eigener Whisper | EU-API (z. B. Mistral) | entfällt / ja | auf CPU unbekannt, größtes Risiko |
| Sprachausgabe | Piper, eigener Server | EU-Cloud-Stimme | entfällt / ja | keine Zusatzkosten |
| LLM | IONOS AI Model Hub (DE) | Mistral, STACKIT, ohne LLM | offen / offen | Schätzung 5–15 €/Monat je Betrieb |
| SMS | seven.io (DE) | anderer | offen / offen | ca. 0,08 € je SMS (Annahme) |
| E-Mail | EU-Postfach | – | offen | gering |
| Hosting | Hetzner (DE) | IONOS, STACKIT | offen / – | Preise vor Bestellung prüfen |
| Code, CI | GitHub (USA) | – | keine Personendaten | – |
| Web-Demo | jsDelivr (USA) lädt Programmteile | selbst hosten | IP-Adresse der Besucher | – |

## 9. Konfiguration je Mandant

`tenants/<kunde>/tenant.yaml` (Öffnungszeiten, Regeln, FAQ, Drucker, Löschfrist, Kostensätze),
`menu.yaml` (Karte), `flows/*.yaml` (Abläufe). Geheimnisse nur als Name einer Umgebungsvariable.
Prüfung mit `cofon validate`. Live-Schalter in der Datenbank. [gebaut]
Offen: Flows und Texte je Kunde oder Branche überschreiben. [fehlt]

## 10. Preis und Kosten (alles Schätzungen)

- Preisrahmen aus dem Gespräch: **99–149 € netto je Monat**, Einrichtung einmalig 149–299 €.
- Annahme je Imbiss: ca. **1.300 Minuten/Monat**.
- Zielwert variabel: 0,04–0,06 €/Min. (`CLAUDE.md`), im Gespräch bis 0,08. Das sind 52–104 €.
- Frühere Schätzung mit vielen SMS: 85–150 € je Betrieb. **Dann bleibt bei 129 € fast keine Marge.**
- Fix: ca. 100–360 €/Monat. Drucker ca. 315 € brutto je Betrieb.
- Wettbewerb (Anbieterangaben, 28.11.2026): IONOS/STRATO pauschal ca. 80 € netto.
- Dein Unterschied: persönliche Betreuung vor Ort, fertig eingerichtet, Ablauf bis zum Bon,
  mehrere Gastro-Anwendungen, Datenschutz.

Folge: Kosten im Testbetrieb messen, bevor Preise zugesagt werden. SMS begrenzen.

## 11. Phasen

### Bereits vorhanden (frühere Phasen 0–6)
Dialog-Engine, Datenschicht, Sprachpipeline, Bon/SMS/E-Mail, Admin, Docker/Terraform,
Dokumente. Automatische Tests, Terraform-Prüfung und Docker-Build liefen auf GitHub grün.
**Nie in echt gelaufen:** Anruf, Spracherkennung, Antwortzeit, Drucker, SMS, E-Mail, Server,
Backup-Wiederherstellung.

### P1 – Freigabe und Entscheidungen
- **Ziel:** dieses Dokument ist verbindlich.
- **Lieferumfang:** Entscheidungen E1–E10, angepasstes Spec.
- **Abnahme:** du schreibst „freigegeben“.
- **Abhängigkeiten:** keine. **Risiko:** gering.
- **Deine TODOs:** Abschnitt 12 beantworten.

### P1b – Kritische Fehler beheben
- **Ziel:** keine verlorenen Bestellungen, kein Fremdstorno, richtig verstandene Bestellungen.
- **Lieferumfang:** Abschnitt 0 ohne Betriebsteil; je Fehler zuerst ein Test, dann die Korrektur.
- **Abnahme:** neue Tests grün; Probegespräche von dir abgenommen; `CLAUDE.md`-Abgleich neu.
- **Abhängigkeiten:** P1. **Risiko:** mittel (Spracherkennung ändert die Fehlerbilder noch).
- **Deine TODOs:** 10 bis 20 typische Bestellsätze aus dem Imbiss-Alltag liefern.

### P2 – Testserver im Netz
- **Ziel:** Admin und Drucker-Schnittstelle unter `cofon.itx-consulting.de`, nur erfundene Daten.
- **Lieferumfang:** Terraform für einen Server (heute fest drei), Betriebsfehler aus
  Abschnitt 0 beheben, Datenbank, TLS, Admin-Login, Backup.
- **Abnahme:** Login vom iPhone; Backup einmal wiederhergestellt.
- **Abhängigkeiten:** P1. **Risiko:** erste echte Ausführung von Terraform und Compose.
- **Deine TODOs:** Hetzner-Konto und AVV, API-Token, DNS-Eintrag bei Cloudflare, Schlüssel.

### P3 – Echte Telefonie und Sprachqualität
- **Ziel:** Beweisen, dass ein Anruf gut genug funktioniert. Wichtigster Risikotest.
- **Lieferumfang:** SIP-Anbindung, Messung von Antwortzeit und Erkennung, Vergleich eigener
  Whisper gegen eine EU-API, LLM-Test, Korrekturen.
- **Abnahme (Vorschlag):** 20 Testanrufe; Antwort meist unter 1,5 s; mindestens 8 von 10
  Bestellungen ohne Fehler; Verschlüsselung SIP/SRTP nachgewiesen.
- **Abhängigkeiten:** P2. **Risiko:** hoch (Dialekt, Lärm, CPU-Latenz).
- **Deine TODOs:** sipgate trunking mit Nummer, optional LLM-Zugang, Testanrufer.

### P4 – Lücken zum Konzept schließen
- **Ziel:** Gastro-Paket vollständig und Plattform sauber.
- **Lieferumfang:** Ändern von Bestellung/Reservierung, Bestätigung für Reservierungen,
  116117-Hinweis, Webhook/Zusammenfassung, Admin zeigt Konfiguration und Löschfrist, Rollen,
  Break-Glass vollständig, Branchenpaket-Struktur, Ergebnisse der Entscheidungen E6/E7.
- **Abnahme:** je Punkt ein automatischer Test; Probegespräche von dir abgenommen.
- **Abhängigkeiten:** P1; Reihenfolge nach den Erkenntnissen aus P3. **Risiko:** mittel.
- **Deine TODOs:** Texte und Abläufe prüfen.

### P5 – Drucker und Ausgaben beim Betrieb
- **Ziel:** Bon kommt zuverlässig an.
- **Lieferumfang:** Drucker eingerichtet, Einrichtungs-Checkliste, SMS und E-Mail echt.
- **Abnahme:** 50 Testbons; Papier leer, Deckel offen, WLAN aus lösen die Warnung und den
  Rückfall aus.
- **Abhängigkeiten:** P2. Kann parallel zu P3/P4 laufen. **Risiko:** mittel (WLAN, Umlaute).
- **Deine TODOs:** Drucker kaufen (WLAN-Variante prüfen), seven.io, E-Mail-Postfach.

### P6 – Reif für echte Daten
- **Ziel:** darf rechtlich und technisch mit echten Anrufern laufen.
- **Lieferumfang:** AVVs und ZDR-Zusagen, geprüfte Vertragsdokumente, Datenschutzhinweis,
  verschlüsselte Platte, Wiederherstellungstest, externe Überwachung, Standby-Test, Repo privat.
- **Abnahme:** Anbietertabelle ohne „offen“; Anwalt hat zugestimmt.
- **Abhängigkeiten:** P2–P5. **Risiko:** Dauer externer Zusagen.
- **Deine TODOs:** Verträge, Anwalt, Gewerbe, Versicherung, Namensprüfung.

### P7 – Pilot mit 3–5 Betrieben
- **Ziel:** Nutzen, Kosten und Betreuungsaufwand messen.
- **Lieferumfang:** Einrichtung je Betrieb, Auswertung, Preisentscheidung.
- **Abnahme:** 4 Wochen Betrieb; echte Kosten je Betrieb bekannt; Zufriedenheit erfragt.
- **Abhängigkeiten:** P6. **Risiko:** Vertrieb, Marge.
- **Deine TODOs:** Betriebe gewinnen (Raum Pleidelsheim), betreuen.

### P8 – Weitere Branchen und Ausbau
- **Ziel:** zweites Branchenpaket (Arztpraxis oder Handwerk).
- **Lieferumfang:** Kalenderabgleich, ggf. Termin-Erinnerungen; für Praxis strengere Vorgaben
  (§ 203 StGB, DSFA, getrennte Schemas prüfen); Kassenanbindung und WhatsApp nur als Option.
- **Abnahme:** eigene Spezifikation je Paket.
- **Abhängigkeiten:** P7. **Risiko:** hoch bei Gesundheitsdaten.

## 12. Offene Entscheidungen

| Nr. | Frage | Optionen | Empfehlung |
|---|---|---|---|
| E1 | Was zuerst? | a) echte Telefonie testen · b) Funktionslücken schließen | **a**: Sprachqualität entscheidet, ob das Produkt trägt |
| E2 | Server im Test | a) ein Server · b) gleich 2 App + 1 DB | **a** bis zum Pilot, günstiger |
| E3 | Spracherkennung | a) eigener Whisper · b) EU-API · c) GPU-Server | **a**, in P3 gegen b messen |
| E4 | LLM | a) ohne · b) IONOS · c) Mistral | **b** testen, nur mit AVV/ZDR; sonst a |
| E5 | Admin | a) eigener Mini-Admin (gebaut) · b) Open-Source-Baukasten | **a** |
| E6 | Gesprochene Sätze bei Beschwerde/Allergie | a) speichern wie jetzt, 30 Tage · b) speichern, nach 7 Tagen löschen · c) nur Kategorie | **b** |
| E7 | Mandantentrennung | a) ein Schema mit Row-Level-Security · b) Schema je Mandant | **a** für Gastro; vor der Praxis neu bewerten |
| E8 | Repo | a) privat (Website dann Variante B) · b) öffentlich lassen | **a**, spätestens jetzt, da Briefing und Verträge darin liegen |
| E9 | Preis im Pilot | a) 79 € + Einrichtung · b) 129 € · c) Minutenpakete | **a**, danach aus gemessenen Kosten ableiten |
| E10 | SMS an Gäste | a) nur auf Wunsch (gebaut) · b) nie · c) immer | **a** |
| E11 | Fehler aus Abschnitt 0 | a) vor den Testanrufen beheben (P1b) · b) nebenbei | **a** |
| E12 | Storno/Ändern am Telefon | a) nur bei passender Anrufernummer, sonst Rückruf · b) wie jetzt | **a** |
| E13 | Bon und Meldungen | a) Warteschlange mit Wiederholung, erst nach Zustellung löschen · b) nur Löschzeitpunkt verschieben | **a** |
| E14 | Allergie in SMS | a) nur „Allergie, bitte Gast anrufen“ · b) voller Text | **a**; Einwilligung anwaltlich klären |
| E15 | Lizenz der Sprachausgabe (Piper, laut Prüfung GPL-3.0) | a) Lizenz prüfen, als eigenen Dienst trennen · b) andere Stimme | **a** vor P7 |
| E16 | Web-Demo | a) Programmteile selbst hosten · b) weiter jsDelivr | **a** vor Kundenwerbung |
| E17 | Wartezeit/Ausverkauft im Admin | a) enden nachts automatisch · b) bleiben | **a** |

Weitere Detailentscheidungen mit Empfehlung stehen in den Teildokumenten. Mit „alle
Empfehlungen“ gelten auch diese, soweit sie diesem Dokument nicht widersprechen.

Bereits entschieden: Gastro zuerst · Python · Flows als Dateien · nur Drucker beim Betrieb ·
Rückruf statt Live-Durchstellen · kein WhatsApp im MVP · Arbeitsname CoFon (Marke/Domain
ungeprüft).

## 13. Technische Entscheidungen im vorhandenen Code

1. Alles in Python, kein TypeScript.
2. Pipecat mit eingebautem SIP, kein Asterisk. Ersatz bei Problemen: Asterisk.
3. Piper lokal für die Sprachausgabe.
4. Hauptschlüssel als Server-Geheimnis; Mandantenschlüssel verschlüsselt in der Datenbank.
5. Bon als reiner Text.
6. SIP REFER ist vorbereitet, aber abgeschaltet.

Diese sind mit der Freigabe ebenfalls änderbar.

## 14. Nicht im MVP

Tablet, App, WhatsApp, Flow-Baukasten, Kunden-Login, Lieferung, Zahlung am Telefon,
Kassenanbindung, ausgehende Anrufe.

## 15. Arbeitsregeln

Umsetzung und jeder Push oder Pull Request nur nach deiner Erlaubnis. Vor größeren
Entscheidungen Optionen mit Empfehlung. Nur erfundene Testdaten. Keine Secrets ins Repo.
