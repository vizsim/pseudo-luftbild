# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Phase 1: Bilder einer Bounding-Box zu Sequenzen aggregieren und ranken.

Reine Logik ohne I/O — dadurch unabhängig von der API testbar.
"""

from __future__ import annotations

from collections import defaultdict

from luftbild.api.models import ImageMeta, SequenceSummary
from luftbild.config import SequencesConfig


def summarize_sequences(images: list[ImageMeta]) -> list[SequenceSummary]:
    """Bilder nach Sequenz gruppieren und je Sequenz Kennzahlen berechnen."""
    grouped: dict[str, list[ImageMeta]] = defaultdict(list)
    for img in images:
        if img.sequence is not None:
            grouped[img.sequence].append(img)

    summaries: list[SequenceSummary] = []
    for seq_id, seq_images in grouped.items():
        scores = [i.quality_score for i in seq_images if i.quality_score is not None]
        timestamps = [i.captured_at for i in seq_images if i.captured_at is not None]
        camera_types = {i.camera_type for i in seq_images if i.camera_type is not None}

        summaries.append(
            SequenceSummary(
                sequence_id=seq_id,
                image_count=len(seq_images),
                mean_quality_score=(sum(scores) / len(scores)) if scores else None,
                camera_types=camera_types,
                captured_at_min=min(timestamps) if timestamps else None,
                captured_at_max=max(timestamps) if timestamps else None,
                image_ids=[i.id for i in seq_images],
            )
        )
    return summaries


def filter_sequences(
    summaries: list[SequenceSummary], cfg: SequencesConfig
) -> list[SequenceSummary]:
    """Sequenzen nach den Konfig-Kriterien filtern (Qualität, Kameratyp, Größe)."""
    result: list[SequenceSummary] = []
    for s in summaries:
        if s.image_count < cfg.min_images:
            continue
        # Sequenz darf nur erlaubte Kameratypen enthalten.  Leere Liste in
        # der Konfiguration bedeutet: keinen Filter anlegen.
        if cfg.allowed_camera_types:
            allowed = set(cfg.allowed_camera_types)
            if s.camera_types and not s.camera_types.issubset(allowed):
                continue
        if (
            cfg.min_quality_score > 0
            and s.mean_quality_score is not None
            and s.mean_quality_score < cfg.min_quality_score
        ):
            continue
        result.append(s)
    return result


def rank_sequences(summaries: list[SequenceSummary]) -> list[SequenceSummary]:
    """Sequenzen nach Eignung sortieren (beste zuerst).

    Sortierschlüssel: zuerst mittlere Bildqualität, dann Bildanzahl.
    Sequenzen ohne Qualitäts-Score werden ans Ende gestellt.
    """

    def key(s: SequenceSummary) -> tuple[float, int]:
        quality = s.mean_quality_score if s.mean_quality_score is not None else -1.0
        return (quality, s.image_count)

    return sorted(summaries, key=key, reverse=True)


def scout(images: list[ImageMeta], cfg: SequencesConfig) -> list[SequenceSummary]:
    """Kompletter Phase-1-Ablauf: aggregieren, filtern, ranken."""
    return rank_sequences(filter_sequences(summarize_sequences(images), cfg))
