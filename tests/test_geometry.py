# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests für die Geometrie: Kamera, Bodenebene, Strahlschnitt, Raster.

Alle Tests nutzen synthetische Daten und sind ohne API/Netzwerk lauffähig.
"""

from __future__ import annotations

import numpy as np

from luftbild.geometry.camera import Camera, rotation_vector_to_matrix
from luftbild.geometry.ground_plane import (
    GroundPlane,
    fit_ground_plane,
    intersect_rays_with_plane,
)
from luftbild.geometry.projection import LocalProjection, utm_epsg_for_lonlat
from luftbild.geometry.raster import RasterGrid, accumulate_mosaic

# --- Rotation -------------------------------------------------------------


def test_zero_rotation_is_identity() -> None:
    r = rotation_vector_to_matrix(np.zeros(3))
    assert np.allclose(r, np.eye(3))


def test_rotation_is_orthonormal() -> None:
    r = rotation_vector_to_matrix(np.array([0.3, -0.7, 1.1]))
    # Rotationsmatrix: R @ R.T == I, Determinante == 1
    assert np.allclose(r @ r.T, np.eye(3), atol=1e-9)
    assert abs(np.linalg.det(r) - 1.0) < 1e-9


def test_rotation_90deg_z_axis() -> None:
    # 90° um die z-Achse: x-Achse -> y-Achse
    r = rotation_vector_to_matrix(np.array([0.0, 0.0, np.pi / 2]))
    rotated = r @ np.array([1.0, 0.0, 0.0])
    assert np.allclose(rotated, [0.0, 1.0, 0.0], atol=1e-9)


# --- Projektion -----------------------------------------------------------


def test_utm_zone_for_berlin() -> None:
    # Berlin (~13.4° O) liegt in UTM-Zone 33 Nord -> EPSG 32633
    assert utm_epsg_for_lonlat(13.4, 52.5) == 32633


def test_projection_roundtrip() -> None:
    proj = LocalProjection.for_point(13.4, 52.5)
    x, y = proj.to_utm(13.4, 52.5)
    lon, lat = proj.to_lonlat(x, y)
    assert abs(lon - 13.4) < 1e-7
    assert abs(lat - 52.5) < 1e-7


# --- Bodenebene -----------------------------------------------------------


def test_fit_recovers_horizontal_plane() -> None:
    rng = np.random.default_rng(42)
    # Perfekt horizontale Ebene bei z = 5
    xy = rng.uniform(-10, 10, size=(200, 2))
    points = np.column_stack([xy, np.full(200, 5.0)])

    plane = fit_ground_plane(points, rng=rng)
    assert abs(plane.a) < 1e-6
    assert abs(plane.b) < 1e-6
    assert abs(plane.c - 5.0) < 1e-6


def test_fit_recovers_tilted_plane() -> None:
    rng = np.random.default_rng(0)
    # Geneigte Ebene: z = 0.1*x - 0.05*y + 2
    xy = rng.uniform(-10, 10, size=(300, 2))
    z = 0.1 * xy[:, 0] - 0.05 * xy[:, 1] + 2.0
    points = np.column_stack([xy, z])

    plane = fit_ground_plane(points, rng=rng, ground_percentile=1.0)
    assert abs(plane.a - 0.1) < 1e-3
    assert abs(plane.b - (-0.05)) < 1e-3
    assert abs(plane.c - 2.0) < 1e-3


def test_fit_robust_against_outliers() -> None:
    rng = np.random.default_rng(7)
    # Bodenebene bei z = 0, plus "Fassadenpunkte" weit oben
    ground = np.column_stack([rng.uniform(-10, 10, (200, 2)), np.zeros(200)])
    facade = np.column_stack([rng.uniform(-10, 10, (80, 2)), rng.uniform(3, 8, 80)])
    points = np.vstack([ground, facade])

    plane = fit_ground_plane(points, rng=rng, ground_percentile=0.5)
    # Trotz Ausreißern muss die Bodenebene nahe z = 0 liegen
    assert abs(plane.c) < 0.1


def test_ray_plane_intersection_straight_down() -> None:
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)  # Ebene z = 0
    origin = np.array([1.0, 2.0, 10.0])
    directions = np.array([[0.0, 0.0, -1.0]])  # senkrecht nach unten

    points, valid = intersect_rays_with_plane(origin, directions, plane)
    assert valid[0]
    assert np.allclose(points[0], [1.0, 2.0, 0.0])


def test_ray_plane_intersection_rejects_upward() -> None:
    plane = GroundPlane(a=0.0, b=0.0, c=0.0)
    origin = np.array([0.0, 0.0, 5.0])
    directions = np.array([[0.0, 0.0, 1.0]])  # nach oben — trifft Ebene nie

    _points, valid = intersect_rays_with_plane(origin, directions, plane)
    assert not valid[0]


# --- Kamera ---------------------------------------------------------------


def test_camera_ray_through_center_points_forward() -> None:
    # Kamera ohne Rotation: Hauptstrahl (Bildmitte) zeigt entlang +Z.
    cam = Camera(
        position=np.zeros(3),
        rotation=np.eye(3),
        focal=0.85,
        width=1000,
        height=800,
    )
    rays = cam.pixel_to_ray(np.array([500.0]), np.array([400.0]))
    assert np.allclose(rays[0], [0.0, 0.0, 1.0], atol=1e-9)


def test_camera_rays_are_unit_length() -> None:
    cam = Camera(np.zeros(3), np.eye(3), focal=0.85, width=1000, height=800)
    px = np.array([0.0, 500.0, 999.0])
    py = np.array([0.0, 400.0, 799.0])
    rays = cam.pixel_to_ray(px, py)
    norms = np.linalg.norm(rays, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-9)


# --- Sphärische (360°-Pano) Kamera ----------------------------------------


def _pano(width: int = 2000, height: int = 1000) -> Camera:
    return Camera(
        position=np.zeros(3),
        rotation=np.eye(3),
        focal=0.0,
        width=width,
        height=height,
        projection_type="spherical",
    )


def test_pano_center_pixel_points_forward() -> None:
    # Pixel-Mitte eines 2:1-Equirectangular -> Strahl entlang +Z.
    cam = _pano()
    ray = cam.pixel_to_ray(np.array([cam.width / 2.0]), np.array([cam.height / 2.0]))
    assert np.allclose(ray[0], [0.0, 0.0, 1.0], atol=1e-9)


def test_pano_top_pixel_points_up() -> None:
    # Pixel oben mittig -> Welt-Up; in OpenSfM-Kameraframe ist das -Y.
    cam = _pano()
    ray = cam.pixel_to_ray(np.array([cam.width / 2.0]), np.array([0.0]))
    assert np.allclose(ray[0], [0.0, -1.0, 0.0], atol=1e-9)


def test_pano_bottom_pixel_points_down() -> None:
    cam = _pano()
    ray = cam.pixel_to_ray(np.array([cam.width / 2.0]), np.array([float(cam.height)]))
    assert np.allclose(ray[0], [0.0, 1.0, 0.0], atol=1e-9)


def test_pano_left_edge_points_backward() -> None:
    # Linker bzw. rechter Bildrand entspricht der Rückrichtung der Kamera.
    cam = _pano()
    ray = cam.pixel_to_ray(np.array([0.0]), np.array([cam.height / 2.0]))
    assert np.allclose(ray[0], [0.0, 0.0, -1.0], atol=1e-9)


def test_pano_rays_are_unit_length() -> None:
    cam = _pano()
    px = np.linspace(0, cam.width - 1, 50)
    py = np.linspace(0, cam.height - 1, 50)
    rays = cam.pixel_to_ray(px, py)
    norms = np.linalg.norm(rays, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-12)


# --- Raster ---------------------------------------------------------------


def test_raster_grid_dimensions() -> None:
    grid = RasterGrid.from_bounds(0.0, 0.0, 10.0, 5.0, resolution_m=0.5)
    assert grid.width == 20
    assert grid.height == 10


def test_raster_world_to_pixel_corners() -> None:
    grid = RasterGrid.from_bounds(0.0, 0.0, 10.0, 10.0, resolution_m=1.0)
    # Unten links in Weltkoordinaten -> Zeile am unteren Rand
    col, row = grid.world_to_pixel(np.array([0.0]), np.array([0.0]))
    assert col[0] == 0
    assert row[0] == grid.height - 1


def test_accumulate_mosaic_median() -> None:
    grid = RasterGrid.from_bounds(0.0, 0.0, 2.0, 2.0, resolution_m=1.0)
    # Drei Punkte in dieselbe Zelle, Median der Farbe erwartet
    coords = np.array([[0.5, 0.5], [0.5, 0.5], [0.5, 0.5]])
    colors = np.array([[10, 10, 10], [20, 20, 20], [30, 30, 30]])

    mosaic, coverage = accumulate_mosaic(grid, coords, colors, blend_mode="median")
    col, row = grid.world_to_pixel(np.array([0.5]), np.array([0.5]))
    assert coverage[row[0], col[0]]
    assert tuple(mosaic[row[0], col[0]]) == (20, 20, 20)


def test_accumulate_mosaic_mean() -> None:
    grid = RasterGrid.from_bounds(0.0, 0.0, 2.0, 2.0, resolution_m=1.0)
    coords = np.array([[0.5, 0.5], [0.5, 0.5], [0.5, 0.5]])
    colors = np.array([[10, 10, 10], [20, 20, 20], [30, 30, 30]])

    mosaic, coverage = accumulate_mosaic(grid, coords, colors, blend_mode="mean")
    col, row = grid.world_to_pixel(np.array([0.5]), np.array([0.5]))
    assert coverage[row[0], col[0]]
    # Mittelwert = 20 ± Rundung.
    assert tuple(mosaic[row[0], col[0]]) == (20, 20, 20)


def test_accumulate_mosaic_ignores_out_of_bounds() -> None:
    grid = RasterGrid.from_bounds(0.0, 0.0, 2.0, 2.0, resolution_m=1.0)
    coords = np.array([[100.0, 100.0]])  # weit außerhalb
    colors = np.array([[255, 255, 255]])

    _mosaic, coverage = accumulate_mosaic(grid, coords, colors, blend_mode="median")
    assert not coverage.any()
