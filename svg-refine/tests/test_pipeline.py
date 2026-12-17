"""End-to-end: a synthetic figure that the model handed back as one raster with a few elements drawn on top."""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path

import cairosvg
import cv2
import numpy as np
import pytest
from lxml import etree
from PIL import Image, ImageDraw, ImageFont

from svgrefine.config import DEFAULT, load as load_config
from svgrefine.fidelity import score
from svgrefine.pipeline import refine
from svgrefine.glyphs import Ink
from svgrefine.reading import Line, located, repeated
from svgrefine.shapefit import laid

W, H = 480, 320
PAPER = (250, 248, 240)
SANS = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
SERIF = "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"


def _figure() -> np.ndarray:
    im = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(im)
    d.ellipse((40, 40, 160, 160), fill=(214, 60, 48), outline=(60, 30, 30), width=4)
    d.rectangle((200, 50, 320, 130), fill=(60, 110, 190), outline=(20, 30, 60), width=4)
    d.line((60, 250, 200, 200), fill=(0, 0, 0), width=3)
    d.text((40, 300), "Label", font=ImageFont.truetype(SANS, 28), fill=(20, 20, 20), anchor="ls")
    rng = np.random.default_rng(7)
    photo = rng.integers(0, 255, (90, 120, 3)).astype(np.uint8)       # stands for a photograph: no flat colours
    out = np.asarray(im).copy()
    out[200:290, 330:450] = photo
    return out


def _model_svg(original: np.ndarray, through_use: bool) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(original).save(buf, format="PNG")
    href = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    raster = (f'<defs><image id="r" x="0" y="0" width="{W}" height="{H}" href="{href}"/></defs><use href="#r"/>'
              if through_use else f'<image x="0" y="0" width="{W}" height="{H}" href="{href}"/>')
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">
  {raster}
  <rect id="box" x="202" y="52" width="117" height="77" fill="#3c6ebe" stroke="#141e3c" stroke-width="4"/>
  <line id="stray" x1="250" y1="280" x2="300" y2="180" stroke="#000" stroke-width="3"/>
  <text id="label" x="40" y="300" font-family="Arial" font-size="28" fill="#141414">Label</text>
</svg>""".encode()


@pytest.fixture(params=[False, True], ids=["inline", "through-use"])
def run(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    original = _figure()
    (tmp_path / "padded").mkdir()
    (tmp_path / "model" / "svg").mkdir(parents=True)
    Image.fromarray(original).save(tmp_path / "padded" / "fig.png")
    (tmp_path / "padded" / "fig.pad.json").write_text(json.dumps({"colour": list(PAPER)}))
    (tmp_path / "model" / "svg" / "fig.svg").write_bytes(_model_svg(original, request.param))
    return tmp_path
































def _refined(run: Path):
    cfg = load_config(DEFAULT)
    report = refine(run, "fig", cfg)
    out = run / "refined" / "fig"
    svg = etree.parse(str(out / "fig.svg"), etree.XMLParser(huge_tree=True)).getroot()
    png = cairosvg.svg2png(bytestring=etree.tostring(svg), output_width=W, output_height=H)
    seen = np.asarray(Image.alpha_composite(Image.new("RGBA", (W, H), PAPER + (255,)),
                                            Image.open(io.BytesIO(png)).convert("RGBA")).convert("RGB"))
    return cfg, report, svg, seen


def _write(tmp_path: Path, original: np.ndarray, svg: bytes) -> Path:
    (tmp_path / "padded").mkdir()
    (tmp_path / "model" / "svg").mkdir(parents=True)
    Image.fromarray(original).save(tmp_path / "padded" / "fig.png")
    (tmp_path / "padded" / "fig.pad.json").write_text(json.dumps({"colour": list(PAPER)}))
    (tmp_path / "model" / "svg" / "fig.svg").write_bytes(svg)
    return tmp_path


def _raster_svg(original: np.ndarray, elements: str) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(original).save(buf, format="PNG")
    href = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">
  <image x="0" y="0" width="{W}" height="{H}" href="{href}"/>
  {elements}
</svg>""".encode()


