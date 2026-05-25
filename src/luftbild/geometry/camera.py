"""Kameramodell nach OpenSfM-Konvention.

Mapillary liefert Kameraposen aus OpenSfM. Wichtige Konventionen:
- Kamera-Koordinatensystem: X rechts, Y nach UNTEN, Z nach vorn.
- `computed_rotation` ist ein Achse-Winkel-Vektor (Rotationsvektor), der die
  Welt -> Kamera-Rotation beschreibt. Betrag = Winkel, Richtung = Achse.
- `camera_parameters` = [focal, k1, k2]. focal ist normalisiert auf die
  längere Bildseite; k1, k2 sind radiale Verzeichnungskoeffizienten.

Dieses Modul stellt nur die Geometrie bereit (Pose, Pixel->Strahl).
Die radiale Entzerrung wird hier bewusst weggelassen: für die erste
Pipeline-Version genügt das ideale Lochkameramodell. k1/k2 können in einer
späteren Iteration ergänzt werden.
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
    """Eine kalibrierte, posierte Kamera in lokalen UTM-Koordinaten.

    Attribute:
        position: Kamerazentrum (x, y, z) in Metern (UTM + Höhe).
        rotation: 3x3-Rotationsmatrix Welt -> Kamera.
        focal: normalisierte Brennweite (bezogen auf die längere Bildseite).
        width, height: Bildgröße in Pixeln.
    """

    position: np.ndarray
    rotation: np.ndarray
    focal: float
    width: int
    height: int

    @classmethod
    def from_mapillary(
        cls,
        position: np.ndarray,
        computed_rotation: tuple[float, float, float],
        camera_parameters: list[float],
        width: int,
        height: int,
    ) -> Camera:
        """Camera aus Mapillary-Feldern aufbauen."""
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

        OpenSfM-Normierung: Bildkoordinaten werden auf die längere Seite
        normiert; der Ursprung liegt in der Bildmitte.

        Args:
            px, py: 1D-Arrays gleicher Länge mit Pixelkoordinaten
                    (Ursprung oben links).

        Returns:
            Array (N, 3) mit Richtungsvektoren (Einheitslänge) im Weltsystem.
        """
        px = np.asarray(px, dtype=float)
        py = np.asarray(py, dtype=float)
        norm = float(max(self.width, self.height))

        # Pixel -> normierte Bildkoordinaten, zentriert.
        x = (px - self.width / 2.0) / norm
        y = (py - self.height / 2.0) / norm

        # Richtung im Kamerasystem (Z nach vorn, Y nach unten).
        dirs_cam = np.column_stack([x / self.focal, y / self.focal, np.ones_like(x)])
        dirs_cam /= np.linalg.norm(dirs_cam, axis=1, keepdims=True)

        # Kamera -> Welt: R ist Welt->Kamera, also Transponierte anwenden.
        dirs_world: np.ndarray = dirs_cam @ self.rotation
        return dirs_world
