# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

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
from luftbild.geometry.projection import LocalProjection


@dataclass(frozen=True)
class ProjectedImage:
    """Ergebnis der Pixel-auf-Ebene-Projektion eines Bildes (SfM-ENU)."""

    enu_xy: np.ndarray  # (N, 2) — Bodenkoordinaten im lokalen ENU-System
    rgb: np.ndarray  # (N, 3) uint8 — Farbe der Quellpixel
    distance: np.ndarray  # (N,)   — Distanz Pixel→Kamera (Gewicht fürs Blending)


def match_shots_to_images(
    images: list[ImageMeta],
    shots: dict[str, dict[str, Any]],
    reference_lla: dict[str, float],
    proj: LocalProjection,
    max_distance_m: float = 50.0,
) -> dict[str, str]:
    """`image.id` -> OpenSfM-`shot`-Key über räumliche Nähe matchen.

    Frühere Variante per `capture_time` war fragil: manche Cluster nutzen
    Unix-Sekunden, andere YYYYMMDDHHMMSSfff — kein einheitliches Format.

    Position-Matching ist robust:
    1. Vorfilter über `shot["skey"]` (== Sequenz-ID), wenn im Shot vorhanden —
       schließt fremde Bilder im selben Cluster aus.
    2. Pro Bild den räumlich nächsten *noch freien* Shot zuordnen (greedy
       nearest-neighbor without replacement). Doppelvergabe würde
       identische Posen für verschiedene Bilder bedeuten — wir wollen 1:1.
    3. `max_distance_m=50` ist großzügig: bei weit vom `reference_lla`
       entfernten Bildern (~1 km) entsteht durch die Krümmungs-Differenz
       UTM vs. lokales tangentiales ENU ein systematischer Versatz von
       bis zu ~20 m.  Match passt trotzdem, weil der nächste Shot eindeutig.
    """
    # Kandidaten je Bild-Sequenz vorbereiten: nur Shots mit passendem skey
    # (wenn vorhanden). Ohne skey nehmen wir alle Shots als Kandidaten.
    from collections import defaultdict

    by_skey: dict[str | None, list[tuple[str, np.ndarray]]] = defaultdict(list)
    for sid, shot in shots.items():
        rvec = np.asarray(shot["rotation"], dtype=float)
        tvec = np.asarray(shot["translation"], dtype=float)
        rot_w_to_c = rotation_vector_to_matrix(rvec)
        pos = -rot_w_to_c.T @ tvec
        by_skey[shot.get("skey")].append((sid, pos))
    if not by_skey:
        return {}

    ref_x, ref_y = proj.to_utm(
        reference_lla["longitude"], reference_lla["latitude"]
    )
    ref_z = float(reference_lla.get("altitude", 0.0))

    # Image-ENU-Positionen sammeln, dann pro Sequenz greedy matchen.
    img_positions: list[tuple[ImageMeta, np.ndarray]] = []
    for img in images:
        geom = img.computed_geometry or img.geometry
        if geom is None:
            continue
        ix, iy = proj.to_utm(geom.lon, geom.lat)
        enu = np.array(
            [ix - ref_x, iy - ref_y, (img.computed_altitude or 0.0) - ref_z]
        )
        img_positions.append((img, enu))

    mapping: dict[str, str] = {}
    used_shot_ids: set[str] = set()
    for img, enu in img_positions:
        # Kandidaten: skey == img.sequence, sonst skey=None-Bucket (Cluster
        # ohne skeys, z.B. ältere Strukturen).
        candidates = (
            by_skey.get(img.sequence, []) if img.sequence in by_skey
            else by_skey.get(None, [])
        )
        free = [(sid, pos) for sid, pos in candidates if sid not in used_shot_ids]
        if not free:
            continue
        positions = np.vstack([pos for _, pos in free])
        dists = np.linalg.norm(positions - enu, axis=1)
        best = int(np.argmin(dists))
        if dists[best] <= max_distance_m:
            mapping[img.id] = free[best][0]
            used_shot_ids.add(free[best][0])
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
