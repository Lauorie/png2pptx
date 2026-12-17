"""R1 and R3: dash patterns and nesting are counted where the shape is drawn - through ``<use>``, in any unit, per leaf."""
from __future__ import annotations

import time
from pathlib import Path
from typing import List, Tuple

import pytest
from lxml import etree

from conftest import A, P, shapes, slide_root
from features.shapegeom import frame_px
from svgpptx import ConversionResult, Converter, ErrorCode
from svgpptx.dashes import dash_period, limit_dashes
from svgpptx.lenient import parse_svg
from svgpptx.limits import Limits
from svgpptx.nesting import nesting_work, split_wide_groups

NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
LIMITS = Limits()
QUICK = 5.0
AT_BOUND = 20.0  # an accepted document at a bound: a bound refuses only what costs about 10 s
ZIGZAG = "M0 0" + "".join(f" L{750 if i % 2 else 50} {i * 0.5}" for i in range(1000))   # 700,000 user units of outline
CLIP = '<clipPath id="c"><rect x="0" y="0" width="700" height="500"/></clipPath>'


def doc(body: str, defs: str = "") -> str:
    return f'<svg {NS} viewBox="0 0 800 600"><defs>{defs}</defs>{body}</svg>'


def timed(converter: Converter, tmp_path: Path, svg: str) -> Tuple[ConversionResult, float]:
    started = time.monotonic()
    result = converter.convert_text(svg, tmp_path / "out.pptx")
    return result, time.monotonic() - started


def dashed(root: etree._Element) -> int:
    """How many outlines of a slide carry a dash pattern."""
    return sum(1 for line in root.iter(f"{A}ln") if line.find(f"{A}prstDash") is not None or line.find(f"{A}custDash") is not None)


DENSE = {
    "on the path": doc(f'<path d="{ZIGZAG}" stroke="black" fill="none" stroke-dasharray="0.05 0.05"/>'),
    "on the use": doc('<use href="#p" stroke="black" fill="none" stroke-dasharray="0.05 0.05"/>', f'<path id="p" d="{ZIGZAG}"/>'),
    "on a group around the use": doc('<g stroke-dasharray="0.05 0.05"><g><use href="#p" stroke="black" fill="none"/></g></g>', f'<path id="p" d="{ZIGZAG}"/>'),
    "on the use of a symbol": doc('<use href="#s" stroke="black" fill="none" stroke-dasharray="0.05 0.05"/>',
                                   f'<symbol id="s" viewBox="0 0 800 600"><path d="{ZIGZAG}"/></symbol>'),
    "on the use of a use": doc('<use href="#u" stroke="black" fill="none" stroke-dasharray="0.05 0.05"/>', f'<path id="p" d="{ZIGZAG}"/><g id="u"><use href="#p"/></g>'),
    "in points": doc(f'<path d="{ZIGZAG}" stroke="black" fill="none" stroke-dasharray="0.04pt 0.04pt"/>'),
    "in percent": doc(f'<path d="{ZIGZAG}" stroke="black" fill="none" stroke-dasharray="0.005%"/>'),
    "in em": doc(f'<path d="{ZIGZAG}" stroke="black" fill="none" stroke-dasharray="0.004em"/>'),
    "in millimetres on a use": doc('<use href="#p" stroke="black" fill="none" stroke-dasharray="0.01mm"/>', f'<path id="p" d="{ZIGZAG}"/>'),
    "by a style sheet": doc(f'<style>path{{stroke-dasharray:0.05 0.05}}</style><path d="{ZIGZAG}" stroke="black" fill="none"/>'),
    "with a zero entry": doc(f'<path d="{ZIGZAG}" stroke="black" fill="none" stroke-dasharray="0 0.05"/>'),
    "on a polyline through use": doc('<use href="#p" stroke="black" fill="none" stroke-dasharray="0.05"/>',
                                      '<polyline id="p" points="' + " ".join(f"{750 if i % 2 else 50},{i * 0.5}" for i in range(1000)) + '"/>'),
    "on a long rect in inches": doc('<rect width="700in" height="5" stroke="black" fill="none" stroke-dasharray="0.05"/>'),
}


