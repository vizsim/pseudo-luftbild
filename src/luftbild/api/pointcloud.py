# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Dekomprimieren und Parsen der Mapillary sfm_cluster-Punktwolken.

Das sfm_cluster-Feld eines Bildes verweist auf eine zlib-komprimierte
JSON-Datei mit der SfM-Rekonstruktion (Kameras + 3D-Punkte). Die JSON-
Struktur folgt dem OpenSfM-Reconstruction-Format.

Da das exakte Schema erst gegen echte Daten verifiziert werden kann
(API aus dieser Umgebung nicht erreichbar), ist der Parser defensiv:
er versucht mehrere bekannte Strukturvarianten und liefert eine klare
Fehlermeldung, falls keine passt.
"""

from __future__ import annotations

import json
import zlib
from typing import Any

import numpy as np

# JSON-Wurzel einer Mapillary-sfm_cluster-Antwort: meist eine Liste von
# Rekonstruktionen, je nach Variante aber auch ein einzelnes Objekt.
ClusterJson = dict[str, Any] | list[Any]


def decompress_cluster(raw: bytes) -> ClusterJson:
    """zlib-komprimierte sfm_cluster-Bytes zu JSON dekomprimieren."""
    try:
        decompressed = zlib.decompress(raw)
    except zlib.error as exc:
        raise ValueError(f"sfm_cluster konnte nicht dekomprimiert werden: {exc}") from exc
    parsed: ClusterJson = json.loads(decompressed)
    return parsed


def extract_points(cluster: ClusterJson) -> np.ndarray:
    """3D-Punktkoordinaten aus einer OpenSfM-Rekonstruktion extrahieren.

    OpenSfM-Reconstruction-Format: eine Liste mit (meist) einem Objekt, das
    einen "points"-Schlüssel enthält; jeder Punkt hat eine "coordinates"-Liste.

    Returns:
        Array (N, 3) der Punktkoordinaten im SfM-Koordinatensystem.

    Raises:
        ValueError: wenn keine bekannte Struktur erkannt wird.
    """
    # Variante A: Liste von Rekonstruktionen (Standard-OpenSfM).
    recs = cluster if isinstance(cluster, list) else [cluster]

    coords: list[list[float]] = []
    for rec in recs:
        if not isinstance(rec, dict):
            continue
        points = rec.get("points")
        if isinstance(points, dict):
            for point in points.values():
                xyz = point.get("coordinates")
                if xyz and len(xyz) == 3:
                    coords.append([float(v) for v in xyz])

    if not coords:
        raise ValueError(
            "Keine 3D-Punkte in der sfm_cluster-Struktur gefunden. "
            "Struktur ggf. gegen echte API-Daten prüfen."
        )
    return np.asarray(coords, dtype=float)


def extract_point_colors(cluster: ClusterJson) -> np.ndarray | None:
    """RGB-Farben der Punkte extrahieren, falls vorhanden.

    Returns:
        Array (N, 3) uint8 mit Farben, oder None, wenn keine Farben vorliegen.
    """
    recs = cluster if isinstance(cluster, list) else [cluster]
    colors: list[list[int]] = []
    for rec in recs:
        if not isinstance(rec, dict):
            continue
        points = rec.get("points")
        if isinstance(points, dict):
            for point in points.values():
                rgb = point.get("color")
                if rgb and len(rgb) == 3:
                    colors.append([int(v) for v in rgb])
    if not colors:
        return None
    return np.asarray(colors, dtype=np.uint8)
