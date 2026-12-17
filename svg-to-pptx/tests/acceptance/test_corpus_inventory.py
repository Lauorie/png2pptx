"""Tests for the corpus inventory: what SVG constructs a set of files really uses."""

from __future__ import annotations

from pathlib import Path

from acceptance.corpus_inventory import CATEGORIES, inventory

SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 50" width="10cm" height="5cm">
<!-- a comment -->
<style><![CDATA[
  .a { fill: rgba(0,0,0,0.5); stroke-width: 2px !important }
  g > .b, #c:hover, text.d::before, [data-x] + rect ~ path, * { font-size: 1.5em }
  @media print { .x { stroke: red } }
  @font-face { font-family: X; src: url(x.woff) }
]]></style>
<g transform="translate(10 20) rotate(45)" data-x="1">
  <rect class="a" x="1" y="2" width="3mm" height="4%" fill="#abc"/>
  <path d="M0 0 L10 10 h5 a1 1 0 0 1 2 2 z" style="fill:#aabbcc;stroke:currentColor"/>
  <text x="5" y="5" font-family="'Noto Sans CJK SC', sans-serif" text-anchor="middle">中文 ab&#x05D0;<tspan dy="-0.3em">x</tspan>y</text>
  <image xlink:href="data:image/png;base64,AAAA" width="1" height="1" preserveAspectRatio="none"/>
  <use href="#r"/>
</g></svg>"""

BROKEN = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text x="1" y="9">a &times; b</text></svg>'


def _files(tmp_path: Path, *texts: str) -> list[Path]:
    paths = []
    for index, text in enumerate(texts):
        path = tmp_path / f"f{index}.svg"
        path.write_text(text, encoding="utf-8")
        paths.append(path)
    return paths


def _count(inv: dict, category: str, name: str) -> tuple[int, int]:
    entry = inv[category].get(name)
    return (entry["count"], entry["files"]) if entry else (0, 0)


def test_every_category_is_reported(tmp_path: Path) -> None:
    inv = inventory(_files(tmp_path, SAMPLE))
    assert inv["files"] == 1
    assert set(CATEGORIES) <= set(inv)


def test_elements_and_attributes_are_counted_with_files(tmp_path: Path) -> None:
    inv = inventory(_files(tmp_path, SAMPLE, SAMPLE))
    assert inv["files"] == 2
    assert _count(inv, "elements", "rect") == (2, 2)
    assert _count(inv, "elements", "tspan") == (2, 2)
    assert _count(inv, "attributes", "xlink:href") == (2, 2)
    assert _count(inv, "attributes", "href") == (2, 2)
    assert _count(inv, "attributes", "data-x") == (2, 2)
    assert _count(inv, "attributes", "fill") == (2, 2)


def test_css_properties_selectors_and_at_rules(tmp_path: Path) -> None:
    inv = inventory(_files(tmp_path, SAMPLE))
    assert _count(inv, "css_properties", "fill")[0] == 2  # one in the sheet, one in a style attribute
    assert _count(inv, "css_properties", "stroke")[0] == 2  # @media content is scanned too
    assert _count(inv, "css_properties", "font-size")[0] == 1
    assert _count(inv, "css_properties", "src") == (0, 0), "@font-face descriptors are not properties"
    selectors = set(inv["css_selectors"])
    assert {"class", "id", "type", "universal", "attribute", "pseudo-class", "pseudo-element",
            "child", "adjacent-sibling", "general-sibling"} <= selectors
    assert set(inv["css_at_rules"]) == {"@media", "@font-face"}
    assert _count(inv, "values", "!important")[0] == 1


def test_units_transforms_and_path_commands(tmp_path: Path) -> None:
    inv = inventory(_files(tmp_path, SAMPLE))
    assert {"cm", "mm", "%", "px", "em", "user"} <= set(inv["units"])
    assert set(inv["transforms"]) == {"translate", "rotate"}
    assert set(inv["path_commands"]) == {"M", "L", "h", "a", "z"}


def test_colours_values_and_scripts(tmp_path: Path) -> None:
    inv = inventory(_files(tmp_path, SAMPLE))
    assert {"rgba()", "hex3", "hex6", "currentcolor"} <= set(inv["colors"])
    assert _count(inv, "values", "text-anchor=middle")[0] == 1
    assert _count(inv, "values", "preserveAspectRatio=none")[0] == 1
    assert _count(inv, "values", "font-family=noto sans cjk sc")[0] == 1
    assert _count(inv, "values", "image-href=data:image/png")[0] == 1
    assert _count(inv, "scripts", "cjk-han")[0] == 2
    assert _count(inv, "scripts", "hebrew")[0] == 1
    assert _count(inv, "scripts", "ascii")[0] >= 4


def test_syntax_features_are_counted(tmp_path: Path) -> None:
    inv = inventory(_files(tmp_path, SAMPLE, BROKEN))
    assert _count(inv, "syntax", "xml-declaration")[0] == 1
    assert _count(inv, "syntax", "comment")[0] == 1
    assert _count(inv, "syntax", "cdata")[0] == 1
    assert _count(inv, "syntax", "character-reference")[0] == 1
    assert _count(inv, "syntax", "html-entity")[0] == 1
    assert _count(inv, "syntax", "not-well-formed") == (1, 1)
    assert inv["recovered"] == ["f1.svg"]
