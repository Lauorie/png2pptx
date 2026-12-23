"""The delivered slide draws what the SVG draws: paints the converter must resolve itself, judged by the
refiner's own standard against cairo's drawing of the same document."""
from __future__ import annotations

import re
import subprocess
import zipfile
from copy import deepcopy
from pathlib import Path
from typing import Dict, List, Optional

import cv2
import numpy as np
import pytest
from lxml import etree

from svgrefine.config import DEFAULT, load as load_config
from svgrefine.deliver import delivered
from svgrefine.fidelity import score
from svgrefine.svgdoc import Renderer, canvas_of

CELL = 200
LINE = '<line x1="20" y1="100" x2="180" y2="100" stroke-width="12" '

PAINTS: Dict[str, str] = {
    "colour_on_group": f'<g color="#c02020">{LINE}stroke="currentColor"/></g>',
    "colour_in_style": f'<g style="color:#c02020">{LINE}stroke="currentColor"/></g>',
    "colour_on_shape": f'{LINE}color="#c02020" stroke="currentColor"/>',
    "colour_by_class": '<g class="tint"><line class="ink" x1="20" y1="100" x2="180" y2="100" stroke-width="12"/></g>',
    "inherited_current_own_colour": f'<g stroke="currentColor" color="#2020c0">{LINE}color="#c02020"/></g>',
    "through_use": '<g color="#c02020"><use href="#mark"/></g>',
    "own_width_inherited_stroke": '<g stroke="#c02020" stroke-width="2"><line x1="20" y1="100" x2="180" y2="100" '
                                  'stroke-width="12"/></g>',
    "own_stroke_inherited_dash": '<g stroke="#2b2b2b" stroke-width="12" stroke-dasharray="30 20"><line x1="20" '
                                 'y1="100" x2="180" y2="100" stroke="#c02020"/></g>',
}
PAINT_DEFS = ('<style>.ink{stroke:currentColor} .tint{color:#c02020}</style>'
              f'<defs><g id="mark">{LINE}stroke="currentColor"/></g></defs>')

GRADIENTS: Dict[str, str] = {
    "centred": '<circle cx="100" cy="100" r="90" fill="url(#centred)"/>',
    "off_centre": '<circle cx="100" cy="100" r="90" fill="url(#off)"/>',
    "wide": '<rect x="10" y="10" width="180" height="180" fill="url(#wide)"/>',
    "repeated": '<circle cx="100" cy="100" r="90" fill="url(#repeated)"/>',
    "user_space": '<circle cx="100" cy="100" r="90" fill="url(#user)"/>',
}
GRADIENT_DEFS = (
    '<defs>'
    '<radialGradient id="centred"><stop offset="0" stop-color="#ff0000"/><stop offset="0.5" stop-color="#00ff00"/>'
    '<stop offset="1" stop-color="#0000ff"/></radialGradient>'
    '<radialGradient id="off" cx="30%" cy="40%" r="50%"><stop offset="0" stop-color="#ff0000"/>'
    '<stop offset="1" stop-color="#0000ff"/></radialGradient>'
    '<radialGradient id="wide" r="80%"><stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'
    '</radialGradient>'
    '<radialGradient id="focal" fx="35%" fy="35%"><stop offset="0" stop-color="#ffffff"/>'
    '<stop offset="1" stop-color="#2050c0"/></radialGradient>'
    '<radialGradient id="repeated" r="25%" spreadMethod="repeat"><stop offset="0" stop-color="#ff0000"/>'
    '<stop offset="1" stop-color="#0000ff"/></radialGradient>'
    '<radialGradient id="user" gradientUnits="userSpaceOnUse" cx="100" cy="100" r="80">'
    '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/></radialGradient>'
    '</defs>')


def _sheet(cases: Dict[str, str], defs: str) -> etree._Element:
    """One cell per case, side by side, on white."""
    cells = "".join(f'<g transform="translate({k * CELL} 0)">{body}</g>' for k, body in enumerate(cases.values()))
    width = CELL * len(cases)
    return etree.fromstring(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {CELL}" width="{width}" '
                            f'height="{CELL}"><rect width="{width}" height="{CELL}" fill="#ffffff"/>{defs}{cells}</svg>')


