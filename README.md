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
muss kleiner als 0,01 Grad² sein (formales Mapillary-Limit). In dicht
fotografierten Gebieten (Innenstädte) ist die effektive Grenze deutlich
enger: die API antwortet dann mit HTTP 500 *„Please reduce the amount of
data you're asking for"*, auch wenn die bbox formal unter dem Limit liegt.
Im Zweifel bbox kleiner wählen. Der Default in `config.toml` ist ein
~50 m × 50 m großer Ausschnitt am Brandenburger Tor.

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

```text
src/luftbild/
  config.py            Konfiguration (.env + config.toml)
  cache.py             Dateibasierter Phasen-Cache
  sequences.py         Phase 1: Sequenzen aggregieren und ranken
  processing.py        Phase 3: Bodenebenen-Fit + Pixel-Projektion je Bild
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
  implementiert und gegen echte Mapillary-Daten verifiziert. Phase 2 lädt
  nur die Bilder einer Sequenz, die in der bbox liegen, dedupliziert die
  SfM-Cluster nach `sfm_cluster.id` und holt Thumbnails in der
  konfigurierten Größe für Phase 3.
- **Phase 3 (`process`)** ist verdrahtet: Bodenebene-Fit im lokalen
  SfM-ENU-System (numerisch stabil), Bild-zu-Shot-Mapping über
  `capture_time`, Pixel-Strahl-Schnitt auf die Ebene, Ergebnis je Bild
  als `(utm_xy, rgb, distance)` im Cache.
- **Phase 5 (`render`)** ist noch ein Gerüst; der Rasterer
  (`accumulate_mosaic`) und GeoTIFF-Writer sind die nächste offene
  Aufgabe.

## Lizenz / Daten

Mapillary-Bilder stehen unter CC BY-SA. Daraus abgeleitete Orthophotos
erben diese Bedingungen (Namensnennung + Weitergabe unter gleichen
Bedingungen).
