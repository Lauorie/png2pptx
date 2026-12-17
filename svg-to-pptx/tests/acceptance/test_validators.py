"""The validators must catch packages broken on purpose and pass a clean one.

A validator that reports nothing proves nothing until it has been seen to
report; every check below starts from one converted package and breaks one thing.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Callable, Optional

import pytest

from acceptance import validate_opc, validate_sdk, validate_xsd
from acceptance.findings import ValidatorUnavailableError
from svgpptx import Converter

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" width="200" height="100">'
       '<rect x="10" y="10" width="80" height="40" fill="#336699"/><text x="20" y="80" font-size="14">Hello</text></svg>')
SLIDE = "ppt/slides/slide1.xml"
Edit = Callable[[str, bytes], Optional[bytes]]


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("validators") / "clean.pptx"
    result = Converter().convert_text(SVG, target)
    assert result.ok, result.error_message
    return target


def broken(clean: Path, tmp_path: Path, edit: Edit) -> Path:
    """A copy of the clean package with each part passed through ``edit`` (None drops the part)."""
    target = tmp_path / "broken.pptx"
    with zipfile.ZipFile(clean) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name in source.namelist():
            data = edit(name, source.read(name))
            if data is not None:
                out.writestr(name, data)
    return target


def undeclared_attribute(name: str, data: bytes) -> bytes:
    return data.replace(b"<p:cSld>", b'<p:cSld bogus="1">', 1) if name == SLIDE else data


def children_out_of_order(name: str, data: bytes) -> bytes:
    if name != SLIDE:
        return data
    text = data.decode("utf-8")
    match = re.search(r"(<p:nvSpPr>.*?</p:nvSpPr>)(\s*)(<p:spPr.*?</p:spPr>)", text, re.S)
    assert match, "the slide has no shape to reorder"
    return (text[:match.start()] + match.group(3) + match.group(2) + match.group(1) + text[match.end():]).encode("utf-8")


def illegal_enum_value(name: str, data: bytes) -> bytes:
    if name != SLIDE:
        return data
    assert b'<a:prstGeom prst="' in data or b"<a:custGeom" in data
    return data.replace(b"<a:bodyPr", b'<a:bodyPr anchor="sideways"', 1)


def dangling_relationship(name: str, data: bytes) -> bytes:
    return data.replace(b"../slideLayouts/", b"../slideLayoutsX/") if name == "ppt/slides/_rels/slide1.xml.rels" else data


def no_root_relationships(name: str, data: bytes) -> Optional[bytes]:
    return None if name == "_rels/.rels" else data


def no_content_type(name: str, data: bytes) -> bytes:
    if name != "[Content_Types].xml":
        return data
    changed = re.sub(rb'<Override[^>]*PartName="/ppt/slides/slide1.xml"[^>]*/>', b"", data)
    assert changed != data, "the slide has no Override to remove"
    return changed


def test_clean_package_passes_xsd_and_opc(clean: Path) -> None:
    assert validate_xsd.validate(clean) == []
    assert validate_opc.validate(clean) == []


@pytest.mark.parametrize("edit", [undeclared_attribute, children_out_of_order, illegal_enum_value])
def test_xsd_reports_schema_violations(clean: Path, tmp_path: Path, edit: Edit) -> None:
    findings = validate_xsd.validate(broken(clean, tmp_path, edit))
    assert findings and all(finding.part == SLIDE for finding in findings)


def test_xsd_reports_a_part_without_schema(clean: Path, tmp_path: Path) -> None:
    def edit(name: str, data: bytes) -> bytes:
        return b'<x xmlns="urn:nobody"/>' if name == "ppt/viewProps.xml" else data
    messages = [finding.message for finding in validate_xsd.validate(broken(clean, tmp_path, edit))]
    assert any("no schema for root element" in message for message in messages)


def test_xsd_resolves_markup_compatibility() -> None:
    part = (b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            b'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            b'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:x="urn:ext" mc:Ignorable="x">'
            b'<p:cSld x:flag="1"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            b'<p:grpSpPr/><mc:AlternateContent><mc:Choice Requires="x"><x:thing/></mc:Choice><mc:Fallback/>'
            b'</mc:AlternateContent></p:spTree></p:cSld></p:sld>')
    assert validate_xsd.validate_part("ppt/slides/slide1.xml", part) == []
    assert validate_xsd.validate_part("ppt/slides/slide1.xml", part.replace(b' mc:Ignorable="x"', b"")) != []


@pytest.mark.parametrize("edit, expected", [
    (dangling_relationship, "relationship target does not exist"),
    (no_root_relationships, "missing"),
    (no_content_type, "no content type"),
])
def test_opc_reports_structure_violations(clean: Path, tmp_path: Path, edit: Edit, expected: str) -> None:
    messages = [finding.message for finding in validate_opc.validate(broken(clean, tmp_path, edit))]
    assert any(expected in message for message in messages), messages


def test_opc_reports_an_undeclared_relationship_id(clean: Path, tmp_path: Path) -> None:
    def edit(name: str, data: bytes) -> bytes:
        return data.replace(b"<p:cSld>", b'<p:cSld><p:bg><p:bgPr><a:blipFill><a:blip r:embed="rId99"/></a:blipFill>'
                                         b"<a:effectLst/></p:bgPr></p:bg>", 1) if name == SLIDE else data
    messages = [finding.message for finding in validate_opc.validate(broken(clean, tmp_path, edit))]
    assert any("rId99" in message for message in messages), messages


def _sdk(path: Path) -> list:
    try:
        return validate_sdk.validate(path)
    except ValidatorUnavailableError as error:
        pytest.skip(f"Open XML SDK validator not available: {error}")


def test_sdk_passes_the_clean_package(clean: Path) -> None:
    assert _sdk(clean) == []


@pytest.mark.parametrize("edit", [undeclared_attribute, children_out_of_order, illegal_enum_value, no_root_relationships])
def test_sdk_reports_broken_packages(clean: Path, tmp_path: Path, edit: Edit) -> None:
    assert _sdk(broken(clean, tmp_path, edit)) != []


def test_sdk_unavailable_is_an_error_not_a_pass(monkeypatch: pytest.MonkeyPatch, clean: Path) -> None:
    monkeypatch.setattr(validate_sdk, "TOOL", Path("/nonexistent/oxml-validate.dll"))
    with pytest.raises(ValidatorUnavailableError):
        validate_sdk.validate(clean)
