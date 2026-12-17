"""text.cjk: Chinese, Japanese and Korean characters reach the slide unchanged and their runs name an East Asian typeface.

PowerPoint draws East Asian characters with ``a:ea`` and Latin ones with ``a:latin``, so one run can hold both.
The face comes from the SVG ``font-family`` when it names an East Asian face, else from the documented defaults
(``svgpptx.text_fonts.DEFAULT_FACES``). Expected values are written out here, not read from the product.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import pytest

from conftest import Converted
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]
SAMPLE = "中文 mixed English 日本語 한국어 123"


def text(attributes: str = "", content: str = "中文", x: float = 10, y: float = 50, size: int = 20) -> str:
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" {attributes}>{content}</text>'


@pytest.mark.parametrize("sample", ["中文", "日本語のテキスト", "한국어 텍스트", "你好，世界！（测试）「引用」", SAMPLE])
def test_cjk_characters_and_fullwidth_punctuation_are_kept(convert: Convert, sample: str) -> None:
    box = only_box(convert(text('font-family="Arial"', sample))[1])
    assert (box.text, box.lines, len(box.runs)) == (sample, 1, 1)
    assert (box.x, box.y, box.h) == pytest.approx((10, 50 - ASCENT * 20, 30), abs=0.06)


def test_a_centred_cjk_text_is_centred(convert: Convert) -> None:
    box = only_box(convert(text('text-anchor="middle"', "中文标题", x=200))[1])
    assert box.algn == "ctr" and box.x + box.w / 2 == pytest.approx(200, abs=0.06)


@pytest.mark.parametrize("family,latin,east_asian", [
    ("'Noto Sans SC', 'Inter', sans-serif", "Noto Sans SC", "Noto Sans SC"),   # the form of the official corpus
    ("SimSun, serif", "SimSun", "SimSun"),
    ("Arial, 'Microsoft YaHei', sans-serif", "Arial", "Microsoft YaHei"),      # the first East Asian face of the list
    ("Georgia, 宋体", "Georgia", "宋体"),                                       # a face named in Chinese
    ("Arial, 'Source Han Serif SC', SimSun", "Arial", "Source Han Serif SC"),
])
def test_the_east_asian_face_named_by_the_svg_is_used(convert: Convert, family: str, latin: str, east_asian: str) -> None:
    run = only_box(convert(text(f'font-family="{family}"'))[1]).runs[0]
    assert (run.latin, run.east_asian) == (latin, east_asian)


@pytest.mark.parametrize("family,sample,east_asian", [
    ("Arial", "中文", "Microsoft YaHei"), ("sans-serif", "中文", "Microsoft YaHei"), ("Helvetica, Arial, sans-serif", "中文", "Microsoft YaHei"),
    ("serif", "中文", "SimSun"), ("'Times New Roman'", "中文", "SimSun"), ("Georgia, serif", "中文", "SimSun"),
    ("monospace", "中文", "SimHei"), ("'Courier New'", "中文", "SimHei"), ("cursive", "中文", "KaiTi"),
    ("Arial", "日本語のテキスト", "Yu Gothic"), ("serif", "カタカナ", "Yu Mincho"),
    ("Arial", "한국어", "Malgun Gothic"), ("serif", "한국어", "Batang"),
])
def test_default_east_asian_face_by_script_and_kind_of_family(convert: Convert, family: str, sample: str, east_asian: str) -> None:
    run = only_box(convert(text(f'font-family="{family}"', sample))[1]).runs[0]
    assert run.east_asian == east_asian
    assert run.latin and run.latin != east_asian  # the Latin face svg2ooxml wrote is kept beside it


def test_without_any_font_family_the_default_is_the_serif_face_as_in_a_browser(convert: Convert) -> None:
    run = only_box(convert(text())[1]).runs[0]
    assert (run.latin, run.east_asian) == (None, "SimSun")


@pytest.mark.parametrize("body", [
    '<text x="10" y="50" font-size="20" style="font-family:SimHei, sans-serif">中文</text>',
    '<style>.zh{font-family:SimHei}</style><text class="zh" x="10" y="50" font-size="20">中文</text>',
    '<g font-family="SimHei"><g><text x="10" y="50" font-size="20">中文</text></g></g>',
    '<svg x="0" y="0" font-family="SimHei"><text x="10" y="50" font-size="20">中文</text></svg>',
    '<text x="10" y="50" font-size="20" font-family="Arial"><tspan font-family="SimHei">中文</tspan></text>',
    '<g font-family="SimHei"><text x="10" y="50" font-size="20" font-family="inherit">中文</text></g>',
    '<text x="10" y="50" font-size="20" font-family="SimHei" transform="translate(5 5) scale(2)">中文</text>',
    '<text x="200" y="50" font-size="20" font-family="SimHei" text-anchor="middle">中文</text>',
    '<text x="200" y="50" font-size="20" font-family="SimHei" text-anchor="end">中文</text>',
    '<text x="50" y="150" font-size="20" font-family="SimHei" transform="rotate(-90 50 150)">中文</text>',
])
def test_the_family_is_found_wherever_it_is_set(convert: Convert, body: str) -> None:
    box = only_box(convert(body)[1])
    assert (box.text, [run.east_asian for run in box.runs]) == ("中文", ["SimHei"])


def test_only_the_runs_with_east_asian_characters_get_the_face(convert: Convert) -> None:
    content = 'Latin <tspan font-weight="bold">粗体</tspan> and <tspan font-family="KaiTi">楷体 mixed</tspan> end'
    result, root = convert(text('font-family="Arial"', content))
    box = only_box(root)
    assert box.text == "Latin 粗体 and 楷体 mixed end"
    assert [(run.text, run.bold, run.latin, run.east_asian) for run in box.runs] == [
        ("Latin ", False, "Arial", None), ("粗体", True, "Arial", "Microsoft YaHei"), (" and ", False, "Arial", None),
        ("楷体 mixed", False, "KaiTi", "KaiTi"), (" end", False, "Arial", None)]
    assert result.stats["east_asian_runs"] == 2


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_the_alignment_point_stays_on_x_when_the_face_is_written(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    box = only_box(convert(text(f'font-family="Arial" text-anchor="{anchor}"', SAMPLE, x=200))[1])
    assert box.algn == algn and box.x + edge * box.w == pytest.approx(200, abs=0.06)
    assert box.w == pytest.approx(0.6 * 20 * len(SAMPLE), rel=0.02)  # the converter's estimate for the real characters only


def test_a_latin_text_is_untouched(convert: Convert) -> None:
    result, root = convert(text('font-family="Arial"', "Only Latin 123"))
    run = only_box(root).runs[0]
    assert (run.latin, run.east_asian) == ("Arial", None)
    assert (result.stats["east_asian_runs"], result.stats["text_runs_planned"]) == (0, 0)


def test_stacked_cjk_lines_each_name_the_face(convert: Convert) -> None:
    body = ('<text x="100" y="50" font-size="20" font-family="\'Noto Sans SC\', sans-serif" text-anchor="middle">'
            '<tspan x="100">第一行</tspan><tspan x="100" dy="24">second 行</tspan></text>')
    found = boxes(convert(body)[1])
    assert [(box.text, box.runs[0].east_asian, box.algn) for box in found] == [("第一行", "Noto Sans SC", "ctr"), ("second 行", "Noto Sans SC", "ctr")]
    assert [box.x + box.w / 2 for box in found] == pytest.approx([100, 100], abs=0.06)


def east_asian_of(convert: Convert, body: str) -> Optional[str]:
    return only_box(convert(body)[1]).runs[0].east_asian


def test_fullwidth_punctuation_alone_counts_as_east_asian(convert: Convert) -> None:
    assert east_asian_of(convert, text('font-family="Arial"', "（！）")) == "Microsoft YaHei"
    assert east_asian_of(convert, text('font-family="Arial"', "(!) → ±")) is None


def test_runs_with_an_east_asian_face_are_valid_drawingml(converter: Converter, tmp_path: Path) -> None:
    body = (text('font-family="Arial" fill="red" stroke="blue"', 'Latin <tspan font-weight="bold">粗体</tspan> 楷体') +
            '<defs><linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient></defs>' +
            text('fill="url(#g)" text-decoration="underline"', "渐变", y=90) + text("", "无字体", y=130))
    assert xsd_findings(converter, tmp_path, body) == []
