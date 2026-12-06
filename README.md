<h1 align="center"><img src="web/logo.png" width="96" alt="Chromaplate logo"><br>Chromaplate</h1>

<div align="center">

**Turn flat, few-colour artwork into multi-material 3D-print plates** — one watertight STL per colour, a thin base under only the printed elements, all in one shared coordinate system so the parts load into a slicer already aligned.

[![CI](https://img.shields.io/github/actions/workflow/status/HitLuca/chromaplate/ci.yml?label=CI&style=flat-square)](https://github.com/HitLuca/chromaplate/actions/workflows/ci.yml) [![docker](https://img.shields.io/badge/docker-ready-2496ED?style=flat-square)](https://hub.docker.com/repository/docker/hitluca94/chromaplate) ![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square) ![last commit](https://img.shields.io/github/last-commit/HitLuca/chromaplate?style=flat-square) [![license](https://img.shields.io/github/license/HitLuca/chromaplate.svg?style=flat-square)](LICENSE)

</div>

Not a general image-to-3D tool: it expects flat areas of solid colour (logos, cartoons, stickers), not photos or shaded art. Everything runs locally.

![The sample Christmas wreath next to the seven STL plates made from it, and all plates loaded together](docs/christmas_plates.png)

*Sample input and a top-down render of the STLs the quick start produces from it.*

![Angled 3D render of all the plates together, with a close-up showing the raised edges](docs/christmas_3d.png)

*The same STLs seen at an angle, at true proportions, with a close-up of the edges (a render, not a photo of a print).*

## Quick start

Package manager: [uv](https://docs.astral.sh/uv/) — `uv run` creates the venv and installs the dependencies from `pyproject.toml` on first use; there is no separate install step.

```bash
uv run scripts/trace.py   data/01_input_transparent.png out/quickstart/traced.svg   # image -> clean SVG (local, no website)
uv run scripts/build.py   out/quickstart/traced.svg out/quickstart --height 200      # one STL per colour + base
uv run scripts/verify.py  out/quickstart                                             # check the result (expect PASS)
```

For your own artwork, put a PNG (ideally with a transparent background) in `data/` and run the same three commands with your own paths. `data/03_cleaned.svg` is the known-good reference SVG the tracer is measured against — don't use it as an output path.

To trace on [anytosvg.com](https://anytosvg.com) (stacked layers) instead, save the SVG as `data/02_stacked_external.svg`, skip `trace.py`, run `uv run scripts/clean_svg.py data/02_stacked_external.svg out/quickstart/traced.svg`, then continue with `build.py`.

## Web UI

A small local web app wraps the same steps, with a preview after each one and every script option as a form field. It only calls the scripts in `scripts/` — the pipeline itself is unchanged.

```bash
uv run scripts/web.py                              # http://127.0.0.1:8000
uv run scripts/web.py --host 0.0.0.0 --port 8000   # reachable from other machines, e.g. a NAS
```

Upload an image, then run **Trace → Build → Verify**:

- **Trace** shows the cleaned SVG and the palette; hover the input for a magnified loupe and click to pick exact colours (empty palette = auto-detect).
- **Build** asks for the print type. *Multi-colour printer* can cap how many colours print in one job (e.g. the printer's filament slots); the extra colours are shrunk by the edge offset and glued on later. The parts table's Print column and the `multicolour-…` / `glued-…` STL names (kept together in the zip) show which is which. *Single colour, glued together* adds the edge offset and a check that marks pieces too small to glue and shows the artwork with them merged into their neighbours.
- **Build** also lists the STL parts from `manifest.json` with download links and a zip, renders an angled 3D picture, and offers an interactive view (drag to rotate, scroll to zoom; needs a browser with WebGL).
- **Verify** shows the `verify.png` raster comparison and the pass/fail checks.

![The Trace step: detected palette, cleaned SVG preview and every script option](docs/web_trace.png)

*The Trace step — palette detected automatically, cleaned SVG previewed, every `trace.py` option a form field.*

![The Build step: parts table with per-colour STL downloads and an angled 3D preview](docs/web_build.png)

*The Build step — one STL per colour with download links and a zip, plus an angled render (and an interactive viewer below).*

Each job gets its own folder under `out/web/<id>/` (gitignored). Steps run in the background with a full log; `--token SECRET` requires `?token=SECRET` on every API call.

### Docker

```bash
docker build -t chromaplate .
docker run --rm -p 8000:8000 -v chromaplate_out:/app/out chromaplate
```

Or pull the pre-built image from Docker Hub:

```bash
docker run --rm -p 8000:8000 -v chromaplate_out:/app/out hitluca94/chromaplate
```

The image installs dependencies with `uv` and runs the same server on `0.0.0.0:8000`. Mount `/app/out` to keep jobs between containers. Version tags (`vX.Y.Z`) publish the image to Docker Hub for amd64 and arm64 via `.github/workflows/dockerhub.yml`.

Pre-built images: [`hitluca94/chromaplate`](https://hub.docker.com/repository/docker/hitluca94/chromaplate)

## How it works

```text
image -> trace.py -> cleaned SVG -> build.py -> <colour>.stl + manifest.json -> verify.py
```

| Step | Script | What it does |
| --- | --- | --- |
| Trace | `scripts/trace.py` | upscale + denoise, background removal, palette detection, vtracer; anti-aliased edge pixels are re-coloured from their nearest flat pixel |
| Clean | `scripts/clean_svg.py` (run inside `trace.py`) | resolves the stacked layers into non-overlapping islands, one `<path>` per island |
| Build | `scripts/build.py` | extrudes each colour's islands plus a base of the printed elements; one STL per colour, centred on the origin |
| Verify | `scripts/verify.py` | re-reads the STLs and checks them against the SVG (exit 1 on failure) |

Full per-script options, measurements and known limits: [docs/pipeline.md](docs/pipeline.md). Alternative route from an STL made elsewhere (e.g. sculptchat.com): [docs/pipeline.md#external-stl](docs/pipeline.md#external-stl).

## Tests

```bash
uv run pre-commit install          # once per clone: checks run before every commit
uv run pre-commit run --all-files  # ruff, file hygiene and the tests, now
uv run pytest                      # just the tests
```

Unit tests cover palette detection, SVG loading and island cleanup; one end-to-end test traces `data/01_input_transparent.png`, builds the STLs and runs `verify.py`. GitHub Actions runs the same hooks plus a Docker image build on every pull request.

## Layout

```text
data/     sample inputs and the known-good reference SVG (03_cleaned.svg)
scripts/  trace.py clean_svg.py build.py verify.py make_base.py split_stl.py
          small_pieces.py common.py   web.py (Web UI server)   preview.py (angled render of a build)
web/      index.html style.css app.js logo.png (served by web.py)
docs/     sample renders + pipeline.md (full CLI reference and notes)
out/      build outputs, gitignored: quickstart/ direct/ external/ web/
```

## License

[MIT](LICENSE)
