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

```
list-sequences  →  fetch  →  process  →  render
   (Phase 1)      (Phase 2)  (Phase 3-4)  (Phase 5)
```

### Modulübersicht

| Modul | Zweck |
|---|---|
| `config.py` | Lädt `.env` (Token) und `config.toml` (Parameter). Pydantic-Modelle. |
| `cache.py` | Dateibasierter Phasen-Cache. Kapselt Pfadlogik + Serialisierung. |
| `sequences.py` | Phase 1: Bilder zu Sequenzen aggregieren, filtern, ranken. Reine Logik. |
| `api/client.py` | Mapillary-Graph-API-Client (httpx, synchron). |
| `api/models.py` | Pydantic-Modelle der API-Entities (`ImageMeta`, `SequenceSummary`, …). |
| `api/pointcloud.py` | `sfm_cluster`-Punktwolken dekomprimieren (zlib) und parsen. |
| `geometry/projection.py` | WGS84 ↔ UTM (pyproj). Metrisches Rechnen. |
| `geometry/camera.py` | OpenSfM-Kameramodell. Rotationsvektor → Matrix, Pixel → Strahl. |
| `geometry/ground_plane.py` | RANSAC-Bodenebenen-Fit, Strahl-Ebene-Schnitt. |
| `geometry/raster.py` | Rasterung der projizierten Punkte zum Mosaik. |
| `cli/main.py` | typer-CLI mit den Phasen-Sub-Befehlen. |

### Datenfluss durch den Cache

```
data/cache/
  sequences.json                     ← Phase 1 schreibt, Phase 2 liest.
                                       SequenceSummary enthält image_ids:
                                       die Bilder einer Sequenz, die in der
                                       bbox liegen — Phase 2 nutzt nur diese.
  <seq_id>/images.json               ← Phase 2 schreibt, Phase 3 liest
  <seq_id>/clusters/<cluster>.npy    ← Phase 2 schreibt, eine Datei pro
                                       sfm_cluster.id. Alle Bilder einer
                                       Sequenz teilen typischerweise denselben
                                       Cluster, daher nur einmal gespeichert.
  <seq_id>/thumbs/<img>.jpg          ← reserviert; Phase 2 lädt aktuell keine
                                       Thumbnails (Pfadlogik in cache.py liegt
                                       bereit, Aufruf folgt mit Phase 3).
data/output/
  <seq_id>_ortho.tif                 ← Phase 5 schreibt (Ziel-GeoTIFF)
```

---

## 3. Umsetzungsstand — WICHTIG für die Weiterarbeit

### Fertig und gegen echte Mapillary-Daten verifiziert

- **Phase 1 (`list-sequences`)** — vollständig.
- **Phase 2 (`fetch`)** — vollständig. Lädt nur die bbox-Schnitt-Bilder
  einer Sequenz (über `SequenceSummary.image_ids` aus Phase 1), nicht die
  komplette Sequenz. SfM-Punktwolken werden nach `sfm_cluster.id`
  dedupliziert (typischerweise ein Cluster je Sequenz).
- **Alle Geometrie-Bausteine** in `geometry/` — implementiert und durch
  Unit-Tests mit synthetischen Daten abgedeckt.

### Bewusst noch offen (Gerüste vorhanden)
- **Phase 3-4 (`process`)** — der CLI-Befehl existiert, liest die Bilder aus
  dem Cache, ist aber noch nicht mit der Geometrie verdrahtet.
- **Phase 5 (`render`)** — CLI-Gerüst vorhanden, noch keine GeoTIFF-Ausgabe.

### Was wir aus dem ersten echten Lauf wissen

- Eine `perspective`-Sequenz hat in der Praxis hunderte bis tausende Bilder
  — die bbox-Filterung über `image_ids` ist daher essenziell, sonst lädt
  Phase 2 weit mehr als gewünscht.
