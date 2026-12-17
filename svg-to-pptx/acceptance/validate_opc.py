"""Check the Open Packaging Conventions structure of a PPTX.

Covers what the part schemas cannot see: every part has a content type, every
internal relationship points at a part that exists, every ``r:id`` style
reference used inside a part is declared in that part's relationships, and the
package has the root relationship to its main document.
"""
from __future__ import annotations

import logging
import posixpath
import zipfile
from pathlib import Path
from typing import Dict, List, Set

from lxml import etree

from .findings import Finding

logger = logging.getLogger(__name__)
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
OFFICE_DOCUMENT = f"{R_NS}/officeDocument"
CONTENT_TYPES = "[Content_Types].xml"
ROOT_RELS = "_rels/.rels"


def _parse(data: bytes) -> etree._Element:
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))


def _source_of(rels_name: str) -> str:
    """The part a relationships part belongs to ("" for the package)."""
    folder, name = posixpath.split(rels_name)
    return posixpath.join(posixpath.dirname(folder), name[:-len(".rels")]) if rels_name != ROOT_RELS else ""


def _rels_of(part: str) -> str:
    folder, name = posixpath.split(part)
    return posixpath.join(folder, "_rels", name + ".rels")


def _content_type_findings(names: List[str], types: etree._Element) -> List[Finding]:
    findings: List[Finding] = []
    defaults = {node.get("Extension", "").lower() for node in types.iter(f"{CT}Default")}
    overrides = [node.get("PartName", "") for node in types.iter(f"{CT}Override")]
    for part_name in overrides:
        if part_name.lstrip("/") not in names:
            findings.append(Finding("opc", CONTENT_TYPES, part_name, "Override names a part that does not exist"))
    if len(set(overrides)) != len(overrides):
        findings.append(Finding("opc", CONTENT_TYPES, "", "duplicate Override entries"))
    covered = {name.lstrip("/") for name in overrides}
    for name in names:
        if name == CONTENT_TYPES or name.endswith("/"):
            continue
        extension = name.rsplit(".", 1)[-1].lower() if "." in posixpath.basename(name) else ""
        if name in covered:
            continue
        if extension == "xml":  # a Default for "xml" can only say application/xml, which no OOXML part is
            findings.append(Finding("opc", name, "", "XML part has no content type Override"))
        elif extension not in defaults:
            findings.append(Finding("opc", name, "", "part has no content type (no Override, no Default for its extension)"))
    return findings


def _relationship_findings(package: zipfile.ZipFile, names: List[str]) -> List[Finding]:
    findings: List[Finding] = []
    declared: Dict[str, Set[str]] = {}
    for name in names:
        if not name.endswith(".rels"):
            continue
        source = _source_of(name)
        if source and source not in names:
            findings.append(Finding("opc", name, "", f"relationships part without its source part {source}"))
        ids: Set[str] = set()
        for node in _parse(package.read(name)).iter(f"{REL}Relationship"):
            identifier, target = node.get("Id", ""), node.get("Target", "")
            if identifier in ids:
                findings.append(Finding("opc", name, identifier, "duplicate relationship Id"))
            ids.add(identifier)
            if node.get("TargetMode") == "External":
                continue
            resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
                posixpath.join(posixpath.dirname(source), target))
            if resolved not in names:
                findings.append(Finding("opc", name, identifier, f"relationship target does not exist: {target}"))
        declared[source] = ids
    for name in names:
        if not name.endswith(".xml") or name == CONTENT_TYPES:
            continue
        used = {value for node in _parse(package.read(name)).iter() if isinstance(node.tag, str)
                for key, value in node.attrib.items() if key.startswith(f"{{{R_NS}}}")}
        for identifier in sorted(used - declared.get(name, set())):
            findings.append(Finding("opc", name, identifier, f"uses relationship {identifier} that {_rels_of(name)} does not declare"))
    return findings


def validate(pptx: Path) -> List[Finding]:
    """Check the package structure of one PPTX."""
    try:
        with zipfile.ZipFile(pptx) as package:
            listed = package.namelist()
            names = sorted(set(listed))
            findings: List[Finding] = []
            if len(names) != len(listed):
                findings.append(Finding("opc", "", "", "duplicate part names in the zip"))
            if CONTENT_TYPES not in names:
                return [*findings, Finding("opc", CONTENT_TYPES, "", "missing")]
            if ROOT_RELS not in names:
                return [*findings, Finding("opc", ROOT_RELS, "", "missing")]
            root_types = {node.get("Type") for node in _parse(package.read(ROOT_RELS)).iter(f"{REL}Relationship")}
            if OFFICE_DOCUMENT not in root_types:
                findings.append(Finding("opc", ROOT_RELS, "", "no officeDocument relationship"))
            findings.extend(_content_type_findings(names, _parse(package.read(CONTENT_TYPES))))
            findings.extend(_relationship_findings(package, names))
            return findings
    except (zipfile.BadZipFile, OSError, etree.XMLSyntaxError) as error:
        return [Finding("opc", "", "", f"cannot read package: {error}")]