def _failing(root, names: List[str], inside: bool, cells: Optional[List[str]] = None) -> Dict[str, dict]:
    """The cells the delivered slide does not draw as cairo does, with their scores; inside, only within the
    shapes, three pixels in from their rims."""
    cfg = load_config(DEFAULT)
    cells = cells or names               # the sheet's cells in order, names the ones judged
    width = CELL * len(cells)
    size = (width, CELL)
    renderer = Renderer(root, canvas_of(root, size))
    drawn = renderer.render(range(len(renderer.drawn)), background=(255, 255, 255))[:, :, :3]
    shown = delivered(root, {}, size, cfg.converter)[:, :, :3]
    within = np.ones((CELL, width), bool)
    if inside:
        solid = deepcopy(root)
        for node in solid.iter():
            if isinstance(node.tag, str) and (node.get("fill") or "").startswith("url("):
                node.set("fill", "#000000")
        flat = Renderer(solid, canvas_of(solid, size))
        dark = flat.render(range(len(flat.drawn)), background=(255, 255, 255))[:, :, :3].max(axis=2) < 128
        within = cv2.erode(dark.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    out = {}
    for k, name in ((cells.index(n), n) for n in names):
        cell = np.zeros((CELL, width), bool)
        cell[:, k * CELL:(k + 1) * CELL] = True
        result = score(shown, drawn, cell & within, cfg.fidelity, width)
        if not (result.share >= cfg.fidelity.min_share and result.flaw <= cfg.fidelity.max_flaw_px):
            out[name] = {"share": round(result.share, 3), "flaw": result.flaw}
    return out


def test_paints_are_resolved_as_svg_inherits_them() -> None:
    """currentColor from wherever color is set, and a stroke's properties a shape does not set itself."""
    assert _failing(_sheet(PAINTS, PAINT_DEFS), list(PAINTS), inside=False) == {}


def test_radial_gradients_are_drawn_as_svg_spreads_them() -> None:
    """Centre, radius and spread of a radial gradient, in the box's units and the user's (under a transform).
    Judged inside the shapes: LibreOffice softens a filled shape's rim by a fraction of a pixel, which is no
    matter of the gradient's."""
    assert _failing(_sheet(GRADIENTS, GRADIENT_DEFS), list(GRADIENTS), inside=True) == {}


@pytest.mark.xfail(strict=True, reason="DrawingML has no focal point: the centre is moved halfway towards it")
def test_radial_gradient_focal_point() -> None:
    focal = {"focal": '<circle cx="100" cy="100" r="90" fill="url(#focal)"/>'}
    assert _failing(_sheet(focal, GRADIENT_DEFS), list(focal), inside=True) == {}


ANCHORS = {"start": 20, "middle": CELL // 2, "end": CELL - 20}
TEXTS = {f"{anchor} {kind}": (f'<text x="{x}" y="70" font-size="30" text-anchor="{anchor}" '
                               f'style="font-family: Arial; font-weight: 700" fill="#000000">{body}</text>')
         for anchor, x in ANCHORS.items()
         for kind, body in (("lines", f'\n      <tspan x="{x}" dy="0">Lagging</tspan>\n      <tspan x="{x}" dy="30">'
                                      'strand</tspan>\n    '),
                            ("spaced", "\n   Helicase  \n  "))}


def _ink(image: np.ndarray, k: int) -> tuple:
    xs = np.nonzero((image[:, k * CELL:(k + 1) * CELL].max(axis=2) < 128).any(axis=0))[0]
    return int(xs.min()), int(xs.max())


def test_anchored_text_keeps_the_spaces_cairo_lays_out() -> None:
    """Indented <tspan> lines end in a space cairo keeps: an end- or middle-anchored line stands that much further
    in, on the slide as in the refiner's judge. Ink extents per cell, to a pixel."""
    root = _sheet(TEXTS, "")
    size = (CELL * len(TEXTS), CELL)
    renderer = Renderer(root, canvas_of(root, size))
    drawn = renderer.render(range(len(renderer.drawn)), background=(255, 255, 255))[:, :, :3]
    shown = delivered(root, {}, size, load_config(DEFAULT).converter)[:, :, :3]
    off = {name: (_ink(drawn, k), _ink(shown, k)) for k, name in enumerate(TEXTS)}
    assert {name: pair for name, pair in off.items() if max(abs(a - b) for a, b in zip(*pair, strict=True)) > 1} == {}


SOURCE = Path(__file__).resolve().parent.parent / "src" / "svgrefine"


def _texts(tmp_path: Path, svg: str) -> List[List[str]]:
    cfg = load_config(DEFAULT).converter
    python = Path(cfg.python) if Path(cfg.python).is_absolute() else SOURCE.parent.parent / cfg.python
    (tmp_path / "t.svg").write_text(svg, encoding="utf-8")
    subprocess.run([str(python), "-I", str(SOURCE / "convert.py"), str(tmp_path / "out"), str(tmp_path / "t.svg"),
                    "--max-path-cost", str(cfg.max_path_cost), "--max-markup-bytes", str(cfg.max_markup_bytes),
                    "--text-raise-em", str(cfg.text_raise_em)], check=True, capture_output=True, timeout=cfg.timeout_s)
    slide = zipfile.ZipFile(tmp_path / "out" / "t.pptx").read("ppt/slides/slide1.xml").decode()
    shapes = re.findall(r"<p:sp>(?:(?!</p:sp>).)*?</p:sp>", slide, re.S)
    return [found for found in (re.findall(r"<a:t>([^<]*)</a:t>", shape) for shape in shapes) if found]


def test_lines_written_with_indentation_between_them_stay_whole(tmp_path: Path) -> None:
    """A model writes a label of two lines as two tspans, indented: each line is one text box, no letter set apart."""
    boxes = _texts(tmp_path, """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 400" width="600" height="400">
    <text x="300" y="200" font-size="25" text-anchor="middle" style="font-family: Arial">
      <tspan x="300" dy="0">News of</tspan>
      <tspan x="300" dy="29">AI crises</tspan>
    </text>
</svg>""")
    assert [["".join(box).strip("  ")] for box in boxes] == [["News of"], ["AI crises"]], boxes


OUTLINED = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 120" width="400" height="120">'
            '<rect width="400" height="120" fill="#3060c0"/>'
            '<text x="20" y="80" font-size="60" font-weight="700" style="font-family: Arial" fill="#e03080" {outline}>'
            'Data</text></svg>')


def test_an_outline_painted_beneath_the_letters_takes_nothing_from_them() -> None:
    """paint-order: stroke puts a text's stroke under its fill. The letters are drawn whole, in their colour, with
    the outline around them; without it the stroke lies over them."""
    def shares(outline: str) -> tuple:
        root = etree.fromstring(OUTLINED.format(outline=outline))
        renderer = Renderer(root, canvas_of(root, (400, 120)))
        image = renderer.render(range(len(renderer.drawn)), background=(255, 255, 255))[:, :, :3].astype(int)
        pink = (np.abs(image - (0xE0, 0x30, 0x80)).max(axis=2) < 40).mean()
        white = (image.min(axis=2) > 230).mean()
        return pink, white

    plain, _ = shares("")
    beneath, around = shares('stroke="#ffffff" stroke-width="10" paint-order="stroke fill"')
    over, _ = shares('stroke="#ffffff" stroke-width="10"')
    assert beneath >= 0.9 * plain and around > 0.02, (plain, beneath, around)
    assert over < 0.5 * plain, (plain, over)


def test_an_outlined_text_is_written_with_a_glow_and_no_line_over_its_letters(tmp_path: Path) -> None:
    """PowerPoint and WPS draw a run's line over its fill. The outline beneath a text becomes a glow of its colour;
    a stroke the SVG paints over the letters stays the run's line."""
    def run_properties(outline: str, folder: str) -> str:
        (tmp_path / folder).mkdir()
        _texts(tmp_path / folder, OUTLINED.format(outline=outline))
        slide = zipfile.ZipFile(tmp_path / folder / "out" / "t.pptx").read("ppt/slides/slide1.xml").decode()
        return re.search(r"<a:rPr.*?</a:rPr>", slide, re.S).group(0)

    beneath = run_properties('stroke="#ffffff" stroke-width="10" paint-order="stroke fill"', "beneath")
    assert "<a:ln" not in beneath and re.search(r'<a:glow rad="\d+"><a:srgbClr val="FFFFFF"', beneath), beneath
    assert beneath.index("<a:solidFill") < beneath.index("<a:effectLst") < beneath.index("<a:latin"), beneath
    over = run_properties('stroke="#ffffff" stroke-width="10"', "over")
    assert "<a:ln" in over and "<a:glow" not in over, over