def test_refine_rebuilds_everything_but_the_labels(run: Path) -> None:
    """Labels stay text; all else the model drew is dropped and the original rebuilt as parts, none of them pixels."""
    cfg, report, svg, seen = _refined(run)
    ns = {"s": "http://www.w3.org/2000/svg"}
    by_id = {el.get("id"): el for el in svg.iter() if el.get("id")}
    assert report["pictures"] == 0 and not svg.findall(".//s:image", ns), report["pictures"]
    assert "box" not in by_id and "stray" not in by_id               # the model's shapes are not kept
    assert ["".join(t.itertext()).strip() for t in svg.findall(".//s:text", ns)] == ["Label"]
    assert report["texts"]["drop"] == 0
    assert report["lines"] >= 1                                      # the black line, as a stroke
    assert any(el.get("stroke") not in (None, "none") for el in svg.findall(".//s:path", ns))
    names = json.loads((run / "refined" / "fig" / "fig.names.json").read_text())
    assert names["__slide_background__"] == "%02X%02X%02X" % PAPER
    original = np.asarray(Image.open(run / "padded" / "fig.png").convert("RGB"))
    drawing = np.ones((H, W), bool)
    drawing[190:300, 320:460] = False                                # the noise patch has no drawing to reproduce
    result = score(seen, original, drawing, cfg.fidelity, W)
    assert result.share >= cfg.fidelity.min_share, result


def test_ground_is_one_shape_and_what_lies_on_it_parts_of_their_own(tmp_path: Path) -> None:
    im = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(im)
    d.rectangle((30, 30, 450, 290), fill=(238, 238, 252))            # a pale panel
    d.rectangle((60, 60, 260, 120), fill=(255, 255, 255))            # a white box on it
    for x in (80, 180, 280):
        d.ellipse((x, 180, x + 50, 230), fill=(214, 60, 48))         # three things on it, apart
    original = np.asarray(im)
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    fills = [a for a in report["attempts"].values() if a["kind"] == "fill"]
    others = [a for a in report["attempts"].values() if a["kind"] not in ("fill", "line")]
    assert len(fills) >= 2, report["attempts"]                       # the panel, and the box on the panel
    assert len(others) >= 3, report["attempts"]                      # the discs are no single part
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


def test_thin_line_with_a_head_is_a_stroke_and_a_triangle(tmp_path: Path) -> None:
    big = Image.new("RGB", (4 * W, 4 * H), PAPER)                    # drawn large and reduced: anti-aliased
    d = ImageDraw.Draw(big)
    d.line((4 * 60, 4 * 100, 4 * 380, 4 * 100), fill=(40, 40, 40), width=6)
    d.polygon([(4 * 380, 4 * 93), (4 * 380, 4 * 107), (4 * 396, 4 * 100)], fill=(40, 40, 40))
    d.line((4 * 100, 4 * 200, 4 * 100, 4 * 280, 4 * 300, 4 * 280), fill=(30, 90, 200), width=6)
    original = np.asarray(big.resize((W, H), Image.LANCZOS))
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    ns = {"s": "http://www.w3.org/2000/svg"}
    strokes = [el for el in svg.findall(".//s:path", ns) if el.get("stroke") not in (None, "none")]
    assert report["lines"] == 2 and len(strokes) == 2, report["lines"]
    assert all(0.8 <= float(el.get("stroke-width")) <= 2.5 for el in strokes), [el.get("stroke-width") for el in strokes]
    assert report["arrowheads"] == 1, report["arrowheads"]
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


def _points(d: str) -> np.ndarray:
    return np.array([[float(v) for v in pair.split(",")] for pair in d.replace("M", "").replace("Z", "").split("L")])


def test_line_runs_on_into_its_barbed_head(tmp_path: Path) -> None:
    """The head of a flow arrow is swept back: the line reaches the head, no paper shows between them, and it
    lies level as drawn."""
    big = Image.new("RGB", (4 * W, 4 * H), PAPER)
    d = ImageDraw.Draw(big)
    d.line((4 * 60, 4 * 100, 4 * 372, 4 * 100), fill=(20, 20, 20), width=10)
    d.polygon([(4 * 362, 4 * 91), (4 * 368, 4 * 100), (4 * 362, 4 * 109), (4 * 386, 4 * 100)], fill=(20, 20, 20))
    original = np.asarray(big.resize((W, H), Image.LANCZOS))
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert report["lines"] == 1 and report["arrowheads"] == 1, (report["lines"], report["arrowheads"])
    line = _points(next(el for el in svg.findall(".//s:path", ns) if el.get("stroke") not in (None, "none")).get("d"))
    head = next(_points(el.get("d")) for el in svg.findall(".//s:path", ns) if el.get("stroke") in (None, "none")
                and len(_points(el.get("d"))) == 3)
    assert line[:, 0].max() >= head[:, 0].min(), (line, head)
    assert abs(line[0, 1] - line[1, 1]) < 0.05 and abs(line[0, 1] - 100) < 0.6, f"the line slants or stands off: {line}"
    between = seen[99:102, 300:380].astype(int)
    assert (np.abs(between - PAPER).max(axis=2) > 100).any(axis=0).all(), "paper shows between the line and its head"


