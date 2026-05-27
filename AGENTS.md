# AGENTS.md — Kontext für KI-Assistenten

Diese Datei gibt einem KI-Assistenten (Claude in der IDE, Claude Code o. Ä.)
den vollen Kontext, um an diesem Projekt weiterzuarbeiten. Sie ergänzt die
`README.md` (die sich an menschliche Nutzer richtet) um Architektur, offene
Aufgaben und projektspezifische Konventionen.

---

## 1. Was das Projekt tut

`luftbild` erzeugt orthorektifizierte „Pseudo-Luftbilder" der **Fahrbahn**
aus Mapillary-Straßenbildern (Bodenperspektive → Draufsicht).

**Kernidee:** Mapillary lässt jede hochgeladene Bildsequenz durch eine
Structure-from-Motion-Pipeline (OpenSfM) laufen. Die teuren Ergebnisse —
korrigierte Kameraposen, 3D-Punktwolken — sind über die API abrufbar.
Dieses Projekt führt **keine eigene SfM-Rekonstruktion** durch, sondern lädt
diese fertigen Ergebnisse und projiziert die Bildpixel auf eine aus der
Punktwolke geschätzte Fahrbahnebene.

**Scope-Grenzen — bewusst eng:**

- Ziel sind Straßenzüge: Fahrbahn, Markierungen, Gehwege, Bordsteine.
- **Kein** Anspruch auf flächige Vollständigkeit, keine Häuserdächer,
  keine Innenhöfe (aus Bodenperspektive nicht sichtbar).
- Erste Version: **eine einzelne Sequenz**, eine **einzige Bodenebene**.
  Mehrere Sequenzen und echte Geländemodelle sind explizit Phase 6 (später).

---

## 2. Architektur

Die Pipeline ist in **Phasen** gegliedert. Jede Phase ist ein CLI-Sub-Befehl,
liest die Ausgabe der Vorphase aus einem **Dateicache** und schreibt ihr
eigenes Ergebnis dorthin. So müssen teure API-Downloads beim Iterieren an
späteren Phasen nicht wiederholt werden.

```text
list-sequences  →  fetch  →  process  →  render
   (Phase 1)      (Phase 2)  (Phase 3-4)  (Phase 5)
```

### Modulübersicht

| Modul | Zweck |
| --- | --- |
| `config.py` | Lädt `.env` (Token) und `config.toml` (Parameter). Pydantic-Modelle. |
| `cache.py` | Dateibasierter Phasen-Cache. Kapselt Pfadlogik + Serialisierung. |
| `sequences.py` | Phase 1: Bilder zu Sequenzen aggregieren, filtern, ranken. Reine Logik. |
| `processing.py` | Phase 3: Shot-Mapping, Camera aus shot, Pixel-Strahl-Schnitt. Reine Logik. |
| `api/client.py` | Mapillary-Graph-API-Client (httpx, synchron). |
| `api/models.py` | Pydantic-Modelle der API-Entities (`ImageMeta`, `SequenceSummary`, …). |
| `api/pointcloud.py` | `sfm_cluster`-Punktwolken dekomprimieren (zlib) und parsen. |
| `geometry/projection.py` | WGS84 ↔ UTM (pyproj). Metrisches Rechnen. |
| `geometry/camera.py` | OpenSfM-Kameramodell (perspective + spherical). Rotationsvektor → Matrix, Pixel → Strahl. |
| `geometry/ground_plane.py` | RANSAC-Bodenebenen-Fit, Strahl-Ebene-Schnitt. |
| `geometry/raster.py` | Rasterung der projizierten Punkte zum Mosaik. |
| `cli/main.py` | typer-CLI mit den Phasen-Sub-Befehlen. |

### Datenfluss durch den Cache

