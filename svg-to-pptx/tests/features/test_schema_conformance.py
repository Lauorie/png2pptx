"""The slide XML must stay valid against the ECMA-376 schema where svg2ooxml's output is not."""
from __future__ import annotations

from pathlib import Path

from acceptance.validate_xsd import validate
from conftest import A, slide_root
from svgpptx import Converter

LEADING_SPACE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" width="200" height="100">'
    '<text x="10" y="40" font-size="14">A<tspan font-weight="bold"> Token</tspan></text></svg>'
)


def _convert(converter: Converter, tmp_path: Path) -> Path:
    """Convert the reproduction and return the package path."""
    target = tmp_path / "out.pptx"
    result = converter.convert_text(LEADING_SPACE_SVG, target)
    assert result.ok, result.error_message
    return target


def test_text_run_with_leading_space_validates_against_ecma376(converter: Converter, tmp_path: Path) -> None:
    """svg2ooxml writes xml:space on a:t, which the schema forbids; the package must validate."""
    assert validate(_convert(converter, tmp_path)) == []


def test_text_run_with_leading_space_keeps_its_space_and_has_no_attributes(converter: Converter, tmp_path: Path) -> None:
    """The space survives as the first character of the run text and no a:t carries an attribute."""
    runs = list(slide_root(_convert(converter, tmp_path)).iter(f"{A}t"))
    assert [run.text for run in runs] == ["A", " Token"]
    assert [dict(run.attrib) for run in runs] == [{}, {}]
