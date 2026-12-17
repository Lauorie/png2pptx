"""Measure what the bounds of ``svgpptx.Limits`` cost: for every bound a document of the kind that costs most.

For each generator the document is built at 0.5, 1, 2 and 4 times the bound (the other bounds lifted) and converted
in a worker with a 40 s deadline (a row is skipped when half of it took over 15 s); the seconds and the worker's
peak memory are printed as JSON lines. A bound may
refuse only what costs more than about 10 s or 1 GiB, so the ``1x`` row of the costliest kind must stay under that
and the ``2x``/``4x`` rows show how far the bound is from it.

Run one generator per command, capped:  timeout 200 bin/capped -m 3G .venv/bin/python tools/calibrate_limits.py OUT NAME
(``NAME`` from ``--list``).
"""
from __future__ import annotations

import dataclasses
import json
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

from svgpptx import Converter, ConverterConfig, IsolationConfig, Limits

HEAD = '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="1200" viewBox="0 0 1600 1200">'
FACTORS = (0.5, 1.0, 2.0, 4.0)
SKIP_AFTER = 15.0   # seconds
STRUCTURAL = ("max_parse_depth", "max_depth", "keep_group_depth", "max_siblings", "sibling_chunk")
LIFTED = dataclasses.replace(Limits(), **{field.name: 10 ** 12 for field in dataclasses.fields(Limits) if field.name not in STRUCTURAL})


def _at(number: int) -> str:
    return f'x="{(number % 60) * 26}" y="{(number // 60 % 45) * 26}"'


def rects(count: int) -> str:
    return "".join(f'<rect {_at(n)} width="20" height="20" fill="#48c"/>' for n in range(count))


def texts(count: int) -> str:
    return "".join(f'<text {_at(n)} font-size="8">t{n}</text>' for n in range(count))


