"""Raster image -> cleaned, non-overlapping SVG. Local replacement for anytosvg.com + clean_svg.py.

usage: uv run scripts/trace.py art.png data/03_cleaned.svg [--palette '#hex,#hex'] [--background auto|none|#hex]

  1. upscale small images and denoise (median filter) so JPEG noise doesn't become shapes
  2. remove the background (real transparency, or the border-connected colour) -> transparent pixels
  3. edge (anti-aliased) pixels take the colour of the nearest flat pixel in space, so no mid-tone halo is traced
     along colour boundaries; palette = detected from the flat pixels, or --palette
  4. vtracer in *stacked* mode with that palette -> <out>.raw.svg
  5. clean_svg.clean(): resolve the stack into non-overlapping islands, clipped to the artwork footprint -> <out>
"""
import argparse
import io
import re
from pathlib import Path

import numpy as np
import vtracer
from PIL import Image, ImageFilter
from scipy import ndimage

import xml.etree.ElementTree as ET

from shapely.ops import unary_union

from clean_svg import clean, read_layers
from common import pick_palette

ap = argparse.ArgumentParser()
ap.add_argument("image"); ap.add_argument("out")
ap.add_argument("--palette", help="comma-separated #hex colours; default: detected")
ap.add_argument("--max-colours", type=int, default=12, help="cap for the detected palette")
ap.add_argument("--min-share", type=float, default=0.001,
                help="a colour must cover at least this share of the artwork to be detected (0.001 = 0.1%%)")
ap.add_argument("--merge-distance", type=float, default=40, help="RGB distance under which two colours count as one")
ap.add_argument("--background", default="auto",
                help="auto = real transparency, else the colour touching the image border; none = keep; or a #hex")
ap.add_argument("--bg-tolerance", type=int, default=30, help="per-channel distance for 'same as background'")
ap.add_argument("--upscale-to", type=int, default=1500, help="upscale so the longest side is at least this many px (0 = off)")
ap.add_argument("--denoise", type=int, default=3, help="median filter size, odd; 0 = off")
ap.add_argument("--flat-tolerance", type=int, default=16,
                help="a pixel is flat if its 3x3 neighbourhood varies by at most this per channel; the rest are edge pixels")
ap.add_argument("--speckle", type=float, default=4, help="drop shapes smaller than this many source pixels")
ap.add_argument("--corner", type=int, default=60, help="vtracer corner_threshold: lower = sharper corners")
ap.add_argument("--keep-raw", action="store_true", help="keep the raw vtracer SVG next to the output")
a = ap.parse_args()

# 1. load, upscale, denoise
im = Image.open(a.image).convert("RGBA")
scale = max(1.0, a.upscale_to / max(im.size)) if a.upscale_to else 1.0
if scale > 1:
    im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
if a.denoise:
    rgb = im.convert("RGB").filter(ImageFilter.MedianFilter(a.denoise))
    im = Image.merge("RGBA", (*rgb.split(), im.getchannel("A")))
px = np.array(im)
rgb, alpha = px[..., :3].astype(int), px[..., 3]

# 2. background -> transparent
if a.background == "none":
    bg = np.zeros(alpha.shape, bool)
elif a.background == "auto" and (alpha < 250).mean() > 0.001:
    bg = alpha < 128                                   # the image already has real transparency
