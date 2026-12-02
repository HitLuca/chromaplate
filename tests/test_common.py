import pytest
from shapely.geometry import Point, Polygon

from common import (colour_name, dist2, hex2rgb, load_colours, luminance,
                    pick_palette, svg_to_mm, svg_to_size)


def rect(x0, y0, x1, y1):
    return f"M {x0} {y0} L {x1} {y0} L {x1} {y1} L {x0} {y1} Z"


def write_svg(path, *paths, size=100):
    body = "\n".join(f'<path fill="{fill}" d="{d}"/>' for fill, d in paths)
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
                    f'viewBox="0 0 {size} {size}">{body}</svg>')
    return path


def test_hex2rgb():
    assert hex2rgb("#ff8000") == [255, 128, 0]


def test_dist2_and_luminance():
    assert dist2("#000000", "#ffffff") == 3 * 255 ** 2
    assert luminance("#000000") == 0
    assert luminance("#ffffff") == 255


def test_colour_name_is_nearest_and_unique():
    assert colour_name("#000000") == "black"
    assert colour_name("#ffffff") == "white"
    assert colour_name("#000000", ["black"]) == "black_2"
    assert colour_name("#000000", ["black", "black_2"]) == "black_3"


def test_pick_palette_merges_close_colours():
    area = {"#ff0000": 100, "#0000ff": 100, "#fe0101": 1}
    assert pick_palette(area, merge_distance=40, min_share=0) == ["#ff0000", "#0000ff"]


def test_pick_palette_skips_colours_below_min_share():
    area = {"#ff0000": 999, "#0000ff": 1}
    assert pick_palette(area, merge_distance=0, min_share=0.01) == ["#ff0000"]


def test_pick_palette_respects_max_colours():
    area = {"#ff0000": 60, "#00ff00": 50, "#0000ff": 40}
    assert pick_palette(area, merge_distance=0, min_share=0, max_colours=2) == ["#ff0000", "#00ff00"]


def test_pick_palette_falls_back_to_the_biggest_colour():
    assert pick_palette({"#ff0000": 1, "#0000ff": 1}, min_share=1.0) == ["#ff0000"]


def test_load_colours_unions_same_fill_and_lowercases(tmp_path):
    svg = write_svg(tmp_path / "a.svg",
                    ("#FF0000", rect(0, 0, 10, 10)),
                    ("#ff0000", rect(20, 0, 30, 10)),
                    ("#0000FF", rect(0, 20, 10, 30)))
    geoms = load_colours(svg)
    assert set(geoms) == {"#ff0000", "#0000ff"}
    assert geoms["#ff0000"].area == pytest.approx(200)


def test_load_colours_ring_in_ring_is_a_hole(tmp_path):
    svg = write_svg(tmp_path / "hole.svg", ("#ff0000", rect(0, 0, 10, 10) + " " + rect(3, 3, 7, 7)))
    geom = load_colours(svg)["#ff0000"]
    assert geom.area == pytest.approx(100 - 16)
    assert len(geom.interiors) == 1


def test_svg_to_size_scales_centres_and_flips_y():
    geoms = {"#ff0000": Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])}
    scaled, s, centre = svg_to_size(geoms, width=100)
    assert s == pytest.approx(10)
    assert centre == (5, 5)
    assert scaled["#ff0000"].bounds == pytest.approx((-50, -50, 50, 50))
    # SVG y points down: the top-left corner must end up at positive y
    assert scaled["#ff0000"].contains(Point(-49, 49))


def test_svg_to_size_keeps_aspect_ratio():
    geoms = {"#ff0000": Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])}
    scaled, s, _ = svg_to_size(geoms, width=100)
    assert s == pytest.approx(5)
    assert scaled["#ff0000"].bounds == pytest.approx((-50, -25, 50, 25))


def test_svg_to_mm_fits_the_stl_bounds():
    geoms = {"#ff0000": Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])}
    fitted = svg_to_mm(geoms, ((-50, -50, 0), (50, 50, 1)))
    assert fitted["#ff0000"].bounds == pytest.approx((-50, -50, 50, 50))
    assert fitted["#ff0000"].contains(Point(-40, 40))


def test_svg_to_mm_rejects_a_different_aspect_ratio():
    geoms = {"#ff0000": Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])}
    with pytest.raises(AssertionError):
        svg_to_mm(geoms, ((-50, -100, 0), (50, 100, 1)))
