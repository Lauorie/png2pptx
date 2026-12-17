"""Chromium observations of fix round 1 about paint and order: opacity (T7), unicode-bidi (T8), decoration colour (T11), calc() (T14).

``PAINT_PROBES``: ``(name, svg body, rectangles, colours)``: the most frequent non-white colour Chromium paints in
each rectangle ``(x0, y0, x1, y1)`` of a 400 x 300 picture (None: nothing painted there).
``tests/test_chromium_probes.py`` reproduces them, and the text probes below, when headless Chromium is available.
"""
from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from features.chromium_text_probes import TextProbe

Colour = Optional[Tuple[int, int, int]]
Rectangle = Tuple[int, int, int, int]
PaintProbe = Tuple[str, str, Tuple[Rectangle, ...], Tuple[Colour, ...]]

BIG = 'x="10" y="100" font-size="80" font-family="Arial"'
RED, BLUE, GREEN = (255, 0, 0), (0, 0, 255), (0, 255, 0)
UNDER_A, UNDER_B = (20, 108, 50, 114), (70, 108, 100, 114)            # the underline below "A" and below "B" of "AB"
STEM_1, STEM_2 = (30, 40, 45, 100), (100, 40, 115, 100)               # the left stems of "HH" in bold
# "A  " + "  B" (preserved spaces): strike and underline between the letters, in the first and the second element
GAP_STRIKE_1, GAP_STRIKE_2, GAP_UNDER_1, GAP_UNDER_2 = (70, 74, 100, 84), (120, 74, 148, 84), (70, 104, 100, 114), (120, 104, 148, 114)   # B starts at 152
GAPS = (GAP_STRIKE_1, GAP_STRIKE_2, GAP_UNDER_1, GAP_UNDER_2)

PAINT_PROBES: List[PaintProbe] = [
    # --- T11: every decoration line has the fill of the nearest element that declares a text-decoration
    ("underline of the text runs under a blue tspan in the text's red",
     f'<text {BIG} fill="#ff0000" text-decoration="underline">A<tspan fill="#0000ff">B</tspan></text>', (UNDER_A, UNDER_B), (RED, RED)),
    ("underline declared on the tspan is the tspan's blue",
     f'<text {BIG} fill="#ff0000">A<tspan fill="#0000ff" text-decoration="underline">B</tspan></text>', (UNDER_A, UNDER_B), (None, BLUE)),
    ("text-decoration-color does nothing on SVG text",
     f'<text {BIG} fill="#ff0000" style="text-decoration:underline;text-decoration-color:#00ff00">A<tspan fill="#0000ff">B</tspan></text>',
     (UNDER_A, UNDER_B), (RED, RED)),
    ("a colour in the text-decoration shorthand does nothing either",
     f'<text {BIG} fill="#ff0000" style="text-decoration:underline #00ff00">AB</text>', (UNDER_A, UNDER_B), (RED, RED)),
    ("text-decoration-color: currentColor does not take color",
     f'<text {BIG} fill="#ff0000" color="#00ff00" style="text-decoration:underline;text-decoration-color:currentColor">AB</text>',
     (UNDER_A, UNDER_B), (RED, RED)),
    ("underline declared on a group has the group's fill",
     f'<g fill="#ff0000" text-decoration="underline"><text {BIG} fill="#0000ff">AB</text></g>', (UNDER_A, UNDER_B), (RED, RED)),
    ("underline declared again on the tspan is the tspan's",
     f'<text {BIG} fill="#ff0000" text-decoration="underline">A<tspan fill="#0000ff" text-decoration="underline">B</tspan></text>',
     (UNDER_A, UNDER_B), (RED, BLUE)),
    ("a tspan that adds a strike paints the underline it inherits in its own blue too",
     f'<text {BIG} fill="#ff0000" text-decoration="underline" xml:space="preserve">A  <tspan fill="#0000ff" text-decoration="line-through">  B</tspan></text>',
     GAPS, (None, BLUE, RED, BLUE)),
    ("the underline has the declaring element's fill-opacity",
     f'<text {BIG} fill="#ff0000" fill-opacity="0.5" text-decoration="underline" xml:space="preserve">A  <tspan fill="#0000ff" fill-opacity="1">  B</tspan></text>',
     GAPS, (None, None, (255, 127, 127), (255, 127, 127))),
    # --- T7: opacity multiplies down the tree and with fill-opacity
    ("opacity on a tspan", f'<text {BIG} font-weight="bold" fill="#ff0000">H<tspan opacity="0.5">H</tspan></text>', (STEM_1, STEM_2), (RED, (255, 126, 126))),
    ("opacity in the style attribute", f'<text {BIG} font-weight="bold" fill="#ff0000">H<tspan style="opacity:0.5">H</tspan></text>', (STEM_1, STEM_2), (RED, (255, 126, 126))),
    ("opacity as a percentage", f'<text {BIG} font-weight="bold" fill="#ff0000">H<tspan opacity="50%">H</tspan></text>', (STEM_1, STEM_2), (RED, (255, 126, 126))),
    ("opacity on the text and on a tspan: 0.5 and 0.25",
     f'<text {BIG} font-weight="bold" fill="#ff0000" opacity="0.5">H<tspan opacity="0.5">H</tspan></text>', (STEM_1, STEM_2), ((255, 126, 126), (255, 189, 189))),
    ("group opacity, fill-opacity and tspan opacity: 0.25 and 0.125",
     f'<g opacity="0.5"><text {BIG} font-weight="bold" fill="#ff0000" fill-opacity="0.5">H<tspan opacity="0.5" fill-opacity="0.5">H</tspan></text></g>',
     (STEM_1, STEM_2), ((255, 190, 190), (255, 222, 222))),
]

