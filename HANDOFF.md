# HANDOFF - Chromaplate

Written 2026-11-30. Read `CLAUDE.md` first (commands, invariants, gotchas); this file is the state of play.

## Goal

A local, offline tool that turns flat, few-colour artwork into multi-material 3D-print files, replacing three
online services the user used: **anytosvg.com** (stacked-layer tracing), **sculptchat.com** (SVG -> STL), plus
manual splitting/base work. Wanted: a reliable pipeline, then **a UI** (the user's stated next step).

Origin: a Christmas-wreath cartoon whose imported SVG had double borders and holes that made CAD selections grab
half the picture. The project grew from fixing that into the full pipeline below. It started as `wreath-print`
and was renamed/moved to `~/Projects/chromaplate` (the user did the move; `git init` done, **no commits yet**).

## State: what works (all verified on the sample)

`image -> trace.py -> SVG -> build.py -> 7 STLs -> verify.py` runs end to end and **PASSES**:
every part closed, per-colour area matches the SVG to 0.000%, colours overlap <= 0.02 mm2, base footprint ==
printed elements, raster vs SVG 0.005% wrong away from edges. Sample: 165.2 x 200 mm, 0.6 mm base + 0.6 mm
colour, 7 colours (black part contains the base as a second shell).

Tracer quality vs the known-good SVG (150 islands):

| Input | Islands | Pixels wrong away from edges | Footprint |
| --- | --- | --- | --- |
| transparent PNG | 139 | 0.020% | -0.02% |
| JPEG q70, 620 px, white bg | 132 | 0.047% | +14% (enclosed white kept - expected) |

Upscale/sharpen experiment (8 variants x 2 degraded sources): keep upscale-to-1500 + median 3; sharpening and
3000 px are not worth it. Details are in `CLAUDE.md`.

## Done this session (in order)

1. `clean_svg.py` - paint-order resolver (visible = shape minus later layers), palette snapping, one path per island.
2. `build.py` - parts straight from the SVG (replaces sculptchat); `verify.py` - independent re-check.
3. `make_base.py` / `split_stl.py` - the external-STL alternative route.
4. `trace.py` - vtracer-based local tracer, background removal, palette detection, edge fill, footprint clip.
5. Speed fix in `clean_svg.py` (STRtree); manifest made portable (see below).

## What failed / was abandoned (do not retry blindly)

- **Median-cut palette** - merged yellow+peach into a wrong cream. Replaced by a histogram.
- **Colour-distance snapping of edge pixels** - traced mid-tone halos (305 islands vs 132 after the fix).
- **Boolean union (manifold3d) for the base** - sliver faces that crack in float32. Replaced by two touching shells.
- **cairosvg** for rasterising - needs a system Cairo that uv's Python cannot load. Replaced by PIL polygons.
- **Sharpening pass / 3000 px upscale** - measured, no gain (see CLAUDE.md).
- A first "transparent" test image was not actually transparent inside the wreath, so an early README number
  (0.013%) was wrong; corrected. Lesson: check that a stand-in really has the property you think it has.

## Known limits / open issues

- **Not validated on a real input.** All tracer numbers come from stand-ins made from one artwork. The user's
  original wreath image was not available, so there is **no head-to-head against anytosvg.com**.
- Enclosed background on non-transparent images is kept as artwork (adds to the base). Needs transparent PNG, or
  a segmentation step (untried).
- Small features (< ~1 mm2 at 165 mm wide) are partly dropped by tracing; no printability/nozzle-width warning.
- Palette auto-merge can fuse two genuinely different close colours (e.g. two pastel greens): check the printed
  merge table, tune `--merge-distance` or pass `--palette`.
- Median size is in pixels, so at higher upscales it removes less noise (suspected cause of the 3000 px JPEG
  failure) - **untested hypothesis**.
- `clean_svg.py` reads `<path fill="...">` only (no transforms, groups, rect/circle, CSS fills). Fine for
  anytosvg/vtracer output; untested on other tracers.
- AI super-resolution (e.g. Real-ESRGAN) untested; only relevant if real inputs are very small (< ~500 px).
- Single uniform colour height, square edges; no 3MF/combined-STL export; no automated tests.

## Housekeeping to do first

- `.gitignore` only lists `.venv/` and `__pycache__/`. Before the first commit consider ignoring `out/` (41 MB,
  regenerable) and decide whether `data/04_cleaned.stl` (11 MB, only for the external route) belongs in git.
- README quick start was verified before the move; the two path-related fixes since are in `build.py`/`verify.py`.

## Next steps (suggested order)

1. **UI** (user's stated next step). Local web app wrapping trace -> build -> verify: upload image, preview the
   traced result + detected palette (with merge table), a few options (size, base thickness/colour, palette),
   download STLs/zip, show verify results. **Ask the user first:** browser on localhost vs desktop-style window,
   and whether they want it hosted or strictly local. Reuse the scripts as functions (`clean()` already is one;
   `trace.py`/`build.py`/`verify.py` are top-level scripts and need a function refactor first).
2. **Validate on a real input** - the user's original wreath image and a real spring-wreath image; ideally
   side by side with anytosvg.com output.
3. Printability warnings: features thinner than the nozzle, minimum island size in mm.
4. Config/entry point (`project.toml` + one command) and a few pytest fixtures (tiny SVG -> parts -> verify).
5. Optional: background removal for enclosed gaps; scale median with upscale factor (test it); per-colour heights
   or bevels - **ask whether the user used sculptchat for anything beyond a flat extrusion**; `--combine` single
   STL; 3MF export.

## Reproducing the quality experiments

The harness lived in the (ephemeral) session scratchpad and is **not** in the repo. Rebuild it from:

- Ground truth: `data/03_cleaned.svg`; rasterise with PIL polygons (own mask per polygon, so a same-colour island
  inside another's hole survives).
- Stand-ins: `data/01_input_transparent.png` (alpha = union of all islands), `data/01_input_standin.jpg`, and a
  blurry one: downscale to 620x824 (LANCZOS), GaussianBlur 0.8, Gaussian noise sigma 5 (seed 1), alpha kept.
- Metrics: % pixels differing (sum |dRGB| > 60) both overall and **away from truth edges** (edge = within 2 px of
  a colour change in the truth), island count, outline-length ratio vs truth, footprint symmetric difference.
- Run each variant as a subprocess with a time limit and unbuffered output.

## Resume

```bash
cd ~/Projects/chromaplate
uv run scripts/trace.py  data/01_input_transparent.png out/resume/traced.svg   # NOT data/03_cleaned.svg: that is the ground truth
uv run scripts/build.py  out/resume/traced.svg out/resume --height 200
uv run scripts/verify.py out/resume     # expect PASS
```
