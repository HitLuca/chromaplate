"""Remove double edges / overlaps from an SVG made of stacked, overlapping layers.

usage: uv run scripts/clean_svg.py data/02_traced.svg data/03_cleaned.svg [--palette '#hex,#hex'] [--merge-distance 40]

Stacked-layer SVGs paint later paths over earlier ones, so every shape is covered twice and edges double up.
Here each path keeps only what is actually visible (its shape minus everything painted above it), shading
variants are snapped to the real colours, and the result is one <path> per island - no overlaps.
Also importable: clean(src, dst, ...).
"""
import argparse
import functools
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from shapely import make_valid
from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree
from svgpathtools import parse_path

from common import SVG_NS, dist2, hex2rgb, pick_palette


SIMPLIFY = 0.05  # SVG units; under 0.01 mm on a 200 mm print of a 1500 px trace


def _flatten(d):
    res = []
    for sp in parse_path(d).continuous_subpaths():
        pts = []
        for seg in sp:
            n = 1 if seg.__class__.__name__ == "Line" else max(6, int(seg.length() / 1.5))
            pts += [(seg.point(t / n).real, seg.point(t / n).imag) for t in range(n)]
        if len(pts) >= 3:
            res.append(pts)
    return res


def path_d(p):
    return " ".join("M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in list(r.coords)[:-1]) + " Z"
                    for r in [p.exterior, *p.interiors])


def write_svg(dst, geoms, root, min_area=0.01):
    """One <path> per island of {fill: geometry}, on the canvas of the source SVG root. Returns the island count."""
    W, H = root.get("width"), root.get("height")
    VB = root.get("viewBox")
    if not VB:
        w, h = (float(re.match(r"[\d.]+", v).group()) for v in (W, H))
        VB = f"0 0 {w} {h}"
    body = [f'<path fill="{fill}" fill-rule="evenodd" d="{path_d(p)}"/>'
            for fill, g in geoms.items() for p in getattr(g, "geoms", [g])
            if p.geom_type == "Polygon" and p.area >= min_area]
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    size = f' width="{W}" height="{H}"' if W and H else ""
    with open(dst, "w") as f:
        f.write(f'<svg xmlns="http://www.w3.org/2000/svg"{size} viewBox="{VB}">\n' + "\n".join(body) + "\n</svg>\n")
    return len(body)


def read_layers(root, fill_of=lambda p: p.get("fill", "#000000").lower()):
    """[(fill, geometry)] in paint order; each path is even-odd (ring inside ring = hole)."""
    return [(fill_of(p), functools.reduce(lambda x, y: x.symmetric_difference(y),
                                          [make_valid(Polygon(r)) for r in _flatten(p.get("d"))]))
            for p in root.iter(SVG_NS + "path")]


def clean(src, dst, palette=None, merge_distance=40, min_share=0.0005, min_area=1.0, verbose=True, clip=None):
    """clip: optional shapely geometry (SVG coordinates); everything outside it is dropped. Used to restore real
    holes that stacked tracing fills in."""
    root = ET.parse(src).getroot()

    # gradient fills -> mean of their stops (a mesh can't carry gradients anyway)
    grad = {}
    for g in root.iter():
        if g.tag in (SVG_NS + "linearGradient", SVG_NS + "radialGradient"):
            cols = [hex2rgb(s.get("stop-color")) for s in g.iter(SVG_NS + "stop")]
            grad[g.get("id")] = "#%02x%02x%02x" % tuple(round(sum(c[i] for c in cols) / len(cols)) for i in range(3))

    def fill_of(p):
        m = re.match(r"url\(#(.+)\)", p.get("fill"))
        return (grad[m.group(1)] if m else p.get("fill")).lower()

    # Flattening oversamples short curves, and every later step pays per vertex. Simplify before the subtraction below:
    # done per colour afterwards, neighbours stop sharing borders and overlap.
    layers = [(h, make_valid(g.simplify(SIMPLIFY))) for h, g in read_layers(root, fill_of)]  # paint order

    # visible part of each layer = shape minus the layers painted after it. Only layers that actually touch it can
    # matter, so subtract just those: a running union of everything above is quadratic and stalls on noisy input.
    geoms = [g for _, g in layers]
    tree = STRtree(geoms)
    vis = []
    for i, (hexc, g) in enumerate(layers):
        later = [geoms[j] for j in tree.query(g, predicate="intersects") if j > i]
        vis.append((hexc, g.difference(unary_union(later)) if later else g))
    if clip is not None:
        vis = [(h, g.intersection(clip)) for h, g in vis]

    area = {}
    for h, g in vis:
        area[h] = area.get(h, 0) + g.area
    total = sum(area.values())
    palette = [c.strip().lower() for c in palette] if palette else pick_palette(area, merge_distance, min_share)
    merged = {p: [] for p in palette}
    variants = {p: set() for p in palette}
    for h, g in vis:
        p = min(palette, key=lambda q: dist2(h, q))
        merged[p].append(g)
        variants[p].add(h)
    if verbose:
        for p in palette:
            print(f"  {p}  {100 * sum(g.area for g in merged[p]) / total:5.1f}% of area  <- {', '.join(sorted(variants[p] - {p})) or 'no variants'}")

    islands = write_svg(dst, {c: unary_union(gs).buffer(0) for c, gs in merged.items()}, root, min_area)
    if verbose:
        print(f"{islands} islands in {len(merged)} colours -> {dst}")
    return palette


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--palette", help="comma-separated #hex colours to keep; default: detected from the artwork")
    ap.add_argument("--merge-distance", type=float, default=40,
                    help="RGB distance under which two colours count as one (shading variants of the same colour)")
    ap.add_argument("--min-share", type=float, default=0.0005,
                    help="colours covering less than this share of the artwork never become palette entries")
    ap.add_argument("--min-area", type=float, default=1.0, help="drop islands smaller than this (SVG px^2)")
    a = ap.parse_args()
    clean(a.src, a.dst, a.palette.split(",") if a.palette else None, a.merge_distance, a.min_share, a.min_area)
