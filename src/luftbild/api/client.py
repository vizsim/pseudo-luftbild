# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""HTTP-Client für die Mapillary Graph-API (v4).

Deckt die für die Pipeline benötigten Endpunkte ab:
- Bildsuche per Bounding-Box
- geordnete Bild-IDs einer Sequenz
- Metadaten mehrerer Bilder per ID-Batch
- Download von Binärdaten (sfm_cluster, Thumbnails)

Hinweis zu den Endpunkten (Stand der API-Doku, Mai 2026):
- bbox-Suche erfordert eine Fläche < 0.01 Grad²
- /images?ids=... erlaubt das Batchen von Entity-Abfragen
- /image_ids?sequence_id=... liefert nur IDs, sortiert nach captured_at
"""

from __future__ import annotations

from typing import Any

import httpx

from luftbild.api.models import ImageMeta

GRAPH_ROOT = "https://graph.mapillary.com"

# Bildfelder, die für die volle Pipeline gebraucht werden.
FULL_IMAGE_FIELDS = (
    "id",
    "sequence",
    "captured_at",
    "camera_type",
    "is_pano",
    "quality_score",
    "geometry",
    "computed_geometry",
    "computed_rotation",
    "computed_altitude",
    "camera_parameters",
    "atomic_scale",
    "merge_cc",
    "sfm_cluster",
    "width",
    "height",
    "thumb_256_url",
    "thumb_512_url",
    "thumb_1024_url",
    "thumb_2048_url",
    "thumb_original_url",
)

# Schlanke Feldauswahl für die Sequenz-Sondierung (Phase 1).
SCOUT_IMAGE_FIELDS = (
    "id",
    "sequence",
    "captured_at",
    "camera_type",
    "is_pano",
    "quality_score",
)

# Mapillary-Limit: maximale bbox-Fläche für die Bildsuche.
MAX_BBOX_AREA_DEG2 = 0.01


class MapillaryError(RuntimeError):
    """Fehler bei einer Mapillary-API-Anfrage."""


class MapillaryClient:
    """Synchroner Client für die Mapillary Graph-API."""

    def __init__(self, token: str, timeout: float = 30.0) -> None:
        self._token = token
        self._client = httpx.Client(
            timeout=timeout,
            headers={"Authorization": f"OAuth {token}"},
        )

    def __enter__(self) -> MapillaryClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _get(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        """GET-Request mit Fehlerbehandlung; gibt den JSON-Body zurück."""
        try:
            resp = self._client.get(url, params=params)
        except httpx.HTTPError as exc:  # Netzwerkfehler
            raise MapillaryError(f"Netzwerkfehler bei {url}: {exc}") from exc

        if resp.status_code != httpx.codes.OK:
            raise MapillaryError(
                f"API-Fehler {resp.status_code} bei {url}: {resp.text[:300]}"
            )
        body: dict[str, Any] = resp.json()
        return body

    def search_images_bbox(
        self, bbox: str, fields: tuple[str, ...] = SCOUT_IMAGE_FIELDS, limit: int = 2000
    ) -> list[ImageMeta]:
        """Bilder in einer Bounding-Box suchen.

        bbox: "min_lon,min_lat,max_lon,max_lat". Fläche muss < 0.01 Grad² sein.
        """
        data = self._get(
            f"{GRAPH_ROOT}/images",
            params={
                "fields": ",".join(fields),
                "bbox": bbox,
                "limit": str(limit),
            },
        )
        return [ImageMeta.model_validate(item) for item in data.get("data", [])]

    def sequence_image_ids(self, sequence_id: str) -> list[str]:
        """Geordnete Bild-IDs einer Sequenz abrufen (sortiert nach captured_at)."""
        data = self._get(
            f"{GRAPH_ROOT}/image_ids",
            params={"sequence_id": sequence_id},
        )
        return [item["id"] for item in data.get("data", [])]

    def images_by_ids(
        self, image_ids: list[str], fields: tuple[str, ...] = FULL_IMAGE_FIELDS
    ) -> list[ImageMeta]:
        """Metadaten mehrerer Bilder per ID-Batch abrufen.

        Nutzt den /images?ids=...-Endpunkt. Sehr lange ID-Listen sollten vom
        Aufrufer in Batches (z. B. 100er) aufgeteilt werden.
        """
        if not image_ids:
            return []
        # Facebook-Graph-Batch-Style am Root liefert ein Dict {id: {entity}, ...}.
        # /images?ids=... antwortet zwar HTTP 200, aber mit leerem data:[].
        data = self._get(
            f"{GRAPH_ROOT}/",
            params={
                "ids": ",".join(image_ids),
                "fields": ",".join(fields),
            },
        )
        return [ImageMeta.model_validate(item) for item in data.values()]

    def download_bytes(self, url: str) -> bytes:
        """Binärdaten von einer (bereits authentifizierten oder CDN-)URL laden.

        Wird für sfm_cluster-Punktwolken und Thumbnails verwendet.
        """
        try:
            resp = self._client.get(url)
        except httpx.HTTPError as exc:
            raise MapillaryError(f"Download fehlgeschlagen ({url}): {exc}") from exc
        if resp.status_code != httpx.codes.OK:
            raise MapillaryError(
                f"Download-Fehler {resp.status_code} bei {url}"
            )
        return resp.content
