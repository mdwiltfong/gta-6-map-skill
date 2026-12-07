#!/usr/bin/env python3
"""Render a synthetic map against a local tile server. Does not call IGN or MapGenie."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
PREVIEW = Path("/tmp/gta6-map-skill-preview.jpg")


class TileHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parts = [p for p in self.path.split("?", 1)[0].split("/") if p]
        try:
            z = int(parts[-3])
            x = int(parts[-2])
            y = int(Path(parts[-1]).stem)
        except (IndexError, ValueError):
            self.send_error(404)
            return
        self.server.hits += 1
        if "block" in parts and z >= self.server.block_from:
            self.send_error(403)
            return
        # Blue-green field so the red overlay is obvious.
        color = ((x * 37) % 80 + 20, (y * 29) % 70 + 80, 150)
        image = Image.new("RGB", (256, 256), color)
        buf = BytesIO()
        image.save(buf, format="JPEG", quality=85)
        body = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        return


class TileServer(ThreadingHTTPServer):
    def __init__(self, block_from: int | None = None) -> None:
        super().__init__(("127.0.0.1", 0), TileHandler)
        self.block_from = 99 if block_from is None else block_from
        self.hits = 0


def fail(msg: str) -> None:
    raise SystemExit(f"FAIL: {msg}")


def load_module(name: str):
    path = ROOT / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        fail(f"could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def base_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env.pop("GTA6_MAP_DATA_DIR", None)
    env.pop("GTA6_MAP_CACHE_DIR", None)
    if extra:
        env.update(extra)
    return env


def run(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "render_map.py"), *args],
        capture_output=True,
        text=True,
        env=env or base_env(),
        cwd=ROOT,
    )


def write_data(directory: Path, regions: list, markers: list) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "regions.json").write_text(json.dumps(regions))
    (directory / "markers.json").write_text(json.dumps(markers))


def harbor_data() -> tuple[list, list]:
    ring = [
        [-0.95, 0.25],
        [-0.45, 0.25],
        [-0.45, 0.75],
        [-0.95, 0.75],
        [-0.95, 0.25],
    ]
    regions = [
        {
            "title": "Harbor District",
            "lat": 0.50,
            "lng": -0.70,
            "region_path": "Leonida / Harbor District",
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        }
    ]
    markers = [
        {
            "title": "North Lookout",
            "lat": 0.52,
            "lng": -0.68,
            "category": "Viewpoint",
            "region": "Harbor District",
        }
    ]
    return regions, markers


def assert_image(path: Path) -> None:
    if not path.is_file():
        fail(f"missing image {path}")
    raw = path.read_bytes()
    if not raw.startswith(b"\xff\xd8"):
        fail("output is not a JPEG")
    with Image.open(path) as image:
        image = image.convert("RGB")
        width, height = image.size
        if not (100 < width < 2000 and 100 < height < 2000):
            fail(f"unexpected size {width}x{height}")
        pixels = image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata()
        red = sum(1 for r, g, b in pixels if r > 190 and g < 80 and b < 80)
    if red < 10:
        fail(f"expected a red highlight or pin, found {red} red pixels in {width}x{height}")


def serve(block_from: int | None = None) -> tuple[TileServer, threading.Thread, str]:
    server = TileServer(block_from=block_from)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    prefix = "/block" if block_from is not None else ""
    url = f"http://127.0.0.1:{port}{prefix}/{{z}}/{{x}}/{{y}}.jpg"
    return server, thread, url


def check_sources() -> None:
    text_files = [
        "render_map.py",
        "fetch_ign_gta6_map.py",
        "SKILL.md",
        "README.md",
        "LICENSE",
        "requirements.txt",
        "Makefile",
        ".gitignore",
    ]
    for rel in text_files:
        text = (ROOT / rel).read_text()
        if "/workspace" in text:
            fail(f"{rel} still contains a hardcoded /workspace path")
        for needle in ("Michael", "wiltfong"):
            if needle.lower() in text.lower():
                fail(f"{rel} contains personal info ({needle})")
    render = load_module("render_map")
    if render.DEFAULT_DATA_DIR != render.SCRIPT_DIR / "data":
        fail(f"data dir default is {render.DEFAULT_DATA_DIR}")
    if render.DEFAULT_CACHE_DIR != render.SCRIPT_DIR / "tile-cache":
        fail(f"cache dir default is {render.DEFAULT_CACHE_DIR}")
    if "mapgenie.io" not in render.DAY_TILE_URL or "mapgenie.io" not in render.NIGHT_TILE_URL:
        fail("MapGenie tile URLs are no longer the default")
    if "ign.com" not in render.REFERER:
        fail("IGN Referer was removed")
    if "Chrome/" not in render.USER_AGENT:
        fail("browser user-agent was removed")
    fetch = load_module("fetch_ign_gta6_map")
    if fetch.DEFAULT_OUT != ROOT / "data":
        fail(f"fetch output default is {fetch.DEFAULT_OUT}")
    if "mollusk.apis.ign.com" not in fetch.GRAPHQL:
        fail("fetch script no longer targets the IGN API")
    print("PASS sources and defaults")


def check_help() -> None:
    proc = run(["--help"])
    if proc.returncode != 0:
        fail(proc.stderr)
    for line in proc.stdout.splitlines():
        if line.strip().startswith("--tile-url") and "required" in line.lower():
            fail("--tile-url should stay optional")
    fetch = subprocess.run(
        [sys.executable, str(ROOT / "fetch_ign_gta6_map.py"), "--help"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if fetch.returncode != 0 or "--out-dir" not in fetch.stdout:
        fail(f"fetch --help failed\n{fetch.stdout}\n{fetch.stderr}")
    print("PASS help")


def check_missing_data(tmp: Path) -> None:
    proc = run(
        [
            "--data-dir",
            str(tmp / "empty"),
            "--cache-dir",
            str(tmp / "cache"),
            "--tile-url",
            "http://127.0.0.1/unused/{z}/{x}/{y}.jpg",
            "--region",
            "Nowhere",
            "--delay",
            "0",
            "--out",
            str(tmp / "missing.jpg"),
        ]
    )
    if proc.returncode == 0:
        fail("missing data should fail")
    if "fetch_ign_gta6_map.py" not in proc.stderr:
        fail(f"missing-data error should name the fetch script:\n{proc.stderr}")
    if "/workspace" in proc.stderr:
        fail(f"missing-data error contains /workspace:\n{proc.stderr}")
    print("PASS missing data")


def check_render(tmp: Path) -> None:
    server, _thread, tile_url = serve()
    try:
        data = tmp / "data"
        cache = tmp / "cache"
        write_data(data, *harbor_data())
        out = tmp / "harbor.jpg"
        proc = run(
            [
                "--data-dir",
                str(data),
                "--cache-dir",
                str(cache),
                "--tile-url",
                tile_url,
                "--region",
                "Harbor District",
                "--marker",
                "North Lookout",
                "--pin",
                "0.48,-0.72:Camp",
                "--zoom",
                "10",
                "--delay",
                "0",
                "--out",
                str(out),
            ]
        )
        if proc.returncode != 0:
            fail(f"render failed\n{proc.stdout}\n{proc.stderr}")
        for snippet in ("Harbor District", "North Lookout", "rendered zoom 10"):
            if snippet not in proc.stdout:
                fail(f"stdout missing {snippet!r}\n{proc.stdout}\n{proc.stderr}")
        if server.hits < 1:
            fail("renderer did not request a local tile")
        assert_image(out)
        cached = list(cache.rglob("*.jpg"))
        if not cached:
            fail("tiles were not cached")
        PREVIEW.write_bytes(out.read_bytes())
    finally:
        server.shutdown()
        server.server_close()
    print("PASS local render")


def cache_snapshot(path: Path) -> tuple[bool, dict[str, tuple[int, int]]]:
    """Whether the directory exists, and each file's size and mtime."""
    if not path.exists():
        return False, {}
    files: dict[str, tuple[int, int]] = {}
    for file in path.rglob("*"):
        if file.is_file():
            stat = file.stat()
            files[str(file.relative_to(path))] = (stat.st_size, stat.st_mtime_ns)
    return True, files


