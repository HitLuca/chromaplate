"""Build the multi-colour print straight from the cleaned SVG: one watertight STL per colour + a base.

usage: uv run scripts/build.py data/03_cleaned.svg out [--height 200 | --width 165] [--base-thickness 0.6]

Each colour's islands are extruded to --colour-height, sitting on a base that covers only the printed
elements. The base goes into the --base-colour part (as a second shell under its islands) (default: the darkest colour). Writes
out/<colour name>.stl and out/manifest.json (read by verify.py).
"""
import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET

import shapely
import trimesh
from shapely.ops import unary_union

from clean_svg import write_svg
from common import colour_name, load_colours, svg_to_size
from small_pieces import base_of, merge_small

ap = argparse.ArgumentParser()
ap.add_argument("svg"); ap.add_argument("outdir")
g = ap.add_mutually_exclusive_group()
g.add_argument("--width", type=float, help="artwork width in mm")
g.add_argument("--height", type=float, help="artwork height in mm (default 200)")
ap.add_argument("--colour-height", type=float, default=0.6, help="mm, thickness of the coloured layer")
ap.add_argument("--base-thickness", type=float, default=0.6, help="mm, 0 = no base")
ap.add_argument("--base-colour", default="auto", help="'auto' = darkest colour, '#hex', or 'none'")
ap.add_argument("--close", type=float, default=0.01,
                help="mm; grow-then-shrink that heals corner-to-corner touches (else meshes are non-manifold)")
ap.add_argument("--offset", type=float, default=0,
                help="mm; total clearance for the colours that are printed separately and glued on. Bare outer "
                     "edges stay put; the kept colours and the base stay full size")
ap.add_argument("--print-colours", type=int, default=0,
                help="how many colours the printer prints in one job, the base colour included; the rest get "
                     "--offset and are glued on later. 0 = only the base colour")
ap.add_argument("--keep-colours",
                help="comma-separated #hex colours to print full size instead of the N largest; the rest get "
                     "--offset. The base colour is always kept")
ap.add_argument("--merge-small", type=float, default=0,
                help="mm; recolour pieces narrower than this into a neighbour (see small_pieces.py), 0 = keep all")
a = ap.parse_args()
os.makedirs(a.outdir, exist_ok=True)
t, h = a.base_thickness, a.colour_height
if a.offset < 0:
    sys.exit("--offset must be >= 0 (it only shrinks parts for gluing)")
if a.print_colours < 0:
    sys.exit("--print-colours must be >= 0")
if a.print_colours and a.keep_colours:
    sys.exit("give --print-colours or --keep-colours, not both")
keep_arg = [c.strip().lower() for c in (a.keep_colours or "").split(",") if c.strip()]
if a.keep_colours is not None and not keep_arg:
    sys.exit("--keep-colours needs at least one #rrggbb colour")
if not all(len(c) == 7 and c[0] == "#" and all(d in "0123456789abcdef" for d in c[1:]) for c in keep_arg):
    sys.exit("--keep-colours must be comma-separated #rrggbb colours")
if a.base_colour == "none":
    t = 0

height = None if a.width else (a.height or 200)


def kept(geoms, base_c, t):
    # colours printed at full size in the multicolour job; the rest are glue-ons that give way to --offset
    keep = {base_c} if t > 0 else set()
    if keep_arg:
        keep |= set(keep_arg)
    elif a.print_colours:
        rest = [k for k in sorted(geoms, key=lambda k: -geoms[k].area) if k not in keep]
        keep |= set(rest[:max(0, a.print_colours - len(keep))])
    return keep


if a.merge_small > 0:
    # the simplified artwork becomes the build's source, so verify.py checks the parts against what was really built
    art = load_colours(a.svg)
    limit = a.merge_small / svg_to_size(art, a.width, height)[1]
    root = ET.parse(a.svg).getroot()
    a.svg = os.path.join(a.outdir, "simplified.svg")
    base_c = base_of(art, a.base_colour, t)
    write_svg(a.svg, merge_small(art, limit, kept(art, base_c, t), base_c), root)
