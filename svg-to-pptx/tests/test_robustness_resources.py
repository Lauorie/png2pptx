"""D22: no number or size in the input may make the converter allocate or compute without bound.

Each hostile document is converted in a child process whose peak RSS is read back, so a runaway shows up as a number
(the cases below needed gigabytes or minutes before the limits). Limits: ``numbers.CAPS``/``LIMIT``, ``text_spacing.SPACING_LIMIT`` (a ``dx`` gap is character spacing, no longer a run of spaces),
``complexity`` (shape count, ``<use>`` expansion, gradient stops, dashes).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

from svgpptx import Converter, ErrorCode
from svgpptx.text_spacing import SPACING_LIMIT, spacing_attribute

NS = "http://www.w3.org/2000/svg"
CHILD = r"""
import json, resource, sys, time
from pathlib import Path
from svgpptx import Converter, ConverterConfig, IsolationConfig
svg = open(sys.argv[1], encoding="utf-8").read()
converter = Converter(ConverterConfig(isolation=IsolationConfig(enabled=False)))  # in this process: its memory is what is measured
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
started = time.monotonic()
result = converter.convert_text(svg, Path(sys.argv[2]) / "a.pptx")
print(json.dumps({"ok": result.ok, "code": result.error_code.value if result.error_code else None,
                  "seconds": time.monotonic() - started, "extra_mb": (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / 1024,
                  "stats": dict(result.stats)}))
"""


def measure(svg: str, tmp_path: Path, timeout: float = 90.0) -> Dict[str, Any]:
    source = tmp_path / "in.svg"
    source.write_text(svg, encoding="utf-8")
    done = subprocess.run([sys.executable, "-c", CHILD, str(source), str(tmp_path)], capture_output=True, text=True, timeout=timeout)
    assert done.returncode == 0, done.stderr[-400:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def doc(body: str) -> str:
    return f'<svg xmlns="{NS}" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 100">{body}</svg>'


@pytest.mark.parametrize("value", ["1e6", "1e9", "1e12"])
@pytest.mark.parametrize("body", [
    "<text x='5' y='50' font-size='10'>A<tspan dx='{v}'>B</tspan></text>",
    "<text x='5' y='50' font-size='10'>A<tspan dy='{v}'>B</tspan></text>",
    "<text x='5 {v} 7' y='50' font-size='10'>ABC</text>",
    "<text x='5' y='50' font-size='10' textLength='{v}'>ABC</text>",
    "<text x='5' y='50' font-size='10' letter-spacing='{v}'>ABC</text>",
    "<text x='5' y='50' font-size='10' word-spacing='{v}'>A B C</text>",
    "<text x='5' y='50' font-size='{v}'>ABC</text>",
    "<path d='M0 0 L{v} 0' stroke='red' stroke-dasharray='0.001 0.001' fill='none'/>",
    "<rect width='{v}' height='{v}' rx='{v}' fill='red' stroke='blue' stroke-width='{v}'/>",
    "<defs><filter id='f'><feGaussianBlur stdDeviation='{v}'/></filter></defs><rect width='50' height='50' filter='url(#f)'/>",
    "<defs><filter id='f'><feTurbulence baseFrequency='0.05' numOctaves='{v}'/></filter></defs><rect width='50' height='50' filter='url(#f)'/>",
    "<defs><filter id='f'><feConvolveMatrix order='{v}' kernelMatrix='1'/></filter></defs><rect width='50' height='50' filter='url(#f)'/>",
])
def test_a_huge_number_costs_neither_memory_nor_time(body: str, value: str, tmp_path: Path) -> None:
    out = measure(doc(body.replace("{v}", value)), tmp_path)
    assert out["extra_mb"] < 256 and out["seconds"] < 10, out


def test_a_gap_is_bounded() -> None:
    assert spacing_attribute(1e12, 1500) == SPACING_LIMIT and spacing_attribute(-1e12, 1500) == -SPACING_LIMIT
    assert spacing_attribute(1e300, 1e300) == SPACING_LIMIT


def test_too_many_shapes_are_refused_quickly(tmp_path: Path) -> None:
    out = measure(doc("".join(f"<rect x='{i % 100}' y='{(i // 100) % 100}' width='1' height='1'/>" for i in range(20000))), tmp_path)
    assert (out["ok"], out["code"]) == (False, ErrorCode.TOO_COMPLEX.value) and out["seconds"] < 5 and out["extra_mb"] < 300


def test_a_use_bomb_is_refused_before_it_is_expanded(tmp_path: Path) -> None:
    n = 20
    defs = "<g id='g0'><rect width='1' height='1'/></g>" + "".join(f"<g id='g{i}'><use href='#g{i-1}'/><use href='#g{i-1}' x='1'/></g>" for i in range(1, n))
    out = measure(doc(f"<defs>{defs}</defs><use href='#g{n - 1}'/>"), tmp_path)
    assert out["code"] == ErrorCode.TOO_COMPLEX.value and out["seconds"] < 5


def test_a_reference_cycle_does_not_loop(tmp_path: Path) -> None:
    out = measure(doc("<g id='a'><use href='#b'/><rect width='5' height='5'/></g><g id='b'><use href='#a'/></g>"), tmp_path)
    assert out["seconds"] < 10 and out["code"] in (None, ErrorCode.EMPTY_SVG.value)


def test_a_gradient_with_thousands_of_stops_is_refused(tmp_path: Path) -> None:
    stops = "".join(f"<stop offset='{i / 8000}' stop-color='red'/>" for i in range(8000))  # 5,000 take 7 s and are allowed
    out = measure(doc(f"<defs><linearGradient id='g'>{stops}</linearGradient></defs><rect width='50' height='50' fill='url(#g)'/>"), tmp_path)
    assert out["code"] == ErrorCode.TOO_COMPLEX.value


def test_a_long_dashed_path_is_drawn_solid_not_expanded(tmp_path: Path) -> None:
    d = "M0 0" + "".join(f"L{i % 100} {(i * 7) % 100}" for i in range(1000))
    out = measure(doc(f"<path d='{d}' fill='none' stroke='red' stroke-dasharray='1 1'/>"), tmp_path)
    assert out["ok"] and out["stats"]["dashes_dropped"] == 1 and out["seconds"] < 10 and out["extra_mb"] < 300


def test_an_ordinary_dashed_line_keeps_its_dashes(converter: Converter, tmp_path: Path) -> None:
    result = converter.convert_text(doc("<path d='M0 50 L100 50' stroke='red' stroke-dasharray='4 2'/><rect width='90' height='20' fill='none' stroke='blue' stroke-dasharray='1,1'/>"), tmp_path / "a.pptx")
    assert result.ok and result.stats["dashes_dropped"] == 0


def test_text_of_a_million_characters_and_many_tspans_stay_small(tmp_path: Path) -> None:
    out = measure(doc("<text x='1' y='50' font-size='1'>" + "abc " * 250_000 + "</text>"), tmp_path)
    assert out["extra_mb"] < 300 and out["seconds"] < 20, out
    out = measure(doc("<text x='1' y='50' font-size='1'>" + "<tspan fill='red'>a</tspan>" * 3000 + "</text>"), tmp_path)
    assert out["extra_mb"] < 300 and out["seconds"] < 30, out


def test_a_document_svg2ooxml_would_refuse_for_size_is_refused_with_a_code(tmp_path: Path) -> None:
    out = measure(doc("<rect width='5' height='5'/><!--" + "x" * 25_000_000 + "-->"), tmp_path)
    assert (out["ok"], out["code"]) == (False, ErrorCode.INPUT_TOO_LARGE.value) and out["extra_mb"] < 400
