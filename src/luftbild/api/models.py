# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Datenmodelle für Mapillary-API-Antworten.

Feldnamen folgen der offiziellen API-Doku (graph.mapillary.com, v4).
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class GeoPoint(BaseModel):
    """GeoJSON-Point, wie ihn die Mapillary-API liefert."""

    type: str
    coordinates: tuple[float, float]  # [lon, lat]

    @property
    def lon(self) -> float:
        return self.coordinates[0]

    @property
    def lat(self) -> float:
        return self.coordinates[1]


class SfmCluster(BaseModel):
    """Verweis auf die SfM-Punktwolke eines Bildes.

    Bei manchen Bildern liefert die Mapillary-API nur die Cluster-ID
    ohne URL — solche Cluster lassen sich nicht herunterladen, das Bild
    bleibt aber gültig.
    """

    id: str
    url: str | None = None


class ImageMeta(BaseModel):
    """Metadaten eines Mapillary-Bildes.

    Es werden nur die für die Pipeline relevanten Felder modelliert.
    Alle Felder außer 'id' sind optional, da die API nur die explizit
    angeforderten 'fields' zurückgibt.
    """

    id: str
    sequence: str | None = None
    captured_at: int | None = None
    camera_type: str | None = None
    is_pano: bool | None = None
    quality_score: float | None = None

    # Originale vs. SfM-berechnete Geometrie
    geometry: GeoPoint | None = None
    computed_geometry: GeoPoint | None = None

    # SfM-Ergebnisse
    computed_rotation: tuple[float, float, float] | None = None
    computed_altitude: float | None = None
    camera_parameters: list[float] | None = None  # [focal, k1, k2]
    atomic_scale: float | None = None
    merge_cc: int | None = None
    sfm_cluster: SfmCluster | None = None

    # Bilddaten
    width: int | None = None
    height: int | None = None
    thumb_256_url: str | None = None
    thumb_512_url: str | None = None
    thumb_1024_url: str | None = None
    thumb_2048_url: str | None = None
    thumb_original_url: str | None = None

    def thumb_url(self, size: str) -> str | None:
        """Thumbnail-URL für eine gewünschte Größe ('256'..'2048' | 'original')."""
        attr = f"thumb_{size}_url" if size != "original" else "thumb_original_url"
        return getattr(self, attr, None)

    def best_geometry(self) -> GeoPoint | None:
        """Bevorzugt die SfM-korrigierte Position, sonst die rohe GPS-Position."""
        return self.computed_geometry or self.geometry


class SequenceSummary(BaseModel):
    """Aus mehreren Bildern aggregierte Kennzahlen einer Sequenz."""

    sequence_id: str
    image_count: int
    mean_quality_score: float | None = None
    camera_types: set[str] = Field(default_factory=set)
    captured_at_min: int | None = None
    captured_at_max: int | None = None
    # IDs derjenigen Bilder dieser Sequenz, die im Suchgebiet (bbox) liegen.
    # Phase 2 verwendet diese Liste als Filter, statt die komplette Sequenz
    # (oft hunderte Bilder weit außerhalb der bbox) zu laden.
    image_ids: list[str] = Field(default_factory=list)

    @property
    def is_perspective(self) -> bool:
        """True, wenn die Sequenz ausschließlich perspektivische Bilder enthält."""
        return self.camera_types == {"perspective"}
