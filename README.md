# pseudo-luftbild

[![CI](https://github.com/vizsim/pseudo-luftbild/actions/workflows/ci.yml/badge.svg)](https://github.com/vizsim/pseudo-luftbild/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

Erzeugt orthorektifizierte „Pseudo-Luftbilder" der Fahrbahn aus
Mapillary-Straßenbildern. Die Idee: Mapillary hat die teure
Structure-from-Motion-Rekonstruktion (Kameraposen + Punktwolken) bereits
gerechnet und gibt sie über die API heraus — diese Pipeline lädt diese
Ergebnisse und projiziert die Bildpixel auf eine geschätzte Fahrbahnebene.

Gedacht für Straßenzüge (Fahrbahn, Markierungen, Gehwege), **nicht** für
flächendeckende Draufsichten oder Häuserdächer.

## Beispiel-Output

L-förmiger Straßenzug am Berliner Pariser Platz — aus einer einzigen
Pano-Sequenz (Ricoh Theta X, ~130 Bilder, 2 SfM-Cluster), 5 cm/Pixel
georeferenziertes GeoTIFF, Auflösung der Pflasterstein-Muster und
einzelner Personen sichtbar:

| Orthophoto (reines Mosaik) | dasselbe über OSM-Carto-Basemap |
| --- | --- |
| ![Pariser Platz – Pano-Mosaik](docs/images/01_pano_long_sequence_pariser_platz.jpg) | ![dasselbe georeferenziert über OpenStreetMap](docs/images/01b_pano_long_sequence_osm.jpg) |

Rechts liegt dasselbe Mosaik georeferenziert über OpenStreetMap — die
L-Form deckt sich mit dem realen Straßenverlauf (Brandenburger Tor im
Knick, Dorotheenstraße oben, Tiergarten-Grün links).

Detail-Crop bei voller 5 cm-Auflösung — Touristen, Beschilderungs-Schatten,
einzelne Pflastersteine erkennbar:

![Pano-Detail bei 5 cm/Pixel](docs/images/02_pano_detail_5cm.jpg)

📥 GeoTIFF: [`docs/samples/pariser_platz_pano_detail.tif`](docs/samples/pariser_platz_pano_detail.tif)

> **Selber ansehen:** Die `.tif`-Dateien unter [`docs/samples/`](docs/samples/)
> sind georeferenzierte GeoTIFFs (EPSG:32633, RGB + Alpha). Einfach in
> [QGIS](https://qgis.org) per Drag&Drop ins Kartenfenster ziehen — sie
> landen automatisch an der richtigen Stelle. Ein OSM-/Luftbild-Layer
> darunter (z. B. via XYZ-Tiles-Eintrag von
> OpenStreetMap) zeigt direkt, wie gut die Georeferenzierung sitzt.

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

Vier Befehle, die nacheinander laufen. Jeder schreibt sein Ergebnis in einen
Cache, sodass teure Schritte (API-Downloads) nicht wiederholt werden:

```bash
# Sequenzen im Gebiet finden und nach Qualität ranken
uv run luftbild list-sequences

# Bild-Metadaten, SfM-Cluster und Thumbnails einer Sequenz laden
uv run luftbild fetch <SEQUENZ-ID>
#   --full-sequence  lädt die komplette Sequenz statt nur den bbox-Schnitt

# Bodenebene fitten und Bildpixel auf die Ebene projizieren
uv run luftbild process <SEQUENZ-ID>
#   --pixel-step / --pixel-step-y  steuern Auflösung vs. Laufzeit

# Orthophoto-Mosaik als georeferenziertes GeoTIFF schreiben
uv run luftbild render <SEQUENZ-ID>

# Mehrere Sequenzen zu einem Mosaik kombinieren
# (jede Sequenz zuvor mit fetch + process cachen)
uv run luftbild render <SEQ-1> <SEQ-2> <SEQ-3> …

# Alle Schritte am Stück
uv run luftbild run-all
```

## Funktionsumfang

Die Kernpipeline ist durchgängig implementiert und gegen echte
Mapillary-Daten verifiziert:

- **`list-sequences`** — findet Bilder in der bbox, aggregiert sie zu
  Sequenzen und rankt nach Qualität.
- **`fetch`** — lädt Bild-Metadaten, OpenSfM-Cluster (komplett) und
  Thumbnails. `--full-sequence` lädt die ganze Sequenz statt nur den
  bbox-Schnitt (empfohlen für lange Pano-Sequenzen: Fußgänger 100+,
  Fahrrad 300+ Bilder).
- **`process`** — fittet die Bodenebene im lokalen SfM-ENU-System
  (numerisch stabil) mit Sanity-Check (`|c|<50 m`, Neigung `<11°`),
  bindet Bilder über räumliche Nähe an die Kameraposen (nicht
  `capture_time` — dessen Format variiert zwischen Clustern), schneidet
  Pixel-Strahlen mit der Ebene. Multi-Cluster pro Sequenz wird
  unterstützt. `--pixel-step` (Default 1.0) und `--pixel-step-y`
  (separater y-Step gegen Pano-Aliasing) wägen Auflösung vs. Laufzeit ab.
- **`render`** — blendet alle projizierten Bodenpunkte zum UTM-Mosaik
  (`mean`/`median`/`nearest`), schreibt ein georeferenziertes GeoTIFF
  (RGB + Alpha). **Tile-basiert** (`[ortho].tile_size`, Default 1024):
  Memory pro Tile ~32 MB unabhängig von der Gesamt-Rastergröße, daher
  sind auch Raster mit über 1 Mrd Zellen kein Problem. Mehrere
  Sequenz-IDs werden zu einem gemeinsamen Mosaik kombiniert.

**Kameratypen:** **perspective** (Smartphone, Action-Cam) und **spherical**
(360°-Pano, equirectangular). Pano-Aufnahmen liefern aus jedem Bild eine
360°-Vogelperspektive und brauchen deutlich weniger Bilder für denselben
Bereich. Steuerung via `[sequences].allowed_camera_types` in `config.toml`.

## Performance

Gemessen am Pariser Platz, 6 Pano-Bilder (Ricoh Theta X, 2048×1024
Thumbnails), 1500×1100-Mosaik bei 5 cm/Pixel, EPSG 32633, 8 CPU-Kerne.

| `--pixel-step` | `--pixel-step-y` | process | render | gesamt | Coverage | Pano-Ringe |
| --- | --- | --- | --- | --- | --- | --- |
| 2 | (= 2) | 1.6 s | 1.5 s | **3 s** | 17.1 % | stark |
| 1.5 | (= 1.5) | 1.6 s | 1.7 s | **3 s** | 21.8 % | mittel |
| **1** | (= 1) | 2.6 s | 2.9 s | **5.5 s** | 31.5 % | sichtbar — Default |
| 1 | 0.5 | 3.9 s | 4.7 s | **8.6 s** | 42.4 % | schwach |
| 1 | 0.3 | ~6 s | ~7 s | **~13 s** | 51 % | kaum |

Daumenregel: linear hochrechnen auf andere Bildzahlen
(`step=1` mit 10 Panos ≈ 9 s).

⚠️ **Coverage ≠ Qualität:** Die höhere Coverage bei `pixel-step-y < 1` ist
überwiegend *Randfüllung* — die radialen Lücken einer Pano-Projektion
werden mit gestreckten, niedrig aufgelösten Pixeln geschlossen. Optisch
verschwinden die Ringe, aber im Kernbereich (nahe den Aufnahmepunkten)
gewinnt man **keine** zusätzliche Schärfe. Echter Detail-Zuwachs kommt nur
durch mehr Aufnahmen mit Überlappung, nicht durch dichteres Sampling
derselben Bilder. `pixel-step-y < 1` ist also primär Kosmetik gegen das
Aliasing, kein Informationsgewinn.

Wichtige Performance-Bausteine in der Pipeline:

- **Threading** in `process`: Bilder werden mit `ThreadPoolExecutor`
  parallel projiziert (numpy releast den GIL, daher echter Speedup).
- **Unkomprimierter Zwischen-Cache** (`np.savez` statt `np.savez_compressed`):
  zlib auf 25 MB pro Bild war der größte Bottleneck — wir sparen 80 % der
  Process-Zeit.
- **`mean`-Blend via `np.bincount`** in `render`: voll vektorisiert,
  100-1000× schneller als die alte Python-Loop-Median.
- **Pano-Horizon-Skip**: die obere Bildhälfte zeigt in den Himmel und
  trifft den Boden nie — wir samplen nur die untere ~55 % (mit 10 %
  Puffer für Kamera-Tilt).

Output-Dateinamen enthalten die Parameter:
`<seq_id>_step{x}{_y{y}}_{blend}_res{res}.tif` — so behält man Läufe
auseinander.

**Blend-Modi** (`[ortho].blend_mode` in `config.toml`):

- `mean` *(Default, schnell)* — vektorisiert via `np.bincount`. Bei
  vielen Punkten pro Zelle praktisch identisch mit Median.
- `median` — echt robust gegen Outlier (z.B. fahrende Autos), aber
  Python-Loop über belegte Zellen → 100–1000× langsamer als `mean`.
- `nearest` — Beitrag der Kamera mit kleinster Distanz gewinnt.

Offene Polish-Punkte: radiometrische Angleichung zwischen Quellbildern
(sichtbare Helligkeits-Kanten an Bildgrenzen), Berücksichtigung der
radialen Verzeichnung (`k1, k2`) für perspective, anti-aliased
Pano-Rendering (azimutales Restmuster am Boden-Ring) — siehe
[AGENTS.md](AGENTS.md).

## Möglichkeiten und Grenzen

### Was am besten klappt

**Eine lange Pano-Sequenz mit dichter Aufnahmefolge** — z. B. ein Fußgänger
mit einer 360°-Kamera (Theta X, Insta360 etc.), der gemächlich einen
Straßenzug abgeht. Innerhalb einer Sequenz ist die SfM-Geometrie sehr
präzise (Mapillary's eigene OpenSfM-Rekonstruktion), und die hohe
Aufnahmedichte sorgt dafür, dass sich die einzelnen Pano-Projektionen zu
einer durchgehenden Vogelperspektive verschmelzen.

Siehe Hero-Bild oben — das ist *eine* Sequenz, *ohne* Stitching zwischen
mehreren.

### Grenze 1 — Multi-Sequenz: GPS-Drift zwischen Aufnahmen

Mapillary rekonstruiert jede Sequenz **unabhängig**. Verschiedene Sequenzen
desselben Orts driften gegeneinander um typisch **5-15 m** (GPS-Genauigkeit
des Referenzpunktes). Wenn man mehrere Sequenzen kombiniert
(`luftbild render <seq1> <seq2> …`), sieht man das deutlich — hier 4
verschiedene Pano-Aufnahmen vom Pariser Platz, sechs sichtbare
Aufnahmepunkte mit klarem Versatz:

![Multi-Sequenz mit GPS-Drift](docs/images/03_multi_sequence_gps_drift.jpg)

📥 GeoTIFF: [`docs/samples/pariser_platz_multi_sequence.tif`](docs/samples/pariser_platz_multi_sequence.tif) — in QGIS über eine Basemap legen, dann sieht man den Versatz der Aufnahmepunkte direkt.

Echte Co-Registrierung zwischen Sequenzen würde Feature-Matching +
Bündelausgleich brauchen — also „luftbild macht selbst SfM nach", was wir
bewusst vermeiden. Für jetzt: **eine lange Sequenz schlägt mehrere kurze**.

### Grenze 2 — Schnelle Sequenzen mit Aufnahme-Lücken (Fahrrad)

Bei einer Fahrrad-Aufnahme (Tempo ~10-20 km/h, größere Abstände zwischen
Pano-Aufnahmen) klappt die Vogelperspektive *stellenweise* gut — hier der
Anfang der Sequenz auf der Hermannstraße (Süd unten → Nord oben): oben mit
dichteren Aufnahmen klar erkennbar — Fahrradspur, Fahrtrichtungspfeil,
parkende Autos — nach unten hin (dünnere Aufnahmefolge) setzt schon das
Spinnennetz-Muster ein:

![Fahrrad-Sequenz — guter Abschnitt](docs/images/04a_bike_hermannstrasse_clean.jpg)

📥 GeoTIFF: [`docs/samples/hermannstrasse_start.tif`](docs/samples/hermannstrasse_start.tif)

> Die wiederkehrenden **blauen Flecken** entlang der Fahrlinie sind kein
> Artefakt, sondern der **Fahrradhelm der aufnehmenden Person**: bei einer
> 360°-Pano sitzt die Kamera über dem Kopf, der Helm liegt direkt darunter
> (Nadir) und landet so bei jeder Aufnahme als blauer Punkt genau am
> Aufnahmepunkt. Praktisch markiert er die Kamera-Positionen.

(Lokal sieht das sehr sauber aus — *aber* die GPS-Pose dieses Clusters ist
gegenüber der echten Karte um einige Meter versetzt. Ohne Basemap im
Hintergrund fällt das nicht auf; in einem GIS über OSM gelegt sieht man den
Versatz. Das ist derselbe GPS-Drift wie in Grenze 1, nur innerhalb einer
Sequenz zwischen ihren Clustern.)

An Stellen mit großen Abständen zwischen Aufnahmen bleiben die einzelnen
Pano-Projektionen als radiales „Spinnennetz" sichtbar (im Bild oben unten
links beginnend). **Wichtig — was hier hilft und was nicht:** ein engerer
`--pixel-step-y` füllt die radialen Lücken *einer einzelnen* Pano-Projektion
und lässt das Spinnennetz optisch verschwinden, ist aber **kein Zugewinn an
echter Information** — die gefüllten Randbereiche sind gestreckte, niedrig
aufgelöste Pixel *derselben* Aufnahme (streifender Blick, weit vom
Aufnahmepunkt). Scharfe Details entstehen nur dort, wo sich *mehrere*
Aufnahmen aus der Nähe überlappen (dichte Aufnahmefolge). Eine schnelle
Sequenz lässt sich dadurch nicht „reparieren": das eigentliche Problem ist
die geringe Aufnahmedichte, nicht das Sampling.

### Grenze 3 — GPS-Jitter im Stand: Doppelbilder / Ghosting

Hält die Kamera an (Ampel, Kreuzung), läuft das GPS oft weiter und „kriecht"
um ein paar Meter. Die SfM bekommt für die Standbilder dann leicht
verschiedene Posen — projiziert dieselbe Fahrbahnmarkierung mehrfach an
versetzte Stellen. Ergebnis: doppelte, verschwommene Markierungen, „wie
betrunken". Hier eine T-Kreuzung, wo der Radfahrer hielt (die blauen
Helm-Flecken häufen sich an einem Punkt) und dann nach links abbog:

![Fahrrad-Sequenz — GPS-Jitter-Ghosting an einer Kreuzung](docs/images/04b_bike_gps_jitter_ghosting.jpg)

📥 GeoTIFF: [`docs/samples/hermannstrasse_kreuzung_ghosting.tif`](docs/samples/hermannstrasse_kreuzung_ghosting.tif)

Die gestrichelten Fahrbahnmarkierungen erscheinen mehrfach versetzt — das
ist *nicht* das Sampling-Aliasing von Grenze 2, sondern unsaubere Posen aus
GPS-Drift im Stillstand. Ein Fix bräuchte Pose-Filterung (Standbilder
erkennen und zusammenfassen) oder Gewichtung nach GPS-Genauigkeit — beides
nicht implementiert.

### Was prinzipiell *nicht* funktioniert

- **Häuserdächer, Innenhöfe, Bereiche abseits des Aufnahmewegs** — die
  Kamera muss draufgeschaut haben.
- **Hochhausschluchten mit verdecktem GPS** — Mapillary-SfM hat dann
  schlechtere Posen, die Bodenebene kann schief gefittet werden.
  Der Sanity-Check in `process` (`|c| < 50 m`, Neigung `< 11°`) filtert
  die schlimmsten Fälle aus, aber subtile Verkippung bleibt.
- **Echte topografische Variation** — wir fitten *eine* Bodenebene pro
  SfM-Cluster. An Hügeln/Steigungen wird's ungenau. Multi-Cluster
  innerhalb einer langen Sequenz hilft etwas (jeder Cluster hat seine
  eigene Ebene), aber kein Ersatz für ein echtes Geländemodell.

## Projektstruktur

```text
src/luftbild/
  config.py            Konfiguration (.env + config.toml)
  cache.py             Dateibasierter Cache zwischen den Schritten
  sequences.py         Sequenzen aggregieren und ranken (list-sequences)
  processing.py        Bodenebenen-Fit + Pixel-Projektion je Bild (process)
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

## Lizenz / Daten

**Code:** Dieses Projekt steht unter der **GNU Affero General Public
License v3.0 oder später** (AGPL-3.0-or-later) — siehe [LICENSE](LICENSE).
Die AGPL verlangt insbesondere, dass auch bei Bereitstellung als
Netzwerkdienst der Quelltext (inkl. Änderungen) zugänglich gemacht wird.

**Daten:** Die zugrundeliegenden Bilder stammen von **Mapillary**
(© Mapillary contributors) und stehen unter **CC BY-SA 4.0**. Daraus
abgeleitete Orthophotos — auch die Beispiel-GeoTIFFs in
[`docs/samples/`](docs/samples/) — erben diese Bedingungen (Namensnennung
und Weitergabe unter gleichen Bedingungen), unabhängig von der Code-Lizenz.
Wer Mosaike weiterverbreitet, muss also sowohl die AGPL (für etwaigen
mitgelieferten Code) als auch CC BY-SA (für die Bilddaten) beachten und
Mapillary als Quelle nennen.

Die OSM-Carto-Basemap im Beispielbild oben stammt von OpenStreetMap
(© OpenStreetMap contributors, ODbL) und dient nur der Illustration der
Georeferenzierung.