@pytest.mark.parametrize("where", sorted(DENSE))
def test_a_dash_pattern_that_would_explode_is_drawn_solid_wherever_it_is_set(where: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, DENSE[where])
    assert result.ok and seconds < QUICK, (where, result.error_code, result.error_message)
    assert result.stats["dashes_dropped"] == 1
    assert result.stats["shapes"] + result.stats["pictures"] >= 1 and dashed(slide_root(tmp_path / "out.pptx")) == 0


@pytest.mark.parametrize("pattern", ["-0.05 -0.05", "0.05 -1", "5 x", "5;5"])
def test_a_pattern_a_browser_rejects_is_ignored_and_not_read_as_dashes(pattern: str, converter: Converter, tmp_path: Path) -> None:
    """svg2ooxml takes the absolute value of a negative entry; Chromium ignores the whole attribute."""
    result, seconds = timed(converter, tmp_path, doc(f'<path d="{ZIGZAG}" stroke="black" fill="none" stroke-dasharray="{pattern}"/>'))
    assert result.ok and seconds < QUICK and dashed(slide_root(tmp_path / "out.pptx")) == 0


@pytest.mark.parametrize("svg", [
    doc('<path d="M10 10 L400 10" stroke="black" fill="none" stroke-dasharray="6 3"/>'),
    doc('<use href="#p" stroke="black" fill="none" stroke-dasharray="6 3"/>', '<path id="p" d="M10 10 L400 10"/>'),
    doc('<path d="M10 10 L400 10" stroke="black" fill="none" stroke-dasharray="4.5pt 2.25pt"/>'),
])
def test_an_ordinary_dash_pattern_stays(svg: str, converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, svg)
    assert result.ok and result.stats["dashes_dropped"] == 0 and dashed(slide_root(tmp_path / "out.pptx")) == 1


def test_a_dense_pattern_is_dropped_where_it_is_too_dense_and_nowhere_else() -> None:
    root, _ = parse_svg(doc('<g stroke-dasharray="0.05"><path id="short" d="M0 0 L10 0"/><use id="long" href="#p"/><use id="small" href="#q"/></g>'
                            '<path id="own" d="M0 0 L100 0" stroke-dasharray="5 5"/><use id="plain" href="#p"/>',
                            f'<path id="p" d="{ZIGZAG}"/><path id="q" d="M0 0 L20 0"/>'))
    assert limit_dashes(root) == 1
    values = {node.get("id"): node.get("stroke-dasharray") for node in root.iter() if node.get("id")}
    assert values == {"short": None, "long": "none", "small": None, "own": "5 5", "plain": None, "p": None, "q": None}


def test_the_period_is_read_the_way_svg2ooxml_reads_it() -> None:
    assert dash_period("6 3") == (9.0, 2) and dash_period("5") == (10.0, 2) and dash_period("1,2,3") == (12.0, 6)
    assert dash_period("3pt 3pt") == (8.0, 2) and dash_period("0.005%") == (0.01, 2) and dash_period("1em") == (24.0, 2)
    assert dash_period("0 4") == (8.0, 2), "svg2ooxml drops the zero entry and doubles what is left"
    assert dash_period("none") == (0, 0) and dash_period("0 0") == (0, 0) and dash_period("-1 2") == (0, 0)


# --- R3: every leaf counts, times two for each group around it, and a use continues into its target ---------------

def boxes(tmp_path: Path) -> List[Tuple[float, ...]]:
    return [tuple(round(v, 2) for v in frame_px(shape)) for shape in shapes(slide_root(tmp_path / "out.pptx"))]


def row(count: int) -> str:
    return "".join(f'<rect x="{i % 50 * 10}" y="{i // 50 * 10}" width="6" height="6" fill="red"/>' for i in range(count))


def nested(opening: str, depth: int, leaves: int) -> str:
    return doc(opening * depth + row(leaves) + "</g>" * depth, CLIP)


def use_chain(levels: int, leaves: int = 1, group: str = '<g clip-path="url(#c)"') -> str:
    chain = "".join(f'{group} id="s{i}"><use href="#s{i - 1}"/></g>' for i in range(1, levels))
    return doc(f'<use href="#s{levels - 1}"/>', f'{CLIP}<g id="s0">{row(leaves)}</g>{chain}')


