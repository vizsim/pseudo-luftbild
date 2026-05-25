"""Phase 3 — vom SfM-Cluster zu projizierten Bodenpunkten je Bild.

Schritte (siehe AGENTS.md A1):
1. Bodenebene (RANSAC) im lokalen SfM-ENU-System fitten.
2. Jedes Bild über sein OpenSfM-`shot` an eine Kamerapose binden, Pixel-
   Strahlen mit der Ebene schneiden, Farben aus dem Thumbnail abgreifen.
3. Die resultierenden Bodenpunkte ins UTM-System verschieben.

**Numerischer Punkt:** Bodenebene + Strahl-Schnitt laufen bewusst im
SfM-ENU-System (Koordinaten << 1 km), nicht in absolutem UTM. UTM-Werte
sind in Mitteleuropa ~3.9e5 / 5.8e6 — schon kleinste Ebenenneigungen
(`a, b`) verursachen dort dramatische `c`-Werte und Numerikfehler.

Das Modul ist absichtlich frei von I/O — die Eingaben kommen vorbereitet
aus `cli/main.py::process`. Tests können daher mit synthetischen Daten
arbeiten.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from luftbild.api.models import ImageMeta
from luftbild.geometry.camera import Camera, rotation_vector_to_matrix
from luftbild.geometry.ground_plane import GroundPlane, intersect_rays_with_plane


@dataclass(frozen=True)
class ProjectedImage:
    """Ergebnis der Pixel-auf-Ebene-Projektion eines Bildes (SfM-ENU)."""

    enu_xy: np.ndarray  # (N, 2) — Bodenkoordinaten im lokalen ENU-System
    rgb: np.ndarray  # (N, 3) uint8 — Farbe der Quellpixel
    distance: np.ndarray  # (N,)   — Distanz Pixel→Kamera (Gewicht fürs Blending)


def match_shots_to_images(
    images: list[ImageMeta], shots: dict[str, dict[str, Any]]
) -> dict[str, str]:
    """`image.id` -> OpenSfM-`shot`-Key über `capture_time` matchen.

    Die `shots`-Keys im SfM-Cluster sind interne OpenSfM-Hashes, die Bilder
    aus der Mapillary-Entity-API haben numerische IDs. Beide tragen aber den
    Aufnahmezeitpunkt (millisekundengenau), und der ist innerhalb einer
    Sequenz eindeutig — also bauen wir das Mapping per Zeit.
    """
    by_capture_ms = {
        round(shot["capture_time"] * 1000): sid for sid, shot in shots.items()
    }
    mapping: dict[str, str] = {}
    for img in images:
        if img.captured_at is None:
            continue
        sid = by_capture_ms.get(img.captured_at)
        if sid is not None:
            mapping[img.id] = sid
    return mapping


def camera_from_shot(
    shot: dict[str, Any],
    cluster_camera: dict[str, Any],
    image_width: int,
    image_height: int,
) -> Camera:
    """Kamera im lokalen SfM-ENU-System aus einem OpenSfM-`shot` aufbauen.

    OpenSfM speichert die Welt→Kamera-Transformation als (rotation, translation),
    also ist die Kamera*position* in Weltkoordinaten c = -R^T @ t. Die "Welt"
    ist hier das ENU-System um `reference_lla` des Clusters.

    `image_width`/`image_height` sind die Maße des Bildes, auf das später
    die Strahlen abgebildet werden (also die des Thumbnails). Da OpenSfM
    `focal` auf die längere Seite normiert, bleibt der Wert bei
    proportionalem Resize gültig.  Bei `projection_type="spherical"` (Pano)
    fehlt `focal` im Cluster-Camera-Eintrag und wird nicht benötigt.
    """
    rvec = np.asarray(shot["rotation"], dtype=float)
    tvec = np.asarray(shot["translation"], dtype=float)
    rot_w_to_c = rotation_vector_to_matrix(rvec)
    pos_enu = -rot_w_to_c.T @ tvec

    projection_type = cluster_camera.get("projection_type", "perspective")
    focal = float(cluster_camera["focal"]) if projection_type != "spherical" else 0.0

    return Camera(
        position=pos_enu,
        rotation=rot_w_to_c,
        focal=focal,
        width=image_width,
        height=image_height,
        projection_type=projection_type,
    )


def project_image(
    camera: Camera,
    thumbnail_rgb: np.ndarray,
    plane: GroundPlane,
    max_ground_distance_m: float,
    pixel_step: float = 1.0,
    pixel_step_y: float | None = None,
) -> ProjectedImage:
    """Pixel eines Bildes auf die Bodenebene projizieren.

    Args:
        camera: kalibrierte Kamera im UTM-System (Maße müssen zu `thumbnail_rgb`
            passen — bei OpenSfM-Konvention darf das Thumbnail kleiner als das
            Original sein, solange das Aspect-Verhältnis erhalten bleibt).
        thumbnail_rgb: Bild als (H, W, 3)-uint8-Array.
        plane: gefittete Bodenebene im selben UTM-System.
        max_ground_distance_m: Pixel jenseits dieser Distanz zur Kamera werden
            verworfen (streifende Geometrie liefert zu wenig Auflösung).
        pixel_step: Sampling-Schritt im Bild (x-Achse).
            `>1`  — Sub-Sampling (4 = jeder 4. Pixel in beiden Achsen, 16x
                  schneller, geringere Auflösung).
            `=1`  — jeder Pixel.
            `<1`  — Super-Sampling (0.5 = doppelte Strahldichte je Achse,
                  4x mehr Bodenpunkte). Farbe der Sub-Pixel kommt per
                  Nearest-Neighbor aus dem ursprünglichen Bild.
        pixel_step_y: Optionaler separater Schritt in y-Richtung (Elevation
            bei Pano). Default ist `pixel_step`. Bei Pano dominiert das
            radiale Aliasing (`dr/dφ ≈ d²/h` am Bodenring); ein viel
            kleinerer y-Step (z.B. 0.1) als x-Step räumt die konzentrischen
            Ringe weg, ohne die Strahlanzahl quadratisch zu sprengen.
    """
    h, w = thumbnail_rgb.shape[:2]
    if (h, w) != (camera.height, camera.width):
        raise ValueError(
            f"Thumbnail-Größe {(w, h)} stimmt nicht mit Kamera "
            f"{(camera.width, camera.height)} überein"
        )

    if pixel_step_y is None:
        pixel_step_y = pixel_step

    # Bei Pano (spherical): die obere Bildhälfte zeigt überwiegend in den
    # Himmel — diese Strahlen treffen die Bodenebene nie. Wir samplen mit
    # 10 % Sicherheitspuffer für Kamera-Tilt nur die untere ~55 % des Bildes.
    # Bei perspective bleibt der volle Bildbereich.
    y_start = h * 0.45 if camera.projection_type == "spherical" else 0.0
    ys, xs = np.mgrid[y_start:h:pixel_step_y, 0:w:pixel_step]
    px = xs.ravel().astype(float)
    py = ys.ravel().astype(float)

    rays = camera.pixel_to_ray(px, py)
    ground, valid = intersect_rays_with_plane(camera.position, rays, plane)

    # Distanz zur Kamera für gültige Schnitte.
    diff = ground - camera.position
    distance = np.linalg.norm(diff, axis=1)
    valid &= distance <= max_ground_distance_m

    # Farbe per Nearest-Neighbor — auch bei Sub-Pixel-Schritten valider Index.
    yi = np.clip(np.round(py).astype(int), 0, h - 1)
    xi = np.clip(np.round(px).astype(int), 0, w - 1)
    rgb = thumbnail_rgb[yi, xi]
    return ProjectedImage(
        enu_xy=ground[valid, :2],
        rgb=rgb[valid].astype(np.uint8),
        distance=distance[valid].astype(float),
    )
