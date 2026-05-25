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
    console.print(f"Suche Bilder in bbox [cyan]{cfg.area.bbox_str()}[/cyan] …")

    try:
        with MapillaryClient(secrets.mapillary_token) as client:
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
) -> None:
    """Phase 2: Bild-Metadaten und SfM-Punktwolken einer Sequenz laden."""
    _cfg, cache = _load(config)
    secrets = load_secrets()

    try:
        with MapillaryClient(secrets.mapillary_token) as client:
            console.print(f"Lade Bild-IDs der Sequenz [cyan]{sequence_id}[/cyan] …")
            image_ids = client.sequence_image_ids(sequence_id)
            console.print(f"{len(image_ids)} Bilder in der Sequenz.")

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

            # Punktwolken herunterladen und dekomprimieren.
            from luftbild.api.pointcloud import decompress_cluster, extract_points

            cloud_count = 0
            for img in all_images:
                if img.sfm_cluster is None:
                    continue
                if cache.read_cloud(sequence_id, img.id) is not None:
                    cloud_count += 1
                    continue  # bereits im Cache
                try:
                    raw = client.download_bytes(img.sfm_cluster.url)
                    cluster = decompress_cluster(raw)
                    points = extract_points(cluster)
                    cache.write_cloud(sequence_id, img.id, points)
                    cloud_count += 1
                except (MapillaryError, ValueError) as exc:
                    console.print(
                        f"[yellow]Warnung:[/yellow] Punktwolke für Bild "
                        f"{img.id} übersprungen ({exc})"
                    )
    except MapillaryError as exc:
        console.print(f"[red]API-Fehler:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"Fertig: {cloud_count} Punktwolken im Cache.\n"
        f"Nächster Schritt:\n  [green]luftbild process {sequence_id}[/green]"
    )


@app.command("process")
def process(
    sequence_id: str = typer.Argument(..., help="ID der zu verarbeitenden Sequenz"),
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
) -> None:
    """Phase 3-4: Bodenebene fitten und Bildpixel auf die Ebene projizieren.

    Hinweis: Diese Phase wird implementiert, sobald die fetch-Phase gegen
    echte Mapillary-Daten verifiziert ist (Punktwolken-Schema bestätigt).
    """
    _cfg, cache = _load(config)
    images = cache.read_images(sequence_id)
    console.print(
        f"[yellow]process[/yellow]: {len(images)} Bilder geladen. "
        "Phase 3-4 wird nach Verifikation der fetch-Phase implementiert."
    )


@app.command("render")
def render(
    sequence_id: str = typer.Argument(..., help="ID der zu rendernden Sequenz"),
    config: str = typer.Option("config.toml", help="Pfad zur config.toml"),
) -> None:
    """Phase 5: Orthophoto-Mosaik als GeoTIFF schreiben.

    Hinweis: Wird nach der process-Phase aktiviert.
    """
    _cfg, _cache = _load(config)
    console.print(
        f"[yellow]render[/yellow]: Sequenz {sequence_id}. "
        "Phase 5 wird nach der process-Phase implementiert."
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
    render(sequence_id=sequence_id, config=config)


if __name__ == "__main__":
    app()
