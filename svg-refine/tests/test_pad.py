from __future__ import annotations

import numpy as np
from PIL import Image

from svgrefine.pad import PAPER, pad_image


def test_transparent_rim_shows_the_paper() -> None:
    rgba = np.zeros((100, 300, 4), np.uint8)                     # transparent, black stored beneath
    rgba[10:90, 10:290] = (0, 0, 0, 255)                         # a black frame
    rgba[14:86, 14:286] = (40, 120, 200, 255)                    # around a drawing
    padded, info = pad_image(Image.fromarray(rgba, "RGBA"))
    out = np.asarray(padded)
    assert info.colour == PAPER
    assert (out[info.top + 2, info.left + 2] == PAPER).all()
    assert (out[info.top + 50, info.left + 150] == (40, 120, 200)).all()
    assert (out[info.top + 12, info.left + 150] == (0, 0, 0)).all()


def test_mixed_edge_of_a_transparent_figure_pads_with_the_paper() -> None:
    rgba = np.zeros((100, 300, 4), np.uint8)
    rgba[:, :, 3] = 255
    rgba[0, ::2, 3] = 0                                           # an edge only partly transparent, black beneath
    _, info = pad_image(Image.fromarray(rgba, "RGBA"))
    assert info.colour == PAPER


def test_opaque_figure_pads_with_its_edge_colour() -> None:
    rgb = np.full((100, 300, 3), (230, 240, 250), np.uint8)
    _, info = pad_image(Image.fromarray(rgb, "RGB"))
    assert info.colour == (230, 240, 250)
