"""The Chromium text-layout observations the text tests cite as ground truth, kept reproducible.

``python -m tests.features.chromium_text_probes`` (or ``tests/test_chromium_probes.py``) lays every probe out in
headless Chromium and compares what the SVG DOM reports for its first ``<text>`` with the values recorded here
(measured with the Liberation fonts Chromium substitutes for Arial and Times on the build machine).
A probe is ``(name, svg body, expected)``; ``expected`` maps a measurement name (see ``measure``) to its value.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Dict, List, Mapping, Sequence, Tuple

TextProbe = Tuple[str, str, Mapping[str, object]]
VIEW = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 400 300" width="400" height="300">{}</svg>'
_MEASURE_JS = """() => {
  const t = document.querySelector('text');
  if (!t || !t.getNumberOfChars) return {chars: 0, texts: 0, foreign: !!t};
  const n = t.getNumberOfChars(), x = [], y = [], end = [], top = [], bottom = [], rotation = [];
  for (let i = 0; i < n; i++) {
    const p = t.getStartPositionOfChar(i), q = t.getEndPositionOfChar(i), e = t.getExtentOfChar(i);
    x.push(p.x); y.push(p.y); end.push(q.x); top.push(e.y); bottom.push(e.y + e.height); rotation.push(t.getRotationOfChar(i));
  }
  let b = {x: 0, y: 0, width: 0, height: 0};
  try { b = t.getBBox(); } catch (error) {}
  const style = getComputedStyle(t);
  return {chars: n, x0: x[0], y0: y[0], x: x, y: y, end: end, top: top, bottom: bottom, rotation: rotation, left: b.x, right: b.x + b.width,
          box_top: b.y, box_bottom: b.y + b.height, length: n ? t.getComputedTextLength() : 0, size: parseFloat(style.fontSize),
          weight: style.fontWeight, style: style.fontStyle, family: style.fontFamily, caps: style.fontVariantCaps,
          decoration: style.textDecorationLine, spacing: style.letterSpacing, fill: style.fill, visibility: style.visibility,
          texts: document.querySelectorAll('text').length};
}"""


def measure(bodies: Sequence[str]) -> List[Dict[str, object]]:
    """What Chromium's SVG DOM reports for the first text of each body (wrapped in a 400 x 300 px document)."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - only needed when probing

    found: List[Dict[str, object]] = []
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as folder:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 400, "height": 300}, device_scale_factor=1)
            for index, body in enumerate(bodies):
                svg = Path(folder) / f"t{index}.svg"
                svg.write_text(body if body.lstrip().startswith("<svg") else VIEW.format(body), encoding="utf-8")
                page.goto(svg.as_uri())
                found.append(page.evaluate(_MEASURE_JS))
        finally:
            browser.close()
    return found


def _close(found: object, expected: object, tolerance: float) -> bool:
    if isinstance(expected, (list, tuple)):
        return isinstance(found, list) and len(found) == len(expected) and all(_close(f, e, tolerance) for f, e in zip(found, expected))
    if isinstance(expected, float) or (isinstance(expected, int) and isinstance(found, float)):
        return isinstance(found, (int, float)) and abs(found - expected) <= tolerance
    return found == expected


def differences(probes: Sequence[TextProbe], tolerance: float = 0.6) -> List[str]:
    """One line per recorded value that Chromium does not reproduce."""
    wrong = []
    for (name, _, expected), found in zip(probes, measure([probe[1] for probe in probes])):
        wrong += [f"{name}: {key} is {found.get(key)!r}, recorded {value!r}" for key, value in expected.items()
                  if not _close(found.get(key), value, tolerance)]
    return wrong


def text(attributes: str = "", content: str = "Abc", x: float = 10, y: float = 50, size: int = 20) -> str:
    """A one-line text element as the feature tests write it."""
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" {attributes}>{content}</text>'


