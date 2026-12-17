"""Style values are read as CSS cascades them, so a label's face is the one the judge renders it in."""
from __future__ import annotations

from lxml import etree

from svgrefine.fonts import css_value, kind_of, own_value

CSS = ("@import url('https://fonts.example/css2?family=Roboto+Mono:wght@400..700');text {\n"
       "  font-family: 'Roboto Mono', monospace;\n}\n"
       ".pill-text { font-size: 12.5px; font-weight: 500; fill: #111111; }\n"
       "g text, tspan { fill: #222222 }\n")


def test_type_rules_cascade_below_class_rules() -> None:
    root = etree.fromstring('<svg xmlns="http://www.w3.org/2000/svg"><g><text class="pill-text" fill="#ff0000">a'
                            '<tspan>b</tspan></text><text fill="#00ff00">c</text></g></svg>')
    pill, span, plain = root[0][0], root[0][0][0], root[0][1]
    assert kind_of(css_value(pill, CSS, "font-family")) == "monospace"
    assert own_value(pill, CSS, "fill") == "#111111"
    assert own_value(span, CSS, "fill") == "#222222"
    assert own_value(plain, CSS, "fill") == "#222222"
    assert own_value(plain, CSS, "font-size") is None
