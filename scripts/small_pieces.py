"""Find pieces too small to print on their own and glue, and show what merging them into a neighbour would give.

usage: uv run scripts/small_pieces.py out/x/traced.svg out/x/check [--height 200 | --width 165] [--min-piece 2]

A piece is too small when its widest spot, at the printed size, is under --min-piece mm. Writes <outdir>/flagged.svg
(the artwork with those pieces marked) and <outdir>/simplified.svg (each one recoloured to the neighbour it shares the
longest border with). The base colour is printed together with the base, so its islands are never flagged.
`build.py --merge-small MM` builds from the same simplified artwork.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter, deque

import shapely
from shapely.ops import unary_union

from clean_svg import path_d, write_svg
from common import colour_name, load_colours, luminance, svg_to_size

TOUCH = 0.05  # SVG units: pieces closer than this share a border


def base_of(geoms, base_colour="auto", base_thickness=0.6):
    """The colour that is printed as one object with the base, or None when there is no base."""
    if base_colour == "none" or base_thickness <= 0:
        return None
    if base_colour == "auto":
        return min(geoms, key=luminance)
    if base_colour.lower() not in geoms:
        sys.exit(f"--base-colour {base_colour} is not in the artwork; colours are: {', '.join(geoms)}")
    return base_colour.lower()


def polygons(g):
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and not p.is_empty]


def too_small(p, limit):
    return p.buffer(-limit / 2).is_empty


def _keep_set(keep):
    return {keep} if isinstance(keep, str) else set(keep or ())


def flagged(geoms, limit, keep):
    keep = _keep_set(keep)
    return [(c, p) for c, g in geoms.items() if c not in keep for p in polygons(g) if too_small(p, limit)]


def merge_small(geoms, limit, keep, base=None):
    """Recolour every too-small piece to the neighbour it borders most. A piece with no neighbour joins the base colour,
    or is dropped when there is no base. limit is in SVG units. keep is the base colour or a set of colours printed
    without gluing, which are left alone."""
    keep = _keep_set(keep)
    if base is None and len(keep) == 1:
        base = next(iter(keep))
    pieces = dict(enumerate((c, p) for c, g in geoms.items() for p in polygons(g)))
    queue = deque(sorted((i for i, (c, p) in pieces.items() if c not in keep and too_small(p, limit)),
                         key=lambda i: pieces[i][1].area))
    uid = len(pieces)
    steps = 4 * uid  # guards against a merge that fails to join and bounces between colours
    while queue and steps:
        steps -= 1
        i = queue.popleft()
        if i not in pieces:
            continue
        colour, p = pieces.pop(i)
        ids = list(pieces)
        hits = shapely.dwithin([pieces[j][1] for j in ids], p, TOUCH) if ids else []
        near = [j for j, hit in zip(ids, hits) if hit and pieces[j][0] != colour]
        grown, border = p.buffer(2 * TOUCH), Counter()
        for j in near:
            border[pieces[j][0]] += grown.intersection(pieces[j][1]).area
        target = max(border, key=border.get) if border else base
        if target is None:
            continue
        joined = [p] + [pieces.pop(j)[1] for j in near if pieces[j][0] == target]
        # mitred: round joins would add points at every corner of a big neighbour on each merge
        closed = unary_union(joined).buffer(TOUCH, join_style="mitre").buffer(-TOUCH, join_style="mitre")
        for q in polygons(closed.simplify(TOUCH / 5)):
            pieces[uid] = (target, q)
            if target not in keep and too_small(q, limit):
                queue.append(uid)
            uid += 1
    out = {}
    for c, p in pieces.values():
        out.setdefault(c, []).append(p)
    return {c: unary_union(ps) for c, ps in out.items()}


def mark(dst, geoms, small, root, radius):
    write_svg(dst, geoms, root)
    marks = []
    for _, p in small:
        x0, y0, x1, y1 = p.bounds
        c = p.centroid
        r = max(radius, 0.75 * max(x1 - x0, y1 - y0))
        marks.append(f'<path fill="#ff00ff" d="{path_d(p)}"/>')
        for colour, width in (("#ffffff", radius / 2), ("#ff00ff", radius / 4)):
            marks.append(f'<circle cx="{c.x:.2f}" cy="{c.y:.2f}" r="{r:.2f}" fill="none" '
                         f'stroke="{colour}" stroke-width="{width:.2f}"/>')
    with open(dst) as f:
        svg = f.read()
    with open(dst, "w") as f:
        f.write(svg.replace("</svg>", "\n".join(marks) + "\n</svg>"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("svg"); ap.add_argument("outdir")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--width", type=float, help="artwork width in mm")
    g.add_argument("--height", type=float, help="artwork height in mm (default 200)")
    ap.add_argument("--min-piece", type=float, default=2, help="mm; narrower pieces are too small")
    ap.add_argument("--base-colour", default="auto", help="'auto' = darkest colour, '#hex', or 'none'")
    ap.add_argument("--base-thickness", type=float, default=0.6, help="mm, 0 = no base")
    ap.add_argument("--print-colours", type=int, default=0,
                    help="how many colours print in one multicolour job (base included); the rest are glue-ons")
    ap.add_argument("--keep-colours",
                    help="comma-separated #hex colours printed full size in the multicolour job (the rest are glue-ons)")
    a = ap.parse_args()
    keep_arg = [c.strip().lower() for c in (a.keep_colours or "").split(",") if c.strip()]
    if a.print_colours < 0:
        sys.exit("--print-colours must be >= 0")
    if a.print_colours and a.keep_colours:
        sys.exit("give --print-colours or --keep-colours, not both")
    if a.keep_colours is not None and not keep_arg:
        sys.exit("--keep-colours needs at least one #rrggbb colour")
    if not all(len(c) == 7 and c[0] == "#" and all(d in "0123456789abcdef" for d in c[1:]) for c in keep_arg):
        sys.exit("--keep-colours must be comma-separated #rrggbb colours")
    geoms = load_colours(a.svg)
    mm_per_unit = svg_to_size(geoms, a.width, None if a.width else (a.height or 200))[1]
    limit = a.min_piece / mm_per_unit
    base = base_of(geoms, a.base_colour, a.base_thickness)
    keep = {base} if base else set()
    if keep_arg:
        keep |= set(keep_arg)
    elif a.print_colours:
        rest = [c for c in sorted(geoms, key=lambda c: -geoms[c].area) if c not in keep]
        keep |= set(rest[:max(0, a.print_colours - len(keep))])
    small = flagged(geoms, limit, keep)
    total = sum(len(polygons(g)) for c, g in geoms.items() if c not in keep)
    merged = merge_small(geoms, limit, keep, base)
    root = ET.parse(a.svg).getroot()
    os.makedirs(a.outdir, exist_ok=True)
    mark(os.path.join(a.outdir, "flagged.svg"), geoms, small, root, 2 / mm_per_unit)
    write_svg(os.path.join(a.outdir, "simplified.svg"), merged, root)
    names = {}
    for c in geoms:
        names[c] = colour_name(c, names.values())
    for c, n in Counter(c for c, _ in small).most_common():
        print(f"  {c} {names[c]}: {n}")
    print(f"flagged: {len(small)} of {total} glued pieces are narrower than {a.min_piece} mm")
    print(f"after merging: {sum(len(polygons(g)) for c, g in merged.items() if c not in keep)} glued pieces")


if __name__ == "__main__":
    main()