S = 'x="200" y="50" font-size="20" font-family="Arial"'
LOGICAL = [200, 213.33, 226.67, 241.11, 246.67, 257.8, 268.92]       # "ABC def" from x = 200
REVERSED = [200, 186.67, 173.33, 158.88, 153.33, 142.2, 131.08]      # each character starts at its right edge and runs left
PLAIN_RTL = [125.52, 138.84, 152.19, 166.62, 172.19, 183.31, 194.44]  # direction rtl alone: left to right, ending at x
INNER = [200, 211.11, 264.48, 250.05, 235.59, 264.48, 270.03]        # ab + CDE reversed in place + fg
INNER_PLAIN = [200, 211.11, 222.25, 236.69, 251.12, 264.48, 270.03]
PAINT_TEXT_PROBES: List[TextProbe] = [
    ("no override", f'<text {S}>ABC def</text>', {"x": LOGICAL}),
    ("bidi-override rtl as attributes", f'<text {S} direction="rtl" unicode-bidi="bidi-override">ABC def</text>', {"x": REVERSED}),
    ("bidi-override rtl in the style", f'<text {S} style="direction:rtl;unicode-bidi:bidi-override">ABC def</text>', {"x": REVERSED}),
    ("isolate-override rtl", f'<text {S} style="direction:rtl;unicode-bidi:isolate-override">ABC def</text>', {"x": REVERSED}),
    ("plaintext rtl: Latin stays left to right and ends at x", f'<text {S} style="direction:rtl;unicode-bidi:plaintext">ABC def</text>', {"x": PLAIN_RTL}),
    ("override on a tspan", f'<text {S}>ab<tspan style="direction:rtl;unicode-bidi:bidi-override">CDE</tspan>fg</text>', {"x": INNER}),
    ("isolate-override on a tspan", f'<text {S}>ab<tspan style="direction:rtl;unicode-bidi:isolate-override">CDE</tspan>fg</text>', {"x": INNER}),
    ("plaintext on a tspan does nothing", f'<text {S}>ab<tspan style="direction:rtl;unicode-bidi:plaintext">CDE</tspan>fg</text>', {"x": INNER_PLAIN}),
    ("RLO ... PDF in the characters is the same order", f'<text {S}>ab&#x202E;CDE&#x202C;fg</text>',
     {"x": [200, 211.11, 264.47, 264.48, 250.05, 235.59, 264.48, 264.48, 270.03]}),
    ("override ltr on Hebrew: logical order left to right", f'<text {S} style="direction:ltr;unicode-bidi:bidi-override">אבג abc</text>',
     {"x": [200, 212.55, 224.52, 232.97, 238.53, 249.66, 260.78]}),
    ("override rtl, anchor middle", f'<text {S} style="direction:rtl;unicode-bidi:bidi-override" text-anchor="middle">ABC def</text>',
     {"x": [237.24, 223.91, 210.57, 196.12, 190.57, 179.45, 168.32]}),
    ("embed rtl on a tspan moves the full stop", f'<text {S}>ab<tspan style="direction:rtl;unicode-bidi:embed">CD.</tspan>fg</text>',
     {"x": [200, 211.11, 227.81, 242.25, 227.81, 256.7, 262.25]}),
    ("isolate rtl on a tspan does the same", f'<text {S}>ab<tspan style="direction:rtl;unicode-bidi:isolate">CD.</tspan>fg</text>',
     {"x": [200, 211.11, 227.81, 242.25, 227.81, 256.7, 262.25]}),
]

