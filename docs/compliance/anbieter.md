# Anbieter und Datenflüsse

Stand 28.11.2026. „Offen“ heißt: noch **nicht** schriftlich bestätigt. Vor dem Livegang ausfüllen.

| Anbieter | Aufgabe | Daten | Region | AVV | Zero Data Retention |
|---|---|---|---|---|---|
| Hetzner | Server, Netz | alle | DE (nbg1/fsn1) oder FI | offen (im Konto abschließbar) | entfällt (eigener Server) |
| sipgate | Telefonie | Rufnummern, Sprache im Durchlauf | DE | offen | offen: Verbindungsdaten nach TK-Recht |
| Spracherkennung (speaches/Whisper, selbst betrieben) | Sprache zu Text | Audio | eigener Server | entfällt | ja, nichts gespeichert |
| Sprachausgabe (Piper, selbst betrieben) | Text zu Sprache | Antworttexte | eigener Server | entfällt | ja |
| LLM (optional: IONOS, STACKIT oder Mistral) | Gericht/Anliegen/Name erkennen | einzelne Aussage, Speisekarte; keine Rufnummer | EU | offen | offen (Mistral: auf Antrag) |
| seven.io | SMS | Rufnummer, SMS-Text | DE | offen | offen: Speicherdauer klären |
| E-Mail-Anbieter | E-Mail | Anliegen, ggf. Bon | offen | offen | entfällt |
| GitHub (USA) | Quellcode | **keine** personenbezogenen Daten | USA | nicht nötig, solange keine Daten im Repo sind | – |
| Hugging Face, Docker/GHCR | Download von Modellen und Images | keine Anruferdaten | – | nicht nötig | – |
| Star Micronics | Druckerhardware | Drucker spricht nur mit eigenem Server | – | nicht nötig (keine Star-Cloud nutzen) | – |

## Hinweise

- Kundendaten (Rufnummer des Betriebs, private Nummern) stehen nur in `.env`, nicht im Repo.
- Sobald ein echter Betrieb unter `tenants/` angelegt wird: Repository privat halten.
- Wird eine EU-API statt der eigenen Spracherkennung genutzt, gehen Audiodaten an diesen Anbieter. Dann hier ergänzen und AVV/ZDR vorher klären.
