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
  sequences.json              ← Phase 1 schreibt, Phase 2 liest
  <seq_id>/images.json        ← Phase 2 schreibt, Phase 3 liest
  <seq_id>/clouds/<img>.npy    ← Phase 2 schreibt (Punktwolke je Bild)
  <seq_id>/thumbs/<img>.jpg    ← Phase 2 schreibt (Thumbnail je Bild)
data/output/
  <seq_id>_ortho.tif          ← Phase 5 schreibt (Ziel-GeoTIFF)
```

---

## 3. Umsetzungsstand — WICHTIG für die Weiterarbeit

### Fertig und getestet
- **Phase 1 (`list-sequences`)** — vollständig.
- **Phase 2 (`fetch`)** — vollständig implementiert, aber **noch nicht gegen
  echte API-Daten verifiziert** (siehe offene Aufgabe A1).
- **Alle Geometrie-Bausteine** in `geometry/` — implementiert und durch
  Unit-Tests mit synthetischen Daten abgedeckt.

### Bewusst noch offen (Gerüste vorhanden)
- **Phase 3-4 (`process`)** — der CLI-Befehl existiert, liest die Bilder aus
  dem Cache, ist aber noch nicht mit der Geometrie verdrahtet.
- **Phase 5 (`render`)** — CLI-Gerüst vorhanden, noch keine GeoTIFF-Ausgabe.

### Warum ist Phase 3-5 nicht fertig?
Der Autor der ersten Version konnte die Mapillary-API **nicht aus seiner
Umgebung erreichen**. Dadurch ist insbesondere das **exakte JSON-Schema der
`sfm_cluster`-Punktwolken** unbestätigt. `api/pointcloud.py` ist defensiv
nach dem OpenSfM-Standardformat gebaut, aber das reale Format kann
abweichen. Phase 3-5 hängen direkt an diesen Punktdaten — sie sauber zu
verdrahten ergibt erst Sinn, wenn das echte Schema bekannt ist.

---

## 4. Offene Aufgaben (priorisiert)

### A1 — `fetch` gegen echte Daten verifizieren  ⭐ ZUERST
Der Nutzer führt `list-sequences` und `fetch <seq_id>` lokal aus (er hat den
Token, der Assistent i. d. R. nicht). Dann:
1. Prüfen, ob `api/models.py::ImageMeta` alle real gelieferten Felder
   korrekt abbildet. Pydantic meldet unbekannte Felder nicht — fehlende
   Felder aber schon, wenn man sie als `required` deklariert (aktuell sind
   fast alle optional, das ist Absicht).
2. Eine dekomprimierte `sfm_cluster`-Datei inspizieren und das tatsächliche
   JSON-Schema mit den Annahmen in `api/pointcloud.py::extract_points`
   abgleichen. Bekannte Unsicherheiten:
   - Ist es eine Liste von Rekonstruktionen oder ein einzelnes Objekt?
   - Heißt der Punkt-Container `points`? Haben Punkte `coordinates`/`color`?
   - In welchem Koordinatensystem liegen die Punkte? (SfM-lokal, topozentrisch?
     Das entscheidet, wie Phase 3 sie mit den Kameraposen zusammenbringt.)
3. `extract_points` / `extract_point_colors` an das reale Schema anpassen
   und die Tests in `tests/test_pointcloud.py` entsprechend nachziehen.

### A2 — Phase 3 (`process`) implementieren
In `cli/main.py::process` ausbauen. Schritte (Bausteine liegen bereit):
1. `cache.read_images(seq_id)` → Bildliste.
2. Eine `LocalProjection` für die UTM-Zone des Gebiets erzeugen
   (`geometry/projection.py`).
3. Alle Punktwolken laden (`cache.read_cloud`), ins gemeinsame
   UTM-System bringen, zu einer Gesamtwolke mergen.
   **Achtung:** Hier hängt alles am in A1 geklärten Koordinatensystem.
4. Fahrbahnebene fitten: `geometry/ground_plane.py::fit_ground_plane`.
5. Pro Bild eine `Camera` bauen (`Camera.from_mapillary`), die Bildpixel
   per `pixel_to_ray` in Strahlen wandeln, mit `intersect_rays_with_plane`
   auf die Ebene schneiden. Pixel jenseits `ortho.max_ground_distance_m`
   verwerfen.
6. Ergebnis je Bild (UTM-Bodenkoordinate + RGB-Farbe + Kameradistanz als
   Gewicht) in den Cache schreiben. Ein passender Cache-Slot muss in
   `cache.py` noch ergänzt werden (z. B. `projected/<img>.npz`).

### A3 — Phase 5 (`render`) implementieren
In `cli/main.py::render`:
1. Projizierte Punkte aller Bilder aus dem Cache laden.
2. UTM-Bounds bestimmen, `RasterGrid.from_bounds` mit `ortho.resolution_m`.
3. `accumulate_mosaic` mit `ortho.blend_mode` aufrufen.
4. Als GeoTIFF schreiben: `rasterio`, CRS = UTM-EPSG der Projektion,
   Transform aus `RasterGrid.affine_transform()`. Ausgabe nach
   `cfg.paths.output_dir`.

### A4 — radiale Verzeichnung (optional, später)
`geometry/camera.py` nutzt aktuell ein ideales Lochkameramodell; die
Koeffizienten `k1, k2` aus `camera_parameters` werden ignoriert. Für mehr
Genauigkeit kann die radiale Entzerrung in `pixel_to_ray` ergänzt werden.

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
  sein. Für größere Gebiete ist das offizielle `mapillary-python-sdk`
  vorgesehen.
- **Sequenz-Bilder:** `/image_ids?sequence_id=…` liefert nur IDs, sortiert
  nach `captured_at`. Der `fields`-Parameter wird hier ignoriert.
- **Batch-Abruf:** `/images?ids=ID1,ID2,…` für Metadaten mehrerer Bilder.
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
