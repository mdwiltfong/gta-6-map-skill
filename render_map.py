#!/usr/bin/env python3
"""Render a labeled GTA 6 (Leonida) map image from MapGenie tiles and IGN map data.

Marker and region files come from fetch_ign_gta6_map.py, which writes data/
next to this script. --tile-url is an optional override of the MapGenie template.

Examples:
  python3 render_map.py --region "Watson Bay" --out watson-bay.jpg
  python3 render_map.py --pin 0.5434372,-0.754769:"Magma Cliffhanger" --zoom 15 --out pin.jpg
  python3 render_map.py --marker "Magma Cliffhanger" --zoom 15 --out marker.jpg
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = SCRIPT_DIR / "data"
DEFAULT_CACHE_DIR = SCRIPT_DIR / "tile-cache"
FETCH_SCRIPT = SCRIPT_DIR / "fetch_ign_gta6_map.py"

DAY_TILE_URL = "https://tiles.mapgenie.io/games/grand-theft-auto-6/leonida/day-v2/{z}/{y}/{x}.jpg"
NIGHT_TILE_URL = "https://tiles.mapgenie.io/games/grand-theft-auto-6/leonida/night-v3/{z}/{y}/{x}.jpg"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REFERER = "https://www.ign.com/maps/gta-6/leonida"
TILE_SIZE = 256
MIN_ZOOM = 8
SAFE_ZOOM_CAP = 15
ABSOLUTE_MAX_ZOOM = 17
MAX_OUTPUT_PX = 1600
PIN_VIEW_PX = 900
DEFAULT_PADDING = 0.25
FETCH_DELAY_S = 0.15
OCEAN = (46, 145, 176)
FONT_PATH = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

# (stroke/label color, fill RGBA)
REGION_COLORS = [
    ((247, 0, 0), (247, 0, 0, 90)),
    ((0, 90, 255), (0, 90, 255, 100)),
    ((255, 140, 0), (255, 140, 0, 90)),
    ((160, 32, 240), (160, 32, 240, 90)),
    ((0, 150, 70), (0, 150, 70, 90)),
    ((220, 0, 140), (220, 0, 140, 90)),
]
PIN_RED = (247, 0, 0)
MARGIN = 12


@dataclass
class Region:
    title: str
    lat: float
    lng: float
    rings: list[list[tuple[float, float]]]  # each ring is [(lng, lat), ...]
    region_path: str = ""


@dataclass
class Pin:
    lat: float
    lng: float
    label: str | None = None
    color: tuple[int, int, int] = PIN_RED


@dataclass
class FreeLabel:
    lat: float
    lng: float
    text: str
    color: tuple[int, int, int] = (255, 255, 255)


@dataclass
class RenderRequest:
    regions: list[Region] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    labels: list[FreeLabel] = field(default_factory=list)


def die(msg: str, code: int = 1) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def load_json(path: Path):
    if not path.is_file():
        die(
            f"missing {path}. From the skill folder run: python3 fetch_ign_gta6_map.py"
        )
    return json.loads(path.read_text())


def normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def fuzzy_score(query: str, title: str) -> int:
    """Higher is better. 0 means no match."""
    q, t = normalize(query), normalize(title)
    if not q or not t:
        return 0
    if q == t:
        return 100
    if t.startswith(q):
        return 80
    if q.startswith(t) and len(t) >= 3:
        return 70
    q_words, t_words = q.split(), t.split()
    if q_words and all(any(w.startswith(qw) or qw in w for w in t_words) for qw in q_words):
        return 60
    if q in t:
        return 40
    if t in q and len(t) >= 4:
        return 30
    return 0


def pick_matches(query: str, items: list, title_attr: str, kind: str, allow_multiple: bool = False):
    scored = []
    for item in items:
        title = item[title_attr] if isinstance(item, dict) else getattr(item, title_attr)
        score = fuzzy_score(query, title)
        if score:
            scored.append((score, title, item))
    if not scored:
        die(f"no {kind} matching {query!r}")
    scored.sort(key=lambda r: (-r[0], len(r[1]), r[1]))
    best = scored[0][0]
    top = [r for r in scored if r[0] == best]
    if best >= 80 and len(top) == 1:
        return [top[0][2]]
    if best >= 100:
        return [top[0][2]]
    if len(top) == 1:
        return [top[0][2]]
    if allow_multiple and best >= 40 and len(top) <= 5:
        return [r[2] for r in top]
    names = ", ".join(repr(r[1]) for r in top[:8])
    die(f"ambiguous {kind} {query!r}. candidates: {names}")


def geometry_rings(geom: dict) -> list[list[tuple[float, float]]]:
    if not geom:
        return []
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    rings: list[list[tuple[float, float]]] = []
    if gtype == "Polygon":
        if coords:
            rings.append([(float(p[0]), float(p[1])) for p in coords[0]])
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly:
                rings.append([(float(p[0]), float(p[1])) for p in poly[0]])
    return rings


def parse_region(raw: dict) -> Region:
    return Region(
        title=raw["title"],
        lat=float(raw["lat"]),
        lng=float(raw["lng"]),
        rings=geometry_rings(raw.get("geometry") or {}),
        region_path=raw.get("region_path") or raw["title"],
    )


def parse_pin_arg(value: str) -> Pin:
    coords, label = value, None
    if ":" in value:
        coords, label = value.split(":", 1)
        label = label.strip() or None
    parts = [p.strip() for p in coords.split(",")]
    if len(parts) != 2:
        die(f"invalid --pin {value!r}; expected LAT,LNG or LAT,LNG:label")
    try:
        lat, lng = float(parts[0]), float(parts[1])
    except ValueError:
        die(f"invalid --pin {value!r}; lat and lng must be numbers")
    return Pin(lat=lat, lng=lng, label=label)


def lnglat_to_pixels(lng: float, lat: float, zoom: int) -> tuple[float, float]:
    n = 2 ** zoom
    lat = max(min(lat, 85.05112878), -85.05112878)
    x = (lng + 180.0) / 360.0 * n * TILE_SIZE
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(math.pi / 4.0 + lat_rad / 2.0)) / math.pi) / 2.0 * n * TILE_SIZE
    return x, y


def cache_namespace(tile_url: str) -> str:
    if tile_url == DAY_TILE_URL:
        return "day-v2"
    if tile_url == NIGHT_TILE_URL:
        return "night-v3"
    return "custom-" + hashlib.sha1(tile_url.encode()).hexdigest()[:10]


class TileStore:
    def __init__(self, tile_url: str, cache_dir: Path, delay: float = FETCH_DELAY_S):
        self.tile_url = tile_url
        self.cache_dir = cache_dir
        self.delay = delay
        self.ns = cache_namespace(tile_url)
        self._last_fetch = 0.0
        self._zoom_blocked: set[int] = set()

    def url_for(self, z: int, x: int, y: int) -> str:
        return (
            self.tile_url.replace("{z}", str(z))
            .replace("{x}", str(x))
            .replace("{y}", str(y))
        )

    def path_for(self, z: int, x: int, y: int) -> Path:
        return self.cache_dir / self.ns / str(z) / str(y) / f"{x}.jpg"

    def get(self, z: int, x: int, y: int) -> Image.Image | None:
        """Return a tile image, or None if the server forbids/misses this zoom."""
        n = 2 ** z
        if x < 0 or y < 0 or x >= n or y >= n:
            return None
        if z in self._zoom_blocked:
            return None
        path = self.path_for(z, x, y)
        if path.is_file() and path.stat().st_size > 0:
            try:
                with Image.open(path) as im:
                    return im.convert("RGB")
            except Exception:
                path.unlink(missing_ok=True)
        url = self.url_for(z, x, y)
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": REFERER,
            "Accept": "image/jpeg,image/*;q=0.8,*/*;q=0.5",
        }
        elapsed = time.time() - self._last_fetch
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        req = urllib.request.Request(url, headers=headers)
        data = None
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = resp.read()
                self._last_fetch = time.time()
                last_err = None
                break
            except urllib.error.HTTPError as e:
                self._last_fetch = time.time()
                if e.code in (403, 404):
                    # 403 means this zoom is blocked (MapGenie rejects z=17).
                    # A lone 404 is usually an empty edge tile.
                    if e.code == 403:
                        self._zoom_blocked.add(z)
                        return None
                    return Image.new("RGB", (TILE_SIZE, TILE_SIZE), OCEAN)
                last_err = e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                self._last_fetch = time.time()
                last_err = e
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
        if last_err is not None or data is None:
            die(f"tile fetch failed ({url}): {last_err}")
        if not data.startswith(b"\xff\xd8"):
            # Not a JPEG; treat like a forbidden zoom.
            self._zoom_blocked.add(z)
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        with Image.open(BytesIO(data)) as im:
            return im.convert("RGB")


def collect_points(req: RenderRequest) -> list[tuple[float, float]]:
    """Return (lng, lat) points that define the view."""
    pts: list[tuple[float, float]] = []
    for region in req.regions:
        for ring in region.rings:
            pts.extend(ring)
        pts.append((region.lng, region.lat))
    for pin in req.pins:
        pts.append((pin.lng, pin.lat))
    for lab in req.labels:
        pts.append((lab.lng, lab.lat))
    if not pts:
        die("nothing to render; pass --region, --pin, and/or --marker")
    return pts


def padded_bbox(
    pts: list[tuple[float, float]], padding: float, zoom: int | None
) -> tuple[float, float, float, float]:
    lngs = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    min_lng, max_lng = min(lngs), max(lngs)
    min_lat, max_lat = min(lats), max(lats)
    span_lng = max_lng - min_lng
    span_lat = max_lat - min_lat

    # Point (or nearly-point) views get a neighborhood-sized window whose
    # final size, including padding, is about PIN_VIEW_PX at the chosen zoom
    # (or ~0.04 degrees when zoom is still unknown).
    if zoom is None:
        target_span = 0.04 * (1 + 2 * padding) / (1 + 2 * DEFAULT_PADDING)
    else:
        deg_per_px = 360.0 / (TILE_SIZE * (2 ** zoom))
        target_px = PIN_VIEW_PX * (1 + 2 * padding) / (1 + 2 * DEFAULT_PADDING)
        target_span = target_px * deg_per_px

    is_point = span_lng < target_span * 0.2 and span_lat < target_span * 0.2
    if is_point:
        mid_lng = (min_lng + max_lng) / 2.0
        mid_lat = (min_lat + max_lat) / 2.0
        half = target_span / 2.0
        return (mid_lng - half, mid_lat - half, mid_lng + half, mid_lat + half)

    pad_lng = span_lng * padding
    pad_lat = span_lat * padding
    return (
        min_lng - pad_lng,
        min_lat - pad_lat,
        max_lng + pad_lng,
        max_lat + pad_lat,
    )


def auto_zoom(bbox: tuple[float, float, float, float], cap: int) -> int:
    min_lng, min_lat, max_lng, max_lat = bbox
    # Pick the highest zoom at which the bbox fits in MAX_OUTPUT_PX.
    for z in range(min(cap, ABSOLUTE_MAX_ZOOM), MIN_ZOOM - 1, -1):
        x0, y0 = lnglat_to_pixels(min_lng, max_lat, z)
        x1, y1 = lnglat_to_pixels(max_lng, min_lat, z)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w <= MAX_OUTPUT_PX and h <= MAX_OUTPUT_PX and w > 0 and h > 0:
            return z
    return MIN_ZOOM


def stitch(
    store: TileStore, zoom: int, bbox: tuple[float, float, float, float]
) -> tuple[Image.Image, int] | None:
    """Download and crop tiles. Returns (image, zoom) or None if zoom is blocked."""
    min_lng, min_lat, max_lng, max_lat = bbox
    x0, y0 = lnglat_to_pixels(min_lng, max_lat, zoom)
    x1, y1 = lnglat_to_pixels(max_lng, min_lat, zoom)
    if x1 <= x0 or y1 <= y0:
        die("invalid bounding box")
    tx0, ty0 = int(math.floor(x0 / TILE_SIZE)), int(math.floor(y0 / TILE_SIZE))
    tx1, ty1 = int(math.floor((x1 - 1) / TILE_SIZE)), int(math.floor((y1 - 1) / TILE_SIZE))
    cols, rows = tx1 - tx0 + 1, ty1 - ty0 + 1
    canvas = Image.new("RGB", (cols * TILE_SIZE, rows * TILE_SIZE), OCEAN)
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            tile = store.get(zoom, tx, ty)
            if tile is None and zoom in store._zoom_blocked:
                return None
            if tile is None:
                tile = Image.new("RGB", (TILE_SIZE, TILE_SIZE), OCEAN)
            canvas.paste(tile, ((tx - tx0) * TILE_SIZE, (ty - ty0) * TILE_SIZE))
    left = int(math.floor(x0 - tx0 * TILE_SIZE))
    top = int(math.floor(y0 - ty0 * TILE_SIZE))
    right = int(math.ceil(x1 - tx0 * TILE_SIZE))
    bottom = int(math.ceil(y1 - ty0 * TILE_SIZE))
    left = max(0, left)
    top = max(0, top)
    right = min(canvas.width, right)
    bottom = min(canvas.height, bottom)
    if right - left < 32 or bottom - top < 32:
        die("cropped map would be too small; try a lower zoom or more padding")
    return canvas.crop((left, top, right, bottom)), zoom


def to_image_xy(
    lng: float, lat: float, zoom: int, bbox: tuple[float, float, float, float]
) -> tuple[float, float]:
    min_lng, min_lat, max_lng, max_lat = bbox
    x, y = lnglat_to_pixels(lng, lat, zoom)
    ox, oy = lnglat_to_pixels(min_lng, max_lat, zoom)
    return x - ox, y - oy


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(str(FONT_PATH), size=size)
    except OSError:
        return ImageFont.load_default()


def text_size(draw: ImageDraw.ImageDraw, text: str, font, stroke: int) -> tuple[int, int]:
    x0, y0, x1, y1 = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
    return x1 - x0, y1 - y0


def font_size_for(image: Image.Image, text: str) -> int:
    # Aim for labels that are readable but not huge on ~900-1200px images.
    base = 34 if min(image.size) >= 800 else 28
    # Shrink a bit if the label is very long.
    if len(text) > 22:
        base = max(24, base - 4)
    return base


def place_text(
    box: tuple[int, int],
    preferred: tuple[float, float],
    img_w: int,
    img_h: int,
    occupied: list[tuple[int, int, int, int]],
    alternatives: list[tuple[float, float]],
) -> tuple[int, int]:
    tw, th = box

    def clamp(x: float, y: float) -> tuple[int, int]:
        x = min(max(x, MARGIN), max(MARGIN, img_w - tw - MARGIN))
        y = min(max(y, MARGIN), max(MARGIN, img_h - th - MARGIN))
        return int(round(x)), int(round(y))

    def overlaps(x: int, y: int) -> bool:
        a = (x, y, x + tw, y + th)
        for b in occupied:
            if a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]:
                return True
        return False

    candidates = [preferred, *alternatives]
    # Also try clamped versions and slight vertical nudges.
    extra: list[tuple[float, float]] = []
    for x, y in list(candidates):
        cx, cy = clamp(x, y)
        extra.append((cx, cy))
        extra.append((cx, cy - th - 8))
        extra.append((cx, cy + th + 8))
    for x, y in candidates + extra:
        px, py = clamp(x, y)
        if not overlaps(px, py):
            return px, py
    return clamp(*preferred)


def draw_label(
    overlay: Image.Image,
    draw: ImageDraw.ImageDraw,
    text: str,
    color: tuple[int, int, int],
    preferred: tuple[float, float],
    alternatives: list[tuple[float, float]],
    occupied: list[tuple[int, int, int, int]],
) -> None:
    if not text:
        return
    size = font_size_for(overlay, text)
    font = load_font(size)
    stroke = 4 if size >= 30 else 3
    tw, th = text_size(draw, text, font, stroke)
    x, y = place_text((tw, th), preferred, overlay.width, overlay.height, occupied, alternatives)
    # Soft drop shadow for contrast on pale roads.
    shadow_font = font
    draw.text((x + 1, y + 2), text, font=shadow_font, fill=(0, 0, 0, 140), stroke_width=stroke, stroke_fill=(0, 0, 0, 80))
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 255), stroke_width=stroke, stroke_fill=color)
    occupied.append((x - 4, y - 2, x + tw + 4, y + th + 2))


def draw_pin(draw: ImageDraw.ImageDraw, x: float, y: float, color: tuple[int, int, int]) -> None:
    r_outer, r_inner = 21, 8
    # Darker ring behind for contrast, then the bullseye from the reference maps.
    cx, cy = float(x), float(y)
    draw.ellipse((cx - r_outer - 1, cy - r_outer - 1, cx + r_outer + 1, cy + r_outer + 1), outline=(0, 0, 0, 80), width=2)
    draw.ellipse((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), outline=color + (255,), width=5)
    draw.ellipse((cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner), fill=color + (255,))


def ring_pixels(ring: list[tuple[float, float]], zoom: int, bbox) -> list[tuple[int, int]]:
    pts = []
    for lng, lat in ring:
        x, y = to_image_xy(lng, lat, zoom, bbox)
        pts.append((int(round(x)), int(round(y))))
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def region_label_anchor(region: Region, zoom: int, bbox) -> tuple[tuple[float, float], list[tuple[float, float]]]:
    """Prefer a label just to the right of the polygon; fall back to the region center."""
    xs: list[float] = []
    ys: list[float] = []
    for ring in region.rings:
        for lng, lat in ring:
            x, y = to_image_xy(lng, lat, zoom, bbox)
            xs.append(x)
            ys.append(y)
    if not xs:
        cx, cy = to_image_xy(region.lng, region.lat, zoom, bbox)
        return (cx + 16, cy - 18), [(cx - 200, cy - 18), (cx + 16, cy + 24), (cx - 200, cy + 24)]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    mid_y = (min_y + max_y) / 2.0 - 16
    right = (max_x + 14, mid_y)
    left = (min_x - 14, mid_y)  # actual x is adjusted after text width in place_text; shift later
    # place_text uses this as the top-left, so left candidate is a guess; we also pass mid.
    above = ((min_x + max_x) / 2.0, min_y - 28)
    below = ((min_x + max_x) / 2.0, max_y + 10)
    return right, [left, above, below]


def render(req: RenderRequest, args: argparse.Namespace) -> Image.Image:
    tile_url = args.tile_url or (NIGHT_TILE_URL if args.night else DAY_TILE_URL)
    store = TileStore(tile_url, Path(args.cache_dir), delay=args.delay)
    pts = collect_points(req)

    cap = SAFE_ZOOM_CAP
    requested_zoom: int | None = args.zoom
    if requested_zoom is not None and requested_zoom > SAFE_ZOOM_CAP:
        print(
            f"note: zoom {requested_zoom} is above the reliable cap of {SAFE_ZOOM_CAP}; "
            "will fall back if tiles are forbidden",
            file=sys.stderr,
        )

    def bbox_for(z: int | None):
        return padded_bbox(pts, args.padding, z)

    if requested_zoom is None:
        # First estimate a zoom from a provisionally padded bbox.
        zoom = auto_zoom(bbox_for(None), cap)
    else:
        zoom = requested_zoom

    zoom = max(MIN_ZOOM, min(ABSOLUTE_MAX_ZOOM, zoom))
    tried: set[int] = set()
    image = None
    used_zoom = zoom
    used_bbox = bbox_for(None)
    while zoom >= MIN_ZOOM and zoom not in tried:
        tried.add(zoom)
        bbox = bbox_for(zoom if requested_zoom is not None else None)
        # When auto-zooming, re-evaluate zoom against the padded bbox once.
        if requested_zoom is None:
            fitted = auto_zoom(bbox, cap)
            if fitted != zoom and fitted not in tried:
                zoom = fitted
                continue
        result = stitch(store, zoom, bbox)
        if result is None:
            print(f"note: zoom {zoom} tiles unavailable; trying {zoom - 1}", file=sys.stderr)
            zoom -= 1
            continue
        image, used_zoom = result
        used_bbox = bbox
        break
    if image is None:
        die("could not fetch tiles at any zoom level")
    bbox = used_bbox

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    occupied: list[tuple[int, int, int, int]] = []

    for i, region in enumerate(req.regions):
        stroke, fill = REGION_COLORS[i % len(REGION_COLORS)]
        for ring in region.rings:
            pts_px = ring_pixels(ring, used_zoom, bbox)
            if len(pts_px) >= 3:
                draw.polygon(pts_px, fill=fill)
                draw.line(pts_px + [pts_px[0]], fill=stroke + (255,), width=4, joint="curve")
        preferred, alts = region_label_anchor(region, used_zoom, bbox)
        # Left alternative should be shifted by estimated text width later; use a wide guess.
        font = load_font(font_size_for(overlay, region.title))
        tw, th = text_size(draw, region.title, font, 4)
        # rebuild left as "to the left of the polygon"
        if alts:
            alts[0] = (alts[0][0] - tw, alts[0][1])
            alts[1] = (alts[1][0] - tw / 2.0, alts[1][1])
            alts[2] = (alts[2][0] - tw / 2.0, alts[2][1])
        draw_label(overlay, draw, region.title, stroke, preferred, alts, occupied)

    for pin in req.pins:
        x, y = to_image_xy(pin.lng, pin.lat, used_zoom, bbox)
        draw_pin(draw, x, y, pin.color)
        pr = 22
        occupied.append((int(x - pr), int(y - pr), int(x + pr), int(y + pr)))
        if pin.label:
            font = load_font(font_size_for(overlay, pin.label))
            tw, th = text_size(draw, pin.label, font, 4)
            preferred = (x + pr + 8, y - th / 2.0)
            alts = [
                (x - pr - 8 - tw, y - th / 2.0),
                (x - tw / 2.0, y - pr - 8 - th),
                (x - tw / 2.0, y + pr + 8),
            ]
            draw_label(overlay, draw, pin.label, pin.color, preferred, alts, occupied)

    for lab in req.labels:
        x, y = to_image_xy(lab.lng, lab.lat, used_zoom, bbox)
        font = load_font(font_size_for(overlay, lab.text))
        tw, th = text_size(draw, lab.text, font, 4)
        preferred = (x + 12, y - th / 2.0)
        alts = [(x - 12 - tw, y - th / 2.0), (x - tw / 2.0, y - 24 - th), (x - tw / 2.0, y + 16)]
        draw_label(overlay, draw, lab.text, lab.color, preferred, alts, occupied)

    out = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    print(
        f"rendered zoom {used_zoom}  {out.width}x{out.height}  "
        f"bbox lng {bbox[0]:.5f}..{bbox[2]:.5f}  lat {bbox[1]:.5f}..{bbox[3]:.5f}"
    )
    return out


def load_data(data_dir: Path) -> tuple[list[dict], list[dict]]:
    regions = load_json(data_dir / "regions.json")
    markers = load_json(data_dir / "markers.json")
    if not isinstance(regions, list) or not isinstance(markers, list):
        die("regions.json / markers.json are not lists")
    return regions, markers


def build_request(args: argparse.Namespace) -> RenderRequest:
    regions_raw, markers_raw = load_data(Path(args.data_dir))
    req = RenderRequest()

    for name in args.region or []:
        matches = pick_matches(name, regions_raw, "title", "region")
        for raw in matches:
            region = parse_region(raw)
            print(f"region: {region.title}  ({region.region_path})  center {region.lat:.5f},{region.lng:.5f}")
            req.regions.append(region)

    for pin in args.pin or []:
        req.pins.append(pin)
        lab = pin.label or "(unlabeled)"
        print(f"pin: {pin.lat:.6f},{pin.lng:.6f}  {lab}")

    for name in args.marker or []:
        matches = pick_matches(name, markers_raw, "title", "marker", allow_multiple=True)
        for raw in matches:
            title = raw["title"]
            lat, lng = float(raw["lat"]), float(raw["lng"])
            where = raw.get("region") or raw.get("region_path") or ""
            print(f"marker: {title}  ({raw.get('category')}, {where})  {lat:.5f},{lng:.5f}")
            req.pins.append(Pin(lat=lat, lng=lng, label=title))

    for name in args.label or []:
        # "extra region labels": look up a region and place its name (or the given text).
        # Also accept LAT,LNG:text for a custom placed label.
        if re.match(r"^-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?:", name):
            pin = parse_pin_arg(name)
            if not pin.label:
                die(f"invalid --label {name!r}; expected LAT,LNG:text or a region name")
            req.labels.append(FreeLabel(lat=pin.lat, lng=pin.lng, text=pin.label))
            print(f"label: {pin.label} at {pin.lat:.5f},{pin.lng:.5f}")
            continue
        matches = pick_matches(name, regions_raw, "title", "region label")
        raw = matches[0]
        already = any(r.title == raw["title"] for r in req.regions)
        if already:
            # Region is already highlighted and auto-labeled.
            print(f"label: {raw['title']} already shown as a highlighted region")
            continue
        req.labels.append(
            FreeLabel(lat=float(raw["lat"]), lng=float(raw["lng"]), text=raw["title"], color=(0, 90, 255))
        )
        print(f"label: {raw['title']} at {raw['lat']:.5f},{raw['lng']:.5f}")

    return req


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Render a labeled GTA 6 (Leonida) map snippet from cached IGN/MapGenie data."
    )
    p.add_argument("--region", action="append", metavar="NAME", help="Highlight a region (fuzzy name). Repeatable.")
    p.add_argument(
        "--pin",
        action="append",
        type=parse_pin_arg,
        metavar="LAT,LNG[:label]",
        help="Drop a pin at MapGenie lat,lng. Repeatable.",
    )
    p.add_argument("--marker", action="append", metavar="NAME", help="Pin a marker by title (fuzzy). Repeatable.")
    p.add_argument(
        "--label",
        action="append",
        metavar="TEXT",
        help="Extra label: a region name, or LAT,LNG:text. Repeatable.",
    )
    p.add_argument("--zoom", type=int, default=None, help=f"Slippy-map zoom. Default: auto, capped at {SAFE_ZOOM_CAP}.")
    p.add_argument(
        "--padding",
        type=float,
        default=DEFAULT_PADDING,
        help=f"Fraction of the bounding box to add on each side (default {DEFAULT_PADDING}).",
    )
    p.add_argument("--night", action="store_true", help="Use night-v3 tiles instead of day-v2.")
    p.add_argument("--tile-url", metavar="TEMPLATE", help="Override tile URL template (use {z}, {y}, {x}).")
    p.add_argument("--out", required=True, metavar="PATH", help="Output image path (.jpg or .png).")
    p.add_argument(
        "--data-dir",
        default=os.environ.get("GTA6_MAP_DATA_DIR", str(DEFAULT_DATA_DIR)),
        help="Directory with regions.json and markers.json (default: data/ next to this script, or GTA6_MAP_DATA_DIR).",
    )
    p.add_argument(
        "--cache-dir",
        default=os.environ.get("GTA6_MAP_CACHE_DIR", str(DEFAULT_CACHE_DIR)),
        help="Tile cache directory (default: tile-cache/ next to this script, or GTA6_MAP_CACHE_DIR).",
    )
    p.add_argument("--delay", type=float, default=FETCH_DELAY_S, help="Seconds between tile downloads.")
    args = p.parse_args(argv)
    if not (args.region or args.pin or args.marker):
        p.error("pass at least one of --region, --pin, or --marker")
    if args.zoom is not None and (args.zoom < MIN_ZOOM or args.zoom > ABSOLUTE_MAX_ZOOM):
        p.error(f"--zoom must be between {MIN_ZOOM} and {ABSOLUTE_MAX_ZOOM}")
    if args.padding < 0 or args.padding > 4:
        p.error("--padding should be a fraction between 0 and 4")
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    req = build_request(args)
    image = render(req, args)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    suffix = out.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        image.save(out, format="JPEG", quality=90, optimize=True)
    elif suffix == ".png":
        image.save(out, format="PNG")
    else:
        die("output path must end in .jpg, .jpeg, or .png")
    print(f"wrote {out}  ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
