import json
from pathlib import Path

import pytest
from shapely.geometry import box

from small_pieces import flagged, merge_small

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_small_piece_joins_the_neighbour_it_borders_most():
    speck = box(10, 4, 11, 6)  # 2 units against red on the left, 1 against blue below
    geoms = {"#ff0000": box(0, 0, 10, 10), "#00ff00": speck, "#0000ff": box(10, 0, 20, 4)}
    assert [c for c, _ in flagged(geoms, 3, None)] == ["#00ff00"]
    merged = merge_small(geoms, 3, None)
    assert "#00ff00" not in merged
    assert merged["#ff0000"].area + merged["#0000ff"].area == pytest.approx(
        sum(g.area for g in geoms.values()), rel=1e-3)


def test_lonely_small_piece_joins_the_base_or_is_dropped_without_one():
    geoms = {"#000000": box(0, 0, 10, 10), "#ff0000": box(20, 20, 21, 21)}
    assert merge_small(geoms, 3, "#000000")["#000000"].area == pytest.approx(101, rel=1e-3)
    assert list(merge_small(geoms, 3, None)) == ["#000000"]


def test_base_colour_and_larger_prints_are_not_flagged():
    geoms = {"#000000": box(20, 20, 21, 21), "#ff0000": box(0, 0, 4, 4)}
    assert flagged(geoms, 3, "#000000") == []
    assert len(flagged(geoms, 5, "#000000")) == 1  # a smaller print means a larger limit in artwork units


def test_multicolour_kept_colours_are_not_flagged_or_merged():
    geoms = {"#000000": box(0, 0, 10, 10), "#ff0000": box(10, 0, 11, 4), "#0000ff": box(20, 20, 21, 21)}
    keep = {"#000000", "#ff0000"}
    assert [c for c, _ in flagged(geoms, 3, keep)] == ["#0000ff"]
    merged = merge_small(geoms, 3, keep, "#000000")
    assert merged["#ff0000"].area == pytest.approx(4, rel=1e-3)
    assert merged["#000000"].area == pytest.approx(101, rel=1e-3)


def test_build_merging_small_pieces_verifies(run_script, tmp_path):
    svg = tmp_path / "art.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 40 40">\n'
        '<path fill="#0000ff" d="M 0 0 L 20 0 L 20 40 L 0 40 Z"/>\n'
        '<path fill="#ff0000" d="M 20 0 L 40 0 L 40 40 L 20 40 Z"/>\n'
        '<path fill="#00ff00" d="M 40 10 L 41 10 L 41 11 L 40 11 Z"/>\n'
        '</svg>\n')
    out = tmp_path / "out"

    result = run_script(SCRIPTS / "build.py", svg, out, "--height", "40", "--merge-small", "2")
    assert result.returncode == 0, result.stderr
    manifest = json.loads((out / "manifest.json").read_text())
    assert {p["hex"] for p in manifest["parts"]} == {"#0000ff", "#ff0000"}
    assert manifest["svg"] == "simplified.svg"
    result = run_script(SCRIPTS / "verify.py", out)
    assert result.returncode == 0, result.stdout + result.stderr
