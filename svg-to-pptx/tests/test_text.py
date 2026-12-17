"""Text: alignment, rotation, sub/superscripts, multi-line and mixed-style texts."""
from __future__ import annotations

from conftest import A, P, frame, text_of, text_shapes


def alignment(shape):
    return shape.find(f".//{A}pPr").get("algn")


def runs(shape):
    return [(run.find(f"{A}t").text, run.find(f"{A}rPr")) for run in shape.iter(f"{A}r")]


def test_text_anchor_from_a_css_class_centres_the_text(convert):
    _, root = convert('<text x="200" y="50" class="c">Hello</text>',
                      defs="<style>.c { font-size: 14px; text-anchor: middle; }</style>")
    assert alignment(text_shapes(root)[0]) == "ctr"


def test_text_anchor_inherited_from_a_group_centres_the_text(convert):
    _, root = convert('<g text-anchor="middle"><text x="200" y="50" font-size="14">Hello</text></g>')
    assert alignment(text_shapes(root)[0]) == "ctr"


def test_rotated_text_is_rotated_and_clean(convert):
    _, root = convert('<text x="100" y="150" font-size="16" text-anchor="middle" transform="rotate(-90 100 150)">Val.Error</text>')
    shape = text_shapes(root)[0]
    assert shape.find(f".//{A}xfrm").get("rot") == "16200000"
    assert text_of(shape) == "Val.Error"
    assert shape.find(f"{P}nvSpPr/{P}cNvPr").get("descr") is None


def test_rotated_text_keeps_its_runs(convert):
    body = ('<text x="100" y="150" font-size="16" transform="rotate(-90 100 150)">'
            'A<tspan dy="3" font-size="10">raw</tspan><tspan dy="-3"> · Scale</tspan></text>')
    _, root = convert(body)
    found = runs(text_shapes(root)[0])
    assert [text for text, _ in found] == ["A", "raw", " · Scale"]
    assert int(found[1][1].get("baseline")) < 0


def test_dy_shift_becomes_a_native_subscript_in_one_text_box(convert):
    _, root = convert('<text x="100" y="50" font-size="20" text-anchor="middle">P<tspan dy="3" font-size="12">1</tspan></text>')
    boxes = text_shapes(root)
    assert len(boxes) == 1
    (first, _), (second, properties) = runs(boxes[0])
    assert (first, second) == ("P", "1")
    assert int(properties.get("baseline")) < 0
    assert alignment(boxes[0]) == "ctr"


def test_baseline_shift_super_becomes_a_native_superscript(convert):
    _, root = convert('<text x="100" y="50" font-size="20" font-family="Arial">x<tspan baseline-shift="super" font-size="12">2</tspan></text>')
    box = text_shapes(root)[0]
    (first, plain), (second, raised) = runs(box)
    assert (first, plain.get("baseline"), plain.get("sz")) == ("x", None, "1500")
    # super: half the font's height (0.55 em of 12 px = 6.6 px) above the baseline; written at 9 pt / 0.62
    assert (second, raised.get("baseline"), raised.get("sz")) == ("2", "34100", "1452")
    offset = box.find(f".//{A}xfrm/{A}off")
    assert (int(offset.get("x")), int(offset.get("y"))) == (100 * 9525, (50 - 16) * 9525)


def test_no_private_marker_characters_reach_the_slide(convert):
    _, root = convert('<text x="100" y="50" font-size="20">P<tspan dy="3" font-size="12">1</tspan></text>')
    assert not [c for shape in text_shapes(root) for c in text_of(shape) if "" <= c <= ""]


def test_stacked_tspans_become_one_box_per_line_in_order(convert):
    body = ('<text x="100" y="50" font-size="14" text-anchor="middle">'
            '<tspan x="100" dy="0">first</tspan><tspan x="100" dy="20">second</tspan><tspan x="100" dy="20">third</tspan></text>')
    _, root = convert(body)
    boxes = text_shapes(root)
    assert [text_of(box) for box in boxes] == ["first", "second", "third"]
    tops = [frame(box)[1] for box in boxes]
    assert tops == sorted(tops) and len(set(tops)) == 3
    assert {alignment(box) for box in boxes} == {"ctr"}


def test_stacked_line_with_an_inline_styled_span_stays_one_line(convert):
    body = ('<text x="100" y="50" font-size="14" text-anchor="middle"><tspan x="100" dy="0">plain line</tspan>'
            '<tspan x="100" dy="20"><tspan fill="#e02020" font-weight="700">red</tspan> rest</tspan></text>')
    _, root = convert(body)
    assert [text_of(box) for box in text_shapes(root)] == ["plain line", "red rest"]


def test_nested_tspans_keep_every_character_in_reading_order(convert):
    body = ('<text x="200" y="100" font-size="21" text-anchor="middle"><tspan font-style="italic">G</tspan>(<tspan font-style="italic">x</tspan>) = '
            '<tspan font-style="italic">e</tspan><tspan font-size="14" dy="-8">−(<tspan font-style="italic">x</tspan>−μ)</tspan></text>')
    _, root = convert(body)
    boxes = text_shapes(root)
    assert len(boxes) == 1
    assert text_of(boxes[0]) == "G(x) = e−(x−μ)"


def test_space_after_an_inline_span_survives_indented_source(convert):
    body = '<text x="10" y="50" font-size="14">\n    <tspan font-weight="bold">Reasoning:</tspan> Let me think.\n  </text>'
    _, root = convert(body)
    assert text_of(text_shapes(root)[0]) == "Reasoning: Let me think."


def test_semi_bold_weight_is_bold(convert):
    _, root = convert('<text x="10" y="50" font-size="14" font-weight="600">Label</text>')
    assert runs(text_shapes(root)[0])[0][1].get("b") == "1"


def test_dx_gap_keeps_the_words_apart_in_one_box(convert):
    _, root = convert('<text x="200" y="50" font-size="14" text-anchor="middle">k:<tspan dx="10">Yes</tspan></text>')
    boxes = text_shapes(root)
    assert len(boxes) == 1
    assert text_of(boxes[0]) == "k:Yes"
    spaced = [(holder, properties.get("spc")) for holder, properties in runs(boxes[0])]
    assert spaced == [("k", None), (":", "750"), ("Yes", None)]  # 10 px after the colon, in hundredths of a point
