# luftbild

Erzeugt orthorektifizierte „Pseudo-Luftbilder" der Fahrbahn aus
Mapillary-Straßenbildern. Die Idee: Mapillary hat die teure
Structure-from-Motion-Rekonstruktion (Kameraposen + Punktwolken) bereits
gerechnet und gibt sie über die API heraus — diese Pipeline lädt diese
Ergebnisse und projiziert die Bildpixel auf eine geschätzte Fahrbahnebene.

Gedacht für Straßenzüge (Fahrbahn, Markierungen, Gehwege), **nicht** für
flächendeckende Draufsichten oder Häuserdächer.

## Setup

Voraussetzung: [uv](https://docs.astral.sh/uv/) und Python ≥ 3.11.

```bash
uv sync
cp .env.example .env
# .env öffnen und den eigenen Mapillary-Token eintragen
```

Einen Mapillary-Client-Token (`MLY|...`) erzeugt man im
[Developer-Dashboard](https://www.mapillary.com/dashboard/developers).
Es genügt der **READ**-Scope. Die `.env` wird per `.gitignore` ausgeschlossen
und niemals committet.

## Konfiguration

Alle Pipeline-Parameter stehen in `config.toml` — Testgebiet (`bbox`),
Qualitätsfilter, Projektionsparameter, Ausgabeauflösung. Die `bbox`-Fläche
muss kleiner als 0,01 Grad² sein (Mapillary-Limit für die Bildsuche).

## Nutzung

Die Pipeline ist in Phasen aufgeteilt. Jede Phase schreibt ihr Ergebnis in
einen Cache, sodass teure Schritte (API-Downloads) nicht wiederholt werden:

```bash
# Phase 1 — Sequenzen im Gebiet finden und nach Qualität ranken
uv run luftbild list-sequences

# Phase 2 — Bilder + SfM-Punktwolken einer gewählten Sequenz laden
uv run luftbild fetch <SEQUENZ-ID>

# Phase 3-4 — Bodenebene fitten, Bildpixel projizieren
uv run luftbild process <SEQUENZ-ID>

# Phase 5 — Orthophoto-Mosaik als GeoTIFF schreiben
uv run luftbild render <SEQUENZ-ID>

# Alle Phasen am Stück
uv run luftbild run-all
```

## Projektstruktur

```
src/luftbild/
  config.py            Konfiguration (.env + config.toml)
  cache.py             Dateibasierter Phasen-Cache
  sequences.py         Phase 1: Sequenzen aggregieren und ranken
  api/
    client.py          Mapillary-Graph-API-Client
    models.py          Pydantic-Modelle der API-Entities
    pointcloud.py      sfm_cluster dekomprimieren und parsen
  geometry/
    projection.py      WGS84 <-> UTM
    camera.py          OpenSfM-Kameramodell, Pixel -> Strahl
    ground_plane.py    Bodenebenen-Fit (RANSAC), Strahl-Ebene-Schnitt
    raster.py          Rasterung zum Orthophoto-Mosaik
  cli/main.py          Kommandozeile (typer)
tests/                 pytest-Tests (synthetische Daten, kein Netzwerk)
```

## Entwicklung

```bash
uv run pytest          # Tests
uv run ruff check .    # Linting
uv run mypy src        # Typprüfung
```

Wer (oder was) an diesem Projekt weiterentwickelt, sollte zuerst
[`AGENTS.md`](AGENTS.md) lesen — dort stehen Architektur, der genaue
Umsetzungsstand, die priorisierten offenen Aufgaben und die
projektspezifischen Konventionen. Die Datei ist primär als Kontext für
KI-Assistenten in der IDE gedacht, hilft aber auch menschlichen Mitwirkenden.

## Stand der Umsetzung

- **Phase 1 (`list-sequences`)** und **Phase 2 (`fetch`)** sind vollständig
  implementiert.
- **Phase 3-5 (`process`, `render`)** sind als verbundene Gerüste vorhanden;
  die Geometrie-Bausteine (Kameramodell, Ebenen-Fit, Strahlschnitt, Raster)
  sind implementiert und durch Unit-Tests abgedeckt. Die Verdrahtung zur
  CLI erfolgt, sobald die `fetch`-Phase gegen echte Mapillary-Daten
  verifiziert ist (insbesondere das exakte Schema der `sfm_cluster`-JSON).

## Lizenz / Daten

Mapillary-Bilder stehen unter CC BY-SA. Daraus abgeleitete Orthophotos
erben diese Bedingungen (Namensnennung + Weitergabe unter gleichen
Bedingungen).