def test_the_work_counts_every_leaf_times_two_per_group() -> None:
    def work(svg: str) -> int:
        return nesting_work(parse_svg(svg)[0])
    assert work(doc(row(7))) == 7
    assert work(nested("<g>", 1, 7)) == 2 * (1 + 7)                       # the group itself and its leaves, doubled
    assert work(nested("<g>", 3, 5)) == 2 + 4 + 8 * (1 + 5)
    assert work(nested("<g>", 16, 3000)) > 3000 * 2 ** 16 > LIMITS.max_nesting_work
    assert work(use_chain(24)) > 2 ** 24                                  # groups reached through use nest all the same
    assert work(doc('<use href="#a"/>', '<g id="a"><use href="#a"/></g>')) < 100   # a cycle ends


def test_plain_groups_reached_through_use_are_written_out_and_merged(converter: Converter, tmp_path: Path) -> None:
    """The reviewer's chain ``<g id="sN"><use href="#sN-1"/></g>``: 24 levels are 25 elements and one shape."""
    result, seconds = timed(converter, tmp_path, use_chain(24, 1, "<g"))
    assert result.ok and seconds < QUICK and result.stats["shapes"] == 1


@pytest.mark.parametrize("name, svg", [
    ("16 clip groups around 3000 shapes", nested('<g clip-path="url(#c)">', 16, 3000)),
    ("19 clip groups around 500 shapes", nested('<g clip-path="url(#c)">', 19, 500)),
    ("12 clip groups around 3900 shapes", nested('<g clip-path="url(#c)">', 12, 3900)),
    ("24 clip groups reached through use", use_chain(24)),
    ("1000 clip groups reached through use", use_chain(1000)),
    ("1000 plain groups reached through use", use_chain(1000, 1, "<g")),
    ("16 clip groups through use around 300 shapes", use_chain(16, 300)),
])
def test_nesting_too_costly_for_its_leaves_is_refused_at_once(name: str, svg: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, svg)
    assert (result.ok, result.error_code) == (False, ErrorCode.NESTING_TOO_DEEP), (name, result.error_code, result.error_message)
    assert seconds < QUICK


def test_plain_wrappers_around_many_shapes_are_merged_until_the_work_fits(converter: Converter, tmp_path: Path) -> None:
    """Twelve plain groups around 500 shapes are over the budget as written (500 x 2**12) and unharmed once merged."""
    _, _ = timed(converter, tmp_path, doc(row(600)))
    flat = boxes(tmp_path)
    assert nesting_work(parse_svg(nested('<g transform="translate(1,2)">', 12, 600))[0]) > LIMITS.max_nesting_work
    result, seconds = timed(converter, tmp_path, nested('<g transform="translate(1,2)">', 12, 600))
    assert result.ok and seconds < QUICK and result.stats["groups_collapsed"] >= 6
    assert boxes(tmp_path) == [(x + 12.0, y + 24.0, w, h) for x, y, w, h in flat]


def test_shallow_groups_of_an_ordinary_drawing_stay_groups(converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, nested("<g>", 4, 200))
    assert result.ok and result.stats["groups_collapsed"] == 0
    assert len(slide_root(tmp_path / "out.pptx").findall(f".//{P}grpSp")) >= 3   # svg2ooxml leaves out the outermost


def test_deep_wrappers_around_several_leaves_keep_every_leaf_in_place(converter: Converter, tmp_path: Path) -> None:
    leaves = ('<rect x="20" y="30" width="10" height="5" fill="red"/><circle cx="60" cy="40" r="4" fill="blue"/>'
              '<g transform="translate(5,5)"><rect x="100" y="10" width="8" height="8"/><rect x="120" y="10" width="8" height="8"/></g>'
              '<text x="20" y="90" font-size="10">label</text>')
    _, _ = timed(converter, tmp_path, doc(leaves))
    shallow = boxes(tmp_path)
    assert len(shallow) == 5
    result, _ = timed(converter, tmp_path, doc('<g transform="translate(0.5,0.25)">' * 40 + leaves + "</g>" * 40))
    assert result.ok and result.stats["groups_collapsed"] >= 28
    assert boxes(tmp_path) == [pytest.approx((x + 20.0, y + 10.0, w, h), abs=0.02) for x, y, w, h in shallow]


