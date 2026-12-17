"""D23-D27: what 20,000 mutated development files found (``acceptance/fuzz.py``), each as the smallest document that shows it."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import List, Set, Tuple

import pytest
from lxml import etree

from acceptance.validate_xsd import validate
from conftest import A, shapes, slide_root, text_of
from features.shapegeom import frame_px
from svgpptx import ConversionResult, ConversionWarning, Converter, ErrorCode
from svgpptx.lenient import parse_svg
from svgpptx.use_cycles import drop_circular_uses

NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
SVG = "{http://www.w3.org/2000/svg}"


def doc(body: str, root: str = 'viewBox="0 0 200 200"') -> str:
    return f"<svg {NS} {root}>{body}</svg>"


def timed(converter: Converter, tmp_path: Path, svg: str) -> Tuple[ConversionResult, float]:
    started = time.monotonic()
    result = converter.convert_text(svg, tmp_path / "out.pptx")
    return result, time.monotonic() - started


def frames(tmp_path: Path) -> List[Tuple[float, ...]]:
    return [tuple(round(v, 2) for v in frame_px(shape)) for shape in shapes(slide_root(tmp_path / "out.pptx"))]


# --- D23: a <use> inside what it points at (case 19976: 24 s, then out of memory) ---------------------------------

def test_a_group_moved_into_the_group_its_uses_point_at_converts_at_once(converter: Converter, tmp_path: Path) -> None:
    inner = "".join(f'<use href="#bot" x="{i * 10}" y="5"/>' for i in range(13))
    body = f'<defs><g id="bot"><circle cx="9" cy="9" r="4"/><g id="grid">{inner}</g></g></defs><use href="#bot" x="20" y="20"/><use href="#bot" x="60" y="20"/>'
    result, seconds = timed(converter, tmp_path, doc(body))
    assert result.ok and seconds < 5.0, (result.error_code, result.error_message)
    assert result.stats["shapes_removed"] == 13 and len(frames(tmp_path)) == 2   # the two uses outside the circle draw the circle
    assert validate(tmp_path / "out.pptx") == []


def ids_left(markup: str) -> Tuple[int, Set[str]]:
    root, _ = parse_svg(doc(markup))
    removed = drop_circular_uses(root)
    return removed, {use.get("id") for use in root.iter(f"{SVG}use")}


def test_only_the_uses_that_close_a_circle_are_removed() -> None:
    assert ids_left('<use id="self" href="#self"/>') == (1, set())
    assert ids_left('<g id="a"><use id="inside" href="#a"/></g><use id="outside" href="#a"/>') == (1, {"outside"})
    removed, left = ids_left('<g id="a"><use id="ab" href="#b"/></g><g id="b"><use id="ba" href="#a"/></g><use id="start" href="#a"/>')
    assert removed == 1 and "start" in left and len(left) == 2                     # one of the two breaks the circle; the other still draws
    removed, left = ids_left('<defs><g id="outer"><g id="inner"><use id="back" href="#far"/></g></g><g id="far"><use id="in" href="#outer"/></g></defs>'
                             '<use id="start" href="#inner"/>')
    assert removed == 1 and "start" in left
    chain = "".join(f'<g id="s{i}"><use id="u{i}" href="#s{i - 1}"/></g>' for i in range(1, 3000))
    removed, left = ids_left(f'<rect id="s0" width="1" height="1"/>{chain}<use id="top" href="#s2999"/>')   # deep, not circular: no recursion, nothing removed
    assert removed == 0 and len(left) == 3000
    assert ids_left('<rect id="r" width="1" height="1"/><g id="pair"><use id="one" href="#r"/><use id="two" href="#r"/></g>'
                    '<use id="a" href="#pair"/><use id="b" href="#pair"/>') == (0, {"one", "two", "a", "b"})   # a diamond is not a circle


# --- D24: an ok result is a valid package (cases 813, 16674: a:rPr sz="645200") --------------------------------------

@pytest.mark.parametrize("body", [
    '<text x="10" y="150" font-size="8603">A</text>',
    '<g transform="scale(900)"><text x="0" y="0.2" font-size="10">A</text></g>',
    '<text x="10" y="150" font-size="12" letter-spacing="99999">AB</text>',
    '<text x="10" y="150" font-size="0.001">A</text>',
    '<rect width="50" height="50" stroke="black" stroke-width="99999"/>',
])
def test_a_number_out_of_range_in_the_slide_is_clamped_after_every_repair(body: str, converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, doc(body))
    assert result.ok, (result.error_code, result.error_message)
    assert validate(tmp_path / "out.pptx") == []
    sizes = [int(run.get("sz")) for run in slide_root(tmp_path / "out.pptx").iter(f"{A}rPr") if run.get("sz")]
    assert all(100 <= size <= 400000 for size in sizes)


def test_whatever_a_slide_fix_writes_is_clamped_afterwards(inprocess_converter: Converter, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The defect as found (a50b95a): a text fix wrote ``sz="645200"`` after the numbers had been clamped.

    The fixes clamp what they write by now, so the order is held here by a fix that does not: clamping is the last step.
    """
    import re  # noqa: PLC0415

    from svgpptx import package  # noqa: PLC0415
    real = package.fix_slide

    def careless(data: bytes, *rest: object) -> Tuple[bytes, object]:
        fixed, fixes = real(data, *rest)
        return re.sub(rb'sz="\d+"', b'sz="645200"', fixed), fixes
    monkeypatch.setattr(package, "fix_slide", careless)
    result = inprocess_converter.convert_text(doc('<text x="10" y="150" font-size="12">A</text>'), tmp_path / "out.pptx")
    assert result.ok and result.stats["values_clamped"] >= 1 and validate(tmp_path / "out.pptx") == []
    assert [run.get("sz") for run in slide_root(tmp_path / "out.pptx").iter(f"{A}rPr")] == ["400000"]