# --- white space: (markup, the characters a browser lays out) -----------------------------------------
# Chromium's getNumberOfChars() counts the characters after white-space processing; each case reproduces its length.
WHITE_SPACE: List[Tuple[str, str]] = [
    (text("", "a <tspan>b</tspan> c"), "a b c"),
    (text("", "a<tspan> b </tspan>c"), "a b c"),
    (text("", "a <tspan> b </tspan> c"), "a b c"),
    (text("", "  a   b\n   c  "), "a b c"),
    (text("", "a\tb\n\n\tc"), "a b c"),
    (text("", "\n    Reasoning:\n    <tspan font-weight=\"bold\">Let me</tspan>\n    think\n  "), "Reasoning: Let me think"),
    (text("", 'Pre <tspan font-size="30">mid <tspan font-size="10">inner</tspan> back</tspan> post'), "Pre mid inner back post"),
    (text("", '<tspan>mid <tspan font-weight="bold">inner</tspan></tspan> post'), "mid inner post"),
    (text("", "a<tspan> </tspan><tspan> </tspan>b"), "a b"),
    (text("", "\n  <tspan>one</tspan>\n  <tspan>two</tspan>\n"), "one two"),
    (text("", "a<title>tip</title> <desc>d</desc> b"), "a b"),
    (text('xml:space="preserve"', "a   b\n   c  "), "a   b    c  "),
    (text('xml:space="preserve"', "  lead   trail  "), "  lead   trail  "),
    (text('xml:space="preserve"', "a\tb\nc"), "a b c"),
    (text('xml:space="preserve"', '  a<tspan xml:space="default">  b   c  </tspan>  d'), "  a b c   d"),
    (text("", '  a<tspan xml:space="preserve">  b   c  </tspan>  d'), "a  b   c   d"),
    (text('xml:space="default"', "  lead   trail  "), "lead trail"),
    (text('style="white-space:pre"', "a   b\n  c"), "a   b   c"),
    (text('style="white-space:pre-wrap"', "a   b  c"), "a   b  c"),
    (text('style="white-space:break-spaces"', "a   b  c"), "a   b  c"),
    (text('style="white-space:pre-line"', "a   b\n  c"), "a b c"),
    (text('style="white-space:nowrap"', "a   b  c"), "a b c"),
    (text('white-space="pre"', "a   b  c"), "a b c"),  # not a presentation attribute
    (text('xml:space="preserve" style="white-space:normal"', "a   b  c"), "a b c"),
    (text('style="white-space:pre"', 'a<tspan style="white-space:normal">  b  </tspan>  c'), "a b   c"),
    ('<style>.keep{white-space:pre}</style>' + text('class="keep"', "a   b"), "a   b"),
    # Chromium's style sheet for SVG sets white-space on every <text>, so a value on a group never reaches the text
    # (SVG 1.1 lets xml:space inherit; Chromium is the reference).
    ('<g style="white-space:pre">' + text("", "a   b") + "</g>", "a b"),
    ('<g xml:space="preserve">' + text("", " a   b ") + "</g>", "a b"),
    ('<g xml:space="preserve">' + text('xml:space="preserve"', " a   b ") + "</g>", " a   b "),
    (text("", "A   B   C"), "A   B   C"),
    (text("", "A  B C　D"), "A  B C　D"),
    (text("", "1 000"), "1 000"),
    (text('text-anchor="middle"', "  mid  "), "mid"),
    (text('text-anchor="end" xml:space="preserve"', "  end  "), "  end  "),
]

# --- letter spacing: (markup of "Abc def" in 20 px Arial, space Chromium adds after every character in px) -------------
ARIAL = 'font-family="Arial"'
NATURAL_X = [10, 23.33, 34.45, 44.45, 50.02, 61.14, 72.27]  # start of each character of "Abc def" without spacing


def spaced(attributes: str = "", wrapper: str = "@@") -> str:
    return wrapper.replace("@@", text(f"{ARIAL} {attributes}", "Abc def"))