```text
data/cache/
  sequences.json                       ← Phase 1 schreibt, Phase 2 liest.
                                         SequenceSummary enthält image_ids:
                                         die Bilder einer Sequenz, die in der
                                         bbox liegen — Phase 2 nutzt nur diese.
  <seq_id>/images.json                 ← Phase 2 schreibt, Phase 3 liest
  <seq_id>/clusters/<cluster>.json.gz  ← Phase 2 schreibt, eine Datei pro
                                         sfm_cluster.id. Vollständige OpenSfM-
                                         Rekonstruktion (reference_lla, shots,
                                         cameras, points). Alle Bilder einer
                                         Sequenz teilen typischerweise denselben
                                         Cluster, daher nur einmal gespeichert.
  <seq_id>/thumbs/<img>.jpg            ← Phase 2 schreibt (Thumbnail in der
                                         konfigurierten thumb_size). Phase 3
                                         liest für die Pixel-Farben.
  <seq_id>/projected/<img>.npz         ← Phase 3 schreibt: (utm_xy, rgb,
                                         distance) der auf die Bodenebene
                                         projizierten Pixel je Bild.
data/output/
  <seq_id>_ortho.tif                   ← Phase 5 schreibt (Ziel-GeoTIFF)
```

---

## 3. Umsetzungsstand — WICHTIG für die Weiterarbeit

### Fertig und gegen echte Mapillary-Daten verifiziert

- **Phase 1 (`list-sequences`)** — vollständig.
- **Phase 2 (`fetch`)** — vollständig. Lädt bbox-Schnitt-Bilder + Cluster
  (komplettes OpenSfM-JSON) + Thumbnails.
- **Phase 3 (`process`)** — vollständig. Bodenebene-Fit im lokalen SfM-ENU,
  Bild-zu-shot-Mapping über `capture_time`, Pixel-Strahl-Schnitt auf die
  Ebene, Ergebnis je Bild als `(utm_xy, rgb, distance)` im Cache.
- **Phase 5 (`render`)** — vollständig. UTM-Raster aus
  `RasterGrid.from_bounds`, `accumulate_mosaic` (`median`/`nearest`),
  4-Band-GeoTIFF (RGB+Alpha) via rasterio. CRS aus
  `LocalProjection.for_point(reference_lla)`. Output:
  `cfg.paths.output_dir / "<seq_id>_ortho.tif"`.
- **Pano-Support (`projection_type="spherical"`)** — vollständig.
  Equirectangular Pixel → Strahl via Azimut/Elevation. Steuerung über
  `[sequences].allowed_camera_types` in `config.toml` (`["perspective"]`,
  `["spherical"]`, oder beides). Eine Pano-Aufnahme deckt 360° um die
  Kamera ab; entsprechend deutlich mehr Boden pro Bild als perspective.
- **Multi-Sequenz-Rendering** — `luftbild render <seq1> <seq2> …`
  kombiniert projizierte Bodenpunkte aus beliebig vielen Sequenzen zu
  einem gemeinsamen Mosaik. Jede Sequenz hat ihr eigenes SfM-Cluster und
  `reference_lla`, aber die projizierten Punkte sind in absolutem UTM
  und damit direkt kombinierbar. **Achtung:** Mapillary-SfM ist pro
  Sequenz unabhängig, daher haben verschiedene Sequenzen einen GPS-
  Drift von typisch 5-15 m zueinander — sichtbar als Versatz im Mosaik.
- **Lange-Sequenz-Modus + Multi-Cluster pro Sequenz** — `fetch
  --full-sequence` umgeht den bbox-Filter und lädt alle Bilder einer
  Sequenz. `process` gruppiert Bilder nach `sfm_cluster.id` und fittet
  pro Cluster eine eigene Bodenebene (Mapillary teilt lange Sequenzen
  auf mehrere SfM-Cluster mit eigenen `reference_lla` auf). Pano-
  Sequenzen haben oft 50-150 Bilder über 2-3 Cluster, Fahrrad-Sequenzen
  auch mal 300+ Bilder über 30+ Cluster — innerhalb einer Sequenz gibt
  es keinen GPS-Drift, daher ergibt sich ein durchgängiger,
  konsistenter Straßenkorridor.
- **Bodenebene-Sanity-Check in `process`** — pro Cluster werden zwei
  Plausibilitätsprüfungen gemacht und der Cluster verworfen, wenn:
  (1) `|plane.c| > 50 m` (Ebene liegt absurd weit über/unter dem
  reference_lla, RANSAC vermutlich Häuserwand oder Outlier-Wolke)
  oder (2) `√(a²+b²) > 0.2` (Neigung > 11.3°, die "Bodenebene" steht
  schief).
- **Tile-basiertes Rendering** — `render` schreibt das GeoTIFF tile-weise
  (Default `[ortho].tile_size = 1024`).  Memory pro Tile ≈ 32 MB,
  unabhängig von der Gesamt-Rastergröße. Damit funktioniert auch ein
  1.3-Mrd-Zellen-Raster (~2 km² bei 5 cm) ohne OOM. Output ist nativ
  tiled GeoTIFF mit `compress="deflate"`.
