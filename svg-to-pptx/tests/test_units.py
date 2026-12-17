"""The SVG rewriting steps on their own."""
from __future__ import annotations

import pytest
from lxml import etree

from svgpptx.css import inline_css
from svgpptx.geometry import apply, parse_transform, rotation_degrees
from svgpptx.lenient import parse_svg
from svgpptx.text_space import normalise_whitespace
from svgpptx.text_flow import flatten_tspans

NS = 'xmlns="http://www.w3.org/2000/svg"'


def parse(markup: str) -> etree._Element:
    return etree.fromstring(markup.encode("utf-8"))


def test_css_cascade_orders_by_specificity_then_inline_then_important():
    root = parse(f'''<svg {NS}><style>
        text {{ fill: #000000; font-style: normal; }}
        .c {{ fill: #111111; font-style: italic !important; }}
        #one {{ fill: #abcdef; }}
    </style><text id="one" class="c" fill="#999999" style="font-weight:700;font-style:normal">t</text></svg>''')
    inline_css(root)
    text = root[1]
    assert (text.get("fill"), text.get("font-weight"), text.get("font-style")) == ("#abcdef", "700", "italic")
    assert text.get("style") is None


def test_css_child_combinator_does_not_match_grandchildren():
    root = parse(f'<svg {NS}><style>g.a > line {{ stroke: red }}</style><g class="a"><line/><g><line/></g></g></svg>')
    inline_css(root)
    assert [line.get("stroke") for line in root.iter("{http://www.w3.org/2000/svg}line")] == ["red", None]


def test_css_rules_it_cannot_apply_stay_in_the_sheet():
    root = parse(f'<svg {NS}><style>@import url("x.css"); a:hover {{ fill: blue }} .k {{ fill: red }}</style><rect class="k"/></svg>')
    inline_css(root)
    sheet = root[0].text
    assert "@import" in sheet and "a:hover" in sheet and ".k" not in sheet


def test_transform_list_applies_right_to_left():
    matrix = parse_transform("translate(10, 20) scale(2)")
    assert apply(matrix, 1, 1) == pytest.approx((12, 22))
    assert rotation_degrees(parse_transform("rotate(-90 5 5)")) == pytest.approx(-90)


def test_well_formed_svg_is_not_flagged_as_recovered():
    root, recovered = parse_svg(f'<svg {NS}><rect/></svg>')
    assert (recovered, len(root)) == (False, 1)


def test_lenient_parse_keeps_element_and_attribute_case():
    root, recovered = parse_svg(f'<svg {NS} viewBox="0 0 1 1"><linearGradient id="g"></linearGradient><p>x</svg>')
    assert recovered and root.get("viewBox") == "0 0 1 1"
    assert root.find("{http://www.w3.org/2000/svg}linearGradient") is not None


def test_whitespace_is_collapsed_and_trimmed_like_svg_renders_it():
    root = parse(f'<svg {NS}><text>\n   a   <tspan>b</tspan>\n   c  \n</text></svg>')
    normalise_whitespace(root)
    assert etree.tostring(root[0], method="text", encoding="unicode") == "a b c"


def test_preserved_whitespace_is_left_alone():
    root = parse(f'<svg {NS}><text xml:space="preserve">  a  </text></svg>')
    normalise_whitespace(root)
    assert root[0].text == "  a  "


def test_flatten_carries_the_styling_of_outer_spans_to_inner_text():
    root = parse(f'<svg {NS}><text font-size="20">e<tspan font-size="14" dy="-8">a<tspan font-style="italic">x</tspan>b</tspan></text></svg>')
    assert flatten_tspans(root) == 1
    spans = list(root[0])
    assert [(span.text, span.get("font-size"), span.get("font-style"), span.get("dy")) for span in spans] == [
        ("a", "14", None, "-8"), ("x", "14", "italic", None), ("b", "14", None, None)]