LETTER_SPACING: List[Tuple[str, float]] = [
    (spaced(), 0.0), (spaced('letter-spacing="3"'), 3.0), (spaced('letter-spacing="2px"'), 2.0), (spaced('letter-spacing="-1"'), -1.0),
    (spaced('letter-spacing="0.1em"'), 2.0), (spaced('letter-spacing="10%"'), 2.0), (spaced('letter-spacing="2pt"'), 8 / 3),
    (spaced('letter-spacing="1mm"'), 96 / 25.4), (spaced('letter-spacing="0"'), 0.0), (spaced('letter-spacing="normal"'), 0.0),
    (spaced('letter-spacing="bogus"'), 0.0), (spaced('style="letter-spacing:2pt"'), 8 / 3),
    (spaced('class="wide"', "<style>.wide{letter-spacing:0.25em}</style>@@"), 5.0),
    (spaced("", '<g letter-spacing="3">@@</g>'), 3.0),
    (spaced("", '<g letter-spacing="0.5em" font-size="10">@@</g>'), 5.0),       # em of the group that declares it
    (spaced('letter-spacing="bogus"', '<g letter-spacing="3">@@</g>'), 3.0),    # an invalid value is no declaration
    (spaced('letter-spacing="inherit"', '<g letter-spacing="3">@@</g>'), 3.0),
    (spaced('letter-spacing="normal"', '<g letter-spacing="3">@@</g>'), 0.0),
    (spaced("", '<g style="letter-spacing:1.5px"><g>@@</g></g>'), 1.5),
]
# Runs with their own spacing: Ab (3) cd (0) ef (1em of 10 px) gh (3); the starts Chromium reports.
SPACING_PER_RUN = text(f'{ARIAL} letter-spacing="3"', 'Ab<tspan letter-spacing="0">cd</tspan><tspan letter-spacing="1em" font-size="10">ef</tspan>gh')
SPACING_PER_RUN_X = [10, 26.33, 40.47, 50.47, 61.59, 77.14, 89.94, 104.05]
# dx: a gap in front of a character; in front of the first one it moves the text. Starts of A, B, C, D (E).
DX_GAPS: List[Tuple[str, List[float]]] = [
    (text(ARIAL, 'AB<tspan dx="30">CD</tspan>'), [10, 23.33, 66.69, 81.13]),
    (text(ARIAL, 'AB<tspan dx="-5">CD</tspan><tspan dx="2em">E</tspan>'), [10, 23.33, 31.69, 46.13, 100.58]),
    (text(f'{ARIAL} text-anchor="middle"', 'AB<tspan dx="30">CD</tspan>', x=100), [57.21, 70.54, 113.9, 128.34]),
    (text(f'{ARIAL} text-anchor="middle"', '<tspan dx="30">AB</tspan>CD', x=100), [102.21, 115.54, 128.9, 143.34]),
    (text(f'{ARIAL} dx="5 10 15"', "ABCD"), [15, 38.34, 66.69, 81.13]),
]

# --- baselines: how far below its alphabetic position Chromium draws a text, in em, per kind of face ------------------
# (family, ascent in em, {dominant-baseline: em}); the values the converter uses are svgpptx.text_baseline.BASELINES.
BASELINE_FACES: List[Tuple[str, float, Dict[str, float]]] = [
    ("Arial", 0.9, {"middle": 0.264, "central": 0.35, "hanging": 0.72, "mathematical": 0.45, "text-before-edge": 0.9,
                    "text-after-edge": -0.2, "ideographic": -0.2}),
    ("Times New Roman", 0.9, {"middle": 0.223, "central": 0.35, "hanging": 0.72, "mathematical": 0.45, "text-before-edge": 0.9,
                              "text-after-edge": -0.2, "ideographic": -0.2}),
    ("Courier New", 0.85, {"middle": 0.264, "central": 0.275, "hanging": 0.68, "mathematical": 0.425, "text-before-edge": 0.85,
                           "text-after-edge": -0.3, "ideographic": -0.3}),
]
ALPHABETIC = ("auto", "alphabetic", "text-top", "text-bottom", "use-script", "no-change", "reset-size", "bogus")  # no shift
# Inline runs of "A<tspan ...>B</tspan>C" in 20 px Arial: (attributes of the tspan, rise of B in px, rise of C in px).
INLINE_RISES: List[Tuple[str, float, float]] = [
    ('alignment-baseline="hanging"', -14.4, 0), ('alignment-baseline="middle"', -5.28, 0), ('alignment-baseline="central"', -7, 0),
    ('alignment-baseline="text-before-edge"', -18, 0), ('alignment-baseline="text-after-edge"', 4, 0),
    ('alignment-baseline="mathematical"', -9, 0), ('alignment-baseline="baseline"', 0, 0),
    ('dominant-baseline="hanging"', -14.4, 0), ('dominant-baseline="central"', -7, 0),
    ('baseline-shift="0.5em"', 10, 0), ('baseline-shift="sub"', -11, 0), ('baseline-shift="super"', 11, 0),
    ('baseline-shift="5"', 5, 0), ('baseline-shift="-5"', -5, 0), ('baseline-shift="50%"', 10, 0), ('baseline-shift="-50%"', -10, 0),
    ('baseline-shift="sub" font-size="10"', -5.5, 0), ('baseline-shift="super" font-size="10"', 5.5, 0),
    ('baseline-shift="50%" font-size="10"', 5, 0), ('baseline-shift="0"', 0, 0), ('baseline-shift="baseline"', 0, 0),
    ('dy="-8"', 8, 8), ('dy="0.5em" font-size="10"', -5, -5), ('dy="5" baseline-shift="super"', 6, -5),
]


