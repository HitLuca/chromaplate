# Pipeline reference

The detailed reference behind the README: the full workflow, every script's options, measured results and known limits.

```text
image -> trace.py -> cleaned SVG -> build.py -> <colour>.stl + manifest.json -> verify.py
```

## Workflow

| # | Step | How |
| --- | ------ | ----- |
| 1 | Start with an image | your artwork (PNG/JPG) |
| 2 | Clean it | manual: remove the background (**transparent PNG is best**), flat colours |
| 3 | Trace to stacked-layer SVG | `scripts/trace.py` (vtracer, local) — or anytosvg.com |
| 4 | Remove double edges | done inside `trace.py`; `scripts/clean_svg.py` for SVGs from elsewhere |
| 5 | Generate the 3D parts | `scripts/build.py` (or sculptchat.com, see "External STL" below) |
| 6 | Base of a given thickness, merged into one colour | `build.py --base-thickness 0.6` |
| 7 | One STL per colour | `build.py` writes `out/<colour>.stl` + `manifest.json` |
| 8 | Check it | `scripts/verify.py` |
| 9 | Slicer: load all parts together, repair if it asks | manual |

## `trace.py` — image to clean SVG, locally

```bash
uv run scripts/trace.py art.png out/art/traced.svg [--palette '#hex,#hex'] [--keep-raw]
```

