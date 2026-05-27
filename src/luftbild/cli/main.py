# SPDX-FileCopyrightText: 2026 vizsim
# SPDX-License-Identifier: AGPL-3.0-or-later

"""luftbild-Kommandozeile.

Phasen-orientierte Sub-Befehle. Jede Phase liest die Ausgabe der vorigen aus
dem Cache, sodass teure Schritte nicht wiederholt werden müssen:

    luftbild list-sequences     Phase 1: Sequenzen im Gebiet finden und ranken
    luftbild fetch SEQ_ID       Phase 2: Bilder + Punktwolken einer Sequenz laden
    luftbild process SEQ_ID     Phase 3-4: Bodenebene fitten, Pixel projizieren
    luftbild render SEQ_ID      Phase 5: Orthophoto-Mosaik als GeoTIFF schreiben
    luftbild run-all            alle Phasen verketten
"""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from luftbild.api.client import FULL_IMAGE_FIELDS, MapillaryClient, MapillaryError
from luftbild.cache import Cache
from luftbild.config import Config, load_secrets
from luftbild.sequences import scout

app = typer.Typer(
    name="luftbild",
    help="Pseudo-Luftbilder aus Mapillary-Straßenbildern erzeugen.",
    no_args_is_help=True,
)
console = Console()


def _load(config_path: str) -> tuple[Config, Cache]:
    """Konfiguration laden und Cache initialisieren."""
    cfg = Config.load(config_path)
    cache = Cache(cfg.paths.cache_dir)
    return cfg, cache


