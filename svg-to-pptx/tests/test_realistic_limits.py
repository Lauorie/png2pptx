"""The limits err towards accepting: diagrams of realistic size convert, and so do the same diagrams twice as large (N5).

The five documents are the reviewer's (``gen_realistic.py``): each was refused by a limit although it converts in
1 to 5 s. A limit may refuse only what costs more than about 10 s or 1 GiB (``tools/calibrate_limits.py``).
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Callable, Dict

import pytest
from lxml import etree

from conftest import shapes, slide_root
from svgpptx import Converter
from svgpptx.complexity import measure_references
from svgpptx.lenient import parse_svg

HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1600" height="1200" '
        'viewBox="0 0 1600 1200">')
ICON = '<symbol id="badge" viewBox="0 0 10 10"><circle cx="5" cy="5" r="5"/></symbol>'
BADGE = '<use href="#badge" x="1500" y="1100" width="40" height="40" fill="url(#{0})"/>'


def labels_and_one_gradient_icon(scale: int) -> str:
    stops = "".join(f'<stop offset="{i / 8:.3f}" stop-color="#{i:02x}{i * 20:02x}ff"/>' for i in range(9))
    labels = "".join(f'<text x="{(i % 30) * 52 + 5}" y="{(i // 30) * 24 // scale + 20}" font-size="8">label {i}</text>' for i in range(1200 * scale))
    return f'<defs><linearGradient id="g9">{stops}</linearGradient>{ICON}</defs>{labels}{BADGE.format("g9")}'


def rects_and_one_hatched_icon(scale: int) -> str:
    hatch = "".join(f'<line x1="{i}" y1="0" x2="{i}" y2="12" stroke="#888"/>' for i in range(12))
    rects = "".join(f'<rect x="{(i % 40) * 39 + 5}" y="{(i // 40) * 30 // scale + 5}" width="30" height="20"/>' for i in range(1400 * scale))
    return f'<defs><pattern id="hp" width="12" height="12" patternUnits="userSpaceOnUse">{hatch}</pattern>{ICON}</defs>{rects}{BADGE.format("hp")}'


def hatched_grid(scale: int) -> str:
    hatch = "".join(f'<line x1="{i * 10 // 12}" y1="0" x2="{i * 10 // 12}" y2="10" stroke="#888" stroke-width="0.5"/>' for i in range(12))
    cells = "".join(f'<rect x="{(i % 40) * 30}" y="{(i // 40) * 30 // scale}" width="28" height="{28 // scale}" fill="url(#p)" stroke="#000" '
                    'stroke-width="0.3"/>' for i in range(1600 * scale))
    return f'<defs><pattern id="p" width="10" height="10" patternUnits="userSpaceOnUse">{hatch}</pattern></defs>{cells}'


def labels_of_two_lines(scale: int) -> str:
    return "".join(f'<text x="{(i % 30) * 52 + 5}" y="{(i // 30) * 24 // scale + 20}" font-size="8" font-family="Arial"><tspan>L{i}</tspan>'
                   f'<tspan x="{(i % 30) * 52 + 5}" dy="9">v{i % 97}</tspan></text>' for i in range(1500 * scale))


def flow_chart_in_six_clips(scale: int) -> str:
    clips = "".join(f'<clipPath id="c{i}"><rect x="{i * 5}" y="{i * 5}" width="{1600 - i * 10}" height="{1600 - i * 10}"/></clipPath>' for i in range(6))
    nodes = "".join(f'<g transform="translate({(i % 40) * 39 + 10} {(i // 40) * 58 // scale + 10})"><rect width="34" height="20" rx="3" fill="#def" '
                    f'stroke="#36c"/><text x="17" y="14" font-size="7" text-anchor="middle">N{i}</text></g>' for i in range(800 * scale))
    return f"<defs>{clips}</defs>" + "".join(f'<g clip-path="url(#c{i})">' for i in range(6)) + nodes + "</g>" * 6


DOCUMENTS: Dict[str, Callable[[int], str]] = {
    "labels1200_plus_one_gradient_use": labels_and_one_gradient_icon, "rects1400_plus_one_pattern_use": rects_and_one_hatched_icon,
    "grid40_pattern12": hatched_grid, "labels1500_2tspans": labels_of_two_lines, "flow800_clip6": flow_chart_in_six_clips,
}
DRAWN = {"labels1200_plus_one_gradient_use": 1201, "rects1400_plus_one_pattern_use": 1401, "grid40_pattern12": 1600,
         "labels1500_2tspans": 1500, "flow800_clip6": 1600}


@pytest.mark.parametrize("scale", [1, 2])
@pytest.mark.parametrize("name", list(DOCUMENTS))
def test_a_diagram_of_realistic_size_converts_and_so_does_one_twice_as_large(converter: Converter, tmp_path: Path, name: str, scale: int) -> None:
    result = converter.convert_text(HEAD + DOCUMENTS[name](scale) + "</svg>", tmp_path / "a.pptx")
    assert result.ok, (result.error_code, result.error_message)
    with zipfile.ZipFile(tmp_path / "a.pptx") as package:
        assert package.testzip() is None
        for part in ("[Content_Types].xml", "ppt/presentation.xml", "ppt/slides/slide1.xml"):
            etree.fromstring(package.read(part))
    drawn = len(shapes(slide_root(tmp_path / "a.pptx")))
    assert drawn >= DRAWN[name] * scale - 1, f"{drawn} shapes on the slide"


def test_a_paint_set_on_one_use_is_not_counted_for_the_shapes_that_stand_elsewhere() -> None:
    root, _ = parse_svg(HEAD + labels_and_one_gradient_icon(1) + "</svg>")
    assert measure_references(root).stop_work <= 9 * 2 + 9, "the nine stops, once for the gradient and once for the icon"
    root, _ = parse_svg(HEAD + rects_and_one_hatched_icon(1) + "</svg>")
    assert measure_references(root).reference_work <= 12 + 1


def test_a_paint_inherited_through_a_use_is_counted_for_the_shapes_it_reaches() -> None:
    stops = "".join(f'<stop offset="{i / 50}" stop-color="#000"/>' for i in range(50))
    shapes_ = "".join(f'<rect x="{i}" width="1" height="1"/>' for i in range(40))
    body = (f'<defs><linearGradient id="g">{stops}</linearGradient><g id="many">{shapes_}</g><g id="outer"><use href="#many"/></g></defs>'
            '<g fill="url(#g)"><use href="#outer"/></g><use href="#many" fill="none"/>')
    root, _ = parse_svg(HEAD + body + "</svg>")
    assert measure_references(root).stop_work >= 40 * 50, "through two uses: every rectangle may be filled with the gradient"


REFUSALS = [   # a limit lowered far enough for a small document, the document, and what it measures there
    ("max_elements", 5, "<g/>" * 7, 8),
    ("max_drawn", 3, '<rect width="1" height="1"/>' * 5, 5),
    ("max_path_cost", 100, f'<path d="M0 0{"L1 1" * 150}"/>', 151),
    ("max_text_runs_per_text", 4, "<text>" + "<tspan>a</tspan>" * 6 + "</text>", 7),
    ("max_text_runs", 6, ("<text>" + "<tspan>a</tspan>" * 3 + "</text>") * 2, 8),
    ("max_text_characters", 20, "<text>" + "a" * 30 + "</text>", 30),
    ("max_style_work", 10, "<style>" + ".a{fill:red}" * 4 + "</style>" + '<rect class="a" width="1" height="1"/>' * 3, 20),
    ("max_paint_servers", 2, "<defs>" + "".join(f'<linearGradient id="g{n}"/>' for n in range(3)) + '</defs><rect width="1" height="1"/>', 3),
    ("max_stops", 4, '<defs><linearGradient id="g">' + "<stop/>" * 6 + '</linearGradient></defs><rect width="1" height="1"/>', 6),
    ("max_stop_work", 10, '<defs><linearGradient id="g">' + "<stop/>" * 4 + "</linearGradient></defs>" + '<rect width="1" height="1" fill="url(#g)"/>' * 3, 16),
    ("max_filter_work", 3, '<defs><filter id="f"><feOffset/></filter></defs>' + '<rect width="1" height="1" filter="url(#f)"/>' * 5, 5),
]


@pytest.mark.parametrize("name, limit, body, measured", REFUSALS, ids=[row[0] for row in REFUSALS])
def test_a_refusal_names_the_limit_what_was_measured_and_the_limit_value(name: str, limit: int, body: str, measured: int, tmp_path: Path) -> None:
    import dataclasses  # noqa: PLC0415

    from svgpptx import ConverterConfig, ErrorCode, IsolationConfig, Limits  # noqa: PLC0415
    limits = dataclasses.replace(Limits(), **{name: limit})
    converter = Converter(ConverterConfig(limits=limits, isolation=IsolationConfig(enabled=False)))
    result = converter.convert_text(HEAD + body + "</svg>", tmp_path / "a.pptx")
    assert result.error_code is ErrorCode.TOO_COMPLEX, (result.error_code, result.error_message)
    message = result.error_message or ""
    assert f"({name})" in message and f"limit of {limit:,}" in message and f"{measured:,}" in message, message