- `api/pointcloud.py::extract_points` parst die realen `sfm_cluster`-Daten
  korrekt (OpenSfM-Format, Liste mit `points`-Dict). Beispielwert:
  ~16 000 Punkte je Cluster für eine 10-Bilder-Sequenz.
- Punktkoordinaten liegen in einem **lokalen SfM-Cluster-Koordinatensystem**
  (in der Stichprobe: x ≈ −1200…−400, y ≈ −650…−150, z ≈ −120…+80) — nicht
  UTM, nicht topozentrisch im Standardsinn. Wie dieses System mit den
  `computed_rotation`/`computed_geometry`-Posen zusammenspielt, ist die
  zentrale offene Frage für A1 — Phase 3 (siehe unten).

---

## 4. Offene Aufgaben (priorisiert)

### A1 — Phase 3 (`process`) implementieren  ⭐ ZUERST

In `cli/main.py::process` ausbauen. Schritte (Bausteine liegen bereit):

1. `cache.read_images(seq_id)` → Bildliste.
2. Eine `LocalProjection` für die UTM-Zone des Gebiets erzeugen
   (`geometry/projection.py`).
3. Die Punktwolke(n) laden — pro eindeutiger `sfm_cluster.id` einmal
   `cache.read_cluster(seq_id, cluster_id)`. Punkte aus dem lokalen
   SfM-Cluster-System ins gemeinsame UTM-System bringen.
   **Achtung — zentrale offene Frage:** Wie genau verhält sich das
   SfM-Cluster-Koordinatensystem zu den `computed_*`-Feldern? Vermutung:
   `computed_geometry` (lon/lat) + `computed_altitude` definieren die
   Kameraposition in WGS84, `computed_rotation` (Achse-Winkel) die Pose;
   die SfM-Punkte liegen im selben lokalen System wie die Kameraposen,
   und `atomic_scale` skaliert das System auf Meter. Erst durch
   Vergleichsrechnung an echten Daten endgültig klären.
4. Fahrbahnebene fitten: `geometry/ground_plane.py::fit_ground_plane`.
5. Pro Bild eine `Camera` bauen (`Camera.from_mapillary`), die Bildpixel
   per `pixel_to_ray` in Strahlen wandeln, mit `intersect_rays_with_plane`
   auf die Ebene schneiden. Pixel jenseits `ortho.max_ground_distance_m`
   verwerfen.
6. Ergebnis je Bild (UTM-Bodenkoordinate + RGB-Farbe + Kameradistanz als
   Gewicht) in den Cache schreiben. Ein passender Cache-Slot muss in
   `cache.py` noch ergänzt werden (z. B. `projected/<img>.npz`).
7. Phase 3 setzt zudem voraus, dass die **Thumbnails** der Bilder lokal
   vorliegen (für die Farbinformation der projizierten Pixel). Aktuell
   lädt `fetch` keine Thumbnails — entweder dort ergänzen (Thumbnail-URL
   aus `ImageMeta.thumb_url(cfg.fetch.thumb_size)` + `cache.thumb_path`)
   oder hier lazy nachladen.

### A2 — Phase 5 (`render`) implementieren

In `cli/main.py::render`:

1. Projizierte Punkte aller Bilder aus dem Cache laden.
2. UTM-Bounds bestimmen, `RasterGrid.from_bounds` mit `ortho.resolution_m`.
3. `accumulate_mosaic` mit `ortho.blend_mode` aufrufen.
4. Als GeoTIFF schreiben: `rasterio`, CRS = UTM-EPSG der Projektion,
   Transform aus `RasterGrid.affine_transform()`. Ausgabe nach
   `cfg.paths.output_dir`.

### A3 — radiale Verzeichnung (optional, später)

`geometry/camera.py` nutzt aktuell ein ideales Lochkameramodell; die
Koeffizienten `k1, k2` aus `camera_parameters` werden ignoriert. Für mehr
Genauigkeit kann die radiale Entzerrung in `pixel_to_ray` ergänzt werden.

### A4 — robuste bbox-Behandlung (optional)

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