def check_env_dirs(tmp: Path) -> None:
    server, _thread, tile_url = serve()
    default_cache = ROOT / "tile-cache"
    created_dir = not default_cache.exists()
    sentinel = default_cache / "_test_sentinel.txt"
    default_cache.mkdir(parents=True, exist_ok=True)
    sentinel.write_text("preexisting")
    before = cache_snapshot(default_cache)
    try:
        data = tmp / "env-data"
        cache = tmp / "env-cache"
        write_data(data, [], [])
        out = tmp / "env-pin.jpg"
        proc = run(
            [
                "--tile-url",
                tile_url,
                "--pin",
                "0.50,-0.70:Camp",
                "--zoom",
                "8",
                "--delay",
                "0",
                "--out",
                str(out),
            ],
            env=base_env(
                {
                    "GTA6_MAP_DATA_DIR": str(data),
                    "GTA6_MAP_CACHE_DIR": str(cache),
                }
            ),
        )
        if proc.returncode != 0:
            fail(f"env-dir render failed\n{proc.stdout}\n{proc.stderr}")
        assert_image(out)
        if not list(cache.rglob("*.jpg")):
            fail("GTA6_MAP_CACHE_DIR was not used")
        after = cache_snapshot(default_cache)
        if after != before:
            fail("env override changed the default tile-cache")
    finally:
        server.shutdown()
        server.server_close()
        sentinel.unlink(missing_ok=True)
        if created_dir:
            try:
                default_cache.rmdir()
            except OSError:
                pass
    print("PASS env data and cache dirs")


def check_zoom_fallback(tmp: Path) -> None:
    server, _thread, tile_url = serve(block_from=12)
    try:
        data = tmp / "fallback-data"
        write_data(data, [], [])
        out = tmp / "fallback.jpg"
        proc = run(
            [
                "--data-dir",
                str(data),
                "--cache-dir",
                str(tmp / "fallback-cache"),
                "--tile-url",
                tile_url,
                "--pin",
                "0.50,-0.70:Camp",
                "--zoom",
                "12",
                "--delay",
                "0",
                "--out",
                str(out),
            ]
        )
        if proc.returncode != 0:
            fail(f"zoom fallback failed\n{proc.stdout}\n{proc.stderr}")
        if "rendered zoom 11" not in proc.stdout:
            fail(f"expected fallback to zoom 11\n{proc.stdout}\n{proc.stderr}")
        if "unavailable" not in proc.stderr:
            fail(f"expected an unavailable-zoom note\n{proc.stderr}")
        assert_image(out)
    finally:
        server.shutdown()
        server.server_close()
    print("PASS zoom fallback")


def main() -> int:
    import tempfile

    check_sources()
    check_help()
    with tempfile.TemporaryDirectory(prefix="gta6-map-skill-") as tmp_name:
        tmp = Path(tmp_name)
        check_missing_data(tmp)
        check_render(tmp)
        check_env_dirs(tmp)
        check_zoom_fallback(tmp)
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
