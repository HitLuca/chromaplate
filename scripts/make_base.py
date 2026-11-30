"""Build a flat base that covers only the printed elements.

usage: uv run scripts/make_base.py data/03_cleaned.svg data/04_cleaned.stl out/base.stl [--thickness 0.6]

Footprint = union of every colour island in the SVG (gaps/holes in the artwork stay open), fitted onto the
STL's XY bounds. The base spans z = 0 .. thickness; split_stl.py lifts the colour parts on top of it.
"""
import argparse

import trimesh
from shapely.ops import unary_union

from common import load_colours, svg_to_mm

ap = argparse.ArgumentParser()
ap.add_argument("svg"); ap.add_argument("stl"); ap.add_argument("dst")
ap.add_argument("--thickness", type=float, default=0.6, help="mm")
ap.add_argument("--close", type=float, default=0.01,
                help="mm; grow-then-shrink to heal points where islands only touch corner to corner (else the base is non-manifold)")
ap.add_argument("--grow", type=float, default=0.0, help="mm to expand the footprint (0 = exactly the artwork)")
a = ap.parse_args()

mesh = trimesh.load(a.stl, process=False)
foot = unary_union(list(svg_to_mm(load_colours(a.svg), mesh.bounds).values()))
foot = foot.buffer(a.close).buffer(-a.close).buffer(a.grow)
parts = [foot] if foot.geom_type == "Polygon" else list(foot.geoms)
base = trimesh.util.concatenate([trimesh.creation.extrude_polygon(p, a.thickness) for p in parts])
base = trimesh.Trimesh(base.vertices, base.faces, process=True)  # merge shared vertices
base.export(a.dst)
print(f"base: {len(parts)} piece(s), footprint {foot.area:.1f} mm2, {len(foot.interiors) if foot.geom_type == 'Polygon' else sum(len(p.interiors) for p in parts)} holes, "
      f"z {base.bounds[0][2]:.2f}..{base.bounds[1][2]:.2f}, watertight={base.is_watertight} -> {a.dst}")
