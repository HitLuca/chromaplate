import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from preview import zbuffer  # noqa: E402


def test_zbuffer_hides_far_parts_of_a_big_triangle():
    # a tilted triangle drawn after a flat one: nearer on the right, farther on the left
    X = np.array([[0, 0, 20], [0, 0, 20]], float)
    Y = np.array([[0, 20, 0], [0, 20, 0]], float)
    depth = np.array([[0, 0, 0], [-1, -1, 1]], float)
    rgb = np.array([[255, 0, 0], [0, 0, 0]], np.uint8)
    img = zbuffer(X, Y, depth, rgb, 20, 20, chunk=100)
    assert tuple(img[2, 2]) == (255, 0, 0)
    assert tuple(img[2, 15]) == (0, 0, 0)
    assert tuple(img[19, 19]) == (255, 255, 255)