else:
    if a.background == "auto":                         # most common border colour (8-level bins)
        edge = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
        vals, cnt = np.unique(edge // 8 * 8, axis=0, return_counts=True)
        bgc = vals[cnt.argmax()] + 4
    else:
        bgc = np.array([int(a.background[i:i + 2], 16) for i in (1, 3, 5)])
    lab, _ = ndimage.label(np.abs(rgb - bgc).max(2) <= a.bg_tolerance)
    touching = set(np.unique(np.r_[lab[0], lab[-1], lab[:, 0], lab[:, -1]])) - {0}
    bg = np.isin(lab, list(touching))                  # only colour-matches connected to the border
px[bg, 3] = 0
print(f"{im.width}x{im.height}px (x{scale:.2f}), background {100 * bg.mean():.1f}% removed")

# 3. flat vs edge pixels. Anti-aliased edge pixels are mixtures (black/white -> grey); snapping them by colour makes a
#    thin mid-tone halo along every boundary. Instead each takes the colour of the nearest flat pixel in space.
mx = np.stack([ndimage.maximum_filter(rgb[..., c], size=3) for c in range(3)], 2)
mn = np.stack([ndimage.minimum_filter(rgb[..., c], size=3) for c in range(3)], 2)
flat = ((mx - mn).max(2) <= a.flat_tolerance) & ~bg
iy, ix = ndimage.distance_transform_edt(~flat, return_distances=False, return_indices=True)
rgb = np.where(bg[..., None], rgb, rgb[iy, ix])
px[..., :3] = rgb
print(f"{100 * (1 - flat.sum() / max(1, (~bg).sum())):.1f}% of artwork pixels were edge pixels, re-coloured from their nearest flat neighbour")
if a.palette:
    palette = [c.strip().lower() for c in a.palette.split(",")]
else:
    # histogram on 8-level bins (keeps near colours apart, unlike median-cut which averages them), each bin
    # represented by the mean colour of its pixels
    px_flat = rgb[flat]
    key = (px_flat // 8) @ np.array([1024, 32, 1])
    _, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    mean = np.stack([np.bincount(inv, weights=px_flat[:, c]) / cnt for c in range(3)], 1)
    tohex = lambda c: "#%02x%02x%02x" % tuple(int(round(v)) for v in c)
    area = {}
    for m, n in zip(mean, cnt):
        area[tohex(m)] = area.get(tohex(m), 0) + n
    reps = pick_palette(area, a.merge_distance, a.min_share, a.max_colours)
    # refine: each representative becomes the weighted mean of the bins that are closest to it (chunked so a big
    # palette on a detailed image does not build a bins x reps matrix at once)
    rep_rgb = np.array([[int(r[i:i + 2], 16) for i in (1, 3, 5)] for r in reps])
    near = np.empty(len(mean), dtype=int)
    for i in range(0, len(mean), 4096):
        near[i:i + 4096] = np.argmin(((mean[i:i + 4096, None, :] - rep_rgb[None]) ** 2).sum(2), axis=1)
    palette = [tohex((mean[near == i] * cnt[near == i, None]).sum(0) / cnt[near == i].sum()) for i in range(len(reps))]
    share = {palette[i]: cnt[near == i].sum() / cnt.sum() for i in range(len(reps))}
    print("palette:", ", ".join(f"{c} ({100 * share[c]:.1f}%)" for c in palette))

# 4. vtracer, stacked, restricted to the palette
buf = io.BytesIO(); Image.fromarray(px).save(buf, "PNG")
cfg = vtracer.Config(hierarchical="stacked", mode="spline", palette=palette, filter_speckle=max(1, round(a.speckle * scale)),
                     corner_threshold=a.corner)
svg = cfg.convert_bytes(buf.getvalue())
Path(a.out).parent.mkdir(parents=True, exist_ok=True)
raw = Path(a.out).with_suffix(".raw.svg")
raw.write_text(svg)
print(f"vtracer: {len(re.findall('<path', svg))} stacked paths")

# 5. stack -> islands. Stacked mode fills the holes of every shape (it assumes a lower layer shows through), which
#    would also fill REAL gaps in the artwork (the inside of a wreath). So the opaque-pixel mask is traced on its own
#    (cutout mode keeps holes) and every island is clipped to it.
clip = None
if bg.any():
    m = np.zeros((*bg.shape, 4), np.uint8); m[~bg] = (0, 0, 0, 255)
    b2 = io.BytesIO(); Image.fromarray(m).save(b2, "PNG")
    fp = vtracer.Config(hierarchical="cutout", mode="spline", palette=["#000000"], filter_speckle=2).convert_bytes(b2.getvalue())
    clip = unary_union([g for _, g in read_layers(ET.fromstring(fp))]).buffer(0.75)  # 0.75px: tolerate boundary jitter
clean(raw, a.out, palette=palette, clip=clip)
if not a.keep_raw:
    raw.unlink()
