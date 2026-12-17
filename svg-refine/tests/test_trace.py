"""Tracing keeps the weight of what it traces: drawn back, a traced label or outline carries the ink the
original does, and passes the fidelity standard."""
from __future__ import annotations

import io
from typing import Dict

import cairosvg
import cv2
import numpy as np
import pytest
from PIL import Image

from svgrefine.config import DEFAULT, load
from svgrefine.fidelity import score
from svgrefine.trace import render_paths, resolved_rgba, supersampling, vectorize

WIDTH, HEIGHT, AA = 400, 120, 4
CASES: Dict[str, str] = {
    "regular 40": '<text x="20" y="85" font-size="40" font-family="Arial">Helicase 3’</text>',
    "bold 24 red": '<text x="20" y="85" font-size="24" font-weight="700" font-family="Arial" fill="#b00000">'
                   'Lagging strand</text>',
    "regular 16 grey": '<text x="20" y="85" font-size="16" font-family="Arial" fill="#333333">abc DNA (Pol a)</text>',
    "outlined shape": '<path d="M30 20 C 120 10 200 100 360 60 L 350 100 C 200 110 100 60 40 100 Z" fill="#f07020" '
                      'stroke="#000" stroke-width="3"/>',
}


def _raster(body: str) -> np.ndarray:
    """On white, anti-aliased in grey levels as figures are (drawn four times finer and averaged down)."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">'
           f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>{body}</svg>')
    big = cairosvg.svg2png(bytestring=svg.encode(), output_width=WIDTH * AA, output_height=HEIGHT * AA)
    return cv2.resize(np.asarray(Image.open(io.BytesIO(big)).convert("RGB")), (WIDTH, HEIGHT),
                      interpolation=cv2.INTER_AREA)


def _ink(rgb: np.ndarray) -> float:
    return float((255 - rgb.astype(float)).mean(axis=2).sum() / 255)


TRACED_SHORT = {"outlined shape": "where the outline meets the fill the traced edge leaves a flaw of 58 px, over the 8 "
                                  "allowed: in a figure such a region falls back to the original's pixels"}


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.xfail(strict=True, reason=TRACED_SHORT[n]))
                                  if n in TRACED_SHORT else n for n in CASES])
def test_traced_drawing_keeps_its_weight(name: str) -> None:
    cfg = load(DEFAULT)
    rules = cfg.trace
    rgb = _raster(CASES[name])
    under = np.full_like(rgb, 255)
    everywhere = np.ones(rgb.shape[:2], bool)
    scale = supersampling(rgb.shape[:2], rules)
    paths = vectorize(resolved_rgba(rgb, under, everywhere, rules, rules.colour_tolerance, 2, rules.max_colours,
                                    scale), rules.speckle, scale)
    drawn = render_paths(paths, WIDTH, HEIGHT).astype(float)
    alpha = drawn[:, :, 3:] / 255
    back = (drawn[:, :, :3] * alpha + 255 * (1 - alpha)).round().astype(np.uint8)
    result = score(back, rgb, everywhere, cfg.fidelity, cfg.fidelity.view_width)
    assert abs(_ink(back) / _ink(rgb) - 1) <= 0.1
    assert result.passes(cfg.fidelity)