geoms, s, centre = svg_to_size(load_colours(a.svg), a.width, height)
GRID = 1e-4  # mm. STL stores float32: vertices closer than ~1e-5 mm collapse on export and break the seams, so snap to a grid
snap = lambda g: shapely.set_precision(g, GRID)
geoms = {k: snap(v.buffer(a.close).buffer(-a.close)) for k, v in geoms.items()}
geoms = {k: v for k, v in geoms.items() if not v.is_empty}

base_c = base_of(geoms, a.base_colour)
keep = kept(geoms, base_c, t)
unknown = set(keep_arg) - set(geoms)
if unknown:
    print(f"warning: --keep-colours names colours not in the artwork: {', '.join(sorted(unknown))}", file=sys.stderr)

foot = snap(unary_union(list(geoms.values())).buffer(a.close).buffer(-a.close))
if a.offset:
    # --offset is the total clearance between two parts. Kept colours and the base plate stay full size, so a
    # glue-on gives up the whole offset against them and half against another glue-on.
    d = a.offset / 2
    fixed = unary_union([w for j, w in geoms.items() if j in keep])
    moved = {}
    for k, v in geoms.items():
        if k in keep:
            continue
        other = unary_union([w for j, w in geoms.items() if j != k and j not in keep])
        moved[k] = v.difference(fixed.buffer(2 * d))
        if not other.is_empty:
            moved[k] = moved[k].difference(other.buffer(d))
    gone = [k for k, v in moved.items() if v.is_empty]
    if gone:
        print(f"warning: --offset {a.offset} mm removed every island of {', '.join(gone)}", file=sys.stderr)
    geoms = {**{k: v for k, v in geoms.items() if k in keep},
             **{k: snap(v) for k, v in moved.items() if not v.is_empty}}
    if not geoms:
        sys.exit(f"--offset {a.offset} mm removed every colour")
    if base_c is None:
        foot = snap(unary_union(list(geoms.values())).buffer(a.close).buffer(-a.close))


def prisms(geom, z0, z1):
    ps = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    m = trimesh.util.concatenate([trimesh.creation.extrude_polygon(p, z1 - z0) for p in ps if p.area > 0])
    m.apply_translation([0, 0, z0])
    return trimesh.Trimesh(m.vertices, m.faces, process=True)


names = {}
for k in sorted(geoms, key=lambda k: -geoms[k].area):
    names[k] = colour_name(k, names.values())

parts = []
for k, geom in sorted(geoms.items(), key=lambda kv: (kv[0] not in keep, -kv[1].area)):
    if k == base_c and t > 0:
        # base colour: base footprint (0..t) and the islands stacked on it (t..t+h) as two closed shells touching at z=t.
        # Not a boolean union: coplanar/coincident faces make booleans leave sliver faces that crack when STL rounds to
        # float32. Two clean extrusions survive the round-trip, and slicers merge touching shells of one object.
        mesh = trimesh.util.concatenate([prisms(foot, 0, t), prisms(geom, t, t + h)])
    else:
        mesh = prisms(geom, t, t + h)
    fn = f"{'multicolour' if k in keep else 'glued'}-{names[k]}.stl"
    mesh.export(os.path.join(a.outdir, fn))
    parts.append({"name": names[k], "hex": k, "file": fn, "glued": k not in keep,
                  "area_mm2": round(geom.area, 2), "has_base": k == base_c and t > 0,
                  "z": [round(float(mesh.bounds[0][2]), 3), round(float(mesh.bounds[1][2]), 3)]})
    print(f"{k} {names[k]:11s} {len(mesh.faces):7d} faces  z {parts[-1]['z'][0]}..{parts[-1]['z'][1]}")

x0, y0, x1, y1 = foot.bounds
# svg path is stored relative to the manifest so the project folder can be moved
json.dump({"svg": os.path.relpath(a.svg, a.outdir), "mm_per_unit": s, "svg_centre": centre, "size_mm": [round(x1 - x0, 2), round(y1 - y0, 2)],
           "colour_height": h, "base_thickness": t, "offset": a.offset, "print_colours": a.print_colours,
           "keep_colours": sorted(keep), "base_colour": base_c,
           "footprint_mm2": round(foot.area, 2), "parts": parts},
          open(os.path.join(a.outdir, "manifest.json"), "w"), indent=1)
print(f"{x1 - x0:.1f} x {y1 - y0:.1f} mm, base {t} mm ({'merged into ' + names[base_c] if base_c and t else 'none'}) -> {a.outdir}/")
