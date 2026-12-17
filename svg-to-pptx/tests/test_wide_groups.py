"""Cutting a wide group into parts changes nothing that is written for its shapes (N6).

svg2ooxml compares every pair of shapes of a group, so a group of more than ``Limits.max_siblings`` shapes is cut
into parts. It applies what a group sets - its opacity above all - to shapes that are the group's own children; the
parts therefore carry the group's attributes. Here the same documents are converted whole and cut (with the bound
lowered to six shapes) and the shapes on the two slides are compared: how many, in which order, where, how large,
which fill, which alpha.
"""
from __future__ import annotations

import random
from pathlib import Path
from typing import Iterator, List, Tuple

import pytest
from lxml import etree
from PIL import Image

from svgpptx import Converter, ConverterConfig, IsolationConfig, Limits
from svgpptx.lenient import parse_svg
from svgpptx.nesting import split_wide_groups

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
HEAD = '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">'
DEFS = ('<defs><clipPath id="c"><circle cx="150" cy="120" r="90"/></clipPath><mask id="m"><rect width="400" height="300" fill="#888"/></mask>'
        '<filter id="s"><feDropShadow dx="2" dy="2" stdDeviation="1"/></filter>'
        '<linearGradient id="g"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient></defs>')
GROUP_ATTRIBUTES = [
    "", 'opacity="0.5"', 'opacity="0.25" fill-opacity="0.5"', 'fill-opacity="0.5"', 'style="opacity:0.4"', 'clip-path="url(#c)"',
    'mask="url(#m)"', 'filter="url(#s)"', 'style="mix-blend-mode:multiply"', 'style="isolation:isolate"',
    'transform="translate(20 10) scale(1.5)"', 'transform="rotate(8 100 100)" opacity="0.5"', 'opacity="0.5" clip-path="url(#c)"',
    'fill="#0a0" stroke="#333" stroke-width="2"', 'fill="url(#g)" opacity="0.7"', 'id="wide" class="k" opacity="0.5"',
    'stroke="#000" stroke-opacity="0.5" stroke-dasharray="4 2"', 'opacity="0.5" transform="translate(5 5)" fill="#909"',
]
SMALL = Limits(max_siblings=6, sibling_chunk=3)
WHOLE = Limits(max_siblings=10 ** 9)
Shape = Tuple[int, int, int, int, str, Tuple[str, ...], Tuple[str, ...]]


@pytest.fixture(scope="module")
def whole() -> Iterator[Converter]:
    with Converter(ConverterConfig(limits=WHOLE, isolation=IsolationConfig(workers=1))) as converter:
        yield converter


@pytest.fixture(scope="module")
def cut() -> Iterator[Converter]:
    with Converter(ConverterConfig(limits=SMALL, isolation=IsolationConfig(workers=1))) as converter:
        yield converter


def children(rng: random.Random, count: int, groups: bool) -> str:
    """Overlapping shapes of several kinds, some with an opacity or a fill of their own; with ``groups``, groups among them."""
    pieces: List[str] = []
    for number in range(count):
        x, y = 30 + number * 17 + rng.randrange(8), 30 + number * 9 + rng.randrange(8)
        own = rng.choice(["", "", 'opacity="0.6"', 'fill="#d00"', 'fill="#00d" fill-opacity="0.8"', 'stroke="#070"'])
        kind = rng.randrange(4 if groups else 3)
        if kind == 0:
            pieces.append(f'<rect x="{x}" y="{y}" width="60" height="50" {own}/>')
        elif kind == 1:
            pieces.append(f'<circle cx="{x + 30}" cy="{y + 25}" r="24" {own}/>')
        elif kind == 2:
            pieces.append(f'<path d="M{x} {y}h50l-25 40z" {own}/>')
        else:
            pieces.append(f'<g><rect x="{x}" y="{y}" width="20" height="20" {own}/><rect x="{x + 25}" y="{y}" width="20" height="20"/></g>')
    return "".join(pieces)