# --- T14: font-size expressions: (declaration or attribute on a text inside <g font-size="20">, computed px; None = not a valid size)
CALC_SIZES: List[Tuple[str, Optional[float]]] = [
    ('style="font-size: calc(10px + 20px)"', 30), ('font-size="calc(10px + 20px)"', 30), ('style="font-size: calc(1em + 50%)"', 30),
    ('style="font-size: calc(2 * 12px - 4px / 2)"', 22), ('style="font-size: max(10px, 2em)"', 40), ('style="font-size: calc((1em + 4px) * 1.5)"', 36),
    ('style="font-size: clamp(10px, 5em, 40px)"', 40), ('style="font-size: calc(1rem + 1pt)"', 17.33), ('style="font-size: min(3em, 25px, 2pc)"', 25),
    ('style="font-size: calc(10px + bogus)"', None), ('style="font-size: calc(10px +20px)"', None), ('style="font-size: calc(10px + 20px"', 30),
]
PAINT_TEXT_PROBES += [(f"font-size expression {attributes}", f'<g font-size="20"><text x="10" y="100" {attributes}>H</text></g>',
                       {"size": 20 if size is None else size}) for attributes, size in CALC_SIZES]

# --- T13: capitals are drawn, not stored: "ab" set in capitals advances like "AB" (13.34 px for A at 20 px Arial, 11.12 for a)
PAINT_TEXT_PROBES += [
    ("text-transform: uppercase draws capitals", '<text x="10" y="50" font-size="20" font-family="Arial" style="text-transform:uppercase">ab</text>', {"x": [10, 23.34]}),
    ("no transform", '<text x="10" y="50" font-size="20" font-family="Arial">ab</text>', {"x": [10, 21.12]}),
    ("the attribute text-transform does nothing (CSS only)", '<text x="10" y="50" font-size="20" font-family="Arial" text-transform="uppercase">ab</text>', {"x": [10, 21.12]}),
]


def colours(probes: Sequence[PaintProbe]) -> Dict[str, Tuple[Colour, ...]]:
    """The most frequent non-white colour in every rectangle of every probe, rendered in Chromium."""
    from acceptance.render_chromium import chromium, render_svg  # noqa: PLC0415 - only needed when probing

    found: Dict[str, Tuple[Colour, ...]] = {}
    with chromium() as browser, tempfile.TemporaryDirectory() as folder:
        for index, (name, body, rectangles, _) in enumerate(probes):
            svg = Path(folder) / f"c{index}.svg"
            svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" width="400" height="300">{body}</svg>', encoding="utf-8")
            png = Path(folder) / f"c{index}.png"
            render_svg(svg, png, 400, browser)
            pixels = np.array(Image.open(png).convert("RGB"))
            seen: List[Colour] = []
            for x0, y0, x1, y1 in rectangles:
                counts = Counter(tuple(int(v) for v in pixel) for pixel in pixels[y0:y1, x0:x1].reshape(-1, 3) if tuple(pixel) != (255, 255, 255))
                seen.append(counts.most_common(1)[0][0] if counts else None)
            found[name] = tuple(seen)
    return found


def same_colours(found: Sequence[Colour], expected: Sequence[Colour], tolerance: int = 3) -> bool:
    """True when every rectangle has the recorded colour within a few levels."""
    if len(found) != len(expected):
        return False
    return all((a is None) == (b is None) and (a is None or all(abs(p - q) <= tolerance for p, q in zip(a, b, strict=True)))
               for a, b in zip(found, expected, strict=True))
