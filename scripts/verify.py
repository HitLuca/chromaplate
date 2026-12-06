"""Check a finished build against its source SVG. Exit code 1 if anything fails.

usage: uv run scripts/verify.py out/direct

Re-reads the STLs (does not trust build.py) and checks:
  1 every part is closed: each edge is shared by an even number of faces (no open edges, no cracks);
    the base-colour part is two shells touching at z=base, which is why it is not a single manifold
  2 each colour's top-face footprint matches the SVG area
  3 colours do not overlap each other
  4 the base covers exactly the printed elements (bottom area == sum of colour areas)
  5 a top-down raster of the parts matches a raster of the SVG geometry (checks scale, centring, flip)
"""
import json
import os
import sys
import xml.etree.ElementTree as ET

import numpy as np
import shapely
import trimesh
from PIL import Image, ImageChops, ImageDraw

from common import hex2rgb, load_colours

out = sys.argv[1]
man = json.load(open(os.path.join(out, "manifest.json")))
man["svg"] = os.path.normpath(os.path.join(out, man["svg"]))  # relative to the manifest (an absolute path passes through)
s, (cx, cy) = man["mm_per_unit"], man["svg_centre"]
t, h = man["base_thickness"], man["colour_height"]
ofs = man.get("offset", 0)
full = load_colours(man["svg"])
keep = set(man.get("keep_colours", [man["base_colour"]] if t > 0 else []))  # colours build printed full size
if ofs:
    # match build: kept colours stay full size, so a glue-on gives up the whole offset against them and half
    # against another glue-on
    d = ofs / (2 * s)
    fixed = shapely.union_all([g for k, g in full.items() if k in keep])
    svg = {}
    for k, g in full.items():
        if k in keep:
            svg[k] = g
            continue
        others = shapely.union_all([w for j, w in full.items() if j != k and j not in keep])
        svg[k] = g.difference(fixed.buffer(2 * d))
        if not others.is_empty:
            svg[k] = svg[k].difference(others.buffer(d))
else:
    svg = full
svg_area = {k: g.area * s * s for k, g in svg.items()}
top = t + h
fails = []


def check(ok, label, detail):
    print(f"  [{'ok' if ok else 'FAIL'}] {label}: {detail}")
    if not ok:
        fails.append(label)


def faces_at(mesh, z, up=True):
    tri = mesh.triangles
    sel = (np.abs(tri[:, :, 2] - z) < 1e-6).all(1) & ((mesh.face_normals[:, 2] > 0.5) if up else (mesh.face_normals[:, 2] < -0.5))
    return shapely.union_all(shapely.polygons(tri[sel][:, :, :2]))


foot, base_bottom = {}, None
print(f"{len(man['parts'])} parts, {man['size_mm'][0]} x {man['size_mm'][1]} mm, colour {h} mm on base {t} mm")
for p in man["parts"]:
    m = trimesh.load(os.path.join(out, p["file"]), process=True)
    foot[p["hex"]] = faces_at(m, top)
    if p["has_base"]:
        base_bottom = faces_at(m, 0, up=False)
    e = m.edges_sorted.astype(np.int64)
    _, cnt = np.unique(e[:, 0] * len(m.vertices) + e[:, 1], return_counts=True)  # far faster than unique(axis=0)
    check((cnt >= 2).all() and (cnt % 2 == 0).all(), f"{p['name']} closed", f"{len(m.faces)} faces, {(cnt < 2).sum()} open edges, {(cnt % 2).sum()} odd edges")
    want = svg_area[p["hex"]]
    check(abs(foot[p["hex"]].area - want) / want < 0.005, f"{p['name']} area",
          f"{foot[p['hex']].area:.1f} mm2 vs svg {want:.1f} ({100 * (foot[p['hex']].area / want - 1):+.3f}%)")

keys = list(foot)
worst = max((foot[a].intersection(foot[b]).area for i, a in enumerate(keys) for b in keys[i + 1:]), default=0)
check(worst < 0.5, "colours overlap", f"worst pair {worst:.4f} mm2")
if base_bottom is not None:
    tot = shapely.union_all(list(full.values())).area * s * s  # base is full size; colour caps may be inset
    check(abs(base_bottom.area - tot) / tot < 0.001, "base footprint",
          f"{base_bottom.area:.1f} mm2 vs artwork {tot:.1f} ({100 * (base_bottom.area / tot - 1):+.3f}%)")

# raster comparison in SVG pixel space (mesh mm -> svg units with the manifest's scale/centre)
vb = [float(v) for v in ET.parse(man["svg"]).getroot().get("viewBox").split()]
W, H = int(vb[2]), int(vb[3])


def raster(shapes, to_px):
    """shapes: {hex: geometry}; holes are cut per colour so neighbours inside a hole survive"""
    img = Image.new("RGB", (W, H), "white")
    for c, g in shapes.items():
        mask = Image.new("L", (W, H), 0)
        for poly in getattr(g, "geoms", [g]):  # own mask per polygon: a same-colour island inside another's hole must survive
            pm = Image.new("L", (W, H), 0)
            d = ImageDraw.Draw(pm)
            d.polygon([to_px(x, y) for x, y in poly.exterior.coords], fill=255)
            for r in poly.interiors:
                d.polygon([to_px(x, y) for x, y in r.coords], fill=0)
            mask = ImageChops.lighter(mask, pm)
        img.paste(tuple(hex2rgb(c)), mask=mask)
    return np.asarray(img).astype(int)


truth = raster(svg, lambda x, y: (x - vb[0], y - vb[1]))
img = raster(foot, lambda x, y: (x / s + cx - vb[0], cy - y / s - vb[1]))
bad = (np.abs(img - truth).sum(2) > 60)
# edge pixels differ only by anti-aliasing: ignore a 1px ring around colour boundaries in the truth image
edge = np.zeros_like(bad)
for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
    edge |= (np.abs(truth - np.roll(truth, (dy, dx), (0, 1))).sum(2) > 60)
real = bad & ~edge
check(real.mean() < 0.001, "raster vs svg", f"{100 * real.mean():.4f}% of pixels differ away from edges ({100 * bad.mean():.2f}% incl. anti-aliased edges)")
Image.fromarray(np.where(real[..., None], [255, 0, 0], img).astype("uint8")).save(os.path.join(out, "verify.png"))
print("PASS" if not fails else f"FAILED: {', '.join(fails)}")
sys.exit(1 if fails else 0)
