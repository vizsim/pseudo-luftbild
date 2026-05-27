# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests für die Sequenz-Aggregation und das Ranking (Phase 1)."""

from __future__ import annotations

from luftbild.api.models import ImageMeta
from luftbild.config import SequencesConfig
from luftbild.sequences import filter_sequences, rank_sequences, summarize_sequences


def _img(seq: str, quality: float, cam: str = "perspective", ts: int = 1000) -> ImageMeta:
    """Kompaktes Test-Bild erzeugen."""
    return ImageMeta(
        id=f"img-{seq}-{ts}",
        sequence=seq,
        camera_type=cam,
        quality_score=quality,
        captured_at=ts,
    )


def test_summarize_groups_by_sequence() -> None:
    images = [
        _img("A", 0.8, ts=1),
        _img("A", 0.6, ts=2),
        _img("B", 0.9, ts=3),
    ]
    summaries = {s.sequence_id: s for s in summarize_sequences(images)}

    assert summaries["A"].image_count == 2
    assert summaries["B"].image_count == 1
    # Mittelwert der Qualität von Sequenz A: (0.8 + 0.6) / 2
    assert abs(summaries["A"].mean_quality_score - 0.7) < 1e-9


def test_summarize_tracks_timestamps_and_cameras() -> None:
    images = [_img("A", 0.5, ts=10), _img("A", 0.5, ts=30)]
    summary = summarize_sequences(images)[0]

    assert summary.captured_at_min == 10
    assert summary.captured_at_max == 30
    assert summary.camera_types == {"perspective"}


def test_summarize_ignores_images_without_sequence() -> None:
    img_without_seq = ImageMeta(id="lonely", sequence=None)
    summaries = summarize_sequences([img_without_seq, _img("A", 0.5)])

    assert len(summaries) == 1
    assert summaries[0].sequence_id == "A"


def test_filter_drops_small_sequences() -> None:
    images = [_img("small", 0.9, ts=i) for i in range(3)]
    cfg = SequencesConfig(min_images=10, min_quality_score=0.0)

    assert filter_sequences(summarize_sequences(images), cfg) == []


def test_filter_drops_low_quality() -> None:
    images = [_img("lowq", 0.1, ts=i) for i in range(20)]
    cfg = SequencesConfig(min_images=5, min_quality_score=0.5)

    assert filter_sequences(summarize_sequences(images), cfg) == []


def test_filter_drops_disallowed_camera_type() -> None:
    images = [_img("pano", 0.9, cam="spherical", ts=i) for i in range(20)]
    cfg = SequencesConfig(
        min_images=5, min_quality_score=0.0, allowed_camera_types=["perspective"]
    )

    assert filter_sequences(summarize_sequences(images), cfg) == []


def test_filter_keeps_valid_sequence() -> None:
    images = [_img("good", 0.8, ts=i) for i in range(20)]
    cfg = SequencesConfig(
        min_images=5, min_quality_score=0.5, allowed_camera_types=["perspective"]
    )

    kept = filter_sequences(summarize_sequences(images), cfg)
    assert len(kept) == 1
    assert kept[0].sequence_id == "good"


def test_filter_allows_multiple_camera_types() -> None:
    persp = [_img("p", 0.8, cam="perspective", ts=i) for i in range(20)]
    pano = [_img("s", 0.8, cam="spherical", ts=i + 100) for i in range(20)]
    cfg = SequencesConfig(
        min_images=5,
        min_quality_score=0.0,
        allowed_camera_types=["perspective", "spherical"],
    )
    kept = {s.sequence_id for s in filter_sequences(summarize_sequences(persp + pano), cfg)}
    assert kept == {"p", "s"}


def test_rank_orders_by_quality_then_count() -> None:
    images = (
        [_img("low", 0.3, ts=i) for i in range(50)]
        + [_img("high", 0.9, ts=i) for i in range(10)]
        + [_img("mid", 0.6, ts=i) for i in range(10)]
    )
    ranked = rank_sequences(summarize_sequences(images))

    assert [s.sequence_id for s in ranked] == ["high", "mid", "low"]
