# GTA 6 map skill

Renders a labeled map image of GTA 6's Leonida: a region outline, a marker pin, or a coordinate you pass in.

Map tiles and the marker/region catalog come from **MapGenie**, as published on **IGN's** GTA 6 interactive map. This repository does not ship that location database. `fetch_ign_gta6_map.py` downloads it into `data/`.

## Install

Drop this folder into an agent skills directory (Cursor or Claude), for example `~/.cursor/skills/gta6-map/` or `~/.claude/skills/gta6-map/`.

From the folder:

```bash
python3 -m pip install -r requirements.txt
```

## Map data

`fetch_ign_gta6_map.py` reads IGN's public map API and writes `data/regions.json`, `data/markers.json`, and related files next to the script. Those files are generated on your machine and are not part of this repo.

```bash
python3 fetch_ign_gta6_map.py
```

`render_map.py` reads that `data/` directory by default. Override it with `--data-dir` or `GTA6_MAP_DATA_DIR` (the fetch script honors the same variable and `--out-dir`).

Coordinates are MapGenie lat/lng for the Leonida tile set, not Earth GPS.

## Usage

Run these from the skill folder. Auto-zoom is capped at 15.

```bash
python3 render_map.py --region "Watson Bay" --out watson-bay.jpg

python3 render_map.py --marker "Magma Cliffhanger" --zoom 15 --out marker.jpg

python3 render_map.py --pin 0.5434372,-0.754769:"Magma Cliffhanger" --zoom 15 --out pin.jpg
```

- `--label "Ocean Beach"` draws a region name without highlighting it. `--label LAT,LNG:text` places your own text.
- `--night` switches to the MapGenie night tileset. The default is the day tileset.
- `--tile-url` optionally overrides the tile template. Use `{z}`, `{x}`, and `{y}` (the default MapGenie templates put `{y}` before `{x}`).
- Downloaded tiles are cached in `tile-cache/` next to the script. Override with `--cache-dir` or `GTA6_MAP_CACHE_DIR`.

## Examples

These were rendered with this tool from MapGenie tiles (IGN's Leonida map):

![Watson Bay, with the region highlighted](docs/examples/watson-bay.jpg)

![Western Magma Cliffhanger, with a marker pin](docs/examples/magma-cliffhanger.jpg)

## Test

`make test` renders a small synthetic map against a local tile server. It does not contact MapGenie or IGN.

## License

MIT. See [LICENSE](LICENSE).
