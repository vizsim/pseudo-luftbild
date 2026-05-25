"""Dateibasierter Cache für Zwischenergebnisse der Pipeline-Phasen.

Jede CLI-Phase schreibt ihr Ergebnis in den Cache; die nächste Phase liest
es wieder ein. Dadurch müssen teure Schritte (API-Downloads) nicht bei jeder
Iteration wiederholt werden.

Layout unter cache_dir:
    sequences.json              Phase 1: gerankte Sequenz-Zusammenfassungen
    <seq_id>/images.json        Phase 2: Bild-Metadaten der gewählten Sequenz
    <seq_id>/clouds/<img>.npy   Phase 2: dekomprimierte Punktwolken je Bild
    <seq_id>/thumbs/<img>.jpg   Phase 2: heruntergeladene Thumbnails
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from luftbild.api.models import ImageMeta, SequenceSummary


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

    def cloud_path(self, sequence_id: str, image_id: str) -> Path:
        d = self.sequence_dir(sequence_id) / "clouds"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{image_id}.npy"

    def write_cloud(self, sequence_id: str, image_id: str, points: np.ndarray) -> None:
        np.save(self.cloud_path(sequence_id, image_id), points)

    def read_cloud(self, sequence_id: str, image_id: str) -> np.ndarray | None:
        path = self.cloud_path(sequence_id, image_id)
        return np.load(path) if path.exists() else None

    def thumb_path(self, sequence_id: str, image_id: str) -> Path:
        d = self.sequence_dir(sequence_id) / "thumbs"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{image_id}.jpg"
