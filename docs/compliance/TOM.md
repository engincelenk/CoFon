# Technische und organisatorische Maßnahmen (Art. 32 DSGVO) – Entwurf

Vor Verwendung rechtlich prüfen. „Umgesetzt“ heißt: im Code oder in der Konfiguration
vorhanden. „Betrieb“ heißt: muss beim Einrichten oder laufend getan werden.

| Bereich | Maßnahme | Stand |
|---|---|---|
| Datenminimierung | Keine Audioaufzeichnung; Audio und Transkript nur im Arbeitsspeicher | Umgesetzt |
| Datenminimierung | Gespeichert werden nur Bestellung, Reservierung, Anliegen, technische Anrufdaten | Umgesetzt |
| Datenminimierung | Bon- und Nachrichteninhalte werden nach Zustellung gelöscht | Umgesetzt, getestet |
| Löschung | Automatisch, Standard 30 Tage, Anliegen 7 Tage, je Mandant einstellbar | Umgesetzt |
| Löschung | Backups laufen nach 14 Tagen aus | Umgesetzt (backup.sh), Cron: Betrieb |
| Verschlüsselung Transit | HTTPS (Caddy), SIP über TLS, Medien über SRTP, Datenbank nur TLS | Datenbank umgesetzt; HTTPS, SIP, SRTP **ungeprüft** |
| Verschlüsselung ruhend | Name, Telefon, Freitext, Druckinhalt: AES-256-GCM je Mandant | Umgesetzt |
| Verschlüsselung ruhend | LUKS auf dem Datenbank-Volume, Backups mit age | Betrieb (RUNBOOK) |
| Schlüssel | Hauptschlüssel außerhalb der Datenbank; Mandantenschlüssel verpackt | Umgesetzt; Sicherung: Betrieb |
| Mandantentrennung | Row-Level-Security, App-Rolle ohne Sonderrechte | Umgesetzt, getestet |
| Zugriff Admin | Argon2 plus TOTP, Sitzung 30 Min. (höchstens 8 h), Abmelden entwertet, Rollen Inhaber/Support, CSRF, Login-Bremse, Fehlversuche im Audit | Umgesetzt, getestet |
| Zugriff Inhalte | Admin zeigt keine Inhalte; Notfalleinsicht nur per Befehl mit Begründung | Umgesetzt |
| Zugriff Server | Nur SSH-Schlüssel, Firewall auf eigene IP, automatische Updates | Vorbereitet, nie ausgerollt |
| Zugriff Server | Persönliche Konten bei Anbietern mit MFA | Betrieb |
| Protokollierung | Audit-Log mit Hash-Kette, Ändern/Löschen gesperrt | Umgesetzt, getestet |
| Protokollierung | Logs ohne Gesprächsinhalte, Positivliste; keine Web-Zugriffslogs | Umgesetzt |
| Verfügbarkeit | Standby-Server, Warteschlange mit Wiederholung, Drucker- und Dienstüberwachung | Code getestet; Server ungeprüft, Umschalten von Hand |
| Transparenz | KI-Hinweis zu Beginn jedes Anrufs, nicht abschaltbar, nicht unterbrechbar | Text getestet; Verhalten am Telefon ungeprüft |
| Vorfälle | Ablauf mit 72-Stunden-Frist | Dokument vorhanden |
| Tests | Nur erfundene Daten | Umgesetzt |

## Bekannte Lücken

- Kein Schlüsselwechsel eingebaut.
- Alle Dienste auf einem Server kennen den Hauptschlüssel.

- Nur zwei grobe Rollen (Inhaber, Support).
- Notfalleinsicht ist nicht durch eine zweite Person freizugeben.
- Ein Angreifer mit Root auf dem App-Server kann Hauptschlüssel und Daten lesen. Abhilfe später: externer Schlüsseldienst (z. B. OpenBao).
- SMS und E-Mail an den Betrieb sind nicht Ende-zu-Ende-verschlüsselt. SMS enthalten bei Druckerausfall den Bon ohne Allergietext (nur „bitte Gast anrufen“).
- Das Audit-Log liegt in derselben Datenbank; ein Datenbank-Superuser kann Trigger abschalten. Abhilfe: regelmäßiger Export an einen zweiten Ort.