- **Output-Naming** — `<seq_id>_step{x}{_y{y}}_{blend}_res{r}.tif`
  (`process` schreibt seine Parameter in `<seq_id>/process_meta.json`,
  `render` zieht sie daraus). Bei Multi-Sequenz: `multi{N}_<id1[:6]>_…`
  oder via `--name <custom>`.
- **Cluster ohne URL werden toleriert** — manche Mapillary-Antworten
  liefern `sfm_cluster.id` ohne `url`. `SfmCluster.url` ist optional;
  `fetch` überspringt diese Cluster mit Warnung, `process` filtert
  betroffene Bilder, `render` ignoriert sie.
- **Alle Geometrie-Bausteine** in `geometry/` — implementiert und durch
  Unit-Tests mit synthetischen Daten abgedeckt.

### Was wir aus dem ersten echten Lauf wissen

- Eine `perspective`-Sequenz hat in der Praxis hunderte bis tausende Bilder
  — die bbox-Filterung über `image_ids` ist daher essenziell, sonst lädt
  Phase 2 weit mehr als gewünscht.
- Das `sfm_cluster`-JSON ist eine vollständige OpenSfM-Rekonstruktion
  (Liste mit einem Dict; Keys: `cameras`, `shots`, `points`, `biases`,
  `rig_cameras`, `rig_instances`, `reference_lla`). Beispielwert:
  ~16 000 Punkte und ~75 Shots je Cluster für eine 10-Bild-Sequenz —
  d.h. der Cluster deckt mehr Bilder ab als unsere bbox-Auswahl.
- Punkte und shots liegen im **topozentrischen ENU-System um `reference_lla`**
  (`x=Ost, y=Nord, z=Auf`). Für kleine Gebiete (< einige 100 m) reicht
  zur UTM-Konvertierung eine Translation um die UTM-Koordinaten von
  `reference_lla`; der Meridian-Konvergenzwinkel ist vernachlässigbar.
- **`shots`-Keys sind OpenSfM-Hashes** (z. B. `JgvplTYrQR4M7o5ubcCBLj`),
  nicht die numerischen Mapillary-Image-IDs. Das Mapping
  `image.id → shot_key` baut `processing.py::match_shots_to_images` per
  räumlicher Nähe — ENU-Position des Bildes (aus `computed_geometry`)
  vs. ENU-Position des Shots (aus `-R^T @ translation`), greedy nearest
  ohne Replacement, mit `max_distance_m=50` als Sanity-Threshold.
  `shot["skey"]` (wenn vorhanden) gibt zusätzlich die Sequenz-ID als
  Vorfilter, um fremde Bilder im selben Cluster auszuschließen.
- **Achtung Krümmung:** Bei Bildern weit (~1 km) vom `reference_lla`
  entstehen 10-20 m systematischer Versatz zwischen UTM und lokalem
  tangentialen ENU. Daher die generösen 50 m im Threshold; greedy ohne
  Replacement liefert dann immer noch eindeutige Matches.
- **Achtung `shot["capture_time"]`-Format**: manche Cluster nutzen
  Unix-Sekunden (`1751352596.65`), andere YYYYMMDDHHMMSSfff numerisch
  (`20220115123435000`). Deshalb *keine* Match-Strategie über
  `capture_time` — Position ist die einzige verlässliche Brücke.
- **Numerischer Punkt:** Bodenebene-Fit und Strahl-Schnitt müssen im
  ENU-System bleiben — UTM-Koordinaten haben in Mitteleuropa Werte
  ~3.9e5 / 5.8e6, da explodiert `z = a*x + b*y + c` für jede noch so
  kleine Ebenenneigung. UTM-Translation erst nach `intersect_rays_with_plane`
  aufaddieren (so macht es `cli/main.py::process`).
- **Pano-Sub-Sampling-Artefakt:** Bei equirectangular Bildern entspricht ein
  Pixel-Schritt am äußeren Boden-Ring (`max_ground_distance_m`) einer
  Welt-Distanz von `d · 2π / width` ≈ 7.5 cm bei `d=25 m, width=2048` —
  also größer als die Default-Rasterauflösung 5 cm. Folge: konzentrische
  Ringe am Mosaik-Rand, selbst bei `pixel_step=1`. Korrekturen wären
  anti-aliased Rendering (Strahl als Fläche) oder `pixel_step<1` (Super-
  Sampling). Geometrisch korrekt, nur visuell sichtbar.
