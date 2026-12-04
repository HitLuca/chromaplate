import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def cleaned_svg(path):
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 40 40">\n'
        '<path fill="#ff0000" fill-rule="evenodd" d="M 2 2 L 18 2 L 18 18 L 2 18 Z"/>\n'
        '<path fill="#0000ff" fill-rule="evenodd" d="M 22 22 L 38 22 L 38 38 L 22 38 Z"/>\n'
        '</svg>\n')
    return path


def test_build_then_verify(run_script, tmp_path):
    svg = cleaned_svg(tmp_path / "cleaned.svg")
    out = tmp_path / "out"

    result = run_script(SCRIPTS / "build.py", svg, out, "--width", "40")
    assert result.returncode == 0, result.stderr

    manifest = json.loads((out / "manifest.json").read_text())
    assert len(manifest["parts"]) == 2
    assert {p["hex"] for p in manifest["parts"]} == {"#ff0000", "#0000ff"}
    assert manifest["base_colour"] == "#0000ff"  # the darkest colour carries the base
    assert manifest["offset"] == 0
    for part in manifest["parts"]:
        assert (out / part["file"]).exists()
    assert (out / manifest["svg"]).resolve() == svg.resolve()  # path is relative to the manifest

    result = run_script(SCRIPTS / "verify.py", out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout


def test_build_offset_keeps_base_and_insets_other_colours(run_script, tmp_path):
    svg = tmp_path / "touching.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 40 40">\n'
        '<path fill="#ff0000" fill-rule="evenodd" d="M 2 2 L 20 2 L 20 38 L 2 38 Z"/>\n'
        '<path fill="#0000ff" fill-rule="evenodd" d="M 20 2 L 38 2 L 38 38 L 20 38 Z"/>\n'
        '</svg>\n')
    out = tmp_path / "out"

    result = run_script(SCRIPTS / "build.py", svg, out, "--width", "40", "--offset", "0.2")
    assert result.returncode == 0, result.stderr

    # each rectangle is 20 x 40 mm; blue is the base colour and keeps its full size.
    # red gives up 0.1 mm on the one shared edge only: 800 - 0.1 * 40 = 796
    areas = {p["hex"]: p["area_mm2"] for p in json.loads((out / "manifest.json").read_text())["parts"]}
    assert areas["#0000ff"] == 800
    assert abs(areas["#ff0000"] - 796) < 0.1

    result = run_script(SCRIPTS / "verify.py", out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout

    result = run_script(SCRIPTS / "build.py", svg, out, "--width", "40", "--offset", "0.2",
                        "--base-thickness", "0")
    assert result.returncode == 0, result.stderr
    # no base: both colours give way at the shared edge, bare edges stay put
    for part in json.loads((out / "manifest.json").read_text())["parts"]:
        assert abs(part["area_mm2"] - 796) < 0.1

    result = run_script(SCRIPTS / "verify.py", out)
    assert result.returncode == 0, result.stdout + result.stderr


def test_trace_build_verify_on_the_sample_image(run_script, tmp_path):
    svg = tmp_path / "traced.svg"
    out = tmp_path / "out"

    result = run_script(SCRIPTS / "trace.py", ROOT / "data/01_input_transparent.png", svg)
    assert result.returncode == 0, result.stderr
    assert svg.exists()

    result = run_script(SCRIPTS / "build.py", svg, out, "--height", "60")
    assert result.returncode == 0, result.stderr

    result = run_script(SCRIPTS / "verify.py", out)
    assert result.returncode == 0, result.stdout + result.stderr
