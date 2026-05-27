# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests für Phase 3 (processing.py).

Alle Tests nutzen synthetische OpenSfM-artige Datenstrukturen — kein Netzwerk,
keine Bilder vom Dateisystem.
"""

from __future__ import annotations

import numpy as np

from luftbild.api.models import GeoPoint, ImageMeta
from luftbild.geometry.ground_plane import GroundPlane
from luftbild.geometry.projection import LocalProjection
from luftbild.processing import (
    camera_from_shot,
    match_shots_to_images,
    project_image,
)


def _img_at_offset(
    image_id: str,
    ref_lon: float,
    ref_lat: float,
    east_m: float,
    north_m: float,
    altitude: float = 0.0,
) -> ImageMeta:
    """Hilfs-Bild bei einem ENU-Offset (east, north) zum Referenzpunkt."""
    # grobe Umrechnung Meter -> Grad (für Test ausreichend)
    dlon = east_m / (111_000.0 * np.cos(np.deg2rad(ref_lat)))
    dlat = north_m / 111_000.0
    return ImageMeta(
        id=image_id,
        computed_geometry=GeoPoint(
            type="Point", coordinates=(ref_lon + dlon, ref_lat + dlat)
        ),
        computed_altitude=altitude,
    )


def _ref_and_proj(lon: float = 13.4, lat: float = 52.5) -> tuple[dict, LocalProjection]:
    return (
        {"longitude": lon, "latitude": lat, "altitude": 0.0},
        LocalProjection.for_point(lon, lat),
    )


def test_match_shots_to_images_by_position() -> None:
    # Drei Shots bei verschiedenen ENU-Positionen; je ein Bild dazu in der Nähe.
    ref, proj = _ref_and_proj()
    shots = {
        # Shot in ENU = (-t) bei identity rotation (rotation=[0,0,0])
        "shotA": {"rotation": [0.0, 0.0, 0.0], "translation": [-10.0, -20.0, 0.0]},
        "shotB": {"rotation": [0.0, 0.0, 0.0], "translation": [-50.0, 0.0, 0.0]},
        "shotC": {"rotation": [0.0, 0.0, 0.0], "translation": [0.0, -100.0, 0.0]},
    }
    images = [
        _img_at_offset("A", 13.4, 52.5, east_m=10.0, north_m=20.0),  # nahe shotA
        _img_at_offset("B", 13.4, 52.5, east_m=50.0, north_m=0.0),  # nahe shotB
    ]
    mapping = match_shots_to_images(images, shots, ref, proj)
    assert mapping == {"A": "shotA", "B": "shotB"}


def test_match_shots_skips_image_without_geometry() -> None:
    ref, proj = _ref_and_proj()
    shots = {
        "shotA": {"rotation": [0.0, 0.0, 0.0], "translation": [0.0, 0.0, 0.0]},
    }
    images = [
        _img_at_offset("A", 13.4, 52.5, 0.0, 0.0),
        ImageMeta(id="no-geom"),
    ]
    mapping = match_shots_to_images(images, shots, ref, proj)
    assert "A" in mapping
    assert "no-geom" not in mapping


def test_match_shots_drops_images_too_far_away() -> None:
    # Bild ist 100 m vom nächsten Shot entfernt -> kein Match.
    ref, proj = _ref_and_proj()
    shots = {
        "shotA": {"rotation": [0.0, 0.0, 0.0], "translation": [0.0, 0.0, 0.0]},
    }
    images = [_img_at_offset("X", 13.4, 52.5, east_m=100.0, north_m=0.0)]
    mapping = match_shots_to_images(images, shots, ref, proj, max_distance_m=5.0)
    assert mapping == {}


def test_camera_from_shot_position_is_inverse_pose() -> None:
    # Identitäts-Rotation: c = -R^T @ t = -t
    shot = {"rotation": [0.0, 0.0, 0.0], "translation": [3.0, 4.0, 5.0]}
    cam_def = {"focal": 0.85}
    cam = camera_from_shot(shot, cam_def, image_width=1000, image_height=800)
    assert np.allclose(cam.position, [-3.0, -4.0, -5.0])
    assert np.allclose(cam.rotation, np.eye(3))
    assert cam.focal == 0.85
    assert (cam.width, cam.height) == (1000, 800)


def test_camera_from_shot_rotation_inverts_translation() -> None:
    # rvec = (0, 0, +π/2): R rotiert um Welt-z um +90° (x -> y).
    # R = [[0,-1,0],[1,0,0],[0,0,1]], R.T @ (1,0,0) = (0,-1,0).
    # Kameraposition c = -R.T @ t = (0, 1, 0).
    shot = {
        "rotation": [0.0, 0.0, np.pi / 2],
        "translation": [1.0, 0.0, 0.0],
    }
    cam = camera_from_shot(shot, {"focal": 0.8}, image_width=100, image_height=100)
    assert np.allclose(cam.position, [0.0, 1.0, 0.0], atol=1e-9)


def test_project_image_nadir_camera_hits_directly_below() -> None:
    # Kamera direkt über (0,0,10), schaut nach unten. Bildmitte muss (0,0,0)
    # treffen.  Camera.pixel_to_ray berechnet `dirs_world = dirs_cam @ R`; bei
    # Identitäts-R schaut die Kamera entlang +z. Eine 180°-Drehung um die
    # x-Achse kippt die Kamera nach unten, d.h. Kamera-Forward zeigt jetzt
    # in -z der Welt.
    from luftbild.geometry.camera import Camera

    rot = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, -1.0, 0.0],
            [0.0, 0.0, -1.0],
        ]
    )
    cam = Camera(
        position=np.array([0.0, 0.0, 10.0]),
        rotation=rot,
        focal=0.85,
        width=100,
        height=100,
    )
    thumb = np.full((100, 100, 3), 128, dtype=np.uint8)
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)

    result = project_image(
        camera=cam,
        thumbnail_rgb=thumb,
        plane=plane,
        max_ground_distance_m=50.0,
        pixel_step=10,
    )
    # Es gibt Treffer.
    assert len(result.enu_xy) > 0
    # Die Bildmitte (Pixel 50, 50) trifft (0, 0).
    center_idx = None
    for i, (x, y) in enumerate(result.enu_xy):
        if abs(x) < 0.05 and abs(y) < 0.05:
            center_idx = i
            break
    assert center_idx is not None, "Bildmitte hat (0,0) nicht erreicht"
    # Distanz = Kamerahöhe.
    assert abs(result.distance[center_idx] - 10.0) < 0.5


def test_project_image_filters_by_distance() -> None:
    # Sehr enger Distanz-Cutoff -> nur Pixel direkt unter der Kamera bleiben.
    from luftbild.geometry.camera import Camera

    rot = np.array(
        [[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]]
    )
    cam = Camera(
        position=np.array([0.0, 0.0, 1.0]),
        rotation=rot,
        focal=0.85,
        width=100,
        height=100,
    )
    thumb = np.zeros((100, 100, 3), dtype=np.uint8)
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)

    loose = project_image(cam, thumb, plane, max_ground_distance_m=50.0, pixel_step=5)
    tight = project_image(cam, thumb, plane, max_ground_distance_m=1.05, pixel_step=5)
    assert len(tight.enu_xy) < len(loose.enu_xy)
    assert bool(np.all(tight.distance <= 1.05 + 1e-9))


def test_project_image_anisotropic_step() -> None:
    # pixel_step_y unterschiedlich von pixel_step: andere Strahl-Anzahl.
    from luftbild.geometry.camera import Camera

    rot = np.array(
        [[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]]
    )
    cam = Camera(
        position=np.array([0.0, 0.0, 10.0]),
        rotation=rot,
        focal=0.85,
        width=20,
        height=20,
    )
    thumb = np.zeros((20, 20, 3), dtype=np.uint8)
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)

    iso = project_image(cam, thumb, plane, max_ground_distance_m=50.0, pixel_step=1.0)
    aniso = project_image(
        cam, thumb, plane,
        max_ground_distance_m=50.0,
        pixel_step=1.0,
        pixel_step_y=0.5,  # y feiner, x gleich -> ~2x mehr Strahlen
    )
    assert len(aniso.enu_xy) > 1.5 * len(iso.enu_xy)
    assert len(aniso.enu_xy) < 3 * len(iso.enu_xy)


def test_project_image_super_samples_with_fractional_step() -> None:
    # pixel_step=0.5 muss 4x so viele Bodenpunkte erzeugen wie pixel_step=1
    # (jeweils gleiche Sichtbarkeit der Ebene). Farbe per Nearest-Neighbor.
    from luftbild.geometry.camera import Camera

    rot = np.array(
        [[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]]
    )
    cam = Camera(
        position=np.array([0.0, 0.0, 5.0]),
        rotation=rot,
        focal=0.85,
        width=20,
        height=20,
    )
    thumb = np.zeros((20, 20, 3), dtype=np.uint8)
    thumb[10, 10] = (200, 100, 50)
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)

    base = project_image(cam, thumb, plane, max_ground_distance_m=50.0, pixel_step=1.0)
    fine = project_image(cam, thumb, plane, max_ground_distance_m=50.0, pixel_step=0.5)
    # 0.5er Schritt erzeugt ungefähr 4x so viele Sample-Positionen
    # (manche mögen außerhalb max_distance liegen, daher kein exaktes Vielfaches).
    assert len(fine.enu_xy) > 3 * len(base.enu_xy)
    # Die Pixel-Mitte (200, 100, 50) muss in den Farben auftauchen.
    assert ((fine.rgb == [200, 100, 50]).all(axis=1)).any()


def test_project_image_dimensions_must_match() -> None:
    from luftbild.geometry.camera import Camera

    cam = Camera(
        position=np.zeros(3),
        rotation=np.eye(3),
        focal=0.85,
        width=100,
        height=100,
    )
    thumb_wrong = np.zeros((50, 100, 3), dtype=np.uint8)
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)

    import pytest

    with pytest.raises(ValueError, match="stimmt nicht"):
        project_image(cam, thumb_wrong, plane, max_ground_distance_m=10.0)