def shapes_of(package: Path) -> List[Shape]:
    """Every shape of the slide in drawing order: its box on the slide, kind, colours and alphas."""
    import zipfile  # noqa: PLC0415
    with zipfile.ZipFile(package) as archive:
        root = etree.fromstring(archive.read("ppt/slides/slide1.xml"))
    found: List[Shape] = []

    def walk(node: etree._Element, shift: Tuple[float, float], scale: Tuple[float, float]) -> None:
        for child in node:
            if child.tag == f"{P}grpSp":
                frame = child.find(f"{P}grpSpPr/{A}xfrm")
                off, ext, inner, size = (frame.find(f"{A}{name}") for name in ("off", "ext", "chOff", "chExt"))
                ratio = (int(ext.get("cx")) / max(int(size.get("cx")), 1), int(ext.get("cy")) / max(int(size.get("cy")), 1))
                walk(child, (shift[0] + scale[0] * (int(off.get("x")) - ratio[0] * int(inner.get("x"))),
                             shift[1] + scale[1] * (int(off.get("y")) - ratio[1] * int(inner.get("y")))),
                     (scale[0] * ratio[0], scale[1] * ratio[1]))
            elif child.tag in (f"{P}sp", f"{P}cxnSp", f"{P}pic"):
                frame = child.find(f"{P}spPr/{A}xfrm")
                off, ext = frame.find(f"{A}off"), frame.find(f"{A}ext")
                kind = "".join(etree.QName(part).localname + (part.get("prst") or "") for part in child.find(f"{P}spPr") if part.tag != f"{A}xfrm")
                found.append((round(shift[0] + scale[0] * int(off.get("x"))), round(shift[1] + scale[1] * int(off.get("y"))),
                              round(scale[0] * int(ext.get("cx"))), round(scale[1] * int(ext.get("cy"))), kind + (frame.get("rot") or ""),
                              tuple(node.get("val") for node in child.iter(f"{A}srgbClr")), tuple(node.get("val") for node in child.iter(f"{A}alpha"))))
    walk(root.find(f"{P}cSld/{P}spTree"), (0.0, 0.0), (1.0, 1.0))
    return found


def same(first: Shape, second: Shape) -> bool:
    """Equal but for 2 EMU (0.0002 px) of rounding in the box: a group on the slide has a frame of whole EMU."""
    return all(abs(a - b) <= 2 for a, b in zip(first[:4], second[:4], strict=True)) and first[4:] == second[4:]


@pytest.mark.parametrize("attributes", GROUP_ATTRIBUTES)
def test_a_group_cut_into_parts_gives_the_shapes_of_the_whole_group(whole: Converter, cut: Converter, tmp_path: Path, attributes: str) -> None:
    rng = random.Random(GROUP_ATTRIBUTES.index(attributes))
    for round_ in range(4):
        body = children(rng, rng.choice([7, 8, 11, 16]), groups=round_ % 2 == 1)
        document = f'{HEAD}{DEFS}<rect x="2" y="2" width="30" height="20" fill="#eee"/><g {attributes}>{body}</g></svg>'
        first = whole.convert_text(document, tmp_path / "whole.pptx")
        second = cut.convert_text(document, tmp_path / "cut.pptx")
        assert first.ok and second.ok, (first.error_message, second.error_message)
        expected, got = shapes_of(tmp_path / "whole.pptx"), shapes_of(tmp_path / "cut.pptx")
        assert len(got) == len(expected) >= 8, (attributes, round_)
        different = [pair for pair in zip(expected, got, strict=True) if not same(*pair)]
        assert different == [], (attributes, round_, different[:2])


