# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Dateibasierter Cache für Zwischenergebnisse der Pipeline-Phasen.

Jede CLI-Phase schreibt ihr Ergebnis in den Cache; die nächste Phase liest
es wieder ein. Dadurch müssen teure Schritte (API-Downloads) nicht bei jeder
Iteration wiederholt werden.

Layout unter cache_dir:
    sequences.json                       Phase 1: gerankte Sequenz-Zusammenfassungen
    <seq_id>/images.json                 Phase 2: Bild-Metadaten der Sequenz
    <seq_id>/clusters/<cluster>.json.gz  Phase 2: dekomprimierte OpenSfM-Cluster
                                         (eine Datei pro sfm_cluster.id; enthält
                                         reference_lla, shots, cameras, points)
    <seq_id>/thumbs/<img>.jpg            Phase 2: heruntergeladene Thumbnails
    <seq_id>/projected/<img>.npz         Phase 3: projizierte Bodenpunkte je Bild
                                         (utm_xy, rgb, distance)
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np

from luftbild.api.models import ImageMeta, SequenceSummary
from luftbild.api.pointcloud import ClusterJson


class Cache:
    """Kapselt die Pfadlogik und Serialisierung des Pipeline-Caches."""

    def __init__(self, cache_dir: Path) -> None:
        self.root = Path(cache_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    # --- Phase 1: Sequenzen --------------------------------------------------

    @property
    def sequences_path(self) -> Path:
        return self.root / "sequences.json"

    def write_sequences(self, sequences: list[SequenceSummary]) -> None:
        payload = [s.model_dump(mode="json") for s in sequences]
        self.sequences_path.write_text(json.dumps(payload, indent=2))

    def read_sequences(self) -> list[SequenceSummary]:
        if not self.sequences_path.exists():
            raise FileNotFoundError(
                "Keine sequences.json im Cache. Zuerst 'list-sequences' ausführen."
            )
        payload = json.loads(self.sequences_path.read_text())
        return [SequenceSummary.model_validate(item) for item in payload]

    # --- Phase 2: Bilder einer Sequenz --------------------------------------

    def sequence_dir(self, sequence_id: str) -> Path:
        d = self.root / sequence_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def write_images(self, sequence_id: str, images: list[ImageMeta]) -> None:
        path = self.sequence_dir(sequence_id) / "images.json"
        payload = [img.model_dump(mode="json") for img in images]
        path.write_text(json.dumps(payload, indent=2))

    def read_images(self, sequence_id: str) -> list[ImageMeta]:
        path = self.sequence_dir(sequence_id) / "images.json"
        if not path.exists():
            raise FileNotFoundError(
                f"Keine images.json für Sequenz {sequence_id}. Zuerst 'fetch' ausführen."
            )
        payload = json.loads(path.read_text())
        return [ImageMeta.model_validate(item) for item in payload]

    def cluster_path(self, sequence_id: str, cluster_id: str) -> Path:
        d = self.sequence_dir(sequence_id) / "clusters"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{cluster_id}.json.gz"

    def write_cluster(
        self, sequence_id: str, cluster_id: str, cluster: ClusterJson
    ) -> None:
        """Eine dekomprimierte OpenSfM-Rekonstruktion gz-komprimiert ablegen.

        Phase 3 braucht außer den Punkten auch `reference_lla`, `shots` und
        `cameras` — daher wird das vollständige Cluster-JSON gespeichert.
        """
        path = self.cluster_path(sequence_id, cluster_id)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(cluster, f)

    def read_cluster(
        self, sequence_id: str, cluster_id: str
    ) -> ClusterJson | None:
        path = self.cluster_path(sequence_id, cluster_id)
        if not path.exists():
            return None
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data: ClusterJson = json.load(f)
        return data

    def thumb_path(self, sequence_id: str, image_id: str) -> Path:
        d = self.sequence_dir(sequence_id) / "thumbs"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{image_id}.jpg"

    # --- Phase 3: projizierte Bodenpunkte je Bild --------------------------

    def process_meta_path(self, sequence_id: str) -> Path:
        return self.sequence_dir(sequence_id) / "process_meta.json"

    def write_process_meta(
        self, sequence_id: str, meta: dict[str, float]
    ) -> None:
        """Process-Parameter (z.B. pixel_step) für Phase 5 ablegen."""
        self.process_meta_path(sequence_id).write_text(json.dumps(meta, indent=2))

    def read_process_meta(self, sequence_id: str) -> dict[str, float] | None:
        path = self.process_meta_path(sequence_id)
        if not path.exists():
            return None
        data: dict[str, float] = json.loads(path.read_text())
        return data

    def projected_path(self, sequence_id: str, image_id: str) -> Path:
        d = self.sequence_dir(sequence_id) / "projected"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{image_id}.npz"

    def write_projected(
        self,
        sequence_id: str,
        image_id: str,
        utm_xy: np.ndarray,
        rgb: np.ndarray,
        distance: np.ndarray,
    ) -> None:
        # Bewusst unkomprimiert: zlib-Compression hat in Profiling ~80% der
        # Process-Phase gefressen.  Die Daten sind ohnehin nur Zwischenstand
        # bis zum Render und werden lokal gehalten.  ~25 MB pro Bild.
        np.savez(
            self.projected_path(sequence_id, image_id),
            utm_xy=utm_xy,
            rgb=rgb,
            distance=distance,
        )

    def read_projected(
        self, sequence_id: str, image_id: str
    ) -> dict[str, np.ndarray] | None:
        path = self.projected_path(sequence_id, image_id)
        if not path.exists():
            return None
        with np.load(path) as data:
            return {k: data[k] for k in data.files}
