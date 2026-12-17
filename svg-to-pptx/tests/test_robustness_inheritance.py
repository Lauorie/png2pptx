"""R9: merging wrapper groups must not change anything a child inherits (relative font sizes, weights, em lengths...).

The reference is the same stack of groups where it is not merged (nested less than ``Limits.keep_group_depth``
deep); the subject is that stack below thirteen plain groups, where every wrapper is a candidate for merging.
"""
from __future__ import annotations

from pathlib import Path
from random import Random
from typing import Dict, List, Optional, Tuple

import pytest
from lxml import etree

from conftest import A, P, shapes, slide_root, text_of
from features.shapegeom import frame_px
from svgpptx import Converter
from svgpptx.inheritance import pushed_down
from svgpptx.limits import Limits

NS = "http://www.w3.org/2000/svg"
DEEP = Limits().keep_group_depth + 1
GROUP_PROPERTIES: Dict[str, List[str]] = {
    "font-size": ["40", "20px", "150%", "50%", "2em", "0.5em", "larger", "smaller", "12pt", "medium"],
    "font-weight": ["bold", "normal", "bolder", "lighter", "700"],
    "font-style": ["italic", "normal"],
    "font-family": ["Arial", "Georgia"],
    "fill": ["#cc0000", "#00aa00"],
    "stroke": ['#222222" stroke-width="2', '#775500" stroke-width="0.1em', '#222222" stroke-width="1px'],   # always the pair
    "letter-spacing": ["1", "0.1em", "normal"],
    "text-anchor": ["start", "middle", "end"],
    "transform": ["translate(3,4)", "scale(1.5)", "translate(-2,1) scale(0.8)"],
}
LEAF_PROPERTIES: Dict[str, List[str]] = {
    "font-size": ["10", "50%", "200%", "1.5em", "0.8em", "larger", "smaller", "inherit", "16px"],
    "font-weight": ["bold", "bolder", "lighter", "normal"],
    "fill": ["#123456"],
    "letter-spacing": ["0.2em", "2"],
}


def _attributes(rng: Random, pool: Dict[str, List[str]], chance: float) -> str:
    return "".join(f' {name}="{rng.choice(values)}"' for name, values in pool.items() if rng.random() < chance)


def stack(seed: int) -> str:
    """A random stack of one to five wrapper groups around a text, a rectangle and (sometimes) an inner group."""
    rng = Random(seed)
    depth = rng.randint(1, 5)
    opening = "".join(f"<g{_attributes(rng, GROUP_PROPERTIES, 0.35)}>" for _ in range(depth))
    text = f'<text x="20" y="60"{_attributes(rng, LEAF_PROPERTIES, 0.45)}>Sample<tspan{_attributes(rng, LEAF_PROPERTIES, 0.3)}> run</tspan></text>'
    rect = f'<rect x="30" y="80" width="40" height="20"{_attributes(rng, {"fill": LEAF_PROPERTIES["fill"], "font-size": ["10", "24"]}, 0.5)}/>'
    inner = f'<g{_attributes(rng, GROUP_PROPERTIES, 0.3)}><text x="20" y="140"{_attributes(rng, LEAF_PROPERTIES, 0.4)}>inner</text></g>' if rng.random() < 0.5 else ""
    return opening + text + rect + inner + "</g>" * depth


def document(body: str, wrappers: int) -> str:
    return f'<svg xmlns="{NS}" viewBox="0 0 400 300" width="400" height="300">{"<g>" * wrappers}{body}{"</g>" * wrappers}</svg>'


def signature(root: etree._Element) -> List[Tuple[object, ...]]:
    """What is drawn, shape by shape: frame, text, run properties, fill and outline."""
    found: List[Tuple[object, ...]] = []
    for shape in shapes(root):
        runs = [(text_of(run), run.find(f"{A}rPr").get("sz"), run.find(f"{A}rPr").get("b"), run.find(f"{A}rPr").get("i"),
                 run.find(f"{A}rPr").get("spc"), [c.get("val") for c in run.find(f"{A}rPr").iter(f"{A}srgbClr")],
                 [f.get("typeface") for f in run.find(f"{A}rPr").iter(f"{A}latin")])
                for run in shape.iter(f"{A}r") if run.find(f"{A}rPr") is not None]
        properties = shape.find(f"{P}spPr")
        fills = [c.get("val") for c in properties.findall(f"{A}solidFill/{A}srgbClr")]
        line = properties.find(f"{A}ln")
        outline = None if line is None else (line.get("w"), [c.get("val") for c in line.iter(f"{A}srgbClr")])
        algn = [p.get("algn") for p in shape.iter(f"{A}pPr")]
        found.append((tuple(round(v, 2) for v in frame_px(shape)), runs, fills, outline, algn))
    return found


def convert(converter: Converter, tmp_path: Path, svg: str, name: str) -> Tuple[List[Tuple[object, ...]], int]:
    result = converter.convert_text(svg, tmp_path / f"{name}.pptx")
    assert result.ok, result.error_message
    return signature(slide_root(tmp_path / f"{name}.pptx")), result.stats["groups_collapsed"]


