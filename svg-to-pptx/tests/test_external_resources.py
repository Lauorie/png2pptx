"""D19: web fonts and @import are never fetched or cached; embedded data: fonts still work."""
from __future__ import annotations

import base64
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from svgpptx import Converter, ConversionWarning
from svgpptx.external_resources import drop_external_resources

NS = 'xmlns="http://www.w3.org/2000/svg"'
FONT = Path("/usr/share/fonts-font-awesome/fonts/fontawesome-webfont.ttf")


def sheet(css: str) -> str:
    root = etree.fromstring(f'<svg {NS}><style>{css}</style></svg>')
    drop_external_resources(root)
    return root[0].text or ""


def test_remote_and_file_sources_are_cut_and_the_rule_goes() -> None:
    css = "@font-face{font-family:A;src:url(https://x.invalid/a.ttf)} @font-face{font-family:B;src:url(../b.ttf) format('truetype')} p{fill:red}"
    assert sheet(css).strip() == "p{fill:red}"


def test_a_data_alternative_survives_next_to_a_remote_one() -> None:
    out = sheet("@font-face{font-family:A;font-weight:700;src:url(https://x.invalid/a.woff2) format('woff2'), url(data:font/ttf;base64,AAEA) format('truetype')}")
    assert "x.invalid" not in out and "data:font/ttf;base64,AAEA" in out and "font-weight:700" in out and 'format("truetype")' in out


def test_imports_go_and_are_counted() -> None:
    root = etree.fromstring(f'<svg {NS}><style>@import url(https://fonts.googleapis.com/css2?family=Roboto);@import "a.css";rect{{fill:red}}</style></svg>')
    stats = drop_external_resources(root)
    assert stats.imports == 2 and "import" not in root[0].text and "rect" in root[0].text


def test_local_only_font_rule_is_dropped_without_a_warning() -> None:
    root = etree.fromstring(f'<svg {NS}><style>@font-face{{font-family:A;src:local(Arial)}}</style></svg>')
    assert drop_external_resources(root).total == 0 and "font-face" not in root[0].text


def test_untouched_sheet_is_byte_identical() -> None:
    css = "@font-face{font-family:A;src:url(data:font/ttf;base64,AAEA)}  rect {fill:red}"
    assert sheet(css) == css


def test_svg_font_face_uri_must_be_embedded() -> None:
    root = etree.fromstring(f'<svg {NS} xmlns:xlink="http://www.w3.org/1999/xlink"><font-face font-family="F"><font-face-src>'
                            '<font-face-uri xlink:href="https://x.invalid/f.svg"/><font-face-uri href="data:image/svg+xml;base64,AA=="/>'
                            '</font-face-src></font-face></svg>')
    assert drop_external_resources(root).fonts == 1
    assert len(root.findall(f".//{{http://www.w3.org/2000/svg}}font-face-uri")) == 1


def test_a_dropped_web_font_is_a_statistic_and_not_a_warning(tmp_path: Path) -> None:
    svg = (f'<svg {NS} viewBox="0 0 100 60"><style>@font-face{{font-family:P;src:url(https://fonts.example.invalid/p.ttf)}}'
           'text{font-family:P}</style><text x="5" y="30">hi</text></svg>')
    result = Converter().convert_text(svg, tmp_path / "a.pptx")
    assert result.ok and result.stats["external_fonts_dropped"] == 1
    assert result.warnings == () and "external_fonts_dropped" not in {warning.value for warning in ConversionWarning}


def test_an_imported_style_sheet_is_counted_and_gives_no_warning(tmp_path: Path) -> None:
    svg = (f'<svg {NS} viewBox="0 0 100 60"><style>@import url("https://fonts.googleapis.com/css2?family=Open+Sans");'
           'text{font-family:"Open Sans"}</style><text x="5" y="30">hi</text></svg>')
    result = Converter().convert_text(svg, tmp_path / "a.pptx")
    assert result.ok and result.stats["external_fonts_dropped"] == 1 and result.warnings == ()


@pytest.mark.skipif(not FONT.exists(), reason="no sample font installed")
def test_an_embedded_font_is_still_embedded_and_leaves_no_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    data = base64.b64encode(FONT.read_bytes()).decode()
    svg = (f'<svg {NS} viewBox="0 0 100 60"><style>@font-face{{font-family:P;src:url(data:font/ttf;base64,{data}) format("truetype")}}'
           'text{font-family:P}</style><text x="5" y="30">hi</text></svg>')
    result = Converter().convert_text(svg, tmp_path / "a.pptx")
    assert result.ok and result.stats["external_fonts_dropped"] == 0 and result.warnings == ()
    with zipfile.ZipFile(tmp_path / "a.pptx") as package:
        assert any(name.startswith("ppt/fonts/") for name in package.namelist())
    assert list(home.iterdir()) == []


def test_malformed_rules_in_a_style_sheet_are_skipped_not_fatal() -> None:
    """Fuzz cases 137, ...: a rule tinycss2 reports as a parse error cannot be serialised."""
    out = sheet("@font-face{font-family:A;src:url(https://x.invalid/a.ttf);0;} @font-face{;;src:url(data:font/ttf;base64,AAEA);:} p{fill:red}")
    assert "x.invalid" not in out and "data:font/ttf;base64,AAEA" in out and "p{fill:red}" in out