def test_dots_and_ticks_are_no_arrowheads_and_lines_meet(tmp_path: Path) -> None:
    """A line ending in a dot and an axis with a tick: neither bears an arrowhead, and the axis is drawn through
    where the tick meets it."""
    big = Image.new("RGB", (4 * W, 4 * H), PAPER)
    d = ImageDraw.Draw(big)
    d.line((4 * 60, 4 * 80, 4 * 300, 4 * 80), fill=(60, 60, 60), width=8)
    d.ellipse((4 * 300, 4 * 75, 4 * 310, 4 * 85), fill=(40, 50, 140))
    d.line((4 * 100, 4 * 140, 4 * 100, 4 * 280), fill=(60, 60, 60), width=8)
    d.line((4 * 100, 4 * 210, 4 * 108, 4 * 210), fill=(60, 60, 60), width=8)
    original = np.asarray(big.resize((W, H), Image.LANCZOS))
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    assert report["arrowheads"] == 0, report["arrowheads"]
    axis = seen[150:270, 99:102].astype(int)
    assert (np.abs(axis - PAPER).max(axis=2) > 100).any(axis=1).all(), "the axis is broken where its tick meets it"
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


def test_dashed_line_with_heads_at_both_ends(tmp_path: Path) -> None:
    big = Image.new("RGB", (4 * W, 4 * H), PAPER)
    d = ImageDraw.Draw(big)
    for y in range(70, 250, 12):
        d.line((4 * 200, 4 * y, 4 * 200, 4 * (y + 6)), fill=(110, 110, 110), width=6)
    d.polygon([(4 * 194, 4 * 66), (4 * 206, 4 * 66), (4 * 200, 4 * 52)], fill=(110, 110, 110))
    d.polygon([(4 * 194, 4 * 250), (4 * 206, 4 * 250), (4 * 200, 4 * 264)], fill=(110, 110, 110))
    original = np.asarray(big.resize((W, H), Image.LANCZOS))
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    assert report["dashed"] == 1 and report["arrowheads"] == 2, (report["dashed"], report["arrowheads"])
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


def test_row_of_dashes_is_one_dashed_stroke(tmp_path: Path) -> None:
    big = Image.new("RGB", (4 * W, 4 * H), PAPER)
    d = ImageDraw.Draw(big)
    for x in range(60, 400, 14):                                     # dashes of 8 with gaps of 6
        d.line((4 * x, 4 * 100, 4 * (x + 8), 4 * 100), fill=(60, 60, 60), width=6)
    for y in range(140, 290, 9):                                     # dots down a column
        d.rectangle((4 * 200, 4 * y, 4 * 202, 4 * (y + 2)), fill=(200, 40, 40))
    original = np.asarray(big.resize((W, H), Image.LANCZOS))
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    ns = {"s": "http://www.w3.org/2000/svg"}
    dashed = [el for el in svg.findall(".//s:path", ns) if el.get("stroke-dasharray")]
    assert report["dashed"] == 2 and len(dashed) == 2, report["dashed"]
    patterns = sorted([float(v) for v in el.get("stroke-dasharray").split()] for el in dashed)
    assert abs(sum(patterns[1]) - 14) < 1 and abs(sum(patterns[0]) - 9) < 1, patterns
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