def test_the_opacity_of_a_wide_group_reaches_every_shape(cut: Converter, tmp_path: Path) -> None:
    rects = "".join(f'<rect x="{20 + n * 40}" y="40" width="30" height="50" fill="#d00"/>' for n in range(8))   # the reviewer's case
    result = cut.convert_text(f'{HEAD}<g opacity="0.5">{rects}</g></svg>', tmp_path / "a.pptx")
    assert result.ok and [shape[6] for shape in shapes_of(tmp_path / "a.pptx")] == [("50000",)] * 8


def test_a_wide_group_with_groups_among_its_children_keeps_its_attributes() -> None:
    rects = "".join(f'<rect x="{n}" width="1" height="1"/>' for n in range(7))
    root, _ = parse_svg(f'{HEAD}<g id="w" opacity="0.5">{rects}<g><rect width="2" height="2"/></g></g></svg>')
    assert split_wide_groups(root, SMALL) == 3
    (group,) = [node for node in root if isinstance(node.tag, str)]
    assert dict(group.attrib) == {"id": "w", "opacity": "0.5"} and all(not part.attrib for part in group)


def test_the_parts_carry_the_attributes_and_the_group_keeps_its_id() -> None:
    rects = "".join(f'<rect x="{n}" width="1" height="1"/>' for n in range(8))
    root, _ = parse_svg(f'{HEAD}<g id="w" opacity="0.5" transform="scale(2)" fill="red">{rects}<title>t</title></g></svg>')
    assert split_wide_groups(root, SMALL) == 3
    (group,) = [node for node in root if isinstance(node.tag, str)]
    assert dict(group.attrib) == {"id": "w"}
    parts = [node for node in group if etree.QName(node).localname == "g"]
    assert [dict(part.attrib) for part in parts] == [{"opacity": "0.5", "transform": "scale(2)", "fill": "red"}] * 3
    assert [len(part) for part in parts] == [3, 3, 2]
    assert [node.get("x") for part in parts for node in part] == [str(n) for n in range(8)], "in the order they had"


def test_a_wide_root_keeps_its_attributes() -> None:
    rects = "".join(f'<rect x="{n}" width="1" height="1"/>' for n in range(8))
    root, _ = parse_svg(f'{HEAD}{rects}</svg>')
    before = dict(root.attrib)
    assert split_wide_groups(root, SMALL) == 3 and dict(root.attrib) == before
    assert all(not part.attrib for part in root if etree.QName(part).localname == "g")


def test_where_the_shapes_of_a_translucent_group_do_not_overlap_the_slide_shows_what_a_browser_shows(cut: Converter, tmp_path: Path) -> None:
    """DrawingML has no opacity of a group: each shape gets the alpha. Apart, that is what a browser paints.

    Where two shapes of the group overlap a browser shows the upper one alone at 50 % (the group is painted as one
    picture); a slide shows both through each other - with the group whole and with it cut alike.
    """
    from acceptance.render_chromium import chromium, render_svg  # noqa: PLC0415 - starts a browser
    rects = "".join(f'<rect x="{20 + n * 44}" y="{40 + (n % 2) * 100}" width="40" height="60" fill="#0000ff"/>' for n in range(8))
    document = f'{HEAD}<rect width="400" height="300" fill="#fff"/><g opacity="0.5">{rects}</g></svg>'
    (tmp_path / "a.svg").write_text(document, encoding="utf-8")
    with chromium() as browser:
        render_svg(tmp_path / "a.svg", tmp_path / "a.png", 400, browser)
    with Image.open(tmp_path / "a.png") as picture:
        painted = picture.convert("RGB").getpixel((40, 70))
    assert all(abs(got - want) <= 2 for got, want in zip(painted, (128, 128, 255), strict=True)), painted   # blue at 50 % on white
    result = cut.convert_text(document, tmp_path / "a.pptx")
    drawn = [shape for shape in shapes_of(tmp_path / "a.pptx") if shape[5] == ("0000FF",)]
    assert result.ok and len(drawn) == 8 and all(shape[6] == ("50000",) for shape in drawn), "blue at alpha 50 %: the same colour on white"
