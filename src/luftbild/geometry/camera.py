# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Kameramodell nach OpenSfM-Konvention.

Mapillary liefert Kameraposen aus OpenSfM. Wichtige Konventionen:
- Kamera-Koordinatensystem: X rechts, Y nach UNTEN, Z nach vorn.
- `computed_rotation` ist ein Achse-Winkel-Vektor (Rotationsvektor), der die
  Welt -> Kamera-Rotation beschreibt. Betrag = Winkel, Richtung = Achse.
- `camera_parameters` = [focal, k1, k2]. focal ist normalisiert auf die
  längere Bildseite; k1, k2 sind radiale Verzeichnungskoeffizienten.

Zwei Projektions-Typen werden unterstützt:
- **perspective**: ideale Lochkamera mit `focal`. Radiale Verzeichnung (k1/k2)
  wird in der ersten Pipeline-Version bewusst ignoriert.
- **spherical**: 360°-Equirectangular-Pano (z.B. Ricoh Theta). Keine `focal`
  nötig; Pixel (px, py) entsprechen direkt (Azimut, Elevation) auf der
  Einheitskugel.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def rotation_vector_to_matrix(rvec: np.ndarray) -> np.ndarray:
    """Achse-Winkel-Rotationsvektor in eine 3x3-Rotationsmatrix umwandeln.

    Verwendet die Rodrigues-Formel. Gibt die Welt->Kamera-Rotation R zurück,
    wenn rvec die Welt->Kamera-Drehung kodiert (OpenSfM-Konvention).
    """
    rvec = np.asarray(rvec, dtype=float).reshape(3)
    theta = float(np.linalg.norm(rvec))
    if theta < 1e-12:
        return np.eye(3)
    axis = rvec / theta
    kx, ky, kz = axis
    k = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]])
    matrix: np.ndarray = np.eye(3) + np.sin(theta) * k + (1.0 - np.cos(theta)) * (k @ k)
    return matrix


@dataclass
class Camera:
    """Eine posierte Kamera in lokalen UTM-Koordinaten.

    Attribute:
        position: Kamerazentrum (x, y, z) in Metern (UTM + Höhe).
        rotation: 3x3-Rotationsmatrix Welt -> Kamera.
        focal: normalisierte Brennweite (bezogen auf die längere Bildseite).
            Bei `projection_type="spherical"` ignoriert.
        width, height: Bildgröße in Pixeln.
        projection_type: "perspective" (Lochkamera) oder "spherical"
            (360°-Equirectangular).
    """

    position: np.ndarray
    rotation: np.ndarray
    focal: float
    width: int
    height: int
    projection_type: str = "perspective"

    @classmethod
    def from_mapillary(
        cls,
        position: np.ndarray,
        computed_rotation: tuple[float, float, float],
        camera_parameters: list[float],
        width: int,
        height: int,
    ) -> Camera:
        """Camera aus Mapillary-Feldern aufbauen (perspective only)."""
        rot = rotation_vector_to_matrix(np.asarray(computed_rotation))
        focal = float(camera_parameters[0])
        return cls(
            position=np.asarray(position, dtype=float).reshape(3),
            rotation=rot,
            focal=focal,
            width=width,
            height=height,
        )

    def pixel_to_ray(self, px: np.ndarray, py: np.ndarray) -> np.ndarray:
        """Pixelkoordinaten in normierte Richtungsvektoren in Weltkoordinaten.

        Verzweigt nach `projection_type` zum passenden Kameramodell.

        Args:
            px, py: 1D-Arrays gleicher Länge mit Pixelkoordinaten
                    (Ursprung oben links).

        Returns:
            Array (N, 3) mit Richtungsvektoren (Einheitslänge) im Weltsystem.
        """
        if self.projection_type == "spherical":
            dirs_cam = self._pixel_to_ray_spherical(px, py)
        else:
            dirs_cam = self._pixel_to_ray_perspective(px, py)
        # Kamera -> Welt: R ist Welt->Kamera, also Transponierte anwenden.
        dirs_world: np.ndarray = dirs_cam @ self.rotation
        return dirs_world

    def _pixel_to_ray_perspective(self, px: np.ndarray, py: np.ndarray) -> np.ndarray:
        """Lochkamera: Pixel -> Kamerasystem-Strahl. OpenSfM-Normierung."""
        px = np.asarray(px, dtype=float)
        py = np.asarray(py, dtype=float)
        norm = float(max(self.width, self.height))

        x = (px - self.width / 2.0) / norm
        y = (py - self.height / 2.0) / norm

        dirs_cam = np.column_stack([x / self.focal, y / self.focal, np.ones_like(x)])
        dirs_cam /= np.linalg.norm(dirs_cam, axis=1, keepdims=True)
        return dirs_cam

    def _pixel_to_ray_spherical(self, px: np.ndarray, py: np.ndarray) -> np.ndarray:
        """Equirectangular: Pixel -> Kamerasystem-Strahl auf der Einheitskugel.

        Normierung wie bei perspective: zentriert, durch die längere Bildseite
        geteilt — bei 2:1-Aspect liegt x_norm in [-0.5, 0.5] (volle 360°),
        y_norm in [-0.25, 0.25] (volle 180°).

        Konvention:
        - Bildmitte (px=W/2, py=H/2) -> Strahl entlang +Z (Kamera-Forward).
        - Oberer Bildrand (py=0) -> nach oben in der Welt (Kamera -Y).
        - Linker Rand (px=0) -> hinter der Kamera (-Z).
        """
        px = np.asarray(px, dtype=float)
        py = np.asarray(py, dtype=float)
        norm = float(max(self.width, self.height))

        x = (px - self.width / 2.0) / norm
        y = (py - self.height / 2.0) / norm

        lon = 2.0 * np.pi * x  # Azimut: [-π, π]
        lat = -2.0 * np.pi * y  # Elevation: [-π/2, π/2] für 2:1-Aspect

        cos_lat = np.cos(lat)
        dirs_cam = np.column_stack(
            [cos_lat * np.sin(lon), -np.sin(lat), cos_lat * np.cos(lon)]
        )
        return dirs_cam