def inline(attributes: str) -> str:
    return text(ARIAL, f"A<tspan {attributes}>B</tspan>C")


def _tops(attributes: str, rise: float, after: float) -> List[float]:
    """The tops of the cells of A, B and C: ascent 0.9 em of each run's size above its baseline."""
    size = 10 if 'font-size="10"' in attributes else 20
    return [32, 50 - rise - 0.9 * size, 32 - after]


TEXT_PROBES: List[TextProbe] = [(f"white space #{index}", body, {"chars": len(shown)}) for index, (body, shown) in enumerate(WHITE_SPACE)]
TEXT_PROBES += [(f"dominant-baseline {value} in {family}", text(f'font-family="{family}" dominant-baseline="{value}"', "Ax"),
                 {"top": [50 + (em - ascent) * 20] * 2})
                for family, ascent, table in BASELINE_FACES for value, em in [*table.items(), *((name, 0.0) for name in ALPHABETIC)]]
TEXT_PROBES += [(f"inline rise {attributes}", inline(attributes), {"top": _tops(attributes, rise, after)}) for attributes, rise, after in INLINE_RISES]
TEXT_PROBES += [
    ("dominant-baseline is inherited by a smaller run", text(f'{ARIAL} dominant-baseline="central"', 'A<tspan font-size="10">B</tspan>C'), {"top": [39, 44.5, 39]}),
    ("dominant-baseline from a group", f'<g dominant-baseline="central">{text(ARIAL, "ABC")}</g>', {"top": [39, 39, 39]}),
    ("alignment-baseline on the text", text(f'{ARIAL} alignment-baseline="central"', "ABC"), {"top": [39, 39, 39]}),
    ("baseline-shift on the text", text(f'{ARIAL} baseline-shift="super"', "ABC"), {"top": [21, 21, 21]}),
    ("a dy on the first characters moves the line", text(ARIAL, '<tspan dy="5">AB</tspan>C'), {"top": [37, 37, 37]}),
]
TEXT_PROBES += [(f"letter spacing #{index}", body, {"x": [x + position * space for position, x in enumerate(NATURAL_X)]})
                for index, (body, space) in enumerate(LETTER_SPACING)]
TEXT_PROBES += [("letter spacing per run", SPACING_PER_RUN, {"x": SPACING_PER_RUN_X})]
TEXT_PROBES += [(f"dx gap #{index}", body, {"x": starts}) for index, (body, starts) in enumerate(DX_GAPS)]
# The spacing after the last character counts for the anchor: in an end-anchored ABCD with 10 px spacing the advance of D
# (14.44 px of glyph + 10 px of spacing) ends on x, so its ink ends 10 px before x.
TEXT_PROBES += [("letter spacing and text-anchor end", text(f'{ARIAL} text-anchor="end" letter-spacing="10"', "ABCD", x=100),
                 {"x": [4.42, 27.75, 51.09, 75.53], "end": [27.77, 51.11, 75.55, 100.0]})]


