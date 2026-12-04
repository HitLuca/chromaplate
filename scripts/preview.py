"""Angled 3D picture of a finished build: every STL part in one shaded isometric view.

usage: uv run scripts/preview.py out/quickstart [preview.png]
"""
import argparse
import json
import os

import numpy as np
import trimesh
from PIL import Image

from common import hex2rgb


def zbuffer(X, Y, depth, rgb, W, H, chunk=2_000_000):
    """Rasterise front faces with a per-pixel depth test (sorting whole triangles lets big ones cover nearer parts)."""
    dx1, dy1 = X[:, 1] - X[:, 0], Y[:, 1] - Y[:, 0]
    dx2, dy2 = X[:, 2] - X[:, 0], Y[:, 2] - Y[:, 0]
    area2 = dx1 * dy2 - dx2 * dy1
    # pixel i has its centre at i + 0.5
    x0 = np.clip(np.ceil(X.min(1) - 0.5), 0, W).astype(int)
    y0 = np.clip(np.ceil(Y.min(1) - 0.5), 0, H).astype(int)
    w = np.clip(np.floor(X.max(1) - 0.5) + 1, 0, W).astype(int) - x0
    h = np.clip(np.floor(Y.max(1) - 0.5) + 1, 0, H).astype(int) - y0
    keep = np.nonzero((area2 < 0) & (w > 0) & (h > 0))[0]
    count = w[keep] * h[keep]
    zb = np.full(W * H, -np.inf)
    img = np.full((W * H, 3), 255, np.uint8)
    for group in np.split(keep, np.nonzero(np.diff(np.cumsum(count) // chunk))[0] + 1):
        n = w[group] * h[group]
        t = np.repeat(group, n)  # one entry per candidate pixel of each triangle's bounding box
        k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        px, py = x0[t] + k % w[t], y0[t] + k // w[t]
        qx, qy = px + 0.5 - X[t, 0], py + 0.5 - Y[t, 0]
        b1 = (qx * dy2[t] - dx2[t] * qy) / area2[t]
        b2 = (dx1[t] * qy - qx * dy1[t]) / area2[t]
        inside = (b1 >= -1e-9) & (b2 >= -1e-9) & (b1 + b2 <= 1 + 1e-9)
        t, b1, b2, pix = t[inside], b1[inside], b2[inside], (py * W + px)[inside]
        z = depth[t, 0] * (1 - b1 - b2) + depth[t, 1] * b1 + depth[t, 2] * b2
        before = zb[pix]
        np.maximum.at(zb, pix, z)
        win = (z > before) & (z == zb[pix])
        img[pix[win]] = rgb[t[win]]
    return img.reshape(H, W, 3)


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

    ss = 2  # supersampling for anti-aliased edges
    W, H = size[0] * ss, size[1] * ss
    pad = 40 * ss
    s = min((W - 2 * pad) / max(sx.max() - sx.min(), 1e-9),
            (H - 2 * pad) / max(sy.max() - sy.min(), 1e-9))
    X = (sx - (sx.min() + sx.max()) / 2) * s + W / 2
    Y = H / 2 - (sy - (sy.min() + sy.max()) / 2) * s
    rgb = np.clip(cols * shade[:, None], 0, 255).astype(np.uint8)
    img = Image.fromarray(zbuffer(X, Y, depth, rgb, W, H)).resize(size, Image.LANCZOS)
    img.save(out)
    print(f"{out} ({len(tris)} triangles)")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("build_dir")
    ap.add_argument("out", nargs="?")
    a = ap.parse_args()
    render(a.build_dir, a.out)
