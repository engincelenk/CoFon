# CoFon

Mandantenfähige Voice-Plattform für KMU im DACH-Raum. Erster Anwendungsfall: Imbiss
(Telefonbestellung, Reservierung, Auskunft). Alle Beispieldaten sind erfunden.

- Spezifikation: [docs/SPEC.md](docs/SPEC.md)
- Was du selbst erledigen musst: [docs/TODO-USER.md](docs/TODO-USER.md)
- Betrieb: [docs/RUNBOOK.md](docs/RUNBOOK.md) · Datenschutz: [docs/compliance](docs/compliance)

## Ausprobieren ohne Telefon (Windows PowerShell)

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -e ".[dev]"
.venv\Scripts\cofon validate
.venv\Scripts\cofon chat --at 2026-12-02T12:00 --caller +491710000000
.venv\Scripts\python -m pytest -q
```

Beispiel im Chat: „zwei große Döner und eine Cola“, „das war's“, „ja“, „so schnell wie möglich“.

## Admin-Oberfläche lokal ansehen

```powershell
.venv\Scripts\python scripts\admin_demo.py
```

Adresse, Passwort und Code stehen danach im Fenster. Nur erfundene Daten, nur auf diesem Rechner.

## Aufbau

- `packages/gastro/flows/` Abläufe des Branchenpakets
- `tenants/<kunde>/` Konfiguration je Betrieb
- `src/cofon/` Kern

## Neuen Betrieb anlegen

1. Ordner `tenants/demo-imbiss` kopieren und `id` anpassen.
2. `tenant.yaml` und `menu.yaml` ausfüllen.
3. `cofon validate`, im Textmodus testen, committen, ausrollen.
