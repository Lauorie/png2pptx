"""D20: deeply nested documents convert in time linear in their size, or are refused with a code.

svg2ooxml's ``Group.bbox`` (ir/scene.py:198) recomputes its children's boxes and reads each child
twice (``hasattr(child, "bbox")`` then ``child.bbox``), so a chain of nested ``<g>`` costs 2**depth.
Wrapper groups below a depth that real documents never reach are collapsed before conversion.
"""
from __future__ import annotations

import math
import time
import zipfile
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

import pytest
from lxml import etree

from conftest import A, P, shapes, slide_root
from features.shapegeom import frame_px
from svgpptx import ConversionResult, Converter, ConverterConfig, ErrorCode, IsolationConfig
from svgpptx.lenient import parse_svg
from svgpptx.nesting import NestingTooDeepError

NS = "http://www.w3.org/2000/svg"
RECT = '<rect x="20" y="30" width="10" height="5" fill="red"/>'
CLIP = '<defs><clipPath id="c"><rect x="22" y="30" width="4" height="5"/></clipPath></defs>'
BUDGET = 8.0  # seconds; a depth-24 chain took 26 s before the fix
THREE = RECT + '<circle cx="60" cy="40" r="4" fill="blue"/><rect x="70" y="60" width="8" height="6" fill="green"/>'
THREE_BOXES = [(20.0, 30.0, 10.0, 5.0), (56.0, 36.0, 8.0, 8.0), (70.0, 60.0, 8.0, 6.0)]


@pytest.fixture(scope="module")
def converter() -> Iterator[Converter]:
    """A converter that gives up after ``BUDGET`` seconds: a cost that grows again fails these tests by assertion, not by hanging."""
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1, deadline_seconds=BUDGET))) as bounded:
        yield bounded


def document(opening: str, closing: str, depth: int, leaf: str = RECT, defs: str = "") -> str:
    return f'<svg xmlns="{NS}" viewBox="0 0 100 100">{defs}{opening * depth}{leaf}{closing * depth}</svg>'


def run(converter: Converter, tmp_path: Path, svg: str) -> Tuple[ConversionResult, float]:
    started = time.monotonic()
    result = converter.convert_text(svg, tmp_path / "out.pptx")
    return result, time.monotonic() - started


def slide(tmp_path: Path) -> etree._Element:
    return slide_root(tmp_path / "out.pptx")


def boxes(root: etree._Element) -> List[Tuple[float, ...]]:
    return [tuple(round(v, 3) for v in frame_px(shape)) for shape in shapes(root)]


def alphas(root: etree._Element) -> List[Optional[int]]:
    found = []
    for shape in shapes(root):
        node = shape.find(f"{P}spPr/{A}solidFill/{A}srgbClr/{A}alpha")
        found.append(int(node.get("val")) if node is not None else None)
    return found


KINDS = {
    "plain": ("<g>", "</g>"),
    "transform": ('<g transform="translate(0.001,0)">', "</g>"),
    "opacity": ('<g opacity="0.999">', "</g>"),
    "nested-svg": ("<svg>", "</svg>"),
    "nested-a": ("<a>", "</a>"),
}


@pytest.mark.parametrize("depth", [10, 30, 100, 1000, 5000])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_depth_ends_in_a_result_in_time(kind: str, depth: int, converter: Converter, tmp_path: Path) -> None:
    result, seconds = run(converter, tmp_path, document(*KINDS[kind], depth))
    assert seconds < BUDGET and result.error_code is not ErrorCode.TIMEOUT
    assert result.ok or result.error_code is ErrorCode.NESTING_TOO_DEEP, (result.error_code, result.error_message)
    if depth <= 30:
        assert result.ok
    if kind in ("plain", "transform", "opacity") and depth <= 1000:
        assert result.ok and len(shapes(slide(tmp_path))) == 1  # wrapper groups are collapsed, not refused


@pytest.mark.parametrize("depth", [10, 30, 100, 1000])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_depth_around_several_leaves_ends_in_a_result_in_time(kind: str, depth: int, converter: Converter, tmp_path: Path) -> None:
    """The work doubles per group for every leaf: one leaf under a chain is the cheapest case, so several are tried too."""
    result, seconds = run(converter, tmp_path, document(*KINDS[kind], depth, THREE))
    assert seconds < BUDGET and result.error_code is not ErrorCode.TIMEOUT
    assert result.ok or result.error_code is ErrorCode.NESTING_TOO_DEEP, (result.error_code, result.error_message)
    if depth <= 10:
        assert result.ok
    if kind in ("plain", "transform"):
        assert result.ok, (result.error_code, result.error_message)  # wrappers that carry nothing or a transform are merged at any depth
        shift = depth * 0.001 if kind == "transform" else 0.0
        assert boxes(slide(tmp_path)) == [pytest.approx((x + shift, y, w, h), abs=0.01) for x, y, w, h in THREE_BOXES]
    elif result.ok:
        assert len(shapes(slide(tmp_path))) == 3