def two_tspans(count: int) -> str:   # a text is three runs: itself and two tspans
    return "".join(f'<text {_at(n)} font-size="8"><tspan>L{n}</tspan><tspan x="{(n % 60) * 26}" dy="9">v</tspan></text>' for n in range(count // 3))


def one_text(count: int) -> str:
    return '<text font-size="8">' + "".join(f'<tspan x="{(n % 150) * 10}" y="{10 + (n // 150) * 10}">a</tspan>' for n in range(count)) + "</text>"


def curves(count: int) -> str:       # a cubic is three pairs of 2.5 each
    segments = max(count // 7, 1)   # three pairs at 2.5, rounded down
    paths = []
    for number in range(20):
        data = "M0 0" + "".join(f"C{k % 97} {k % 89} {k % 83} {k % 79} {k % 1500} {(k * 7) % 1100}" for k in range(number, number + segments // 20))
        paths.append(f'<path d="{data}" fill="none" stroke="#000"/>')
    return "".join(paths)


def lines(count: int) -> str:        # straight segments in twenty paths
    return "".join('<path d="M0 0' + "".join(f"L{k % 9} {k % 7}" for k in range(count // 20)) + '" fill="none" stroke="#000"/>' for _ in range(20))


def characters(count: int) -> str:
    return "".join(f'<text x="5" y="{10 + n * 5}" font-size="4">{"lorem ipsum " * (count // 2400)}</text>' for n in range(200))


def styled(count: int) -> str:       # rules x elements
    rules = "".join(f".c{n}{{fill:#{n % 4096:03x}}}" for n in range(1000))
    return f"<style>{rules}</style>" + "".join(f'<rect class="c{n % 1000}" {_at(n)} width="9" height="9"/>' for n in range(count // 1000))


def elements(count: int) -> str:
    return "<defs>" + "<g/>" * count + "</defs>" + rects(10)


def stops(count: int) -> str:
    gradient = "".join(f'<stop offset="{n / count:.5f}" stop-color="#{n % 4096:03x}"/>' for n in range(count))
    return f'<defs><linearGradient id="g">{gradient}</linearGradient></defs><rect width="800" height="600" fill="url(#g)"/>'


def stop_work(count: int) -> str:    # a gradient of 50 stops behind every shape
    gradient = "".join(f'<stop offset="{n / 50:.3f}" stop-color="#{n * 80 % 4096:03x}"/>' for n in range(50))
    return f'<defs><linearGradient id="g">{gradient}</linearGradient></defs>' + "".join(
        f'<rect {_at(n)} width="20" height="20" fill="url(#g)"/>' for n in range(count // 50))


def paint_servers(count: int) -> str:
    gradients = "".join(f'<linearGradient id="g{n}"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient>' for n in range(count))
    return f"<defs>{gradients}</defs>" + "".join(f'<rect {_at(n)} width="20" height="20" fill="url(#g{n})"/>' for n in range(count))


def _referenced(kind: str, attribute: str, content: int) -> Callable[[int], str]:
    inner = "".join(f'<rect x="{k * 3}" y="0" width="2" height="30"/>' for k in range(content))
    extra = ' width="30" height="30" patternUnits="userSpaceOnUse"' if kind == "pattern" else ""

    def build(count: int) -> str:
        return f'<defs><{kind} id="r"{extra}>{inner}</{kind}></defs>' + "".join(
            f'<rect {_at(n)} width="24" height="24" {attribute}="url(#r)"/>' for n in range(count // content))
    return build


def markers(count: int) -> str:      # a marker of two shapes on every vertex: they are shapes on the slide
    marker = '<marker id="m" markerWidth="4" markerHeight="4"><circle cx="2" cy="2" r="2"/><rect width="1" height="1"/></marker>'
    points = " ".join(f"{k * 15} {(k % 2) * 10}" for k in range(100))
    return f"<defs>{marker}</defs>" + "".join(
        f'<polyline transform="translate(0 {n * 12})" points="{points}" fill="none" stroke="#000" marker-start="url(#m)" marker-mid="url(#m)" marker-end="url(#m)"/>'
        for n in range(max(count // 200, 1)))


def blurred(count: int) -> str:      # a blur of radius 2 behind every shape: BLUR_UNIT decides what one costs
    return '<defs><filter id="f"><feGaussianBlur stdDeviation="2"/></filter></defs>' + "".join(
        f'<rect {_at(n)} width="20" height="20" filter="url(#f)"/>' for n in range(max(count // 2, 1)))


def nested_clips(count: int) -> str:  # a flow chart of 400 nodes (a group of a box and a label) inside as many clipped groups as give the work
    depth = max((count // 2000).bit_length() - 1, 1)   # a node is 2 for its group, doubled, plus 2 shapes doubled: about 5 before the clips
    clip = '<defs><clipPath id="c"><rect width="1600" height="1200"/></clipPath></defs>'
    nodes = "".join(f'<g transform="translate({(n % 40) * 39} {(n // 40) * 58})"><rect width="34" height="20" fill="#def"/>'
                    f'<text x="3" y="14" font-size="7">N{n}</text></g>' for n in range(400))
    return clip + '<g clip-path="url(#c)">' * depth + nodes + "</g>" * depth


def markup(count: int) -> str:       # declarations in style attributes
    per = count // 1000
    return "".join(f'<rect {_at(n)} width="20" height="20" style="{"fill:#123;stroke:#456;" * (per // 22)}"/>' for n in range(1000))


GENERATORS: Dict[str, Tuple[str, Callable[[int], str]]] = {
    "drawn.rects": ("max_drawn", rects), "drawn.texts": ("max_drawn", texts),
    "text_runs.two_tspans": ("max_text_runs", two_tspans), "text_runs_per_text": ("max_text_runs_per_text", one_text),
    "path_cost.curves": ("max_path_cost", curves), "path_cost.lines": ("max_path_cost", lines), "text_characters": ("max_text_characters", characters),
    "style_work": ("max_style_work", styled), "elements": ("max_elements", elements),
    "stops": ("max_stops", stops), "stop_work": ("max_stop_work", stop_work), "paint_servers": ("max_paint_servers", paint_servers),
    "reference.clip": ("max_reference_work", _referenced("clipPath", "clip-path", 10)),
    "reference.mask": ("max_reference_work", _referenced("mask", "mask", 10)),
    "reference.pattern": ("max_reference_work", _referenced("pattern", "fill", 10)),
    "drawn.markers": ("max_drawn", markers),
    "filter_work.blur": ("max_filter_work", blurred), "nesting_work.clips": ("max_nesting_work", nested_clips),
    "markup_bytes.style": ("max_markup_bytes", markup),
}


def _peak(pid: int) -> Optional[int]:
    try:
        lines = Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines()
    except OSError:
        return None
    return next((int(line.split()[1]) // 1024 for line in lines if line.startswith("VmHWM")), None)


class _Watch(threading.Thread):
    """Follows the peak memory of a worker while it converts (a worker that is killed or replaced takes its record along)."""

    def __init__(self, pid: int) -> None:
        super().__init__(daemon=True)
        self.pid, self.peak, self.done = pid, 0, threading.Event()

    def run(self) -> None:
        while True:
            self.peak = max(self.peak, _peak(self.pid) or 0)
            if self.done.wait(0.05):
                self.peak = max(self.peak, _peak(self.pid) or 0)
                return


def measure(name: str, out: Path) -> None:
    """Convert the documents of one generator and write one JSON line for each to standard output."""
    bound_name, build = GENERATORS[name]
    bound = getattr(Limits(), bound_name)
    last = 0.0
    for factor in FACTORS:
        if last > SKIP_AFTER:   # twice as much again would only show the deadline
            sys.stdout.write(json.dumps({"generator": name, "bound": bound_name, "value": int(bound * factor), "factor": factor,
                                         "lifted": f"not run: half of it took {last} s"}) + "\n")
            continue
        document = HEAD + build(int(bound * factor)) + "</svg>"
        config = ConverterConfig(limits=LIFTED, isolation=IsolationConfig(workers=1, deadline_seconds=40.0))
        with Converter(config) as lifted, Converter(ConverterConfig(isolation=IsolationConfig(workers=1))) as default:
            verdict = default.convert_text(document, out / "default.pptx")
            watch = _Watch(lifted.worker_pids()[0])
            watch.start()
            started = time.monotonic()
            result = lifted.convert_text(document, out / "lifted.pptx")
            seconds = round(time.monotonic() - started, 2)
            watch.done.set()
            watch.join()
            row = {"generator": name, "bound": bound_name, "value": int(bound * factor), "factor": factor,
                   "seconds": seconds, "peak_mb": watch.peak,
                   "lifted": "ok" if result.ok else result.error_code.value if result.error_code else "?",
                   "default": "ok" if verdict.ok else f"{verdict.error_code.value if verdict.error_code else '?'}: {verdict.error_message}"[:150],
                   "svg_kb": len(document) // 1024}
        last = seconds
        sys.stdout.write(json.dumps(row) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    logging.basicConfig(level=logging.CRITICAL)
    if sys.argv[1:] == ["--list"]:
        sys.stdout.write("\n".join(GENERATORS) + "\n")
    else:
        target = Path(sys.argv[1])
        target.mkdir(parents=True, exist_ok=True)
        measure(sys.argv[2], target)