# --- positions with units: (markup, x and y of the first character) -----------------------------------
POSITIONS: List[Tuple[str, float, float]] = [
    ('<text x="50%" y="50" font-size="20">Abc</text>', 200, 50), ('<text x="30pt" y="50" font-size="20">Abc</text>', 40, 50),
    ('<text x="2em" y="50" font-size="20">Abc</text>', 40, 50), ('<text x="1in" y="50" font-size="20">Abc</text>', 96, 50),
    ('<text x="10mm" y="50" font-size="20">Abc</text>', 37.8, 50), ('<text x="1cm" y="2pc" font-size="20">Abc</text>', 37.8, 32),
    ('<text x="10" y="50%" font-size="20">Abc</text>', 10, 150), ('<text x="10" y="3em" font-size="20">Abc</text>', 10, 60),
    ('<text x="10" y="60pt" font-size="20">Abc</text>', 10, 80), ('<text font-size="20">Abc</text>', 0, 0),
    ('<text y="50" font-size="20"><tspan x="25%" y="10%">Abc</tspan></text>', 100, 30),
    ('<text y="50" font-size="20"><tspan x="2em" font-size="30">Abc</tspan></text>', 60, 50),          # the em of the tspan
    ('<text x="10" y="50" dx="5" dy="1em" font-size="20">Abc</text>', 15, 70),
    ('<text x="10" y="50" dx="10%" dy="10%" font-size="20">Abc</text>', 50, 80),                        # shares of the viewport
    ('<g font-size="40"><text x="1em" y="1em" font-size="50%">Abc</text></g>', 20, 20),                 # the text's own size
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600" width="400" height="300"><text x="50%" y="50%" font-size="20">Abc</text></svg>',
     400, 300),                                                                                         # of the viewBox
    ('<text x="2ex" y="50" font-size="20" font-family="Arial">Abc</text>', 21.13, 50),                  # Arial's x-height: 0.528 em
]
TEXT_PROBES += [(f"position #{index}", body, {"x0": float(x), "y0": float(y)}) for index, (body, x, y) in enumerate(POSITIONS)]
# A text drawn through <use>: the use's x / y and transform move it; a use of a group draws the group's text.
USED = '<defs><text id="tt" x="10" y="50" font-size="20">Used</text><g id="gg"><text x="10" y="50" font-size="20">Used</text></g></defs>'


# --- characters positioned one by one: (markup, x of every character, y of every character) -------------
SCRIPTS = ('<text x="20" y="100" font-size="17" font-style="italic" font-family="Times New Roman">s<tspan font-size="13" dy="-7" dx="1">(1)</tspan>'
           '<tspan font-size="13" dy="12" dx="-15">t-h</tspan></text>')   # a subscript under a superscript, as the corpus writes it
