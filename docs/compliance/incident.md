# Ablauf bei Sicherheits- oder Datenschutzvorfällen

**Frist:** Der Verantwortliche meldet der Aufsichtsbehörde binnen 72 Stunden (Art. 33). Als
Auftragsverarbeiter informierst du den Betrieb binnen 24 Stunden.

1. **Festhalten** (sofort): Uhrzeit, was bemerkt wurde, von wem.
2. **Eindämmen:** betroffene Zugänge sperren, Passwörter, SIP-, SMS-, SMTP-Schlüssel und Druckertoken wechseln; notfalls `docker compose stop` und Telefon aufs Handy des Betriebs umleiten.
3. **Sichern:** Server-Snapshot, Logs, Audit-Log (`audit_verify`) – nichts löschen.
4. **Bewerten:** Welche Mandanten, Datenarten, Personenzahl, wahrscheinliche Folgen?
5. **Melden:** Betriebe informieren (Art, Umfang, Folgen, Maßnahmen, Kontakt). Sie melden an die Behörde und ggf. an Betroffene (Art. 34).
6. **Beheben** und aus Backup wiederherstellen, falls nötig.
7. **Nachbereiten:** Ursache, Maßnahme, Termin; im Vorfallregister ablegen (auch ohne Meldung).

Kontakte (selbst ausfüllen, nicht im öffentlichen Repo): Datenschutzberatung, Anwalt,
zuständige Aufsichtsbehörde (Baden-Württemberg: LfDI), Support Hetzner und sipgate.
