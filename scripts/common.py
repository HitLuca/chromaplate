"""Shared helpers: read cleaned.svg as per-colour geometry and map it onto an STL's mm space."""
import functools
import re
import xml.etree.ElementTree as ET

import trimesh
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

SVG_NS = "{http://www.w3.org/2000/svg}"


def load_colours(svg_path):
    """{'#rrggbb': geometry} in SVG units. Each path is 'M x y L ... Z' rings, even-odd (ring in ring = hole)."""
    out = {}
    for p in ET.parse(svg_path).getroot().iter(SVG_NS + "path"):
        rings = [[tuple(map(float, m)) for m in re.findall(r"(-?[\d.]+) (-?[\d.]+)", sub)]
                 for sub in p.get("d").split("Z") if sub.strip()]
        g = functools.reduce(lambda a, b: a.symmetric_difference(b), [Polygon(r).buffer(0) for r in rings])
        out.setdefault(p.get("fill").lower(), []).append(g)
    return {k: unary_union(v) for k, v in out.items()}


def svg_to_mm(geoms, stl_bounds):
    """Fit SVG-space geometries onto the STL's XY bounds (uniform scale, Y flipped: SVG y points down).
    Assumes the STL was made from the same artwork, centred, with its bounding box = artwork bounding box."""
    x0, y0, x1, y1 = unary_union(list(geoms.values())).bounds
    (bx0, by0, _), (bx1, by1, _) = stl_bounds
    s = (by1 - by0) / (y1 - y0)
    assert abs((x1 - x0) * s - (bx1 - bx0)) < 0.05, "SVG and STL aspect ratios differ - not the same artwork?"
    m = [s, 0, 0, -s, bx0 - x0 * s, by0 + y1 * s]  # x' = s(x-x0)+bx0 ; y' = by0 + s(y1-y)
    return {k: affinity.affine_transform(g, m) for k, g in geoms.items()}


# ---------------------------------------------------------------- colours
NAMED = {
    "black": (0, 0, 0), "white": (255, 255, 255), "grey": (128, 128, 128), "red": (215, 35, 40),
    "orange": (240, 140, 40), "yellow": (250, 200, 70), "green": (35, 150, 70), "dark_green": (20, 90, 50),
    "light_green": (150, 210, 120), "teal": (0, 140, 140), "blue": (40, 90, 200), "light_blue": (150, 200, 240),
    "navy": (20, 30, 100), "purple": (130, 60, 160), "lavender": (190, 170, 230), "pink": (248, 175, 180),
    "magenta": (210, 40, 140), "brown": (175, 120, 75), "peach": (252, 224, 200), "cream": (250, 240, 200),
    "tan": (210, 180, 140),
}


def hex2rgb(h):
    return [int(h[i:i + 2], 16) for i in (1, 3, 5)]


def dist2(p, q):
    return sum((x - y) ** 2 for x, y in zip(hex2rgb(p), hex2rgb(q)))


def luminance(h):
    r, g, b = hex2rgb(h)
    return 0.299 * r + 0.587 * g + 0.114 * b


def colour_name(h, taken=()):
    """Nearest named colour, made unique with _2, _3 ... when two colours map to the same name."""
    rgb = hex2rgb(h)
    base = min(NAMED, key=lambda n: sum((x - y) ** 2 for x, y in zip(rgb, NAMED[n])))
    name, i = base, 2
    while name in taken:
        name, i = f"{base}_{i}", i + 1
    return name


# ---------------------------------------------------------------- size
def svg_to_size(geoms, width=None, height=None):
    """Scale SVG-space geometries to a real size, centred on the origin, Y flipped (SVG y points down).
    Give width OR height in mm (the other follows the aspect ratio). Returns (geoms_mm, mm_per_unit, (cx, cy))."""
    x0, y0, x1, y1 = unary_union(list(geoms.values())).bounds
    s = width / (x1 - x0) if width else height / (y1 - y0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    m = [s, 0, 0, -s, -s * cx, s * cy]  # x' = s(x-cx) ; y' = s(cy-y)
    return {k: affinity.affine_transform(g, m) for k, g in geoms.items()}, s, (cx, cy)


def pick_palette(area, merge_distance=40, min_share=0.0005, max_colours=None):
    """Palette from {hex: area}: biggest first, skipping colours too small (< min_share of the total) or within
    merge_distance (RGB) of an already chosen one - those are shading variants / anti-aliasing and snap to it."""
    total = sum(area.values())
    pal, pal_rgb = [], []
    d2 = merge_distance ** 2
    for h in sorted(area, key=area.get, reverse=True):
        if area[h] / total < min_share:
            continue
        rgb = hex2rgb(h)
        # ints instead of dist2(h, ...) so a large max_colours stays cheap on detailed images
        if all(sum((x - y) ** 2 for x, y in zip(rgb, p)) > d2 for p in pal_rgb):
            pal.append(h)
            pal_rgb.append(rgb)
    pal = pal or [max(area, key=area.get)]
    return pal[:max_colours] if max_colours else pal
