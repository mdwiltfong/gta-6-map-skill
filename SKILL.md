---
name: gta6-map
description: Render a labeled GTA 6 (Leonida) map image when someone asks where a place or pin is.
---

# GTA 6 map

When someone asks where something is, render a labeled map instead of only describing it.

Paths below are relative to this skill folder. The scripts read and write `data/` and `tile-cache/` next to themselves.

## Steps

1. If `data/regions.json` or `data/markers.json` is missing, download them:

   `python3 fetch_ign_gta6_map.py`

2. Find the place in `data/regions.json` or `data/markers.json` by title, category, or region. Coordinates are MapGenie lat/lng for this tile set, not Earth GPS.

3. Render with `python3 render_map.py`. Auto-zoom is capped at 15. Repeat `--region`, `--pin`, and `--marker` as needed.

   ```bash
   python3 render_map.py --region "Watson Bay" --out watson-bay.jpg

   python3 render_map.py --pin 0.5434372,-0.754769:"Magma Cliffhanger" --zoom 15 --out pin.jpg

   python3 render_map.py --marker "Magma Cliffhanger" --zoom 15 --out marker.jpg
   ```

   `--label "Ocean Beach"` adds a region name without a highlight. `--label LAT,LNG:text` places a custom label. `--night` uses the night tiles. `--tile-url` optionally overrides the tile template (`{z}`, `{x}`, `{y}`).

4. Open the image. The highlight or pin should be on the right spot, and labels should sit inside the frame.

5. Send the image.

## Spoilers

Do not pin or label places past the player's story progress. Skip later-chapter locations, tools, and the people who give them.

## Data source

Tiles and marker/region data are MapGenie's Leonida map, fetched through IGN's public map. `fetch_ign_gta6_map.py` downloads the marker and region metadata. Day and night tiles use the MapGenie tilesets. Sample images in `docs/examples/` were rendered from those tiles.