1. Upscales small images (longest side to >=1500 px) and median-filters them, so JPEG noise doesn't become shapes.
2. Removes the background: real transparency if the image has it, otherwise the colour that touches the image border (`--background none` to keep everything, or a `#hex` to name it).
3. Re-colours **edge pixels from their nearest flat pixel**. Anti-aliased edges are mixtures (black/white -> grey); snapping those by colour traces a thin mid-tone halo along every boundary (this alone took a test from 305 islands down to 132).
4. Detects the palette from flat pixels with a histogram (or takes `--palette`), then runs [vtracer](https://github.com/visioncortex/vtracer) in **stacked** mode restricted to that palette. Raising `--max-colours` alone does not add colours: candidates are first dropped below `--min-share` and merged within `--merge-distance`, so lower those two for detailed artwork with many small colours.
5. Resolves the stack into non-overlapping islands with `clean_svg.clean()`.

There is deliberately no sharpening pass. In tests it never reduced gross errors and it amplified noise (one run produced about 15,000 stacked paths instead of 75). Upscaling does matter: without it gross errors were 13-35x higher, while going to 3000 px was not reliably better (much worse on a JPEG).

| Option | Default | |
| --- | --- | --- |
| `--palette` | detected | colours to keep |
| `--max-colours` | 12 | cap for the detected palette |
| `--min-share` | 0.001 | a colour must cover this share of the artwork to be detected (0.001 = 0.1%) |
| `--merge-distance` | 40 | RGB distance under which two colours count as one |
| `--background` | auto | `auto`, `none`, or `#hex` |
| `--upscale-to` | 1500 | px; `0` = off |
| `--denoise` | 3 | median filter size; `0` = off |
| `--flat-tolerance` | 16 | 3x3 variation under which a pixel counts as flat |
| `--speckle` | 4 | drop shapes smaller than this many source px |
| `--corner` | 60 | vtracer corner threshold; lower = sharper corners |

**Measured** (stand-ins made from the sample artwork, compared with the known-good SVG, 150 islands):

| Input | Islands | Pixels wrong away from edges | Footprint vs truth |
| --- | --- | --- | --- |
| transparent PNG (`data/01_input_transparent.png`) | 139 | 0.020% | -0.02% (0.9% symmetric difference) |
| JPEG q70, 620 px, white background | 132 | 0.047% | +14% (enclosed white kept, see below) |

Small features are the main loss: islands under 50 px^2 (about 1 mm^2 at 165 mm wide) are partly dropped (18 traced vs 25 in the truth on the transparent input).

**Background caveat:** background *enclosed* by the artwork (the white inside a wreath) doesn't touch the border, so on a non-transparent image it is kept as white artwork — on the JPEG test that added 14% to the base footprint. Use a transparent PNG (step 2). Why transparency matters beyond that: stacked tracing fills the holes of every shape, so `trace.py` traces the opaque-pixel mask separately and clips every island to it (without this, a transparent test came out 7.7% too large).

## `clean_svg.py` — remove double edges

Stacked-layer SVGs paint later paths over earlier ones, so every shape is covered twice and edges double up; imported into CAD that gives overlapping faces ("selecting one piece selects half the picture"). The script keeps only the visible part of each path (its shape minus everything painted above it), merges shading variants into real colours, and writes one `<path>` per island with no overlaps.

```bash
uv run scripts/clean_svg.py in.svg out/traced.svg
```

| Option | Default | |
| --- | --- | --- |
| `--palette '#hex,#hex'` | detected | colours to keep; everything else snaps to the nearest |
| `--merge-distance` | 40 | RGB distance under which two colours count as one |
| `--min-share` | 0.0005 | colours under this share of the artwork never become palette entries |

The palette is **detected**: colours ranked by visible area, skipping any within `--merge-distance` of a bigger one. It prints what it merged into what (`#118c55 <- #14945b, #129057 ...`), so check that table — two genuinely different but close colours (say two pastel greens) can get merged; lower `--merge-distance` or pass `--palette` if so. Gradient fills are flattened to their mean colour. Fills are even-odd (a ring inside a ring is a hole).

## `build.py` — parts straight from the SVG

```bash
uv run scripts/build.py data/03_cleaned.svg out/direct --height 200 --base-thickness 0.6
```

Each colour's islands are extruded from the SVG geometry, so every part is a clean, separate mesh with no external STL tool and no triangle classification. Output: `multicolour-<colour>.stl` for the colours in the printer's set, `glued-<colour>.stl` for the parts to glue on later, and `manifest.json` (each part carries `file` and `glued`).

| Option | Default | |
| --- | --- | --- |
| `--width MM` / `--height MM` | height 200 | physical size; the other side follows the aspect ratio |
| `--colour-height` | 0.6 | mm, thickness of the coloured layer |
| `--base-thickness` | 0.6 | mm; `0` = no base |
| `--base-colour` | `auto` | `auto` = darkest colour, or `#hex`, or `none` |
| `--offset` | 0 | mm; total clearance for the colours printed separately and glued on later, split between two glue-ons where they touch. A glue-on facing a kept colour (below) gives the whole offset, since the kept colours and the base plate stay full size. Bare outer edges stay put. A colour thinner than the offset disappears. |
| `--print-colours N` | 0 | how many colours the printer prints in one job, the base colour included. The rest are shrunk by `--offset` and glued on later. `0` = only the base colour. |
| `--keep-colours '#hex,#hex'` | — | print these colours full size instead of the N largest; the rest are shrunk by `--offset` and glued on later. The base colour is always kept. |
| `--merge-small` | 0 | mm; recolour pieces narrower than this into a neighbour before building (see below); `0` = keep all. The merged artwork is written to `<outdir>/simplified.svg`. |
| `--close` | 0.01 | mm; heals corner-to-corner touches (see notes) |

Layout in Z: base 0 .. `base-thickness`, colours on top up to `base + colour-height`. The base footprint is the union of every island, so gaps in the artwork stay open — only printed elements get a base. Parts are named after the nearest colour name (`black`, `light_green`, `peach` ...) and are centred on the origin, so they line up when loaded together.

**The base colour part is two closed shells**: the base, and that colour's islands stacked on it, touching at z = base thickness. It is deliberately *not* a boolean union — see notes.

## `small_pieces.py` — pieces too small to glue

For single-colour printing, where every colour is printed on its own and glued onto the base.

```bash
uv run scripts/small_pieces.py out/art/traced.svg out/art/check --height 200 --min-piece 2
```

A piece is too small when its widest spot, at the printed size, is under `--min-piece` (default 2 mm), so a bigger print keeps more detail. It writes `flagged.svg` (those pieces marked) and `simplified.svg` (each recoloured to the neighbour it shares the longest border with). A piece with no neighbour joins the base colour, or is dropped when there is no base. The base colour is printed with the base, so its islands are never flagged. `--height`/`--width`, `--base-colour` and `--base-thickness` mean the same as for `build.py`; `build.py --merge-small MM` builds the simplified artwork.

Only the widest spot counts: a large piece with a thin tail is not flagged. The width is measured before `--offset`.

## `verify.py` — check the result

```bash
uv run scripts/verify.py out/direct      # exit code 1 on failure
```

Re-reads the STLs (does not trust `build.py`) and checks: every part is closed (each edge shared by an even number of faces: no open edges or cracks), each colour's top-face area matches the SVG, colours don't overlap, the base footprint equals the printed elements, and a top-down raster of the parts matches a raster of the SVG (checks scale, centring and flip). The raster tolerance (0.1% of pixels away from edges) was chosen empirically, not taken from a standard.

## Slicer

Load all parts together as one multi-part object and assign one filament per part (the base is already inside the base-colour part). All parts share one coordinate system, so they line up without moving anything. Menu wording differs between slicers and versions, and this step has not been tested here, so check your slicer's multi-part / multi-material import.

## External STL

If you generate the STL elsewhere (e.g. [sculptchat.com](https://sculptchat.com)), the other two scripts reproduce steps 6-7 from it. The STL must be the same artwork, **uniformly scaled and centred** (XY bounding box = the artwork's); the SVG is the colour map.

`data/04_cleaned.stl` is **not in the repo** (about 11 MB, and only this route uses it). Export your own STL, save it under that name, then run:

```bash
uv run scripts/make_base.py  data/03_cleaned.svg data/04_cleaned.stl out/external/base.stl --thickness 0.6
uv run scripts/split_stl.py  data/03_cleaned.svg data/04_cleaned.stl out/external/parts --base out/external/base.stl
```

Each triangle goes to the colour island it sits in (wall triangles are probed 0.02 mm inside their own island; boundary slivers go to the nearest colour). Parts are lifted by the base thickness and the base is added to `--base-colour` (default: darkest). The result is cut from a mesh that may not be watertight, so expect to run the slicer's repair; `build.py` doesn't have that problem.

## Notes and known limits

- **Why not a boolean union for the base?** Tried it (manifold3d). The base and the base-colour islands share walls exactly; the boolean has to cut coplanar triangles there and leaves sliver faces that crack when STL rounds to float32 (~1.7 % of edges, only visible after a save/reload). Stacked, closed shells have no such cracks.
- **`--close`**: islands that touch corner to corner make an extrusion non-manifold (an edge shared by 4 faces). Grow-then-shrink by 0.01 mm heals it with no measurable area change (<0.01 mm^2 on the sample). Geometry is also snapped to a 0.1 um grid so vertices don't collapse in the float32 STL.
- `trace.py` has been tested on one artwork, as a JPEG and as a transparent PNG; not on photos or gradients, and not compared head-to-head with anytosvg.com. Outlines from a low-resolution source come out slightly wobbly.
- `clean_svg.py` reads `<path fill="...">` only. `transform`, groups, `<rect>`/`<circle>` and CSS fills are not handled; anytosvg output uses plain paths. Untested on other tracers.
- No printability check (features thinner than the nozzle are kept), no 3MF export, no automated tests — `verify.py` checks each build instead.
- Tested on the sample Christmas wreath and one synthetic pastel wreath (no black, gradient fill, different canvas size and physical size). Not yet tried on a second real artwork.