@pytest.mark.xfail(reason="gradient-filled regions are switched off (shading.regions) until they are checked as PowerPoint draws them")
def test_shaded_ball_and_colour_bar_are_filled_with_gradients(tmp_path: Path) -> None:
    """A ball lit from the upper left, outlined, and a bar running through three colours: each one shape filled
    with a gradient, not a stack of flat bands."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    canvas = np.empty((H, W, 3), np.float32)
    canvas[:] = PAPER
    away = np.hypot(xx - 140, yy - 130)
    lit = np.clip(np.hypot(xx - 115, yy - 105) / 95, 0, 1)[..., None]
    ball = (1 - lit) * np.float32((235, 240, 255)) + lit * np.float32((30, 60, 160))
    canvas = np.where((away <= 70)[..., None], ball, canvas)
    canvas = np.where(((away > 68) & (away <= 71))[..., None], np.float32((10, 20, 60)), canvas)
    along = np.clip((xx - 260) / 180, 0, 1)[..., None]
    bar = np.where(along < 0.5, (1 - 2 * along) * np.float32((200, 30, 30)) + 2 * along * np.float32((240, 230, 60)),
                   (2 - 2 * along) * np.float32((240, 230, 60)) + (2 * along - 1) * np.float32((30, 140, 60)))
    canvas = np.where(((xx >= 260) & (xx < 440) & (yy >= 240) & (yy < 270))[..., None], bar, canvas)
    original = cv2.GaussianBlur(canvas, (0, 0), 0.6).round().astype(np.uint8)
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, "")))
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert len(svg.findall(".//s:radialGradient", ns)) == 1 and len(svg.findall(".//s:linearGradient", ns)) == 1
    assert len(svg.findall(".//s:path", ns)) <= 20, len(svg.findall(".//s:path", ns))   # flat bands took 51
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


def test_label_read_short_of_a_letter_stays_where_its_line_is() -> None:
    """A legend's entry read without its first letter: the letter is in the line, misread, and the icon the entry
    begins with is none of the label. A number left unread before a label is a word of its own, and may stand
    apart: there the label's place reaches out to it."""
    rules = load_config(DEFAULT).reader
    shape = (800, 1000)
    lines = [Line((516, 681, 676, 700), "earnableParameters", 0.99), Line((300, 200, 420, 220), "IC50=12nM", 0.99)]
    labels = {1: ("Learnable Parameters", (510, 686, 651, 701)), 2: ("1 IC50 = 12 nM", (280, 202, 420, 218))}
    found = located(lines, labels, shape, rules)
    assert found[1] == (516, 681, 676, 700)
    assert found[2][0] < 290 and found[2][1:] == (200, 420, 220)


