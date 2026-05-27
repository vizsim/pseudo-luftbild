# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Koordinatentransformation zwischen WGS84 (lon/lat) und lokaler UTM-Zone.

Für metrisches Rechnen (Ebenen-Fit, Projektion) wird durchgehend eine
UTM-Projektion verwendet. Die passende Zone wird aus der geografischen
Länge des Gebiets abgeleitet.
"""

from __future__ import annotations

import numpy as np
from pyproj import CRS, Transformer


def utm_epsg_for_lonlat(lon: float, lat: float) -> int:
    """EPSG-Code der UTM-Zone bestimmen, in der ein Punkt liegt."""
    zone = int((lon + 180.0) / 6.0) + 1
    # Nordhalbkugel: 326xx, Südhalbkugel: 327xx
    return (32600 if lat >= 0 else 32700) + zone


class LocalProjection:
    """Bidirektionale Transformation WGS84 <-> UTM für ein festes Gebiet."""

    def __init__(self, epsg: int) -> None:
        self.epsg = epsg
        wgs84 = CRS.from_epsg(4326)
        utm = CRS.from_epsg(epsg)
        self._fwd = Transformer.from_crs(wgs84, utm, always_xy=True)
        self._inv = Transformer.from_crs(utm, wgs84, always_xy=True)

    @classmethod
    def for_point(cls, lon: float, lat: float) -> LocalProjection:
        """Projektion passend zur UTM-Zone eines Referenzpunktes erzeugen."""
        return cls(utm_epsg_for_lonlat(lon, lat))

    def to_utm(self, lon: float, lat: float) -> tuple[float, float]:
        """Einen WGS84-Punkt nach UTM (Meter) transformieren."""
        x, y = self._fwd.transform(lon, lat)
        return float(x), float(y)

    def to_lonlat(self, x: float, y: float) -> tuple[float, float]:
        """Einen UTM-Punkt zurück nach WGS84 transformieren."""
        lon, lat = self._inv.transform(x, y)
        return float(lon), float(lat)

    def array_to_utm(self, lonlat: np.ndarray) -> np.ndarray:
        """Array (N, 2) von lon/lat-Paaren nach UTM transformieren."""
        x, y = self._fwd.transform(lonlat[:, 0], lonlat[:, 1])
        return np.column_stack([x, y])
