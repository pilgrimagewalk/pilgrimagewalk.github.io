#!/usr/bin/env python3
"""Convert public Google My Maps KML export into a compact GeoJSON file."""

import json
import math
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Folders to ignore (matched case-insensitively)
EXCLUDE_FOLDERS = {
    "memorials",
    "european marian network",
    "kz camp",
}

# Raw full-resolution KML backup (single file; Git keeps previous versions in history)
BACKUP_KML_PATH = (
    Path(__file__).resolve().parent.parent / "backups" / "pilgrimage-latest.kml"
)

# Simplification tolerance in degrees (~0.0005 deg ≈ 55 m latitude, ~35–40 m in Europe)
# Increase to 0.001 for an even smaller file; decrease to 0.0002 for finer street bends.
SIMPLIFY_TOLERANCE = 0.0005
COORD_DECIMALS = 5


def local(tag: str) -> str:
    """Strip XML namespace from a tag name."""
    return tag.split("}", 1)[1] if "}" in tag else tag


def kml_color_to_hex(kml_color: str) -> str | None:
    """Convert KML aabbggrr color to CSS #rrggbb."""
    c = (kml_color or "").strip().lstrip("#")
    if len(c) == 8:
        rr, gg, bb = c[6:8], c[4:6], c[2:4]
        return f"#{rr}{gg}{bb}".lower()
    if len(c) == 6:
        return f"#{c}".lower()
    return None


def parse_styles(doc: ET.Element) -> dict[str, dict]:
    """Build lookup map from Style / StyleMap ID to color and width."""
    styles: dict[str, dict] = {}
    style_maps: dict[str, str] = {}

    for el in doc:
        tag = local(el.tag)
        el_id = el.attrib.get("id")
        if not el_id:
            continue

        if tag == "Style":
            info: dict = {}
            for child in el:
                ctag = local(child.tag)
                if ctag == "LineStyle":
                    for sub in child:
                        stag = local(sub.tag)
                        if stag == "color" and sub.text:
                            hx = kml_color_to_hex(sub.text)
                            if hx:
                                info["lineColor"] = hx
                        elif stag == "width" and sub.text:
                            try:
                                info["lineWidth"] = float(sub.text)
                            except ValueError:
                                pass
                elif ctag == "IconStyle":
                    for sub in child:
                        if local(sub.tag) == "color" and sub.text:
                            hx = kml_color_to_hex(sub.text)
                            if hx:
                                info["iconColor"] = hx
            styles[el_id] = info

        elif tag == "StyleMap":
            for pair in el:
                if local(pair.tag) != "Pair":
                    continue
                key = ""
                url = ""
                for sub in pair:
                    if local(sub.tag) == "key" and sub.text:
                        key = sub.text.strip()
                    elif local(sub.tag) == "styleUrl" and sub.text:
                        url = sub.text.strip().lstrip("#")
                if key == "normal" and url:
                    style_maps[el_id] = url
                    break

    for map_id, target_id in style_maps.items():
        if target_id in styles:
            styles[map_id] = styles[target_id]

    return styles


def fallback_color_from_style_url(style_url: str) -> str | None:
    """Extract hex RGB color from Google My Maps style IDs if needed."""
    m = re.search(r"(?:line|icon-\d+)-([0-9A-Fa-f]{6})", style_url)
    return f"#{m.group(1).lower()}" if m else None


def parse_coords(text: str) -> list[tuple[float, float]]:
    """Parse KML coordinate string 'lon,lat[,alt] ...' into [(lon, lat), ...]."""
    pts: list[tuple[float, float]] = []
    for token in (text or "").split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        try:
            lon = float(parts[0])
            lat = float(parts[1])
            pts.append((lon, lat))
        except ValueError:
            continue
    return pts


def perp_dist_sq(p, a, b) -> float:
    """Squared perpendicular distance from point p to segment a-b."""
    ax, ay = a
    bx, by = b
    px, py = p
    dx = bx - ax
    dy = by - ay
    if dx == 0.0 and dy == 0.0:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return (px - proj_x) ** 2 + (py - proj_y) ** 2


