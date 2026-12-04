import xml.etree.ElementTree as ET

import pytest
from shapely.geometry import Polygon

from clean_svg import clean, read_layers
from common import load_colours


def rect(x0, y0, x1, y1):
    return f"M {x0} {y0} L {x1} {y0} L {x1} {y1} L {x0} {y1} Z"


def write_stacked(path, *paths, size=40):
    body = "\n".join(f'<path fill="{fill}" d="{d}"/>' for fill, d in paths)
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
                    f'viewBox="0 0 {size} {size}">{body}</svg>')
    return path


def stacked(tmp_path):
    return write_stacked(tmp_path / "stacked.svg",
                         ("#ff0000", rect(0, 0, 10, 10)),
                         ("#0000ff", rect(5, 0, 15, 10)))


def test_read_layers_keeps_paint_order(tmp_path):
    layers = read_layers(ET.parse(stacked(tmp_path)).getroot())
    assert [fill for fill, _ in layers] == ["#ff0000", "#0000ff"]
    assert [g.area for _, g in layers] == pytest.approx([100, 100])


def test_read_layers_ring_in_ring_is_a_hole(tmp_path):
    svg = write_stacked(tmp_path / "hole.svg", ("#ff0000", rect(0, 0, 10, 10) + " " + rect(3, 3, 7, 7)))
    [(_, geom)] = read_layers(ET.parse(svg).getroot())
    assert geom.area == pytest.approx(100 - 16)


def test_clean_subtracts_later_layers_without_overlap(tmp_path):
    src = stacked(tmp_path)
    dst = tmp_path / "cleaned.svg"
    palette = clean(src, dst, verbose=False)

    assert set(palette) == {"#ff0000", "#0000ff"}
    geoms = load_colours(dst)
    assert set(geoms) == {"#ff0000", "#0000ff"}
    assert geoms["#ff0000"].area == pytest.approx(50)   # blue covers x >= 5
    assert geoms["#0000ff"].area == pytest.approx(100)
    assert geoms["#ff0000"].intersection(geoms["#0000ff"]).area == pytest.approx(0, abs=1e-6)
    assert dst.read_text().count("<path") == 2         # one <path> per island


def test_clean_merges_every_layer_into_an_explicit_palette(tmp_path):
    dst = tmp_path / "cleaned.svg"
    clean(stacked(tmp_path), dst, palette=["#00ff00"], verbose=False)

    geoms = load_colours(dst)
    assert set(geoms) == {"#00ff00"}
    assert geoms["#00ff00"].area == pytest.approx(150)


def test_clean_clips_to_the_given_geometry(tmp_path):
    dst = tmp_path / "cleaned.svg"
    clip = Polygon([(0, 0), (5, 0), (5, 10), (0, 10)])
    clean(stacked(tmp_path), dst, clip=clip, verbose=False)

    geoms = load_colours(dst)
    assert set(geoms) == {"#ff0000"}                   # blue only touches the clip along an edge
    assert geoms["#ff0000"].area == pytest.approx(50)


def test_clean_drops_redundant_outline_points(tmp_path):
    dense = "M 0 0 " + " ".join(f"L {i / 10} 0" for i in range(1, 101)) + " L 10 10 L 0 10 Z"
    dst = tmp_path / "cleaned.svg"
    clean(write_stacked(tmp_path / "dense.svg", ("#ff0000", dense)), dst, verbose=False)

    assert dst.read_text().count(" L ") == 3
    assert load_colours(dst)["#ff0000"].area == pytest.approx(100)