CHUNKS: List[Tuple[str, List[float], List[float]]] = [
    ('<text x="100 150 200" y="50" font-size="20" text-anchor="middle" font-family="Arial">ABC</text>', [93.33, 143.33, 192.77], [50, 50, 50]),
    ('<text x="100 150 200" y="50" font-size="20" text-anchor="end" font-family="Arial">ABC</text>', [86.66, 136.66, 185.55], [50, 50, 50]),
    ('<text x="10 40" y="50 60" font-size="20" font-family="Arial">ABC</text>', [10, 40, 53.34], [50, 60, 60]),
    ('<text x="10" y="50" dx="0 5 5" dy="0 3 3" font-size="20" font-family="Arial">ABC</text>', [10, 28.34, 46.69], [50, 53, 56]),
    ('<text x="10" y="50" font-size="20" font-family="Arial">AB<tspan dx="-30">CD</tspan></text>', [13.31, 26.64, 10, 24.44], [50, 50, 50, 50]),
    ('<text x="10" y="50" font-size="20" font-family="Arial">AB<tspan dx="-10">CD</tspan></text>', [10, 23.34, 26.68, 41.12], [50, 50, 50, 50]),
    ('<text x="10 23.34 36.68 51.12" y="50" font-size="20" font-family="Arial">AB<tspan fill="red">CD</tspan></text>', [10, 23.34, 36.68, 51.12], [50] * 4),
    ('<text y="50" font-size="20" font-family="Arial"><tspan x="10 60">AB</tspan><tspan y="80">CD</tspan></text>', [10, 60, 73.34, 87.78], [50, 50, 80, 80]),
    (SCRIPTS, [20, 27.61, 31.94, 38.44, 27.77, 31.38, 35.71], [100, 93, 93, 93, 105, 105, 105]),
    ('<text x="100" y="50" font-size="20" font-family="Arial" text-anchor="middle">AB<tspan dx="-30">CD</tspan></text>', [88.31, 101.64, 85, 99.44], [50] * 4),
    ('<text x="100" y="50" font-size="20" font-family="Arial" text-anchor="end">AB<tspan dx="-30">CD</tspan></text>', [73.31, 86.64, 70, 84.44], [50] * 4),
]
TEXT_PROBES += [(f"chunks #{index}", body, {"x": xs, "y": [float(y) for y in ys]}) for index, (body, xs, ys) in enumerate(CHUNKS)]


# --- textLength, vertical text, right-to-left text, text on a path ---------------------------------------
STRETCHED_X = [10, 45.37, 78.52, 110.55, 138.14, 171.29, 204.44]   # "Abc def" over 200 px: 22.03 px more after each character but the last
ON_A_LINE = '<defs><path id="p" d="M10 100 L200 100"/></defs><text font-size="20" font-family="Arial"><textPath href="#p" startOffset="50%" text-anchor="middle">Straight</textPath></text>'
UP_HILL = '<defs><path id="p" d="M50 250 L250 50"/></defs><text font-size="20" font-family="Arial"><textPath href="#p" startOffset="20">Up hill</textPath></text>'
ON_AN_ARC = ('<path id="c" d="M 46 102 A 35 35 0 0 1 114 102" fill="none"/><text font-size="8" font-family="Arial" text-anchor="middle">'
             '<textPath href="#c" startOffset="50%">HERITAGE WALK</textPath></text>')
TEXT_PROBES += [
    ("textLength adds spacing between the characters", text(f'{ARIAL} textLength="200"', "Abc def"), {"x": STRETCHED_X, "right": 210.0}),
    ("textLength with spacingAndGlyphs has the same length", text(f'{ARIAL} textLength="200" lengthAdjust="spacingAndGlyphs"', "Abc def"), {"left": 10.0, "length": 200.0}),
    ("textLength squeezes", text(f'{ARIAL} textLength="40"', "Abc def"), {"left": 10.0, "right": 50.0}),
    ("vertical text runs down from y, centred on x", text(f'{ARIAL} writing-mode="tb"', "Abc def", x=100),
     {"x0": 100.0, "y0": 50.0, "left": 89.0, "right": 111.0, "box_top": 50.0, "box_bottom": 118.27}),
    ("vertical-lr runs down too", text(f'{ARIAL} style="writing-mode:vertical-lr"', "Abc def", x=100), {"x0": 100.0, "y0": 50.0, "box_bottom": 118.27}),
    ("a centred vertical text", text(f'{ARIAL} writing-mode="vertical-rl" text-anchor="middle"', "Abc def", x=100, y=100), {"box_top": 65.87, "box_bottom": 134.13}),
    ("Hebrew starts at x in a left-to-right document", text(ARIAL, "שלום עולם", x=100), {"left": 100.0, "right": 190.11}),
    ("Hebrew with text-anchor end ends at x", text(f'{ARIAL} text-anchor="end"', "שלום", x=100), {"left": 56.03, "right": 100.0}),
    ("direction rtl: start is the right edge", text(f'{ARIAL} direction="rtl"', "Hello world", x=100), {"left": 1.06, "right": 100.0}),
    ("text on a straight path", ON_A_LINE, {"x0": 70.52, "y0": 100.0}),
    ("text on an arc", ON_AN_ARC, {"x0": 51.77, "y0": 89.41}),
    ("text up a straight path", UP_HILL, {"x0": 64.14, "y0": 235.86, "rotation": [-45.0] * 7}),
]