def test_a_cost_that_grows_again_fails_by_assertion(tmp_path: Path) -> None:
    """With the merging switched off (``keep_group_depth`` and the work budget out of reach) the same chain must end as ``timeout``.

    This is what the tests above would see if the cost of nesting came back: a result within the deadline, not a hung test run.
    """
    from svgpptx import Limits  # noqa: PLC0415
    unbounded = Limits(keep_group_depth=10 ** 6, max_nesting_work=2 ** 62, max_depth=10 ** 6)
    config = ConverterConfig(limits=unbounded, isolation=IsolationConfig(workers=1, deadline_seconds=3.0))
    with Converter(config) as unprotected:
        result, seconds = run(unprotected, tmp_path, document('<g opacity="0.999">', "</g>", 26, THREE))
    assert (result.ok, result.error_code) == (False, ErrorCode.TIMEOUT) and seconds < BUDGET


@pytest.mark.parametrize("depth", [10, 30, 100, 1000, 5000])
def test_deep_tspans_end_in_a_result_in_time(depth: int, converter: Converter, tmp_path: Path) -> None:
    svg = f'<svg xmlns="{NS}" viewBox="0 0 100 100"><text x="5" y="20">' + '<tspan fill="red">a' * depth + "</tspan>" * depth + "</text></svg>"
    result, seconds = run(converter, tmp_path, svg)
    assert seconds < BUDGET
    assert result.ok or result.error_code is ErrorCode.NESTING_TOO_DEEP, (result.error_code, result.error_message)
    assert result.ok == (depth <= 100)


@pytest.mark.parametrize("opening", ["<g>", "<svg>", "<a>", "<g transform='scale(1)'>"])
def test_unclosed_and_malformed_deep_input_never_raises(opening: str, converter: Converter, tmp_path: Path) -> None:
    svg = f'<svg xmlns="{NS}" viewBox="0 0 100 100">' + opening * 5000 + RECT + "&times;"  # parsed by the lenient route
    result, seconds = run(converter, tmp_path, svg)
    assert seconds < BUDGET and (result.ok or result.error_code is ErrorCode.NESTING_TOO_DEEP), (result.error_code, result.error_message)


def test_the_parser_refuses_what_lxml_cannot_hold() -> None:
    with pytest.raises(NestingTooDeepError):
        parse_svg(document("<g>", "</g>", 3000))


# --- flattening keeps what the groups carried -----------------------------------------------------------

def test_collapsed_plain_groups_leave_the_shape_where_it_was(converter: Converter, tmp_path: Path) -> None:
    run(converter, tmp_path, document("<g>", "</g>", 0))
    reference = boxes(slide(tmp_path))
    result, _ = run(converter, tmp_path, document("<g>", "</g>", 60))
    assert result.ok and boxes(slide(tmp_path)) == reference == [(20.0, 30.0, 10.0, 5.0)]


def test_collapsed_translations_add_up(converter: Converter, tmp_path: Path) -> None:
    depth = 200
    result, _ = run(converter, tmp_path, document('<g transform="translate(0.5,0.25)">', "</g>", depth))
    assert result.ok
    (x, y, w, h), = boxes(slide(tmp_path))
    assert (x, y, w, h) == (pytest.approx(20 + 0.5 * depth, abs=0.01), pytest.approx(30 + 0.25 * depth, abs=0.01), 10.0, 5.0)


def test_collapsed_scales_and_translations_compose_in_order(converter: Converter, tmp_path: Path) -> None:
    opening = '<g transform="translate(1,2)"><g transform="scale(1.01)">'
    depth = 40
    result, _ = run(converter, tmp_path, document(opening, "</g></g>", depth))
    assert result.ok
    # point -> scale(1.01) -> translate(1,2), applied from the innermost pair outwards
    def place(x: float, y: float) -> Tuple[float, float]:
        for _ in range(depth):
            x, y = x * 1.01 + 1, y * 1.01 + 2
        return x, y
    (left, top), (right, bottom) = place(20, 30), place(30, 35)
    (x, y, w, h), = boxes(slide(tmp_path))
    assert (x, y, w, h) == pytest.approx((left, top, right - left, bottom - top), abs=0.01)