@pytest.mark.xfail(reason="shaded grounds are switched off (shading.grounds) until lines over them keep their width")
def test_lines_across_a_shaded_band_are_lines_on_one_gradient(tmp_path: Path) -> None:
    """A band shaded from green to peach with two lines drawn across it: the band is one shape filled with a
    gradient, whole beneath the lines, and the lines are strokes of their own colour."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    canvas = np.empty((H, W, 3), np.float32)
    canvas[:] = PAPER
    along = np.clip((xx - 30) / 420, 0, 1)[..., None]
    band = (1 - along) * np.float32((200, 235, 190)) + along * np.float32((250, 215, 185))
    canvas = np.where(((xx >= 30) & (xx < 450) & (yy >= 120) & (yy < 200))[..., None], band, canvas)
    for x in (150, 300):
        canvas[60:260, x:x + 2] = (70, 70, 70)
    original = cv2.GaussianBlur(canvas, (0, 0), 0.6).round().astype(np.uint8)
    # The model draws the band itself, a little off and in colours of its own: its guess at where a gradient is.
    guess = ('<defs><linearGradient id="band"><stop offset="0" stop-color="#9c9"/><stop offset="1" stop-color="#fc9"/>'
             '</linearGradient></defs><rect x="33" y="118" width="420" height="80" fill="url(#band)"/>')
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, guess)))
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert len([p for p in svg.findall(".//s:path", ns) if (p.get("fill") or "").startswith("url(")]) == 1
    assert report["lines"] == 2, report["lines"]
    strokes = [p for p in svg.findall(".//s:path", ns) if p.get("stroke") not in (None, "none")]
    assert len(strokes) == 2
    for stroke in strokes:
        rgb = [int(stroke.get("stroke")[i:i + 2], 16) for i in (1, 3, 5)]
        assert max(rgb) < 110, stroke.get("stroke")
        ys = [float(v) for v in re.findall(r"[-\d.]+,([-\d.]+)", stroke.get("d"))]
        assert min(ys) < 70 and max(ys) > 250, stroke.get("d")
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.passes(cfg.fidelity), result


def test_label_on_a_filled_box_leaves_the_box(tmp_path: Path) -> None:
    im = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(im)
    d.rectangle((100, 100, 220, 160), fill=(84, 150, 60))
    d.text((120, 144), "Frame", font=ImageFont.truetype(SANS, 28), fill=(255, 255, 255), anchor="ls")
    original = np.asarray(im)
    label = '<text id="label" x="120" y="144" font-family="Arial" font-size="28" fill="#ffffff">Frame</text>'
    cfg, report, svg, seen = _refined(_write(tmp_path, original, _raster_svg(original, label)))
    assert report["texts"]["drop"] == 0
    clean = np.asarray(Image.open(tmp_path / "refined" / "fig" / "clean.png").convert("RGB")).astype(int)
    assert np.abs(clean[105:155, 105:215] - (84, 150, 60)).max(axis=2).mean() < 6      # the box is still there, unwritten
    result = score(seen, original, np.ones((H, W), bool), cfg.fidelity, W)
    assert result.share >= cfg.fidelity.min_share, result


def _up_the_page(text: str, size: int, colour: tuple) -> Image.Image:
    word = Image.new("RGBA", (240, 40), (0, 0, 0, 0))
    ImageDraw.Draw(word).text((120, 30), text, font=ImageFont.truetype(SERIF, size), fill=colour + (255,), anchor="ms")
    return word.rotate(90, expand=True)


def test_label_up_the_page_is_found_whole_in_the_original() -> None:
    """An axis title runs up the page and the model writes it smaller than it is drawn: its first and last
    letters lie past where the model put it, along the line, and are its glyphs like the rest."""
    im = Image.new("RGB", (W, H), PAPER)
    drawn = _up_the_page("Advantage Value", 26, (20, 20, 20))
    im.paste(drawn, (80, 60), drawn)
    ImageDraw.Draw(im).rectangle((200, 100, 300, 200), fill=(84, 150, 60))
    original = np.asarray(im)
    ys, xs = np.nonzero(np.abs(original[:, :160].astype(int) - PAPER).max(axis=2) > 60)
    shown = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    written = _up_the_page("Advantage Value", 19, (20, 20, 20))
    shown.paste(written, (84, 60), written)
    template = np.asarray(Image.alpha_composite(Image.new("RGBA", (W, H), PAPER + (255,)), shown).convert("RGB"))
    cfg = load_config(DEFAULT)
    found = Ink(original, cfg.glyphs).near(template, np.asarray(shown)[:, :, 3], (0, 0, W, H), 26.0, (20, 20, 20), 0,
                                           cfg.text.max_ratio, None, True)
    assert found is not None
    box, mask = found[0], found[1]
    assert abs(box[1] - ys.min()) <= 1 and abs(box[3] - 1 - ys.max()) <= 1, (box, int(ys.min()), int(ys.max()))
    assert mask[ys, xs].all(), "strokes of the label left out of its glyphs"
    assert not mask[100:200, 200:300].any()


def test_label_written_twice_by_the_model_is_written_once() -> None:
    lines = [Line((40, 270, 110, 300), "Label", 0.99)]
    labels = {3: ("Label", (40, 270, 110, 300)), 7: ("Label", (44, 272, 112, 302)), 9: ("Other", (300, 40, 360, 60))}
    found = located(lines, labels, (H, W), load_config(DEFAULT).reader)
    assert set(found) == {3}
    assert repeated(labels, found) == [7]                            # the unread label elsewhere is not a repeat


def test_labels_read_in_pieces_are_located_each_at_its_own_pieces() -> None:
    """The model sets both labels off their places; each is the pair of pieces that reads like it."""
    lines = [Line((395, 102, 414, 121), "LI", 0.96), Line((387, 123, 422, 146), "401", 1.0),
             Line((408, 212, 444, 235), "FCV", 0.99), Line((409, 235, 443, 258), "501", 1.0)]
    labels = {1: ("LI 401", (392, 100, 428, 136)), 2: ("FCV 501", (365, 212, 403, 250))}
    found = located(lines, labels, (H, W), load_config(DEFAULT).reader)
    assert found == {1: (387, 102, 422, 146), 2: (408, 212, 444, 258)}


def test_label_read_as_two_words_far_apart_is_located_whole() -> None:
    lines = [Line((60, 200, 72, 222), "1", 0.98), Line((110, 200, 290, 224), "IC50 = 12 nM", 0.97),
             Line((60, 60, 72, 82), "2", 0.98)]
    found = located(lines, {5: ("1   IC50 = 12 nM", (70, 198, 300, 226))}, (H, W), load_config(DEFAULT).reader)
    assert found == {5: (60, 200, 290, 224)}


def test_label_whose_number_is_not_read_reaches_to_where_it_may_stand() -> None:
    """A bold number set apart before a formula goes unread: the label's place reaches back over it, no further
    than the line read before it; a label read whole keeps the place of its line, and a letter that stands
    alone elsewhere takes none out of the formula."""
    lines = [Line((83, 197, 186, 221), "ICs0 = 12 nM", 0.9), Line((10, 199, 40, 219), "Ki", 0.9),
             Line((285, 198, 297, 214), "2", 0.99)]
    labels = {5: ("1   IC50 = 12 nM", (70, 198, 300, 226)), 6: ("Ki", (10, 199, 40, 219)), 7: ("N", (156, 128, 165, 139))}
    found = located(lines, labels, (H, W), load_config(DEFAULT).reader)
    assert found[5][0] == 40 and found[5][1:] == (197, 186, 221), found
    assert found[6] == (10, 199, 40, 219), found
    assert 7 not in found, "a letter standing alone took one out of a word another label reads whole"


def test_label_read_in_pieces_one_above_another_is_located() -> None:
    lines = [Line((100, 100, 130, 115), "TIC", 0.99), Line((100, 118, 130, 133), "201", 0.99)]
    found = located(lines, {1: ("TIC 201", (98, 98, 134, 136))}, (H, W), load_config(DEFAULT).reader)
    assert found == {1: (100, 100, 130, 133)}


@pytest.mark.parametrize("shift", [(7, -5, 12, 5), (-9, 4, -9, 4), (0, 0, 0, 0)])
def test_shape_search_lays_a_frame_on_its_counterpart(shift) -> None:
    """A frame drawn moved and resized in the original is found where it is drawn; a frame already in place
    stays. The canvas is wider than the coarse search's view, so both search levels take part."""
    cfg = load_config(DEFAULT)
    have = (300, 250, 500, 400)
    want = tuple(v + d for v, d in zip(have, shift, strict=True))

    def frame(box) -> np.ndarray:
        canvas = np.zeros((700, 900), np.uint8)
        cv2.rectangle(canvas, box[:2], (box[2] - 1, box[3] - 1), 1, 3)
        cv2.circle(canvas, ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), 30, 1, -1)
        return canvas

    layers = frame(have)[:, :, None].astype(np.float32)
    found = laid(layers, [frame(want) > 0], np.ones(layers.shape[:2], bool), have, cfg.fidelity.align_px, cfg.shapes)
    if shift == (0, 0, 0, 0):
        assert found is None
    else:
        assert found is not None and max(abs(a - b) for a, b in zip(found, want, strict=True)) <= 1, (found, want)


