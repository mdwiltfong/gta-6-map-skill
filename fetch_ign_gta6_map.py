#!/usr/bin/env python3
"""Re-fetch IGN's public GTA 6 (Leonida) map marker metadata and rebuild the cache.

Uses only unauthenticated POST requests to https://mollusk.apis.ign.com/graphql
(the same GraphQL API the IGN map page uses). No login or tokens required.

Writes regions.json, markers.json, and the rest of the cache into data/ next
to this script, which is render_map.py's default data directory.

Usage:
  python3 fetch_ign_gta6_map.py
  python3 fetch_ign_gta6_map.py --out-dir data
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import urllib.request
from collections import Counter
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parent / "data"
GRAPHQL = "https://mollusk.apis.ign.com/graphql"
PAGE = "https://www.ign.com/maps/gta-6/leonida"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://www.ign.com",
    "Referer": PAGE,
    "User-Agent": UA,
    "apollographql-client-name": "kraken",
}

MAP_QUERY = """
query MapWidget($objectSlug: String!, $mapSlug: String!, $includeMapGenie: Boolean, $accessPremiumMap: Boolean) {
  map(objectSlug: $objectSlug, mapSlug: $mapSlug, includeMapGenie: $includeMapGenie, accessPremiumMap: $accessPremiumMap) {
    mapName
    mapSlug
    mapType
    mapGenieGameId
    mapId
    objectSlug
    minZoom
    maxZoom
    initialZoom
    initialLat
    initialLng
    tilesets
    regionsEnabled
    sections { sectionSlug sectionName }
    types {
      typeSlug
      typeName
      parentTypeSlug
      sectionSlug
      markerCount
    }
  }
}
"""

MARKERS_QUERY = """
query MapGenieMarkersMultiple($mapGenieGameId: Int!, $mapId: Int!, $typeSlugs: [String!]!, $accessPremiumMap: Boolean) {
  mapGenieMarkersMultiple(mapGenieGameId: $mapGenieGameId, mapId: $mapId, typeSlugs: $typeSlugs, accessPremiumMap: $accessPremiumMap) {
    id
    lat
    lng
    markerName
    markerSlug
    typeSlug
    wikiPage
    checklistTaskId
    iconSlug
    regionId
    mapSlug
    objectSlug
    mapGenieLocationId
  }
}
"""

REGIONS_QUERY = """
query MapGenieRegions($mapGenieGameId: Int!, $mapId: Int!) {
  mapGenieRegions(mapGenieGameId: $mapGenieGameId, mapId: $mapId) {
    id
    mapId
    mapSlug
    parentRegionId
    title
    lat
    lng
    geometry { type coordinates }
  }
}
"""

WIKI_BASE = "https://www.ign.com/wikis/gta-6/"
MAP_BASE = "https://www.ign.com/maps/gta-6/leonida?marker="


def gql(query: str, variables: dict, operation: str) -> dict:
    body = json.dumps(
        {"operationName": operation, "query": query, "variables": variables}
    ).encode()
    req = urllib.request.Request(GRAPHQL, data=body, method="POST", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read())
    if data.get("errors"):
        raise RuntimeError(f"{operation} errors: {data['errors']}")
    return data["data"]


def section_for(t: dict, types_by: dict, sections: dict):
    if t.get("sectionSlug") and t["sectionSlug"] in sections:
        return sections[t["sectionSlug"]]
    parent = types_by.get(t.get("parentTypeSlug") or "")
    if parent:
        return section_for(parent, types_by, sections)
    return None


def region_path(region: dict | None, reg_by_id: dict) -> list[str]:
    titles = []
    seen = set()
    cur = region
    while cur and cur.get("id") not in seen:
        seen.add(cur["id"])
        titles.append(cur["title"])
        pid = cur.get("parentRegionId")
        cur = reg_by_id.get(pid) if pid else None
    titles.reverse()
    return titles


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Download IGN GTA 6 (Leonida) marker and region data."
    )
    parser.add_argument(
        "--out-dir",
        default=os.environ.get("GTA6_MAP_DATA_DIR", str(DEFAULT_OUT)),
        help="Output directory (default: data/ next to this script, or GTA6_MAP_DATA_DIR).",
    )
    args = parser.parse_args(argv)
    out = Path(args.out_dir).expanduser()
    raw_dir = out / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    map_data = gql(
        MAP_QUERY,
        {
            "objectSlug": "gta-6",
            "mapSlug": "leonida",
            "includeMapGenie": True,
            "accessPremiumMap": False,
        },
        "MapWidget",
    )["map"]
    game_id = map_data["mapGenieGameId"]
    map_id = map_data["mapId"]
    types = map_data["types"]
    leaf_slugs = [t["typeSlug"] for t in types if t.get("parentTypeSlug")]

    markers_data = gql(
        MARKERS_QUERY,
        {
            "mapGenieGameId": game_id,
            "mapId": map_id,
            "typeSlugs": leaf_slugs,
            "accessPremiumMap": False,
        },
        "MapGenieMarkersMultiple",
    )
    markers_raw = markers_data["mapGenieMarkersMultiple"]

    regions_data = gql(
        REGIONS_QUERY, {"mapGenieGameId": game_id, "mapId": map_id}, "MapGenieRegions"
    )
    regions_raw = regions_data["mapGenieRegions"]

    (raw_dir / "markers-graphql.json").write_text(
        json.dumps({"data": markers_data})
    )
    (raw_dir / "regions-graphql.json").write_text(
        json.dumps({"data": regions_data})
    )
    (raw_dir / "map-metadata.json").write_text(
        json.dumps(
            {
                "source_page": PAGE,
                "graphql_endpoint": GRAPHQL,
                "map_id": map_id,
                "mapgenie_game_id": game_id,
                "object_slug": map_data["objectSlug"],
                "map_slug": map_data["mapSlug"],
                "tilesets": map_data["tilesets"],
                "min_zoom": map_data["minZoom"],
                "max_zoom": map_data["maxZoom"],
                "initial_zoom": map_data["initialZoom"],
                "initial_lat": map_data["initialLat"],
                "initial_lng": map_data["initialLng"],
                "coordinate_system": (
                    "MapGenie/Leaflet WGS84-like lat/lng on the Leonida tile set "
                    "(not Earth GPS). GeoJSON region coordinates are [lng, lat]. "
                    "On the map, x = lng and y = lat. Tile URL template uses {z}/{y}/{x}.jpg."
                ),
            },
            indent=2,
        )
    )

    sections = {s["sectionSlug"]: s["sectionName"] for s in map_data["sections"]}
    types_by = {t["typeSlug"]: t for t in types}
    count_by_type = Counter(m["typeSlug"] for m in markers_raw)

    categories = []
    for t in types:
        parent = types_by.get(t.get("parentTypeSlug") or "")
        rec = {
            "type_slug": t["typeSlug"],
            "category": t["typeName"],
            "parent_type_slug": t.get("parentTypeSlug"),
            "parent_category": parent["typeName"] if parent else None,
            "section": section_for(t, types_by, sections),
            "is_parent": not bool(t.get("parentTypeSlug")),
            "declared_count": t.get("markerCount"),
            "actual_count": count_by_type.get(t["typeSlug"], 0),
        }
        categories.append(rec)
    for c in categories:
        if c["is_parent"]:
            c["actual_count"] = sum(
                x["actual_count"]
                for x in categories
                if x["parent_type_slug"] == c["type_slug"]
            )
    (out / "categories.json").write_text(json.dumps(categories, indent=2))

    reg_by_id = {r["id"]: r for r in regions_raw}
    regions_out = []
    for r in regions_raw:
        path = region_path(r, reg_by_id)
        parent = reg_by_id.get(r["parentRegionId"]) if r.get("parentRegionId") else None
        geom = r.get("geometry")
        if geom and geom.get("type") == "Polygon":
            coords = geom.get("coordinates") or []
            # IGN returns a flat linear ring [[lng,lat],...] instead of GeoJSON [[[lng,lat],...]]
            if coords and isinstance(coords[0], list) and not isinstance(coords[0][0], list):
                ring = list(coords)
                if ring[0] != ring[-1]:
                    ring.append(ring[0])
                geom = {"type": "Polygon", "coordinates": [ring]}
        regions_out.append(
            {
                "id": r["id"],
                "title": r["title"],
                "lat": r["lat"],
                "lng": r["lng"],
                "parent_region_id": r.get("parentRegionId"),
                "parent_title": parent["title"] if parent else None,
                "region_path": " / ".join(path),
                "depth": len(path) - 1,
                "map_id": r.get("mapId"),
                "map_slug": r.get("mapSlug"),
                "geometry": geom,
            }
        )
    (out / "regions.json").write_text(json.dumps(regions_out))

    markers_out = []
    for m in markers_raw:
        t = types_by.get(m["typeSlug"], {})
        parent = types_by.get(t.get("parentTypeSlug") or "", {})
        region = reg_by_id.get(m.get("regionId"))
        path = region_path(region, reg_by_id) if region else []
        wiki = m.get("wikiPage")
        markers_out.append(
            {
                "id": m["markerSlug"],
                "full_id": m["id"],
                "mapgenie_location_id": m["mapGenieLocationId"],
                "category": t.get("typeName"),
                "category_slug": m["typeSlug"],
                "parent_category": parent.get("typeName"),
                "section": section_for(t, types_by, sections) if t else None,
                "title": m["markerName"],
                "description": None,
                "wiki_page": wiki,
                "wiki_url": (WIKI_BASE + wiki) if wiki else None,
                "x": m["lng"],
                "y": m["lat"],
                "lng": m["lng"],
                "lat": m["lat"],
                "region_id": m.get("regionId"),
                "region": region["title"] if region else None,
                "parent_region": (
                    reg_by_id.get(region.get("parentRegionId")) or {}
                ).get("title")
                if region and region.get("parentRegionId")
                else None,
                "region_path": " / ".join(path) if path else None,
                "icon_slug": m.get("iconSlug"),
                "checklist_task_id": m.get("checklistTaskId"),
                "ign_url": MAP_BASE + str(m["markerSlug"]),
            }
        )

    section_order = {"Locations": 0, "Collections": 1, "Activities": 2}
    markers_out.sort(
        key=lambda r: (
            section_order.get(r["section"], 9),
            r["parent_category"] or "",
            r["category"] or "",
            r["id"],
        )
    )
    (out / "markers.json").write_text(
        json.dumps(markers_out, indent=2, ensure_ascii=False)
    )

    csv_fields = [
        "id",
        "category",
        "title",
        "description",
        "x",
        "y",
        "region",
        "parent_region",
        "region_path",
        "region_id",
        "parent_category",
        "section",
        "category_slug",
        "wiki_page",
        "wiki_url",
        "icon_slug",
        "lat",
        "lng",
        "mapgenie_location_id",
        "checklist_task_id",
        "full_id",
        "ign_url",
    ]
    with (out / "markers.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        w.writeheader()
        for rec in markers_out:
            w.writerow(rec)

    print(
        f"Wrote {len(markers_out)} markers, {len(regions_out)} regions, "
        f"{len(categories)} category rows to {out}"
    )


if __name__ == "__main__":
    main()
