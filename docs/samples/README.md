# Beispiel-GeoTIFFs

Georeferenzierte Orthophoto-Ausschnitte aus der Pipeline (EPSG:32633,
RGB + Alpha, 5 cm/Pixel) — zum direkten Ausprobieren in einem GIS.

**Drag&Drop in [QGIS](https://qgis.org):** Datei einfach ins Kartenfenster
ziehen, sie landet automatisch an der richtigen Stelle. Mit einem
OSM-/Luftbild-Layer darunter (z. B. *QuickMapServices* oder der
XYZ-Tiles-Eintrag von OpenStreetMap) sieht man sofort, wie gut die
Georeferenzierung sitzt.

| Datei | Inhalt | zeigt |
| --- | --- | --- |
| `pariser_platz_pano_detail.tif` | Pariser Platz, eine Pano-Sequenz (`--pixel-step-y 0.3`) | beste Pano-Qualität, Personen & Pflaster |
| `pariser_platz_multi_sequence.tif` | Pariser Platz, 4 kombinierte Pano-Sequenzen | GPS-Drift zwischen Sequenzen (5–15 m Versatz) |
| `hermannstrasse_start.tif` | Hermannstraße (Fahrrad-Sequenz, Anfang) | Süd→Nord; oben sauber, unten beginnendes Aliasing |
| `hermannstrasse_kreuzung_ghosting.tif` | T-Kreuzung (Fahrrad-Sequenz) | GPS-Jitter im Stand → Doppelbilder/Ghosting |

Details zu den Phänomenen in der [Haupt-README](../../README.md)
(Abschnitt *Möglichkeiten und Grenzen*).

Die zugrundeliegenden Bilder stammen von Mapillary (© Mapillary
contributors) und stehen unter CC BY-SA 4.0; diese abgeleiteten
Orthophotos erben die Bedingungen (Namensnennung und Share-Alike).