@app.command("list-sequences")
def list_sequences(
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
) -> None:
    """Phase 1: Bilder im Gebiet abrufen, zu Sequenzen aggregieren, ranken."""
    cfg, cache = _load(config)

    area_deg2 = cfg.area.area_deg2()
    if area_deg2 >= 0.01:
        console.print(
            f"[red]Fehler:[/red] bbox-Fläche {area_deg2:.5f} Grad² überschreitet "
            "das Mapillary-Limit von 0.01 Grad². Bitte bbox in config.toml verkleinern."
        )
        raise typer.Exit(code=1)

    secrets = load_secrets()

    try:
        with (
            MapillaryClient(secrets.mapillary_token) as client,
            console.status(
                f"Suche Bilder in bbox [cyan]{cfg.area.bbox_str()}[/cyan] …",
                spinner="dots",
            ),
        ):
            images = client.search_images_bbox(cfg.area.bbox_str())
    except MapillaryError as exc:
        console.print(f"[red]API-Fehler:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"{len(images)} Bilder gefunden.")
    sequences = scout(images, cfg.sequences)

    if not sequences:
        console.print(
            "[yellow]Keine Sequenz erfüllt die Filterkriterien.[/yellow] "
            "Ggf. Schwellwerte in config.toml ([sequences]) lockern."
        )
        raise typer.Exit(code=0)

    table = Table(title="Sequenzen (beste zuerst)")
    table.add_column("#", justify="right")
    table.add_column("Sequenz-ID")
    table.add_column("Bilder", justify="right")
    table.add_column("Ø Qualität", justify="right")
    table.add_column("Kameratyp")
    for i, s in enumerate(sequences, start=1):
        quality = f"{s.mean_quality_score:.3f}" if s.mean_quality_score is not None else "—"
        table.add_row(
            str(i),
            s.sequence_id,
            str(s.image_count),
            quality,
            ", ".join(sorted(s.camera_types)) or "—",
        )
    console.print(table)

    cache.write_sequences(sequences)
    console.print(
        f"\nGespeichert im Cache. Nächster Schritt:\n"
        f"  [green]luftbild fetch {sequences[0].sequence_id}[/green]"
    )


@app.command("fetch")
def fetch(
    sequence_id: str = typer.Argument(..., help="ID der zu ladenden Sequenz"),
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
    full_sequence: bool = typer.Option(
        False,
        "--full-sequence",
        help="Komplette Sequenz laden, statt nur den bbox-Schnitt aus Phase 1. "
        "Bei langen Sequenzen ergeben sich oft mehrere SfM-Cluster.",
    ),
) -> None:
    """Phase 2: Bild-Metadaten und SfM-Punktwolken einer Sequenz laden."""
    cfg, cache = _load(config)
    secrets = load_secrets()

    # Wenn Phase 1 die Image-IDs im Cache hat *und* --full-sequence nicht gesetzt
    # ist, nur die bbox-Schnitt-Bilder laden. Sonst die ganze Sequenz.
    cached_seq = next(
        (s for s in cache.read_sequences() if s.sequence_id == sequence_id), None
    )

    try:
        with MapillaryClient(secrets.mapillary_token) as client:
            if cached_seq and cached_seq.image_ids and not full_sequence:
                image_ids = cached_seq.image_ids
                console.print(
                    f"Verwende [cyan]{len(image_ids)}[/cyan] Bilder aus Phase 1 "
                    f"(bbox-Schnitt der Sequenz {sequence_id})."
                )
            else:
                with console.status(
                    f"Lade Bild-IDs der Sequenz [cyan]{sequence_id}[/cyan] …",
                    spinner="dots",
                ):
                    image_ids = client.sequence_image_ids(sequence_id)
                console.print(
                    f"{len(image_ids)} Bilder in der "
                    f"{'kompletten Sequenz' if full_sequence else 'Sequenz'}."
                )

            if not image_ids:
                console.print("[yellow]Sequenz enthält keine Bilder.[/yellow]")
                raise typer.Exit(code=0)

            # Metadaten in 100er-Batches abrufen (Entity-API).
            all_images = []
            for start in range(0, len(image_ids), 100):
                batch = image_ids[start : start + 100]
                all_images.extend(
                    client.images_by_ids(batch, fields=FULL_IMAGE_FIELDS)
                )
            console.print(f"Metadaten für {len(all_images)} Bilder geladen.")
            cache.write_images(sequence_id, all_images)

            # SfM-Cluster nach Cluster-ID dedupliziert herunterladen. Alle Bilder
            # einer Sequenz verweisen typischerweise auf denselben sfm_cluster,
            # daher wird jeder Cluster nur einmal geholt. Phase 3 braucht außer
            # den Punkten auch reference_lla, shots und cameras — wir speichern
            # also das vollständige OpenSfM-JSON.
            from luftbild.api.pointcloud import decompress_cluster

            # Cluster ohne URL (manche API-Antworten kommen nur mit id) werden
            # übersprungen — Bilder bleiben im Cache, aber Phase 3 verwirft sie.
            cluster_ids: dict[str, str] = {
                img.sfm_cluster.id: img.sfm_cluster.url
                for img in all_images
                if img.sfm_cluster is not None and img.sfm_cluster.url is not None
            }
            skipped_no_url = sum(
                1
                for img in all_images
                if img.sfm_cluster is not None and img.sfm_cluster.url is None
            )
            if skipped_no_url:
                console.print(
                    f"[yellow]Hinweis:[/yellow] {skipped_no_url} Bilder haben "
                    "einen sfm_cluster ohne URL (von Mapillary nicht bereitgestellt) "
                    "und werden in Phase 3 verworfen."
                )
            for cluster_id, url in cluster_ids.items():
                if cache.read_cluster(sequence_id, cluster_id) is not None:
                    continue
                try:
                    raw = client.download_bytes(url)
                    cluster = decompress_cluster(raw)
                    cache.write_cluster(sequence_id, cluster_id, cluster)
                except (MapillaryError, ValueError) as exc:
                    console.print(
                        f"[yellow]Warnung:[/yellow] Cluster {cluster_id} "
                        f"übersprungen ({exc})"
                    )
            cloud_count = len(cluster_ids)

            # Thumbnails für Phase 3 (Pixel-Farben) herunterladen.
            thumb_count = 0
            with console.status("Lade Thumbnails …", spinner="dots") as status:
                for i, img in enumerate(all_images, start=1):
                    status.update(f"Lade Thumbnails … {i}/{len(all_images)}")
                    thumb_path = cache.thumb_path(sequence_id, img.id)
                    if thumb_path.exists():
                        thumb_count += 1
                        continue
                    thumb_url = img.thumb_url(cfg.fetch.thumb_size)
                    if thumb_url is None:
                        continue
                    try:
                        thumb_path.write_bytes(client.download_bytes(thumb_url))
                        thumb_count += 1
                    except MapillaryError as exc:
                        console.print(
                            f"[yellow]Warnung:[/yellow] Thumbnail {img.id} "
                            f"übersprungen ({exc})"
                        )
    except MapillaryError as exc:
        console.print(f"[red]API-Fehler:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"Fertig: {cloud_count} SfM-Cluster, {thumb_count} Thumbnails im Cache.\n"
        f"Nächster Schritt:\n  [green]luftbild process {sequence_id}[/green]"
    )


@app.command("process")
def process(
    sequence_id: str = typer.Argument(..., help="ID der zu verarbeitenden Sequenz"),
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
    pixel_step: float = typer.Option(
        1.0,
        help=(
            "Sampling-Schritt im Bild (x-Achse). >1 sub-sampled (schneller, "
            "gröber); =1 jeder Pixel (Default, guter Speed/Quality-Kompromiss); "
            "<1 super-sampled."
        ),
    ),
    pixel_step_y: float | None = typer.Option(
        None,
        help=(
            "Optionaler separater Schritt in y-Richtung. Default = pixel_step. "
            "Für Pano bringt z.B. 0.1 die radialen Boden-Ringe weg."
        ),
    ),
) -> None:
    """Phase 3-4: Bodenebene fitten und Bildpixel auf die Ebene projizieren."""
    import os
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor
    from typing import Any

    import numpy as np
    from PIL import Image

    from luftbild.api.models import ImageMeta
    from luftbild.api.pointcloud import extract_points
    from luftbild.geometry.ground_plane import fit_ground_plane
    from luftbild.geometry.projection import LocalProjection
    from luftbild.processing import (
        camera_from_shot,
        match_shots_to_images,
        project_image,
    )

    cfg, cache = _load(config)
    images = cache.read_images(sequence_id)
    if not images:
        console.print("[yellow]Keine Bilder im Cache.[/yellow]")
        raise typer.Exit(code=0)

    # Bilder nach sfm_cluster.id gruppieren — eine Sequenz kann auf mehrere
    # SfM-Cluster aufgeteilt sein, jeder mit eigenem reference_lla und
    # eigener Bodenebene.
    images_by_cluster: dict[str, list[ImageMeta]] = defaultdict(list)
    for img in images:
        if img.sfm_cluster is not None:
            images_by_cluster[img.sfm_cluster.id].append(img)
    if not images_by_cluster:
        console.print("[red]Fehler:[/red] Keine Bilder mit sfm_cluster im Cache.")
        raise typer.Exit(code=1)

    max_workers = min(len(images), (os.cpu_count() or 4))
    max_ground = cfg.ortho.max_ground_distance_m
    projected_count = 0
    point_count = 0
    used_cluster_count = 0

    console.print(
        f"[cyan]{len(images)}[/cyan] Bilder in [cyan]{len(images_by_cluster)}[/cyan] "
        f"SfM-Cluster:"
    )

    # Pro Cluster: laden, Bodenebene fitten, Bilder dieses Clusters projizieren.
    for cluster_id, cluster_imgs in images_by_cluster.items():
        cluster_raw = cache.read_cluster(sequence_id, cluster_id)
        if cluster_raw is None:
            console.print(
                f"  [yellow]Warnung:[/yellow] Cluster {cluster_id} nicht im "
                "Cache — übersprungen."
            )
            continue
        cluster = cluster_raw[0] if isinstance(cluster_raw, list) else cluster_raw
        reference_lla = cluster["reference_lla"]
        shots = cluster["shots"]
        cameras = cluster["cameras"]

        proj = LocalProjection.for_point(
            reference_lla["longitude"], reference_lla["latitude"]
        )
        ref_utm_x, ref_utm_y = proj.to_utm(
            reference_lla["longitude"], reference_lla["latitude"]
        )
        ref_utm = np.array([ref_utm_x, ref_utm_y])

        points_enu = extract_points(cluster_raw)
        plane = fit_ground_plane(
            points_enu,
            ground_percentile=cfg.ground_plane.ground_percentile,
            ransac_threshold_m=cfg.ground_plane.ransac_threshold_m,
        )

        # Sanity-Check der gefitteten Ebene:
        # (1) `|c|` zu groß → Ebene viele Meter über/unter dem echten Boden
        #     (RANSAC fittet vermutlich Häuserwand oder Outlier-Wolke).
        # (2) Neigung √(a²+b²) zu groß → die "Bodenebene" steht schief, oft
        #     weil RANSAC eine Hauswand statt den Boden als Ebene gewählt
        #     hat (typisches Symptom: Pano projiziert eine Wand statt eine
        #     Vogelperspektive im Mosaik).
        plane_sane_offset_m = 50.0
        plane_max_tilt = 0.20  # √(a²+b²); 0.20 ≈ 11.3° Neigung
        tilt = float((plane.a**2 + plane.b**2) ** 0.5)
        tilt_deg = float(np.degrees(np.arctan(tilt)))
        if abs(plane.c) > plane_sane_offset_m:
            console.print(
                f"  [yellow]Cluster {cluster_id} verworfen:[/yellow] "
                f"Ebene-Offset c={plane.c:.1f} m unrealistisch "
                f"({len(cluster_imgs)} Bilder, RANSAC vermutlich fehl-fit)."
            )
            continue
        if tilt > plane_max_tilt:
            console.print(
                f"  [yellow]Cluster {cluster_id} verworfen:[/yellow] "
                f"Ebene zu schief (Neigung {tilt_deg:.1f}°, "
                f"a={plane.a:.3f}, b={plane.b:.3f}) — vermutlich auf "
                f"einer Hauswand gefittet."
            )
            continue

        img_to_shot = match_shots_to_images(
            cluster_imgs, shots, reference_lla, proj
        )

        console.print(
            f"  Cluster {cluster_id}: {len(cluster_imgs)} Bilder, "
            f"{len(img_to_shot)} matchen einen Shot. "
            f"Ebene c={plane.c:.2f} m, Neigung {tilt_deg:.1f}°."
        )

        def _project_one(
            img: ImageMeta,
            *,
            _shots: dict[str, Any] = shots,
            _cameras: dict[str, Any] = cameras,
            _plane: object = plane,
            _ref_utm: np.ndarray = ref_utm,
            _img_to_shot: dict[str, str] = img_to_shot,
        ) -> int:
            shot_id = _img_to_shot.get(img.id)
            if shot_id is None:
                return 0
            shot = _shots[shot_id]
            cluster_cam = _cameras[shot["camera"]]

            thumb_path = cache.thumb_path(sequence_id, img.id)
            if not thumb_path.exists():
                console.print(
                    f"[yellow]Warnung:[/yellow] Thumbnail {img.id} fehlt, "
                    "übersprungen."
                )
                return 0
            with Image.open(thumb_path) as im:
                thumb = np.asarray(im.convert("RGB"))

            camera = camera_from_shot(
                shot=shot,
                cluster_camera=cluster_cam,
                image_width=thumb.shape[1],
                image_height=thumb.shape[0],
            )
            result = project_image(
                camera=camera,
                thumbnail_rgb=thumb,
                plane=_plane,  # type: ignore[arg-type]
                max_ground_distance_m=max_ground,
                pixel_step=pixel_step,
                pixel_step_y=pixel_step_y,
            )
            utm_xy = result.enu_xy + _ref_utm
            cache.write_projected(
                sequence_id, img.id, utm_xy, result.rgb, result.distance
            )
            return len(utm_xy)

        with (
            console.status(
                f"  Projiziere {len(cluster_imgs)} Bilder ({max_workers} parallel) …",
                spinner="dots",
            ),
            ThreadPoolExecutor(max_workers=max_workers) as executor,
        ):
            for n in executor.map(_project_one, cluster_imgs):
                if n > 0:
                    projected_count += 1
                    point_count += n
        used_cluster_count += 1

    # Process-Parameter mitspeichern, damit render sie in den Dateinamen
    # aufnehmen kann (Nachvollziehbarkeit verschiedener Läufe).
    cache.write_process_meta(
        sequence_id,
        {
            "pixel_step": float(pixel_step),
            "pixel_step_y": float(pixel_step_y if pixel_step_y is not None else pixel_step),
        },
    )

    console.print(
        f"Fertig: {projected_count} Bilder aus {used_cluster_count} Cluster "
        f"projiziert ({point_count:,} Bodenpunkte gesamt).\n"
        f"Nächster Schritt:\n  [green]luftbild render {sequence_id}[/green]"
    )


@app.command("render")
def render(
    sequence_ids: list[str] = typer.Argument(  # noqa: B008
        ..., help="Eine oder mehrere Sequenz-IDs; werden gemeinsam gemosaikt"
    ),
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
    output_name: str | None = typer.Option(
        None,
        "--name",
        help="Optionaler Datei-Stem; sonst aus IDs + Parametern abgeleitet.",
    ),
) -> None:
    """Phase 5: Orthophoto-Mosaik als GeoTIFF schreiben.

    Mehrere Sequenz-IDs werden gemeinsam in ein Raster gemosaikt — jede
    Sequenz hat ihr eigenes SfM-Cluster und reference_lla, aber die
    projizierten Bodenpunkte sind alle in absolutem UTM und damit direkt
    kombinierbar.
    """
    from pathlib import Path

    import numpy as np
    import rasterio
    from rasterio.transform import Affine

    from luftbild.geometry.projection import LocalProjection
    from luftbild.geometry.raster import RasterGrid, accumulate_pixels

    cfg, cache = _load(config)

    coords_list: list[np.ndarray] = []
    colors_list: list[np.ndarray] = []
    weights_list: list[np.ndarray] = []
    image_counts: dict[str, int] = {}
    metas: list[dict[str, float]] = []
    epsg: int | None = None
    for sid in sequence_ids:
        images = cache.read_images(sid)
        if not images:
            console.print(f"[yellow]Keine Bilder in Sequenz {sid}.[/yellow]")
            continue

        # EPSG aus reference_lla des ersten *verfügbaren* Clusters ableiten.
        # Bei langen Sequenzen kann es viele Cluster ohne URL geben (nicht
        # gecached) — wir suchen den ersten gecachten.
        cluster_ids = {
            img.sfm_cluster.id for img in images if img.sfm_cluster is not None
        }
        cluster_raw = None
        for cid in cluster_ids:
            cluster_raw = cache.read_cluster(sid, cid)
            if cluster_raw is not None:
                break
        if cluster_raw is None:
            console.print(
                f"[yellow]Sequenz {sid}: kein gecachter Cluster gefunden — "
                "übersprungen.[/yellow]"
            )
            continue
        cluster = cluster_raw[0] if isinstance(cluster_raw, list) else cluster_raw
        ref = cluster["reference_lla"]
        proj = LocalProjection.for_point(ref["longitude"], ref["latitude"])
        if epsg is None:
            epsg = proj.epsg
        elif epsg != proj.epsg:
            console.print(
                f"[yellow]Warnung:[/yellow] Sequenz {sid} liegt in EPSG "
                f"{proj.epsg}, bisherige in {epsg} — wird trotzdem zusammengeführt."
            )

        meta = cache.read_process_meta(sid) or {}
        metas.append(meta)

        seq_count = 0
        for img in images:
            data = cache.read_projected(sid, img.id)
            if data is None:
                continue
            coords_list.append(data["utm_xy"])
            colors_list.append(data["rgb"])
            weights_list.append(data["distance"])
            seq_count += 1
        image_counts[sid] = seq_count

    if not coords_list or epsg is None:
        console.print(
            "[red]Fehler:[/red] Keine projizierten Daten gefunden. "
            "Zuerst [green]luftbild process <seq_id>[/green] für jede Sequenz."
        )
        raise typer.Exit(code=1)

    coords = np.vstack(coords_list)
    colors = np.vstack(colors_list)
    weights = np.concatenate(weights_list)

    grid = RasterGrid.from_bounds(
        min_x=float(coords[:, 0].min()),
        min_y=float(coords[:, 1].min()),
        max_x=float(coords[:, 0].max()),
        max_y=float(coords[:, 1].max()),
        resolution_m=cfg.ortho.resolution_m,
    )
    parts_summary = ", ".join(
        f"{sid[:8]}={n}" for sid, n in image_counts.items()
    )
    console.print(
        f"Mosaik: [cyan]{len(coords):,}[/cyan] Bodenpunkte aus "
        f"{len(image_counts)} Sequenzen ({parts_summary}) in Raster "
        f"{grid.width}x{grid.height} @ {grid.resolution_m} m/Pixel "
        f"(EPSG {epsg})."
    )

    # ---- Tile-basierter Render ----
    # Statt das ganze Mosaik auf einmal zu akkumulieren (Memory!), berechnen
    # wir die Pixel-Indizes *einmal* für alle Punkte, sortieren die Punkte
    # nach Tile-ID, und akkumulieren tile-weise.  Pro Tile bleibt der bincount-
    # Buffer klein (≈ tile_size² Zellen), das GeoTIFF wird nativ tiled.
    tile_size = cfg.ortho.tile_size

    out_dir = Path(cfg.paths.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if output_name:
        stem = output_name
    elif len(sequence_ids) == 1:
        stem = sequence_ids[0]
    else:
        joined = "_".join(s[:6] for s in sequence_ids[:4])
        stem = f"multi{len(sequence_ids)}_{joined}"

    name_parts = [stem]
    unique_steps = {(m.get("pixel_step"), m.get("pixel_step_y")) for m in metas}
    if len(unique_steps) == 1 and metas and "pixel_step" in metas[0]:
        m = metas[0]
        name_parts.append(f"step{m['pixel_step']:g}")
        if m.get("pixel_step_y") != m.get("pixel_step"):
            name_parts.append(f"y{m['pixel_step_y']:g}")
    name_parts.append(cfg.ortho.blend_mode)
    name_parts.append(f"res{cfg.ortho.resolution_m:g}")
    out_path = out_dir / ("_".join(name_parts) + ".tif")

    # Pixel-Indizes einmal global berechnen + Out-of-bounds filtern.
    col_all, row_all = grid.world_to_pixel(coords[:, 0], coords[:, 1])
    in_bounds = (
        (col_all >= 0) & (col_all < grid.width)
        & (row_all >= 0) & (row_all < grid.height)
    )
    col_all = col_all[in_bounds]
    row_all = row_all[in_bounds]
    colors_in = colors[in_bounds]
    weights_in = weights[in_bounds]

    n_tiles_x = (grid.width + tile_size - 1) // tile_size
    n_tiles_y = (grid.height + tile_size - 1) // tile_size

    # Tile-ID pro Punkt; nach Tile sortieren ergibt zusammenhängende Slices.
    tile_id = (row_all // tile_size).astype(np.int64) * n_tiles_x + (
        col_all // tile_size
    ).astype(np.int64)
    order = np.argsort(tile_id, kind="stable")
    sorted_tile_id = tile_id[order]
    sorted_col = col_all[order]
    sorted_row = row_all[order]
    sorted_colors = colors_in[order]
    sorted_weights = weights_in[order]

    unique_tiles, tile_starts = np.unique(sorted_tile_id, return_index=True)
    tile_ends = np.append(tile_starts[1:], len(sorted_tile_id))

    transform = Affine(*grid.affine_transform())
    total_covered = 0

    console.print(
        f"Render in Tiles a {tile_size}x{tile_size} - "
        f"Raster {n_tiles_x}x{n_tiles_y} Tiles, {len(unique_tiles)} belegt."
    )

    with (
        rasterio.open(
            out_path, "w",
            driver="GTiff", width=grid.width, height=grid.height,
            count=4, dtype="uint8",
            crs=f"EPSG:{epsg}", transform=transform,
            compress="deflate", predictor=2,
            tiled=True, blockxsize=tile_size, blockysize=tile_size,
            photometric="rgb",
            BIGTIFF="IF_SAFER",
        ) as dst,
        console.status(
            f"Schreibe {len(unique_tiles)} Tiles (mode={cfg.ortho.blend_mode}) …",
            spinner="dots",
        ),
    ):
        dst.colorinterp = [
            rasterio.enums.ColorInterp.red,
            rasterio.enums.ColorInterp.green,
            rasterio.enums.ColorInterp.blue,
            rasterio.enums.ColorInterp.alpha,
        ]

        for tid, ts, te in zip(unique_tiles, tile_starts, tile_ends, strict=True):
            ty = int(tid // n_tiles_x)
            tx = int(tid % n_tiles_x)
            tile_w = min(tile_size, grid.width - tx * tile_size)
            tile_h = min(tile_size, grid.height - ty * tile_size)

            local_col = sorted_col[ts:te] - tx * tile_size
            local_row = sorted_row[ts:te] - ty * tile_size

            tile_mosaic, tile_cov = accumulate_pixels(
                tile_w, tile_h,
                local_col, local_row,
                sorted_colors[ts:te],
                sorted_weights[ts:te],
                blend_mode=cfg.ortho.blend_mode,
            )
            alpha = (tile_cov.astype(np.uint8) * 255)
            window = rasterio.windows.Window(
                tx * tile_size, ty * tile_size, tile_w, tile_h
            )
            for b in range(3):
                dst.write(tile_mosaic[:, :, b], b + 1, window=window)
            dst.write(alpha, 4, window=window)
            total_covered += int(tile_cov.sum())

    total = grid.width * grid.height
    console.print(
        f"Fertig: [green]{out_path}[/green]\n"
        f"  Abdeckung: {total_covered:,}/{total:,} Pixel "
        f"({100 * total_covered / total:.1f} %)"
    )


@app.command("run-all")
def run_all(
    sequence_id: str = typer.Argument(
        None, help="Sequenz-ID; ohne Angabe wird die bestgerankte verwendet"
    ),
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
) -> None:
    """Alle Phasen nacheinander ausführen."""
    list_sequences(config=config)
    _cfg, cache = _load(config)
    if sequence_id is None:
        sequence_id = cache.read_sequences()[0].sequence_id
        console.print(f"Verwende bestgerankte Sequenz: [cyan]{sequence_id}[/cyan]")
    fetch(sequence_id=sequence_id, config=config)
    process(sequence_id=sequence_id, config=config)
    render(sequence_ids=[sequence_id], config=config, output_name=None)


if __name__ == "__main__":
    app()