# --- D25: control characters (case 878: "All strings must be XML compatible") ---------------------------------------

@pytest.mark.parametrize("character", ["\x1e", "\x01", "\x0b", "\x0c", "\x1f", "￾"])
@pytest.mark.parametrize("place", ["<rect width='50' height='50'/>{c}<text x='5' y='80' font-size='10'>ab</text>",
                                   "<text x='5' y='80' font-size='10'>a{c}b</text><rect width='50' height='50'/>",
                                   "<text x='5' y='80' font-size='10' font-family='Ar{c}ial'>ab</text><rect width='50' height='50' id='r{c}'/>"])
def test_a_control_character_is_dropped_not_an_error(place: str, character: str, converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, doc(place.replace("{c}", character)))
    assert result.ok, (result.error_code, result.error_message)
    assert ConversionWarning.XML_RECOVERED in result.warnings and validate(tmp_path / "out.pptx") == []
    assert [text_of(run) for run in slide_root(tmp_path / "out.pptx").iter(f"{A}r")] == ["ab"]


def test_a_nul_byte_ends_in_a_result(converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, doc("<rect width='50' height='50'/>\x00<text x='5' y='80'>ab</text>"))
    assert result.ok or result.error_code in (ErrorCode.INVALID_SVG, ErrorCode.EMPTY_SVG), (result.error_code, result.error_message)


# --- D26: a polygon or polyline in a clip path or mask (cases 1689, 15117: TypeError in svg2ooxml) -------------------

SQUARE = "20,30 80,30 80,90 20,90"
AS_PATH = '<path d="M20 30 L80 30 L80 90 L20 90 Z"/>'


@pytest.mark.parametrize("shape", [f'<polygon points="{SQUARE}"/>', f'<polyline points="{SQUARE}"/>',
                                   f'<g><polygon points="{SQUARE}" fill="white"/></g>'])
@pytest.mark.parametrize("kind", ["clipPath", "mask"])
def test_a_polygon_in_a_clip_path_or_mask_converts_and_clips_like_the_same_path(kind: str, shape: str, converter: Converter, tmp_path: Path) -> None:
    attribute = "clip-path" if kind == "clipPath" else "mask"
    template = '<defs><{kind} id="c">{shape}</{kind}></defs><rect x="0" y="0" width="150" height="150" fill="red" {attribute}="url(#c)"/>'
    reference, _ = timed(converter, tmp_path, doc(template.format(kind=kind, shape=AS_PATH.replace("/>", ' fill="white"/>'), attribute=attribute)))
    assert reference.ok
    expected, pictures = frames(tmp_path), reference.stats["pictures"]
    result, _ = timed(converter, tmp_path, doc(template.format(kind=kind, shape=shape, attribute=attribute)))
    assert result.ok, (result.error_code, result.error_message)
    assert frames(tmp_path) == expected and result.stats["pictures"] == pictures and validate(tmp_path / "out.pptx") == []


@pytest.mark.parametrize("body", [
    f'<clipPath id="unused"><polygon points="{SQUARE}"/></clipPath><rect width="50" height="50"/>',
    f'<mask id="unused"><g><text x="5" y="20">t</text><polyline points="{SQUARE}" marker-end="url(#m)"/></g></mask><rect width="50" height="50"/>',
    f'<defs><polygon id="p" points="{SQUARE}"/><clipPath id="c"><use href="#p"/></clipPath></defs><rect width="150" height="150" clip-path="url(#c)"/>',
    '<clipPath id="c"><polygon points="20,30 80,30 x"/><polygon points="5,5"/><polygon/></clipPath><rect width="50" height="50" clip-path="url(#c)"/>',
])
def test_any_polygon_a_clip_path_holds_ends_in_a_result(body: str, converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, doc(body))
    assert result.ok or result.error_code is ErrorCode.EMPTY_SVG, (result.error_code, result.error_message)
    if result.ok:
        assert validate(tmp_path / "out.pptx") == []


def test_a_polygon_that_is_drawn_stays_a_polygon(converter: Converter, tmp_path: Path) -> None:
    from svgpptx.clip_shapes import polys_in_clips_to_paths  # noqa: PLC0415
    root, _ = parse_svg(doc(f'<polygon id="drawn" points="{SQUARE}"/><clipPath id="c"><polygon id="clip" points="{SQUARE}"/></clipPath>'))
    assert polys_in_clips_to_paths(root) == 1
    assert {node.get("id"): etree.QName(node).localname for node in root.iter() if node.get("id") in ("drawn", "clip")} == {"drawn": "polygon", "clip": "path"}
    assert root.find(f".//{SVG}path").get("d") == "M20 30 L80 30 L80 90 L20 90 Z"


# --- D27: nothing is left in the temporary directory ---------------------------------------------------------------------

def test_a_document_with_web_fonts_leaves_no_directory_behind(tmp_path: Path) -> None:
    def entries() -> Set[str]:
        return {item.name for item in Path(tempfile.gettempdir()).iterdir() if item.name.startswith("svgpptx_")}
    before = entries()
    sheet = "@import url(https://fonts.example/css); @font-face{font-family:W;src:url(https://fonts.example/w.woff2)}"
    with Converter() as private:
        for _ in range(3):
            result = private.convert_text(doc(f"<style>{sheet}</style><text x='5' y='50' font-family='W'>web</text>"), tmp_path / "out.pptx")
            assert result.ok and result.stats["external_fonts_dropped"] >= 1
            assert {name for name in entries() - before if not name.startswith("svgpptx_worker_")} == set()
    assert entries() - before == set()
