"""Angled 3D picture of a finished build: every STL part in one shaded isometric view.

usage: uv run scripts/preview.py out/quickstart [preview.png]
"""
import argparse
import json
import os

import numpy as np
import trimesh
from PIL import Image, ImageDraw

from common import hex2rgb


def render(build_dir, out=None, size=(1200, 900), azimuth=35, elevation=52):
    out = out or os.path.join(build_dir, "preview.png")
    man = json.load(open(os.path.join(build_dir, "manifest.json")))
    tris, cols = [], []
    for part in man["parts"]:
        mesh = trimesh.load(os.path.join(build_dir, part["file"]), process=False)
        t = np.asarray(mesh.triangles, dtype=np.float64)
        if len(t):
            tris.append(t)
            cols.append(np.tile(hex2rgb(part["hex"]), (len(t), 1)))
    if not tris:
        raise SystemExit(f"{build_dir}: no STL parts to render")
    tris, cols = np.concatenate(tris), np.concatenate(cols)
    v = tris - (tris.reshape(-1, 3).min(0) + tris.reshape(-1, 3).max(0)) / 2

    # flat shading from the model-space normals with a fixed light
    n = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    light = np.array([0.35, -0.45, 0.82])
    light /= np.linalg.norm(light)
    shade = 0.55 + 0.45 * np.clip(n @ light, 0, 1)

    a, e = np.radians(azimuth), np.radians(elevation)
    ca, sa, ce, se = np.cos(a), np.sin(a), np.cos(e), np.sin(e)
    x = ca * v[:, :, 0] - sa * v[:, :, 1]
    y = sa * v[:, :, 0] + ca * v[:, :, 1]
    z = v[:, :, 2]
    sx = x
    sy = ce * y + se * z
    depth = ce * z - se * y  # larger = nearer the camera

    W, H = size
    pad = 40
    s = min((W - 2 * pad) / max(sx.max() - sx.min(), 1e-9),
            (H - 2 * pad) / max(sy.max() - sy.min(), 1e-9))
    X = (sx - (sx.min() + sx.max()) / 2) * s + W / 2
    Y = H / 2 - (sy - (sy.min() + sy.max()) / 2) * s
    # front faces only, far -> near by the farthest vertex: centroid order lets the big base triangles paint
    # over the parts sitting on them
    area2 = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (X[:, 2] - X[:, 0]) * (Y[:, 1] - Y[:, 0])
    front = np.nonzero(area2 < 0)[0]
    order = front[np.argsort(depth[front].min(1))]
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    rgb = np.clip(cols * shade[:, None], 0, 255).astype(int)
    for i in order:
        draw.polygon(list(zip(X[i], Y[i])), fill=tuple(rgb[i]))
    img.save(out)
    print(f"{out} ({len(tris)} triangles)")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("build_dir")
    ap.add_argument("out", nargs="?")
    a = ap.parse_args()
    render(a.build_dir, a.out)