# --- svg2ooxml compares every pair of shapes in a group: wide groups are cut into runs ------------------------------

def test_a_wide_flat_document_converts_in_time_with_every_shape_in_order(converter: Converter, tmp_path: Path) -> None:
    """The reviewer's 3,990 shapes in one group took 10.5 s; in runs of 250 they take a quarter of that (9,990: 7 s)."""
    count = LIMITS.max_drawn - 10
    body = "<title>t</title>" + "".join(f'<rect x="{i % 100 * 7}" y="{i // 100 * 7}" width="5" height="5" fill="red"/>' + ("<desc>d</desc>" if i % 900 == 0 else "")
                                         for i in range(count))
    result, seconds = timed(converter, tmp_path, doc(body))
    assert result.ok and seconds < AT_BOUND, (seconds, result.error_code, result.error_message)
    assert boxes(tmp_path) == [(i % 100 * 7.0, i // 100 * 7.0, 5.0, 5.0) for i in range(count)]
    assert slide_root(tmp_path / "out.pptx").findall(f".//{P}grpSp") == []   # svg2ooxml writes a group without attributes as its shapes
    root, _ = parse_svg(doc(body))
    assert split_wide_groups(root) == -(-count // LIMITS.sibling_chunk)
    assert [len(group) for group in root.findall("{http://www.w3.org/2000/svg}g")] == [250] * 39 + [240]
    assert [child.tag.split("}")[1] for child in root][:3] == ["defs", "title", "g"]


def test_a_group_of_ordinary_width_is_not_cut(converter: Converter, tmp_path: Path) -> None:
    result, _ = timed(converter, tmp_path, doc(row(LIMITS.max_siblings)))
    assert result.ok and slide_root(tmp_path / "out.pptx").findall(f".//{P}grpSp") == []
    assert LIMITS.max_siblings >= 782   # the widest group of the development files stays as it is


def test_the_pieces_texts_are_split_into_count_as_shapes(converter: Converter, tmp_path: Path) -> None:
    text = '<text y="20" font-size="10">' + "".join(f'<tspan x="{i % 80 * 10}" y="{20 + i // 80 * 12}">w{i}</tspan>' for i in range(1200)) + "</text>"
    under = (LIMITS.max_drawn - 400) // 1201
    result, seconds = timed(converter, tmp_path, doc(text * under))
    assert (result.ok, result.error_code) == (True, None) and seconds < AT_BOUND    # 8,407 runs: under both bounds
    result, seconds = timed(converter, tmp_path, doc(text * (LIMITS.max_drawn // 1200 + 1)))
    assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX) and seconds < QUICK


def test_texts_drawn_through_use_are_written_out_only_within_a_budget(converter: Converter, tmp_path: Path) -> None:
    """A chain of 1,000 groups that each use the one before: writing the uses out took 68 s of copying."""
    result, seconds = timed(converter, tmp_path, use_chain(1000, 1, "<g"))
    assert not result.ok and result.error_code is ErrorCode.NESTING_TOO_DEEP and seconds < QUICK
    label = '<g id="label"><rect width="30" height="10" fill="none" stroke="black"/><text x="2" y="8" font-size="8">node</text></g>'
    result, seconds = timed(converter, tmp_path, doc("".join(f'<use href="#label" x="{i % 20 * 35}" y="{i // 20 * 14}"/>' for i in range(400)), label))
    assert result.ok and seconds < QUICK and result.stats["text_shapes"] == 400


def test_shapes_and_text_pieces_are_bounded_together(converter: Converter, tmp_path: Path) -> None:
    """6,000 shapes and 4,800 pieces of text are each within their bound and 10,800 boxes on the slide."""
    text = '<text y="20" font-size="10">' + "".join(f'<tspan x="{i % 80 * 10}" y="{20 + i // 80 * 12}">w{i}</tspan>' for i in range(1199)) + "</text>"
    assert LIMITS.max_drawn == 10_000 and LIMITS.max_text_runs > 4 * 1200
    result, seconds = timed(converter, tmp_path, doc(row(6000) + text * 4))
    assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX) and "pieces of text" in (result.error_message or "") and seconds < QUICK
