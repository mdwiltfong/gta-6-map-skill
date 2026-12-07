---
name: GTA 6 map maker
description: Render a labeled GTA 6 (Leonida) map image when the player asks where a place, vehicle, or pin is.
---

# GTA 6 map maker

When the player asks where something is, render a labeled map instead of describing it in words only.

## Steps

1. If `/workspace/ign-gta6-map/regions.json` or `markers.json` is missing, refresh the cache:

   `python3 /workspace/ign-gta6-map/fetch_ign_gta6_map.py`

2. Find the place in `regions.json` or `markers.json` (title, category, region). Coordinates are MapGenie lat/lng, not Earth GPS.

3. Render with `python3 /workspace/gta6-map-skill/render_map.py`. Auto-zoom is capped at 15 (zoom 17 returns 403). Examples:

   ```bash
   python3 /workspace/gta6-map-skill/render_map.py \
     --region "Watson Bay" --out /tmp/watson-bay.jpg

   python3 /workspace/gta6-map-skill/render_map.py \
     --pin 0.5434372,-0.754769:"Magma Cliffhanger" --zoom 15 \
     --out /tmp/magma-pin.jpg

   python3 /workspace/gta6-map-skill/render_map.py \
     --marker "Magma Cliffhanger" --zoom 15 --out /tmp/magma-marker.jpg
   ```

   Repeat `--region`, `--pin`, and `--marker` as needed. `--label "Ocean Beach"` adds a region name without a highlight; `--label LAT,LNG:text` places a custom label. `--night` uses night tiles. `--tile-url` overrides the tile template (`{z}/{y}/{x}`).

4. Open the image and check that the highlight or pin is on the right spot and that labels sit inside the frame.

5. Send the image.

## Spoilers

Do not label or pin places past the player's recorded story progress. Skip later-chapter markers, tools, and the people who give them.

## Data source

Tiles and marker/region data belong to MapGenie/IGN and come from undocumented endpoints. Fine for personal use. A public or shared version should let the user supply their own tile URL template with `--tile-url`.
