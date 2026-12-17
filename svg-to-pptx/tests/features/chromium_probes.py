"""Reproduce the Chromium observations the geometry tests cite ("follow Chromium" expectations).

``python -m tests.features.chromium_probes`` (or ``tests/test_chromium_probes.py``) renders each probe in headless
Chromium and compares the painted bounding box of the non-white pixels with the box recorded here.
A probe is ``(name, svg_body, viewBox, width, expected)``; ``expected`` is ``(x0, y0, x1, y1)`` or None (nothing painted).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

Box = Optional[Tuple[int, int, int, int]]
Probe = Tuple[str, str, str, int, Box]  # name, body, viewBox, width (px, = long edge), expected painted bbox


def painted_bbox(png: Path) -> Box:
    """Bounding box (x0, y0, x1, y1) of the non-white pixels, None when the picture is white."""
    pixels = np.array(Image.open(png).convert("RGB")).astype(int)
    mask = pixels.sum(axis=2) < 740
    if not mask.any():
        return None
    ys, xs = np.where(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


def render_probes(probes: List[Probe]) -> Dict[str, Box]:
    """Painted boxes of the probes, rendered one by one in Chromium."""
    from acceptance.render_chromium import chromium, render_svg  # noqa: PLC0415 - only needed when probing

    found: Dict[str, Box] = {}
    with chromium() as browser, tempfile.TemporaryDirectory() as folder:
        for index, (name, body, view_box, width, _) in enumerate(probes):
            _, _, vw, vh = (float(v) for v in view_box.split())
            svg = Path(folder) / f"p{index}.svg"
            svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}" width="{width}" height="{round(width * vh / vw)}">{body}</svg>')
            png = Path(folder) / f"p{index}.png"
            render_svg(svg, png, width, browser)
            found[name] = painted_bbox(png)
    return found


def close(found: Box, expected: Box, tolerance: int = 1) -> bool:
    if found is None or expected is None:
        return found is expected
    return all(abs(a - b) <= tolerance for a, b in zip(found, expected, strict=True))


F = 'fill="red"'
CIRCLE_BIG = "M{x} 300 A40 40 0 1 1 {x2} 300 Z"
PROBES: List[Probe] = []


def _arc_idiom(x: float, offset: float, expected: Box) -> Probe:
    """C1: a full circle as one arc whose end point is ``offset`` left of its start (viewBox centred on x)."""
    return (f"arc idiom x={x} offset={offset}", f'<path d="M{x} 300 A40 40 0 1 1 {x - offset} 300 Z" {F}/>', f"{x - 100} 200 200 200", 200, expected)


CIRCLE = (60, 100, 140, 180)
PROBES += [_arc_idiom(10, 0.001, CIRCLE), _arc_idiom(10, 0.0001, CIRCLE), _arc_idiom(100, 1e-6, None), _arc_idiom(1500, 0.001, CIRCLE),
           _arc_idiom(1500, 0.0001, CIRCLE), _arc_idiom(1500, 1e-5, None), _arc_idiom(15000, 0.001, CIRCLE), _arc_idiom(15000, 0.0001, None)]


def main() -> int:
    """Print every probe whose Chromium box differs from the recorded one; exit 1 when there is any."""
    found = render_probes(PROBES)
    wrong = [(p[0], found[p[0]], p[4]) for p in PROBES if not close(found[p[0]], p[4])]
    for name, got, want in wrong:
        print(f"DIFFERS {name}: chromium {got}, recorded {want}")
    print(f"{len(PROBES) - len(wrong)} of {len(PROBES)} probes reproduce")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
