# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Bodenebene aus einer Punktwolke schätzen und Strahlen darauf schneiden.

Die Fahrbahn wird in der ersten Pipeline-Version durch eine einzige Ebene
approximiert (Form: z = a*x + b*y + c). Das genügt für ebene, gerade
Straßenabschnitte. Bei bewegter Topografie muss später ein echtes
Geländemodell treten (siehe Projektplan, Phase 6).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class GroundPlane:
    """Eine Ebene der Form z = a*x + b*y + c im lokalen UTM-System."""

    a: float
    b: float
    c: float

    def height_at(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Ebenenhöhe z an gegebenen (x, y)-Koordinaten."""
        return self.a * np.asarray(x) + self.b * np.asarray(y) + self.c

    @property
    def normal(self) -> np.ndarray:
        """Normalenvektor der Ebene (nicht normiert)."""
        # Ebene: a*x + b*y - z + c = 0  ->  Normale (a, b, -1)
        n = np.array([self.a, self.b, -1.0])
        unit: np.ndarray = n / np.linalg.norm(n)
        return unit


def _fit_plane_lstsq(points: np.ndarray) -> GroundPlane:
    """Ebene z = a*x + b*y + c per kleinster Quadrate an Punkte (N,3) fitten."""
    a_mat = np.column_stack([points[:, 0], points[:, 1], np.ones(len(points))])
    coeffs, *_ = np.linalg.lstsq(a_mat, points[:, 2], rcond=None)
    return GroundPlane(a=float(coeffs[0]), b=float(coeffs[1]), c=float(coeffs[2]))


def fit_ground_plane(
    points: np.ndarray,
    ground_percentile: float = 0.15,
    ransac_threshold_m: float = 0.20,
    ransac_iters: int = 200,
    rng: np.random.Generator | None = None,
) -> GroundPlane:
    """Fahrbahnebene aus einer Punktwolke robust schätzen.

    Vorgehen:
    1. Vorauswahl bodennaher Punkte über ein Höhenperzentil (verwirft Fassaden,
       Vegetation, Fahrzeugdächer).
    2. RANSAC: wiederholt 3 Punkte ziehen, Ebene aufstellen, Inlier zählen.
    3. Finalen Least-Squares-Fit auf der größten Inlier-Menge.

    Args:
        points: Punktwolke (N, 3) in lokalen UTM-Koordinaten + Höhe.
        ground_percentile: Anteil der niedrigsten Punkte für die Vorauswahl.
        ransac_threshold_m: max. Abstand zur Ebene, ab dem ein Punkt Inlier ist.
        ransac_iters: Anzahl der RANSAC-Iterationen.
        rng: optionaler Zufallsgenerator (für reproduzierbare Tests).

    Returns:
        Die geschätzte GroundPlane.
    """
    if rng is None:
        rng = np.random.default_rng()
    points = np.asarray(points, dtype=float)
    if len(points) < 3:
        raise ValueError("Mindestens 3 Punkte für einen Ebenen-Fit nötig.")

    # 1. Bodennahe Vorauswahl per Höhenperzentil.
    z_cutoff = np.quantile(points[:, 2], ground_percentile)
    ground = points[points[:, 2] <= z_cutoff]
    if len(ground) < 3:
        ground = points  # Fallback: zu wenige Punkte, alle verwenden.

    # 2. RANSAC auf der Vorauswahl.
    best_inliers: np.ndarray | None = None
    best_count = 0
    n = len(ground)
    for _ in range(ransac_iters):
        idx = rng.choice(n, size=3, replace=False)
        try:
            candidate = _fit_plane_lstsq(ground[idx])
        except np.linalg.LinAlgError:
            continue
        residual = np.abs(ground[:, 2] - candidate.height_at(ground[:, 0], ground[:, 1]))
        inliers = residual <= ransac_threshold_m
        count = int(inliers.sum())
        if count > best_count:
            best_count = count
            best_inliers = inliers

    # 3. Finaler Fit auf den Inliern.
    if best_inliers is None or best_count < 3:
        return _fit_plane_lstsq(ground)
    return _fit_plane_lstsq(ground[best_inliers])


def intersect_rays_with_plane(
    origin: np.ndarray, directions: np.ndarray, plane: GroundPlane
) -> tuple[np.ndarray, np.ndarray]:
    """Strahlen mit einer Bodenebene schneiden.

    Args:
        origin: gemeinsamer Strahlursprung (3,) — das Kamerazentrum.
        directions: Richtungsvektoren (N, 3).
        plane: die Schnittebene.

    Returns:
        (points, valid):
        - points: Schnittpunkte (N, 3); ungültige Zeilen sind NaN.
        - valid: bool-Array (N,) — True, wenn der Strahl die Ebene vor der
          Kamera (t > 0) schneidet.
    """
    origin = np.asarray(origin, dtype=float).reshape(3)
    directions = np.asarray(directions, dtype=float)

    # Ebene a*x + b*y - z + c = 0. Strahl: P = origin + t * dir.
    coeff = np.array([plane.a, plane.b, -1.0])
    denom = directions @ coeff
    numer = -(coeff @ origin + plane.c)

    valid = np.abs(denom) > 1e-9
    t = np.full(len(directions), np.nan)
    t[valid] = numer / denom[valid]

    # Nur Schnittpunkte vor der Kamera zulassen.
    valid &= t > 0

    points = origin[None, :] + t[:, None] * directions
    points[~valid] = np.nan
    return points, valid
