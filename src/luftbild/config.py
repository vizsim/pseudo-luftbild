# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Konfiguration: Token aus der Umgebung, Parameter aus config.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Secrets(BaseSettings):
    """Geheimnisse aus Umgebungsvariablen bzw. .env-Datei."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    mapillary_token: str = Field(..., description="Mapillary-Client-Token (MLY|...)")


class AreaConfig(BaseModel):
    bbox: tuple[float, float, float, float]

    def bbox_str(self) -> str:
        """bbox als kommagetrennter String für die Mapillary-API."""
        return ",".join(str(v) for v in self.bbox)

    def area_deg2(self) -> float:
        """Fläche der bbox in Grad², zur Prüfung des 0.01-Limits."""
        min_lon, min_lat, max_lon, max_lat = self.bbox
        return abs((max_lon - min_lon) * (max_lat - min_lat))


class SequencesConfig(BaseModel):
    min_quality_score: float = 0.2
    # Welche Kameratypen werden für die Pipeline zugelassen?  Eine Sequenz
    # passiert den Filter, wenn alle ihre Bilder in dieser Liste vertreten
    # sind.  Unterstützt sind aktuell "perspective" und "spherical" (Pano).
    allowed_camera_types: list[str] = Field(default_factory=lambda: ["perspective"])
    min_images: int = 10


class FetchConfig(BaseModel):
    thumb_size: str = "2048"
    concurrency: int = 8


class GroundPlaneConfig(BaseModel):
    ground_percentile: float = 0.15
    ransac_threshold_m: float = 0.20


class OrthoConfig(BaseModel):
    max_ground_distance_m: float = 25.0
    resolution_m: float = 0.05
    blend_mode: str = "median"
    # Tile-Groesse fuer tile-basiertes Rendering (Memory pro Tile etwa
    # tile_size^2 * 32 Byte fuer bincount-Buffer). 1024 ist guter Trade-off
    # zwischen Overhead und Memory.
    tile_size: int = 1024


class PathsConfig(BaseModel):
    cache_dir: Path = Path("data/cache")
    output_dir: Path = Path("data/output")


class Config(BaseModel):
    """Gesamte Pipeline-Konfiguration aus config.toml."""

    area: AreaConfig
    sequences: SequencesConfig = SequencesConfig()
    fetch: FetchConfig = FetchConfig()
    ground_plane: GroundPlaneConfig = GroundPlaneConfig()
    ortho: OrthoConfig = OrthoConfig()
    paths: PathsConfig = PathsConfig()

    @classmethod
    def load(cls, path: Path | str = "config.toml") -> Config:
        """config.toml einlesen und validieren."""
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        return cls.model_validate(raw)


def load_secrets() -> Secrets:
    """Token aus Umgebung/.env laden."""
    return Secrets()  # type: ignore[call-arg]