def test_a_rotation_far_down_the_chain_is_kept(converter: Converter, tmp_path: Path) -> None:
    rotated = f'<g transform="rotate(90 50 50)">{RECT}</g>'
    run(converter, tmp_path, document("<g>", "</g>", 0, rotated))
    shallow = boxes(slide(tmp_path))
    result, _ = run(converter, tmp_path, document("<g>", "</g>", 40, rotated))
    assert result.ok and boxes(slide(tmp_path)) == shallow


def test_collapsed_opacities_multiply(converter: Converter, tmp_path: Path) -> None:
    depth = 40
    # the first twelve groups stay groups (svg2ooxml keeps only the innermost group opacity when groups nest);
    # the ones below them are merged into the shape, whose opacity is the product
    result, _ = run(converter, tmp_path, document("<g>", "</g>", 12, document('<g opacity="0.98">', "</g>", depth)[len(f'<svg xmlns="{NS}" viewBox="0 0 100 100">'):-6]))
    assert result.ok
    assert alphas(slide(tmp_path)) == [pytest.approx(round(0.98 ** depth * 100000), abs=60)]


def test_an_inherited_fill_reaches_the_shape_and_an_own_fill_still_wins(converter: Converter, tmp_path: Path) -> None:
    leaf = '<rect x="20" y="30" width="10" height="5"/><rect x="40" y="30" width="10" height="5" fill="red"/>'
    result, _ = run(converter, tmp_path, document('<g fill="green">', "</g>", 50, leaf))
    assert result.ok
    colours = [shape.find(f"{P}spPr/{A}solidFill/{A}srgbClr").get("val") for shape in shapes(slide(tmp_path))]
    assert colours == ["008000", "FF0000"]


def test_a_clip_path_survives_the_collapse_of_its_wrappers(converter: Converter, tmp_path: Path) -> None:
    clipped = f'<g clip-path="url(#c)">{RECT}</g>'
    run(converter, tmp_path, document("<g>", "</g>", 0, clipped, CLIP))
    shallow = boxes(slide(tmp_path))
    assert shallow == [(22.0, 30.0, 4.0, 5.0)]
    result, _ = run(converter, tmp_path, document("<g>", "</g>", 50, clipped, CLIP))
    assert result.ok and boxes(slide(tmp_path)) == shallow


def test_opacity_ends_up_on_a_group_that_holds_two_shapes(converter: Converter, tmp_path: Path) -> None:
    pair = RECT + '<rect x="40" y="30" width="10" height="5" fill="blue"/>'
    result, _ = run(converter, tmp_path, document("<g>", "</g>", 12, document('<g opacity="0.98">', "</g>", 30, pair)[len(f'<svg xmlns="{NS}" viewBox="0 0 100 100">'):-6]))
    assert result.ok and alphas(slide(tmp_path)) == [pytest.approx(0.98 ** 30 * 100000, abs=60)] * 2


def test_a_referenced_group_keeps_its_id(converter: Converter, tmp_path: Path) -> None:
    inner = f'<g id="target">{RECT}</g>'
    svg = f'<svg xmlns="{NS}" viewBox="0 0 100 100">' + "<g>" * 30 + inner + "</g>" * 30 + '<use href="#target" x="40"/></svg>'
    result, _ = run(converter, tmp_path, svg)
    assert result.ok and len(shapes(slide(tmp_path))) == 2


# --- what stays deep is refused ----------------------------------------------------------------------------

def test_clip_groups_that_cannot_be_merged_are_refused_when_too_deep(converter: Converter, tmp_path: Path) -> None:
    result, seconds = run(converter, tmp_path, document('<g clip-path="url(#c)">', "</g>", 30, RECT, CLIP))
    assert not result.ok and result.error_code is ErrorCode.NESTING_TOO_DEEP and seconds < 2.0
    result, _ = run(converter, tmp_path, document('<g clip-path="url(#c)">', "</g>", 8, RECT, CLIP))
    assert result.ok


def test_a_wide_flat_document_is_not_mistaken_for_a_deep_one(converter: Converter, tmp_path: Path) -> None:
    body = "".join(f'<g><rect x="{i % 90}" y="{i // 90}" width="1" height="1"/></g>' for i in range(300))
    result, seconds = run(converter, tmp_path, f'<svg xmlns="{NS}" viewBox="0 0 100 100">{body}</svg>')
    assert result.ok and seconds < BUDGET