@pytest.mark.parametrize("block", range(8))
def test_a_stack_of_wrappers_is_drawn_the_same_merged_or_not(block: int, converter: Converter, tmp_path: Path) -> None:
    merged_groups = 0
    for seed in range(block * 15, block * 15 + 15):
        body = stack(seed)
        shallow, none = convert(converter, tmp_path, document(body, 0), "shallow")
        deep, merged = convert(converter, tmp_path, document(body, DEEP), "deep")
        assert none == 0
        assert deep == shallow, f"seed {seed}: {body}"
        merged_groups += merged
    assert merged_groups >= 15, "the stacks must really be merged for this comparison to mean anything"


@pytest.mark.parametrize("size, own, expected", [
    ("40", "50%", 1500), ("40", "1.5em", 4500), ("40", "200%", 6000), ("20px", "0.5em", 750), ("40", "larger", None), ("40", "smaller", None),
])
def test_a_relative_font_size_is_still_relative_to_the_merged_group(size: str, own: str, expected: Optional[int], converter: Converter,
                                                                    tmp_path: Path) -> None:
    """The reviewer's case: thirteen wrappers around ``<g font-size="40"><text font-size="50%">`` gave 6 pt instead of 15 pt."""
    body = f'<g font-size="{size}"><text x="20" y="60" font-size="{own}">Sample</text></g>'
    shallow, _ = convert(converter, tmp_path, document(body, 0), "shallow")
    deep, _ = convert(converter, tmp_path, document(body, DEEP), "deep")
    assert deep == shallow
    if expected is not None:  # px to hundredths of a point: x 75
        assert [run[1] for run in deep[0][1]] == [str(expected)]


def element(markup: str) -> etree._Element:
    return etree.fromstring(f'<svg xmlns="{NS}">{markup}</svg>')[0]


@pytest.mark.parametrize("name, value, child, expected", [
    ("font-size", "40", "<text/>", (True, "40")),                                   # not set: takes the group's
    ("font-size", "40", '<text font-size="inherit"/>', (True, "40")),
    ("font-size", "40", '<text font-size="10"/>', (True, None)),                    # absolute: its own stands
    ("font-size", "40", '<text font-size="2rem"/>', (True, None)),                  # relative to the root, not the parent
    ("font-size", "40", '<text font-size="50%"/>', (True, "20px")),
    ("font-size", "12pt", '<text font-size="1.5em"/>', (True, "24px")),
    ("font-size", "50%", '<text font-size="50%"/>', (True, "25%")),                 # both relative: the product, still relative
    ("font-size", "2em", '<text font-size="50%"/>', (True, "1em")),
    ("font-size", "40", '<text font-size="larger"/>', (False, None)),               # only the group's presence can say
    ("font-size", "40", '<text font-size="2ex"/>', (False, None)),
    ("font-size", "40", '<text font-size="calc(1em + 2px)"/>', (False, None)),
    ("font-size", "large", '<text font-size="50%"/>', (False, None)),
    ("font-weight", "bold", '<text font-weight="bolder"/>', (False, None)),
    ("font-weight", "bold", '<text font-weight="700"/>', (True, None)),
    ("stroke-width", "0.1em", "<rect/>", (True, "0.1em")),                          # same font size as the group: same length
    ("stroke-width", "0.1em", '<rect font-size="10"/>', (False, None)),             # computed against the group's font size
    ("stroke-width", "2", '<rect font-size="10"/>', (True, "2")),
    ("fill", "red", '<rect fill="currentColor"/>', (True, None)),
])
def test_what_a_merged_groups_property_becomes_on_a_child(name: str, value: str, child: str, expected: Tuple[bool, Optional[str]]) -> None:
    assert pushed_down(name, value, element(child)) == expected


@pytest.mark.parametrize("body, expected", [
    ('<g font-size="40"><text x="20" y="60" font-size="50%">Sample</text></g>', 20.0),         # the reviewer's case (R9)
    ('<g font-size="40"><g font-size="50%"><text x="20" y="60" font-size="150%">Sample</text></g></g>', 30.0),
    ('<g font-size="12pt"><text x="20" y="60" font-size="1.5em">Sample</text></g>', 24.0),
    ('<g font-size="40"><text x="20" y="60" font-size="larger">Sample</text></g>', 48.0),      # the group has to stay for this one
])
def test_merging_wrappers_before_the_font_sizes_are_resolved_keeps_every_size(body: str, expected: float) -> None:
    """The steps of ``prepare`` resolve the font sizes of texts before wrappers are merged, so end to end nothing

    depends on ``pushed_down`` multiplying relative sizes out (120 random stacks and the cases above convert the
    same with it replaced by "the child's own value stands"; measured for N10). Here the merge runs first, on the
    document as written, and the product's own resolver reads the sizes afterwards: the order must not matter.
    """
    from svgpptx.lenient import parse_svg  # noqa: PLC0415
    from svgpptx.nesting import collapse_wrappers  # noqa: PLC0415
    from svgpptx.text_style import normalise_text_styles  # noqa: PLC0415

    def size(svg: str, merge: bool) -> float:
        root, _ = parse_svg(svg)
        merged = collapse_wrappers(root) if merge else 0
        assert bool(merged) == merge
        normalise_text_styles(root)
        (text,) = list(root.iter(f"{{{NS}}}text"))
        return float(str(text.get("font-size")).removesuffix("px"))

    assert size(document(body, 0), merge=False) == pytest.approx(expected)
    assert size(document(body, DEEP), merge=True) == pytest.approx(expected)
