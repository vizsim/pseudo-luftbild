# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests für Punktwolken-Parsing und Konfiguration."""

from __future__ import annotations

import json
import zlib

import numpy as np
import pytest

from luftbild.api.pointcloud import (
    decompress_cluster,
    extract_point_colors,
    extract_points,
)
from luftbild.config import AreaConfig


def _make_cluster(points_xyz: list[list[float]], colors: list[list[int]] | None = None):
    """Eine OpenSfM-artige Rekonstruktionsstruktur zum Testen erzeugen."""
    points = {}
    for i, xyz in enumerate(points_xyz):
        entry: dict = {"coordinates": xyz}
        if colors is not None:
            entry["color"] = colors[i]
        points[str(i)] = entry
    return [{"points": points}]


def test_decompress_roundtrip() -> None:
    cluster = _make_cluster([[1.0, 2.0, 3.0]])
    raw = zlib.compress(json.dumps(cluster).encode())
    assert decompress_cluster(raw) == cluster


def test_decompress_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="dekomprimiert"):
        decompress_cluster(b"not-zlib-data")


def test_extract_points_shape() -> None:
    cluster = _make_cluster([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
    points = extract_points(cluster)
    assert points.shape == (2, 3)
    assert np.allclose(points[1], [4.0, 5.0, 6.0])


def test_extract_points_raises_when_empty() -> None:
    with pytest.raises(ValueError, match="Keine 3D-Punkte"):
        extract_points([{"points": {}}])


def test_extract_colors_present() -> None:
    cluster = _make_cluster([[0.0, 0.0, 0.0]], colors=[[255, 128, 0]])
    colors = extract_point_colors(cluster)
    assert colors is not None
    assert tuple(colors[0]) == (255, 128, 0)


def test_extract_colors_absent() -> None:
    cluster = _make_cluster([[0.0, 0.0, 0.0]])
    assert extract_point_colors(cluster) is None


def test_area_config_area_and_bbox_string() -> None:
    area = AreaConfig(bbox=(13.375, 52.515, 13.380, 52.520))
    assert area.bbox_str() == "13.375,52.515,13.38,52.52"
    # Fläche: 0.005 * 0.005 = 0.000025 Grad²
    assert abs(area.area_deg2() - 0.000025) < 1e-12


def test_area_config_detects_oversized_bbox() -> None:
    # bbox größer als das 0.01-Grad²-Limit
    area = AreaConfig(bbox=(13.0, 52.0, 13.2, 52.2))
    assert area.area_deg2() >= 0.01
