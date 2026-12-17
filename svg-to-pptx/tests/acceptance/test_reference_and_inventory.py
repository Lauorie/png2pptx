"""Chromium facts about an SVG and the inventory of a PPTX must report known documents correctly."""
from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from acceptance.pptx_inventory import inventory
from acceptance.render_chromium import chromium, render_svg

HEAD = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 400 200" width="400" height="200">'


def png_uri(colour: str = "red") -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


@pytest.fixture(scope="module")
def browser():
    with chromium() as instance:
        yield instance


def facts_of(browser, tmp_path: Path, body: str):
    svg = tmp_path / "in.svg"
    svg.write_text(HEAD + body + "</svg>", encoding="utf-8")
    return render_svg(svg, tmp_path / "out.png", 800, browser), tmp_path / "out.png"


def test_picture_has_the_requested_long_edge_and_a_white_background(browser, tmp_path: Path) -> None:
    facts, picture = facts_of(browser, tmp_path, '<rect x="0" y="0" width="200" height="200" fill="#0000ff"/>')
    image = Image.open(picture).convert("RGB")
    assert (facts.width, facts.height) == image.size == (800, 400)
    assert image.getpixel((200, 200)) == (0, 0, 255) and image.getpixel((600, 200)) == (255, 255, 255)


def test_texts_are_listed_with_their_boxes_and_hidden_ones_are_not(browser, tmp_path: Path) -> None:
    facts, _ = facts_of(browser, tmp_path, (
        '<text x="200" y="100" font-size="20" text-anchor="middle">Centre</text>'
        '<text x="10" y="30" display="none">Hidden</text><defs><text id="d">Defined</text></defs>'
        '<g visibility="hidden"><text x="10" y="60">Invisible</text></g><text x="10" y="190"> </text>'))
    assert [fact.text for fact in facts.texts] == ["Centre"]
    left, top, right, bottom = facts.texts[0].bbox
    assert (left + right) / 2 == pytest.approx(0.5, abs=0.01)   # centred on x=200 of 400
    assert 0.3 < top < 0.5 < bottom < 0.6                       # baseline at y=100 of 200
    assert facts.parsed_as_xml is True


def test_images_are_counted_only_when_drawn_and_decodable(browser, tmp_path: Path) -> None:
    good, broken = png_uri(), "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAgAAAA"
    facts, _ = facts_of(browser, tmp_path, (
        f'<defs><image id="stamp" href="{good}" width="20" height="20"/></defs>'
        f'<image href="{good}" x="0" y="0" width="20" height="20"/>'
        f'<use href="#stamp" x="40"/><use xlink:href="#stamp" x="80"/>'
        f'<image href="{broken}" x="120" y="0" width="20" height="20"/>'
        f'<g display="none"><image href="{good}" width="20" height="20"/></g>'))
    assert facts.images_rendered == 3     # one direct, two through <use>; not the defs original, the hidden or the broken one
    assert facts.images_broken == 1


def test_a_file_that_is_not_well_formed_is_still_rendered_by_html_rules(browser, tmp_path: Path) -> None:
    svg = tmp_path / "bad.svg"
    svg.write_text(HEAD + '<text x="10" y="40">3 &times; 4</text><rect x="10" y="60" width="50" height="50" fill="green"></svg>',
                   encoding="utf-8")
    facts = render_svg(svg, tmp_path / "bad.png", 800, browser)
    assert facts.parsed_as_xml is False
    assert [fact.text for fact in facts.texts] == ["3 × 4"]
    assert Image.open(tmp_path / "bad.png").convert("RGB").getpixel((60, 160)) == (0, 128, 0)


def test_a_file_without_svg_is_an_error(browser, tmp_path: Path) -> None:
    other = tmp_path / "x.svg"
    other.write_text("<html><body>no drawing</body></html>", encoding="utf-8")
    with pytest.raises(ValueError):
        render_svg(other, tmp_path / "x.png", 800, browser)


NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')


def shape(text: str, x: int, y: int, cx: int, cy: int) -> str:
    return (f'<p:sp><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm></p:spPr>'
            f'<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>')


def package(tmp_path: Path, tree: str) -> Path:
    target = tmp_path / "deck.pptx"
    with zipfile.ZipFile(target, "w") as out:
        out.writestr("ppt/presentation.xml", f'<p:presentation {NS}><p:sldSz cx="1000" cy="500"/></p:presentation>')
        out.writestr("ppt/slides/slide1.xml", f'<p:sld {NS}><p:cSld><p:spTree>{tree}</p:spTree></p:cSld></p:sld>')
    return target


def test_inventory_counts_shapes_and_pictures_and_places_text_boxes(tmp_path: Path) -> None:
    found = inventory(package(tmp_path, shape("top", 100, 50, 200, 100) + shape("", 0, 0, 10, 10) + "<p:pic/><p:cxnSp/>"))
    assert (found.native_shapes, found.pictures) == (3, 1)
    assert [(fact.text, fact.bbox) for fact in found.text_boxes] == [("top", (0.1, 0.1, 0.3, 0.3))]


def test_inventory_maps_group_children_through_the_group_transform(tmp_path: Path) -> None:
    group = ('<p:grpSp><p:grpSpPr><a:xfrm><a:off x="500" y="0"/><a:ext cx="500" cy="250"/>'
             '<a:chOff x="0" y="0"/><a:chExt cx="1000" cy="500"/></a:xfrm></p:grpSpPr>'
             + shape("inner", 200, 100, 400, 200) + "<p:pic/></p:grpSp>")
    found = inventory(package(tmp_path, group))
    assert found.pictures == 1 and found.native_shapes == 1
    assert found.text_boxes[0].bbox == pytest.approx((0.6, 0.1, 0.8, 0.3))


def test_lines_are_cut_where_a_tspan_is_repositioned_and_inline_tspans_stay_in_the_line(browser, tmp_path: Path) -> None:
    facts, _ = facts_of(browser, tmp_path, (
        '<text x="5" y="20">send it <tspan font-weight="bold">back</tspan> post\n   haste</text>'
        '<text x="5" y="60"><tspan x="5" dy="0">first line</tspan><tspan x="5" dy="14">second line</tspan></text>'
        '<text x="5" y="120" xml:space="preserve">kept   as  is</text><text x="5" y="150">single</text>'))
    assert facts.lines == ("send it back post haste", "first line", "second line")


def test_inventory_lists_paragraph_lines_split_at_breaks(tmp_path: Path) -> None:
    body = ('<p:sp><p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="10" cy="10"/></a:xfrm></p:spPr><p:txBody>'
            '<a:p><a:r><a:t>one </a:t></a:r><a:r><a:t>two</a:t></a:r><a:br/><a:r><a:t>three</a:t></a:r></a:p>'
            '<a:p><a:r><a:t>four</a:t></a:r></a:p><a:p/></p:txBody></p:sp>')
    assert inventory(package(tmp_path, body)).paragraphs == ("one two", "three", "four")