# --- computed styling: (name, markup, what getComputedStyle reports for the text) -----------------------
G20 = '<g font-size="20">@@</g>'
STYLES: List[TextProbe] = [
    ("no font-size is 16 px", '<text x="10" y="50">Abc</text>', {"size": 16}),
    *[(f"font-size {keyword}", f'<text x="10" y="50" font-size="{keyword}">Abc</text>', {"size": pixels}) for keyword, pixels in
      [("xx-small", 9), ("x-small", 10), ("small", 13), ("medium", 16), ("large", 18), ("x-large", 24), ("xx-large", 32), ("xxx-large", 48),
       ("12pt", 16), ("0.25in", 24)]],
    *[(f"font-size {value} in a 20 px group", G20.replace("@@", f'<text x="10" y="50" font-size="{value}">Abc</text>'), {"size": pixels})
      for value, pixels in [("larger", 24.0), ("smaller", 16.6667), ("150%", 30), ("2em", 40), ("2rem", 32), ("bogus", 20), ("-5", 20)]],
    ("the font attribute is no presentation attribute", '<text x="10" y="50" font="italic bold 24px Georgia, serif">Abc</text>',
     {"size": 16, "weight": "400", "style": "normal"}),
    ("font shorthand in style", '<text x="10" y="50" style="font:italic bold 24px Georgia, serif">Abc</text>',
     {"size": 24, "weight": "700", "style": "italic", "family": "Georgia, serif"}),
    ("font shorthand with a line height", '<text x="10" y="50" style="font:italic 700 24px/30px Georgia, serif">Abc</text>',
     {"size": 24, "weight": "700", "style": "italic", "family": "Georgia, serif"}),
    ("font shorthand from a style sheet", '<style>.f{font:italic small-caps bold 18px Courier}</style><text class="f" x="10" y="50">Abc</text>',
     {"size": 18, "weight": "700", "style": "italic", "caps": "small-caps", "family": "Courier"}),
    ("font shorthand resets what it leaves out", '<text x="10" y="50" font-weight="bold" font-style="italic" style="font:20px Arial">Abc</text>',
     {"size": 20, "weight": "400", "style": "normal"}),
    ("a longhand after the shorthand wins", '<text x="10" y="50" style="font:20px Arial; font-weight:bold">Abc</text>', {"size": 20, "weight": "700"}),
    ("an invalid shorthand is ignored", '<text x="10" y="50" font-size="30" style="font:bold Arial">Abc</text>', {"size": 30, "weight": "400"}),
    ("font shorthand with a keyword size", '<text x="10" y="50" style="font:oblique 300 large fantasy">Abc</text>', {"size": 18, "weight": "300"}),
    ("font shorthand in em", G20.replace("@@", '<text x="10" y="50" style="font:1.5em Arial">Abc</text>'), {"size": 30}),
    ("font shorthand on a group", '<g style="font:bold 30px Arial"><text x="10" y="50">Abc</text></g>', {"size": 30, "weight": "700"}),
    ("font-variant-caps is no presentation attribute", text('font-variant-caps="small-caps"'), {"caps": "normal"}),
    ("font-variant-caps in style", text('style="font-variant-caps:small-caps"'), {"caps": "small-caps"}),
    ("font-variant attribute", text('font-variant="small-caps"'), {"caps": "small-caps"}),
    ("font-variant all-small-caps", text('font-variant="all-small-caps"'), {"caps": "all-small-caps"}),
    ("font-variant from a group", '<g font-variant="small-caps">' + text() + "</g>", {"caps": "small-caps"}),
    ("text-decoration-line is no presentation attribute", text('text-decoration-line="underline"'), {"decoration": "none"}),
    ("text-decoration-line in style", text('style="text-decoration-line:line-through"'), {"decoration": "line-through"}),
    ("text-decoration with style and colour", text('style="text-decoration:underline red wavy"'), {"decoration": "underline"}),
    ("two decoration lines", text('text-decoration="underline line-through"'), {"decoration": "underline line-through"}),
    ("text-transform is no presentation attribute", text('text-transform="uppercase"', "Abc def"), {"length": 63.86}),   # the untransformed width
    ("fill none", text('fill="none"'), {"fill": "none"}),
    ("currentColor from a group", '<g color="blue">' + text('fill="currentColor"') + "</g>", {"fill": "rgb(0, 0, 255)"}),
    ("currentColor from the text", text('fill="currentColor" color="#ff0000"'), {"fill": "rgb(255, 0, 0)"}),
    ("currentColor is inherited as the keyword", '<g color="green" fill="currentColor">' + text('color="red"') + "</g>", {"fill": "rgb(255, 0, 0)"}),
    ("rgba fill", text('fill="rgba(255,0,0,0.5)"'), {"fill": "rgba(255, 0, 0, 0.5)"}),
    ("visibility hidden keeps the layout", text('visibility="hidden"'), {"visibility": "hidden", "chars": 3}),
    ("display none has no layout", text('display="none"'), {"chars": 0}),
    ("a hidden tspan keeps its room", text(ARIAL, 'A<tspan visibility="hidden">B</tspan>C'), {"x": [10, 23.34, 36.68]}),
    ("a tspan that is not displayed takes none", text(ARIAL, 'A<tspan display="none">B</tspan>C'), {"x": [10, 23.34]}),
    ("visible inside a hidden group", '<g visibility="hidden">' + text('visibility="visible"') + "</g>", {"visibility": "visible"}),
    ("text-anchor inherit", '<g text-anchor="end"><text x="100" y="50" font-size="20" text-anchor="inherit">Hello</text></g>', {"x0": 55.56}),
    ("text-anchor of the tspan that starts the text", '<text x="100" y="50" font-size="20"><tspan text-anchor="middle">Hello</tspan></text>', {"x0": 77.78}),
    ("oblique with an angle", text('font-style="oblique 10deg"'), {"style": "oblique 10deg"}),
    ("oblique 0deg is upright", text('font-style="oblique 0deg"'), {"style": "normal"}),
]
TEXT_PROBES += STYLES
# text-transform: (value, source, the characters Chromium lays out). Each pair is laid out twice, transformed and
# written out, and must give the same character positions (``transform_differences``).
TRANSFORMS: List[Tuple[str, str, str]] = [
    ("uppercase", "Abc def", "ABC DEF"), ("lowercase", "ABC DEF", "abc def"), ("capitalize", "abc def", "Abc Def"),
    ("uppercase", "straße ﬁ i", "STRASSE FI I"), ("lowercase", "HeLLo Ünïcode", "hello ünïcode"),
    ("capitalize", "hello wORLD-foo bar_baz 3rd o'neil ünder (paren) a.b", "Hello WORLD-Foo Bar_baz 3rd O'neil Ünder (Paren) A.B"),
    ("none", "Abc def", "Abc def"),
]


def transform_differences() -> List[str]:
    """The text-transform pairs whose transformed layout differs from the layout of the recorded characters."""
    styled = measure([text(f'{ARIAL} style="text-transform:{value}"', source) for value, source, _ in TRANSFORMS])
    written = measure([text(ARIAL, shown) for _, _, shown in TRANSFORMS])
    return [f"{value} {source!r}" for (value, source, _), one, other in zip(TRANSFORMS, styled, written)
            if not _close(one["end"], [float(x) for x in other["end"]], 0.05)]


def main() -> int:
    """Print every recorded value Chromium does not reproduce; exit 1 when there is any."""
    wrong = differences(TEXT_PROBES) + transform_differences()
    for line in wrong:
        print(f"DIFFERS {line}")  # noqa: T201 - a command-line report
    print(f"{len(TEXT_PROBES)} probes, {len(wrong)} values differ")  # noqa: T201
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