def simplify_dp(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Iterative Douglas-Peucker simplification (safe for very long lines)."""
    n = len(pts)
    if n <= 2 or tol <= 0:
        return pts

    tol_sq = tol * tol
    keep = [False] * n
    keep[0] = True
    keep[-1] = True

    stack = [(0, n - 1)]
    while stack:
        start, end = stack.pop()
        if end - start <= 1:
            continue
        max_d_sq = -1.0
        idx = -1
        a, b = pts[start], pts[end]
        for i in range(start + 1, end):
            d_sq = perp_dist_sq(pts[i], a, b)
            if d_sq > max_d_sq:
                max_d_sq = d_sq
                idx = i
        if max_d_sq > tol_sq and idx != -1:
            keep[idx] = True
            stack.append((start, idx))
            stack.append((idx, end))

    return [pts[i] for i in range(n) if keep[i]]


def round_coord(pt: tuple[float, float]) -> list[float]:
    return [round(pt[0], COORD_DECIMALS), round(pt[1], COORD_DECIMALS)]


def collect_geometries(node: ET.Element):
    """Yield ('Point', coords) or ('LineString', coords) recursively."""
    tag = local(node.tag)
    if tag == "Point":
        for sub in node:
            if local(sub.tag) == "coordinates" and sub.text:
                pts = parse_coords(sub.text)
                if pts:
                    yield ("Point", pts[0])
    elif tag == "LineString":
        for sub in node:
            if local(sub.tag) == "coordinates" and sub.text:
                pts = parse_coords(sub.text)
                if len(pts) >= 2:
                    yield ("LineString", pts)
    elif tag in ("MultiGeometry", "Placemark"):
        for sub in node:
            yield from collect_geometries(sub)


def get_child_text(el: ET.Element, child_name: str) -> str:
    for child in el:
        if local(child.tag) == child_name and child.text:
            return child.text.strip()
    return ""


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: build_route.py <input.kml> <output.geojson>", file=sys.stderr)
        return 1

    in_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])

    tree = ET.parse(in_path)
    root = tree.getroot()

    doc = None
    if local(root.tag) == "Document":
        doc = root
    else:
        for child in root:
            if local(child.tag) == "Document":
                doc = child
                break
    if doc is None:
        print("Error: KML <Document> element not found.", file=sys.stderr)
        return 1

    styles = parse_styles(doc)
    features: list[dict] = []

    raw_line_pts = 0
    kept_line_pts = 0
    line_count = 0
    point_count = 0

    for folder in doc:
        if local(folder.tag) != "Folder":
            continue

        folder_name = get_child_text(folder, "name")
        folder_key = folder_name.lower()

        if folder_key in EXCLUDE_FOLDERS:
            print(f"Skipping folder: {folder_name}")
            continue

        is_directions_layer = folder_key.startswith("directions from")
        print(f"Keeping folder:  {folder_name} (lines only: {is_directions_layer})")

        for pm in folder:
            if local(pm.tag) != "Placemark":
                continue

            name = get_child_text(pm, "name")
            desc = get_child_text(pm, "description")
            style_url = get_child_text(pm, "styleUrl").lstrip("#")
            style = styles.get(style_url, {})

            for geom_type, geom_data in collect_geometries(pm):
                if geom_type == "Point":
                    # Only keep route line from the dynamic "Directions from..." layer
                    if is_directions_layer:
                        continue

                    color = (
                        style.get("iconColor")
                        or fallback_color_from_style_url(style_url)
                        or "#fbc02d"
                    )
                    features.append({
                        "type": "Feature",
                        "properties": {
                            "kind": "point",
                            "folder": folder_name,
                            "name": name,
                            "description": desc,
                            "color": color,
                        },
                        "geometry": {
                            "type": "Point",
                            "coordinates": round_coord(geom_data),
                        },
                    })
                    point_count += 1

                elif geom_type == "LineString":
                    raw_line_pts += len(geom_data)
                    simplified = simplify_dp(geom_data, SIMPLIFY_TOLERANCE)
                    if len(simplified) < 2:
                        continue
                    kept_line_pts += len(simplified)

                    color = (
                        style.get("lineColor")
                        or fallback_color_from_style_url(style_url)
                        or "#0288d1"
                    )
                    width = style.get("lineWidth", 4.0)

                    features.append({
                        "type": "Feature",
                        "properties": {
                            "kind": "line",
                            "folder": folder_name,
                            "name": name,
                            "color": color,
                            "weight": round(max(2.5, min(width, 6.0)), 1),
                        },
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [round_coord(p) for p in simplified],
                        },
                    })
                    line_count += 1

    if not features:
        print("Error: No features extracted — refusing to overwrite output.", file=sys.stderr)
        return 1

    geojson = {"type": "FeatureCollection", "features": features}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(geojson, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    size_kb = out_path.stat().st_size / 1024
    print(
        f"Done: {line_count} lines ({raw_line_pts} -> {kept_line_pts} pts), "
        f"{point_count} pins -> {out_path} ({size_kb:.1f} KB)"
    )

    if in_path.resolve() != BACKUP_KML_PATH.resolve():
        BACKUP_KML_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(in_path, BACKUP_KML_PATH)
        backup_kb = BACKUP_KML_PATH.stat().st_size / 1024
        print(f"Backed up raw KML -> {BACKUP_KML_PATH} ({backup_kb:.1f} KB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())