- **Sichtbarkeit der Pano-Ringe hängt von der Bildüberlappung ab:**
  Bei dichten Pano-Sequenzen (Fußgänger, viele Aufnahmen je
  Bodenstelle) verschmelzen die Ring-Strukturen verschiedener Aufnahmen
  zu einer durchgehenden Fläche. Bei schnellen Sequenzen (Fahrrad mit
  größeren Abständen zwischen Aufnahmen) bleiben einzelne Pano-Ringe
  sichtbar und sehen wie Spinnennetz-/Wand-Artefakte aus. Fix: dichteres
  Sampling via `--pixel-step-y 0.3` (kostet ~3× Process-Zeit) oder
  echtes Footprint-Sampling (A2).
- **RANSAC ist stochastisch:** `geometry/ground_plane.py::fit_ground_plane`
  nutzt `np.random.default_rng()` ohne Seed — zwei aufeinanderfolgende
  Process-Läufe können leicht andere Bodenebenen ergeben. Bei dichten
  Punktwolken ist die Streuung klein, bei kleinen Clustern (~5 Bilder)
  manchmal sichtbar.  Für reproduzierbare Ergebnisse wäre ein fester
  Seed in `cli/main.py::process` (5-Zeiler) sinnvoll.
- **Drei verschiedene Artefakt-Quellen — nicht verwechseln:**
  1. *Pano-Bodenring-Aliasing* (Grenze 2 im README): radiales Spinnennetz
     bei dünner Aufnahmefolge, kommt vom Sampling der einzelnen Projektion.
     `pixel_step_y < 1` füllt es kosmetisch, kein Infogewinn.
  2. *GPS-Drift zwischen Sequenzen/Clustern* (Grenze 1): 5-15 m Versatz,
     weil Mapillary-SfM pro Sequenz unabhängig rekonstruiert. Auch zwischen
     Clustern *einer* Sequenz sichtbar.
  3. *GPS-Jitter im Stand* (Grenze 3): hält die Kamera an (Ampel), kriecht
     das GPS weiter → Standbilder bekommen leicht verschiedene Posen →
     dieselbe Fahrbahnmarkierung wird mehrfach versetzt projiziert
     (Doppelbilder/„betrunken"). Standstill-Cluster lassen sich in
     `processing.py` über räumliche Nähe aufeinanderfolgender Shots
     erkennen (`< ~1.5 m` über viele Frames) und könnten zusammengefasst
     oder nach `gps_dop`/Genauigkeit gewichtet werden — nicht implementiert.

---

## 4. Offene Aufgaben (priorisiert)

Die Kernpipeline ist durchgängig — die folgenden Punkte sind Polish und
Genauigkeits-Verbesserungen.

### A1 — radiometrische Angleichung der Quellbilder

Im aktuellen Mosaik sind harte Helligkeits-Kanten zwischen den
Bildfächern sichtbar — jedes Mapillary-Foto hat eine eigene Belichtung
und Weißabgleich. Median-Blending pro Zelle hilft nur, wenn viele
Bilder dieselbe Zelle treffen. Ansätze:

1. Pro Bild eine Helligkeits-/Farbkorrektur aus den Überlappungsbereichen
   schätzen (klassisches *exposure compensation* aus dem Panorama-Stitching).
2. Im `nearest`-Modus die Wahl der Quelle smoothen statt hart umzuschalten.
3. Optional: Histogramm-Matching gegen ein „Referenzbild" der Sequenz.

### A2 — Pano-Anti-Aliasing am Boden-Ring (gelöst für den Hauptfall)

**Hintergrund:** Equirectangular Pixel-Strahlen werden 1:1 als Punkte ins
Raster getragen. Zwei Aliasing-Quellen am Bodenring:

- **Azimutal** (x-Pixel): Welt-Distanz pro Pixel `d * 2π / width`,
  z.B. 7.5 cm bei `d=25 m, width=2048`.  Vs. 5 cm Raster: Faktor 1.5.
- **Radial** (y-Pixel = Elevation): `dr/dφ = h / sin²(φ) ≈ d² / h` für
  kleine φ.  Bei `h=3 m, d=25 m`: ~64 cm pro Pixel.  Vs. 5 cm: Faktor 13.

Das **radiale** Aliasing dominiert.

**Erledigt:** `processing.py::project_image` nimmt `pixel_step: float`
und optionales `pixel_step_y: float | None` (Default = `pixel_step`).
Für Pano `--pixel-step 1.0 --pixel-step-y 0.1` ergab am Pariser Platz
49 % → 68 % Coverage und entfernt die konzentrischen radialen Ringe
optisch. Übrig bleiben dezente azimutale Strahlen am äußeren Rand
(Faktor 1.5 Aliasing, geometrisch unkritisch, eher als Textur sichtbar).

**Wichtig — Coverage ≠ Qualität:** Der Coverage-Zuwachs durch
`pixel_step_y < 1` ist überwiegend Randfüllung. Die radialen Lücken einer
*einzelnen* Pano-Projektion werden mit gestreckten, niedrig aufgelösten
Pixeln derselben Aufnahme geschlossen — kein Informationsgewinn. Scharfe
Details entstehen nur durch Überlappung *mehrerer* Aufnahmen aus der Nähe
(dichte Aufnahmefolge). Bei dünn aufgenommenen Sequenzen (Fahrrad) ist
`pixel_step_y < 1` daher reine Kosmetik gegen das Spinnennetz, kein echter
Qualitätsgewinn.

**Noch offen** (nice-to-have, keine Blocker mehr):

1. **Footprint-Sampling**: jeden Pixel als kleine Fläche statt Punkt,
   proportional auf umliegende Rasterzellen verteilen.  Korrekteste
   Lösung, würde auch das azimutale Restmuster lösen, größerer Eingriff
   in `accumulate_mosaic`.
2. **Adaptiv**: `pixel_step` als Funktion der Boden-Entfernung
   (dichter am Rand). Spart Punkte gegenüber stumpfem y-Super-Sampling,
   in dem viele Strahlen nahe dem Nadir „verschwendet" werden.

### A3 — radiale Verzeichnung (perspective)

`geometry/camera.py::_pixel_to_ray_perspective` nutzt aktuell ein ideales
Lochkameramodell. Die Koeffizienten `k1, k2` (in
`cluster["cameras"][shot["camera"]]`) sind bei Smartphone-Linsen nicht
null (typ. ±0.1). An den Bildrändern wird das einige Pixel Versatz im
projizierten Boden geben — relevant, sobald Mosaik-Details gefragt sind
(Markierungen, Bordsteinkanten). Bei `spherical` entfällt das.

### A4 — Performance bei hoher Auflösung (gelöst)

**Stand:** `render` läuft jetzt tile-basiert (`[ortho].tile_size`, Default
1024). Punkte werden einmal world→pixel konvertiert, nach Tile-ID
sortiert, dann pro Tile via `accumulate_pixels` akkumuliert und direkt
ins GeoTIFF (tiled, `compress="deflate"`) geschrieben. Memory pro Tile
≈ `tile_size² × 32 Byte` (bincount-Buffer); bei 1024er Tiles also ~33 MB
unabhängig vom Gesamtraster.

Damit wird eine 286-Bild-Fahrrad-Sequenz (281 M Punkte, 1.3 Mrd Zellen
@ 5 cm/Pixel, ~2 km² Bounding-Box) in ~3 min gerendert, statt mit OOM
abzustürzen wie zuvor.

`mean`-Blend mit `np.bincount` ist weiter der Default (100-1000× schneller
als der ursprüngliche Median-Loop). `median` und `nearest` bleiben für
Spezialfälle verfügbar.

Optimierungsreserve: Numba/Cython für die Akkumulation (~2-3× möglich,
aber zusätzliche Dependency), oder parallelisierte Tile-Verarbeitung
(rasterio braucht single-threaded write, also nur Akkumulation
parallelisierbar).

### A5 — robuste bbox-Behandlung

Die formale 0,01 Grad²-Schranke in `config.py` ist nicht eng genug:
Mapillary lehnt dichte Gebiete schon bei deutlich kleineren bboxes mit
HTTP 500 *„Please reduce the amount of data"* ab. Reduzieren von `limit`
hilft nicht. Lösungsidee: bei genau dieser 500er-Antwort die bbox
automatisch in 4 Teile splitten und die Ergebnisse zusammenführen.

---

## 5. Konventionen

- **Sprache:** Code-Bezeichner englisch; Kommentare, Docstrings und
  CLI-Ausgaben **deutsch** (Konsistenz mit dem bestehenden Code).
- **Typing:** Vollständige Type-Hints. `mypy` läuft im `strict`-Modus.
- **Linting:** `ruff` (Konfiguration in `pyproject.toml`). Vor dem Commit
  muss `ruff check .` sauber sein.
- **Tests:** `pytest`. Jede neue Geometrie-/Logikfunktion bekommt einen
  Test mit **synthetischen Daten** — Tests dürfen kein Netzwerk brauchen.
  Die API-Schicht wird, wenn nötig, gemockt.
- **Secrets:** Der Token kommt ausschließlich aus `.env` über
  `config.load_secrets()`. Niemals Tokens in Code, Tests oder Commits.
- **Reine Logik von I/O trennen:** `sequences.py` und alle `geometry/`-
  Module sind frei von Netzwerk-/Datei-I/O — nur `api/`, `cache.py` und
  `cli/` berühren die Außenwelt. Diese Trennung beim Erweitern beibehalten.
- **Fehlerbehandlung:** API-Fehler werfen `MapillaryError`; die CLI fängt
  sie und beendet mit `typer.Exit(code=1)` plus verständlicher Meldung.

---

## 6. Befehle

```bash
uv sync                    # Umgebung einrichten
uv run pytest              # Tests (sollten alle grün sein)
uv run ruff check .        # Linting
uv run mypy src            # Typprüfung
uv run luftbild --help     # CLI-Übersicht
```

Falls `uv` nicht verfügbar ist, funktioniert die Test-Ausführung auch mit
`PYTHONPATH=src python -m pytest`.

---

## 7. Wichtige externe Fakten (Mapillary-API v4)

Verifiziert gegen die offizielle API-Doku, Stand Mai 2026:

- **Root:** `https://graph.mapillary.com`. Auth per Header
  `Authorization: OAuth <token>`.
- **bbox-Suche** (`/images?bbox=…`): Die bbox-Fläche **muss < 0,01 Grad²**
  sein (formales Limit). In dichten Gebieten ist die effektive Grenze
  enger: die API antwortet mit **HTTP 500** und Body
  `{"error":{"code":1,"message":"Please reduce the amount of data you're
  asking for, then retry your request"}}`. Reduzieren von `limit` hilft
  nicht — die Engine scannt die Treffermenge vorher. Lösung: bbox
  kleiner wählen (siehe A4).
- **Sequenz-Bilder:** `/image_ids?sequence_id=…` liefert nur IDs, sortiert
  nach `captured_at`. Der `fields`-Parameter wird hier ignoriert. Der
  Default-Limit liegt offenbar bei 1000 IDs — daher in `fetch` bevorzugt
  die `image_ids` aus Phase 1 (bbox-Schnitt) verwenden.
- **Batch-Abruf:** `https://graph.mapillary.com/?ids=ID1,ID2,…&fields=…`
  am **Root** (nicht `/images?ids=…` — das antwortet zwar HTTP 200, aber
  mit leerem `data:[]`). Facebook-Graph-Batch-Stil: die Antwort ist ein
  **Dict** `{id: {entity}, …}`, kein `data:[]`-Array. Siehe
  `MapillaryClient.images_by_ids`.
- **Relevante Bildfelder:** `computed_geometry` (SfM-korrigierte Position,
  besser als `geometry`), `computed_rotation` (Achse-Winkel-Vektor, 3
  Floats, OpenSfM-Konvention), `computed_altitude`, `camera_parameters`
  (`[focal, k1, k2]`), `camera_type`, `atomic_scale`, `merge_cc`,
  `sfm_cluster` (`{id, url}` → zlib-komprimierte Punktwolken-JSON).
- **OpenSfM-Kamerakonvention:** Kamerasystem X rechts, **Y nach unten**,
  Z nach vorn. `focal` ist auf die längere Bildseite normiert.
- **Rate Limits:** Entity-API 60k/min, Such-API 10k/min, Tile-API 50k/Tag.
  Darum cacht Phase 2 aggressiv.
- **Lizenz:** Mapillary-Bilder sind CC BY-SA; abgeleitete Orthophotos
  erben Namensnennung + Share-Alike.