LINES = ("Motion and occlusion", "Static spatial relations", "Logical reasoning", "Functional use", "Daily planning")


def _lines_svg(weight: str) -> str:
    rows = "".join(f'<text x="70" y="{90 + 44 * k}" font-family="Arial" font-size="22" font-weight="{weight}" '
                   f'fill="#202020">{line}</text>' for k, line in enumerate(LINES))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">'
            f'<rect width="{W}" height="{H}" fill="rgb{PAPER}"/>{rows}</svg>')


@pytest.mark.parametrize("drawn, variant", [("bold", "reweighted"), ("normal", "named")])
def test_labels_of_one_style_are_written_in_one_weight(tmp_path: Path, drawn: str, variant: str) -> None:
    """The model names one style for the lines of a list and the original sets them all in one weight, which may
    be the other one: every line is written in the weight of the original, none left in the other."""
    (tmp_path / "padded").mkdir()
    (tmp_path / "model" / "svg").mkdir(parents=True)
    png = cairosvg.svg2png(bytestring=_lines_svg(drawn).encode(), output_width=4 * W, output_height=4 * H)
    Image.open(io.BytesIO(png)).convert("RGB").resize((W, H), Image.BOX).save(tmp_path / "padded" / "list.png")
    (tmp_path / "padded" / "list.pad.json").write_text(json.dumps({"colour": list(PAPER)}))
    (tmp_path / "model" / "svg" / "list.svg").write_text(_lines_svg("normal"))
    report = refine(tmp_path, "list", load_config(DEFAULT))

    labels = [d for d in report["decisions"].values() if d["text"]]
    assert len(labels) == len(LINES) and all(d["action"] != "drop" for d in labels), labels
    assert {d["variant"] for d in labels} == {variant}, [(d["text"], d["variant"], d["score"]) for d in labels]
    assert report["styles"] == {variant: len(LINES)}, report["styles"]
