"""Rasterung der orthorektifizierten Bildpunkte zu einem Mosaik.

Jeder projizierte Bildpixel hat eine UTM-Bodenkoordinate und eine Farbe.
Diese werden in ein regelmäßiges Raster einsortiert. Überlappungen mehrerer
Bilder werden je nach Modus aufgelöst:
- "mean":    Mittelwert je Zelle (vektorisiert, schnell, smoothed; bei
             vielen Punkten pro Zelle praktisch identisch mit median)
- "median":  echter Median (robuster gegen Outlier, aber Python-Loop
             über die Zellen → bei vielen Zellen langsam)
- "nearest": Beitrag der Kamera mit dem geringsten Abstand gewinnt
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class RasterGrid:
    """Definition eines georeferenzierten Ausgaberasters (UTM)."""

    min_x: float
    min_y: float
    resolution_m: float
    width: int
    height: int

    @classmethod
    def from_bounds(
        cls,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
        resolution_m: float,
    ) -> RasterGrid:
        """Raster aus UTM-Grenzen und gewünschter Auflösung erzeugen."""
        width = max(1, int(np.ceil((max_x - min_x) / resolution_m)))
        height = max(1, int(np.ceil((max_y - min_y) / resolution_m)))
        return cls(min_x, min_y, resolution_m, width, height)

    def world_to_pixel(
        self, x: np.ndarray, y: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """UTM-Koordinaten in Spalten-/Zeilenindizes umrechnen.

        Zeile 0 liegt am oberen Rand (max_y), daher wird y invertiert.
        """
        col = ((np.asarray(x) - self.min_x) / self.resolution_m).astype(int)
        row = (
            self.height - 1 - ((np.asarray(y) - self.min_y) / self.resolution_m)
        ).astype(int)
        return col, row

    def affine_transform(self) -> tuple[float, float, float, float, float, float]:
        """Affine Transform-Koeffizienten (rasterio-Konvention) zurückgeben.

        Reihenfolge: (a, b, c, d, e, f) für
        x = a*col + b*row + c, y = d*col + e*row + f.
        """
        return (
            self.resolution_m,
            0.0,
            self.min_x,
            0.0,
            -self.resolution_m,
            self.min_y + self.height * self.resolution_m,
        )


def accumulate_mosaic(
    grid: RasterGrid,
    coords: np.ndarray,
    colors: np.ndarray,
    weights: np.ndarray | None = None,
    blend_mode: str = "median",
) -> tuple[np.ndarray, np.ndarray]:
    """Projizierte Punkte in ein RGB-Mosaik einrastern.

    Args:
        grid: Zielraster.
        coords: UTM-Koordinaten der Punkte (N, 2).
        colors: zugehörige RGB-Farben (N, 3), uint8 oder float.
        weights: optionale Gewichte (N,) — bei "nearest" gewinnt das
                 kleinste Gewicht (z. B. Kameradistanz). Bei "median" ignoriert.
        blend_mode: "median" oder "nearest".

    Returns:
        (mosaic, coverage):
        - mosaic: RGB-Bild (height, width, 3) als uint8.
        - coverage: bool-Maske (height, width) — True, wo Daten vorliegen.
    """
    coords = np.asarray(coords, dtype=float)
    colors = np.asarray(colors, dtype=float)

    col, row = grid.world_to_pixel(coords[:, 0], coords[:, 1])
    in_bounds = (
        (col >= 0) & (col < grid.width) & (row >= 0) & (row < grid.height)
    )
    col, row, colors = col[in_bounds], row[in_bounds], colors[in_bounds]

    mosaic = np.zeros((grid.height, grid.width, 3), dtype=np.uint8)
    coverage = np.zeros((grid.height, grid.width), dtype=bool)
    if len(col) == 0:
        return mosaic, coverage

    flat_idx = row * grid.width + col

    if blend_mode == "nearest":
        if weights is None:
            raise ValueError("blend_mode='nearest' benötigt weights.")
        w = np.asarray(weights, dtype=float)[in_bounds]
        # Punkte nach Gewicht absteigend sortieren; spätere (kleineres Gewicht)
        # überschreiben frühere -> kleinstes Gewicht gewinnt.
        order = np.argsort(-w)
        acc = np.zeros((grid.height * grid.width, 3), dtype=np.uint8)
        seen = np.zeros(grid.height * grid.width, dtype=bool)
        acc[flat_idx[order]] = colors[order].astype(np.uint8)
        seen[flat_idx[order]] = True
        mosaic = acc.reshape(grid.height, grid.width, 3)
        coverage = seen.reshape(grid.height, grid.width)
        return mosaic, coverage

    if blend_mode == "mean":
        # Vektorisiert via np.bincount: pro Zelle Summe und Anzahl, dann teilen.
        # Bei vielen Punkten pro Zelle ist Mean ≈ Median, aber 100-1000x schneller.
        n_cells = grid.height * grid.width
        count = np.bincount(flat_idx, minlength=n_cells)
        acc_flat = np.zeros((n_cells, 3), dtype=np.uint8)
        for ch in range(3):
            ch_sum = np.bincount(
                flat_idx, weights=colors[:, ch].astype(float), minlength=n_cells
            )
            with np.errstate(invalid="ignore"):
                means = np.where(count > 0, ch_sum / np.maximum(count, 1), 0.0)
            acc_flat[:, ch] = np.clip(means, 0, 255).astype(np.uint8)
        mosaic = acc_flat.reshape(grid.height, grid.width, 3)
        coverage = (count > 0).reshape(grid.height, grid.width)
        return mosaic, coverage

    if blend_mode == "median":
        # Punkte nach Zellindex gruppieren und je Zelle den Median bilden.
        # Achtung: Python-Loop über belegte Zellen — bei großen Rastern langsam.
        # Für reine Performance "mean" wählen.
        order = np.argsort(flat_idx)
        sorted_idx = flat_idx[order]
        sorted_colors = colors[order]
        boundaries = np.searchsorted(
            sorted_idx, np.unique(sorted_idx), side="right"
        )
        starts = np.concatenate([[0], boundaries[:-1]])
        acc = np.zeros((grid.height * grid.width, 3), dtype=np.uint8)
        seen = np.zeros(grid.height * grid.width, dtype=bool)
        for cell, start, end in zip(
            np.unique(sorted_idx), starts, boundaries, strict=True
        ):
            median_color = np.median(sorted_colors[start:end], axis=0)
            acc[cell] = median_color.astype(np.uint8)
            seen[cell] = True
        mosaic = acc.reshape(grid.height, grid.width, 3)
        coverage = seen.reshape(grid.height, grid.width)
        return mosaic, coverage

    raise ValueError(f"Unbekannter blend_mode: {blend_mode!r}")
