"""Arrowheads: SVG markers become native line ends at the right end of the line."""
from __future__ import annotations

import pytest
from conftest import A, EMU, frame, line_of, shapes

TRIANGLE = ('<marker id="m" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
            'orient="auto-start-reverse"><path d="M0 1L9 5L0 9z" fill="#000"/></marker>')
LINE = '<line x1="50" y1="50" x2="250" y2="50" stroke="#000" stroke-width="2" {attrs}/>'


def ends(shape):
    line = line_of(shape)
    return line.find(f"{A}headEnd"), line.find(f"{A}tailEnd")


def test_marker_end_is_a_native_arrow_at_the_end_of_the_line(convert):
    _, root = convert(LINE.format(attrs='marker-end="url(#m)"'), defs=TRIANGLE)
    assert len(shapes(root)) == 1, "the converter's separate arrowhead outline must be gone"
    head, tail = ends(shapes(root)[0])
    assert head is None
    assert tail is not None and tail.get("type") == "triangle"


def test_marker_start_is_a_native_arrow_at_the_start_of_the_line(convert):
    _, root = convert(LINE.format(attrs='marker-start="url(#m)"'), defs=TRIANGLE)
    head, tail = ends(shapes(root)[0])
    assert tail is None
    assert head is not None and head.get("type") == "triangle"


@pytest.mark.parametrize("content, kind", [
    ('<path d="M0 0L10 5L0 10L3 5z" fill="#000"/>', "stealth"),
    ('<path d="M1 1L9 5L1 9" fill="none" stroke="#000" stroke-width="1.5"/>', "arrow"),
    ('<circle cx="5" cy="5" r="4" fill="#000"/>', "oval"),
    ('<path d="M0 5L5 1L10 5L5 9z" fill="#000"/>', "diamond"),
])
def test_arrowhead_shape_is_recognised(convert, content, kind):
    marker = f'<marker id="m" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto">{content}</marker>'
    _, root = convert(LINE.format(attrs='marker-end="url(#m)"'), defs=marker)
    assert len(shapes(root)) == 1
    assert ends(shapes(root)[0])[1].get("type") == kind


def test_arrowhead_of_another_colour_keeps_its_own_shape_without_the_line_stroke(convert):
    body = '<line x1="50" y1="50" x2="250" y2="50" stroke="#cc0000" stroke-width="2" marker-end="url(#m)"/>'
    _, root = convert(body, defs=TRIANGLE)
    line, outline = shapes(root)
    assert ends(line) == (None, None), "a native arrowhead would take the line's colour"
    border = line_of(outline)
    assert border is None or border.find(f"{A}noFill") is not None, "the outline must not be stroked like the line"


def test_marker_set_on_a_group_reaches_its_lines(convert):
    body = ('<g stroke="#000" stroke-width="2" marker-end="url(#m)">'
            '<line x1="50" y1="50" x2="250" y2="50"/><line x1="50" y1="90" x2="250" y2="90"/></g>')
    _, root = convert(body, defs=TRIANGLE)
    assert [ends(shape)[1] is not None for shape in shapes(root)] == [True, True]


def test_a_small_shape_next_to_an_arrow_is_left_where_it_is(convert):
    body = (LINE.format(attrs='marker-end="url(#m)"')
            + '<g transform="translate(256,42)"><rect width="20" height="19" fill="#e8eef7" stroke="#222"/></g>')
    _, root = convert(body, defs=TRIANGLE)
    line, rectangle = shapes(root)
    assert ends(line)[1] is not None
    assert frame(rectangle)[:2] == (256 * EMU, 42 * EMU)


def test_no_internal_tag_is_left_in_shape_descriptions(convert):
    _, root = convert(LINE.format(attrs='marker-end="url(#m)"'), defs=TRIANGLE)
    assert not [node.get("descr") for node in root.iter() if (node.get("descr") or "").startswith("s2p")]
