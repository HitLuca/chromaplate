"""Split a single-colour-blind STL into one STL per colour, using the cleaned SVG as the colour map.

usage: uv run scripts/split_stl.py data/03_cleaned.svg data/04_cleaned.stl out/parts [--base out/base.stl]

Every triangle goes to the colour island it sits in (wall triangles are probed 0.02 mm inside their own
island). With --base, all parts are lifted by the base thickness and the base is added to the --base-colour part.
"""
import argparse
import os

import numpy as np
import shapely
import trimesh
from shapely.geometry import Point

import sys

from common import colour_name, load_colours, luminance, svg_to_mm

ap = argparse.ArgumentParser()
ap.add_argument("svg"); ap.add_argument("stl"); ap.add_argument("outdir")
ap.add_argument("--base", help="base STL (z from 0) to merge into the black part")
ap.add_argument("--base-colour", default="auto", help="colour part that receives the base: 'auto' = darkest, or #hex")
a = ap.parse_args()
os.makedirs(a.outdir, exist_ok=True)

m = trimesh.load(a.stl, process=False)
col = svg_to_mm(load_colours(a.svg), m.bounds)
names = list(col)
base_c = min(col, key=luminance) if a.base_colour == "auto" else a.base_colour.lower()
if a.base and base_c not in col:
    sys.exit(f"--base-colour {base_c} is not in the artwork; colours are: {', '.join(col)}")
label = {}
for k in sorted(col, key=lambda k: -col[k].area):
    label[k] = colour_name(k, label.values())

# probe point per triangle: centroid; walls are nudged against their outward normal
n = m.face_normals
wall = np.abs(n[:, 2]) < 0.5
probe = m.triangles_center[:, :2] - n[:, :2] * 0.02 * wall[:, None]
owner = np.full(len(m.faces), -1)
for i, k in enumerate(names):
    owner[(owner < 0) & shapely.contains_xy(col[k], probe[:, 0], probe[:, 1])] = i
for j in np.nonzero(owner < 0)[0]:  # boundary slivers: nearest colour wins
    owner[j] = min(range(len(names)), key=lambda i: col[names[i]].distance(Point(probe[j])))

lift = 0.0
base = None
if a.base:
    base = trimesh.load(a.base, process=False)
    lift = base.bounds[1][2] - base.bounds[0][2]

for i, k in enumerate(names):
    part = m.submesh([np.nonzero(owner == i)[0]], append=True)
    part.apply_translation([0, 0, lift])
    if base is not None and k == base_c:
        part = trimesh.util.concatenate([part, base])
    fn = os.path.join(a.outdir, label[k] + ".stl")
    part.export(fn)
    print(f"{k} {len(part.faces):7d} faces, z {part.bounds[0][2]:.2f}..{part.bounds[1][2]:.2f} -> {fn}")
