"""Validate every XML part of a PPTX against the ECMA-376 Transitional and OPC schemas.

Markup-compatibility constructs are resolved first the way a consumer that
understands no extension would (ECMA-376 Part 3): ``mc:AlternateContent`` is
replaced by its ``mc:Fallback`` content, and elements and attributes of the
namespaces named in ``mc:Ignorable`` are dropped. A part whose root element has
no schema here is itself a finding - nothing is skipped silently.
"""
from __future__ import annotations

import logging
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

from lxml import etree

from .findings import Finding

logger = logging.getLogger(__name__)
SCHEMAS = Path(__file__).resolve().parent / "schemas"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_OX = "http://schemas.openxmlformats.org"
SCHEMA_FOR_NAMESPACE: Dict[str, str] = {
    f"{_OX}/presentationml/2006/main": "transitional/pml.xsd",
    f"{_OX}/drawingml/2006/main": "transitional/dml-main.xsd",
    f"{_OX}/officeDocument/2006/extended-properties": "transitional/shared-documentPropertiesExtended.xsd",
    f"{_OX}/package/2006/content-types": "opc/opc-contentTypes.xsd",
    f"{_OX}/package/2006/relationships": "opc/opc-relationships.xsd",
    f"{_OX}/package/2006/metadata/core-properties": "opc/opc-coreProperties.xsd",
}
XML_SUFFIXES = (".xml", ".rels")


class _LocalResolver(etree.Resolver):
    """Serve the Dublin Core and xml.xsd imports from ``schemas/dc`` instead of the network."""

    def resolve(self, system_url: Optional[str], public_id: Optional[str], context: object) -> object:
        name = (system_url or "").rsplit("/", 1)[-1]
        local = SCHEMAS / "dc" / name
        if name and local.is_file() and (system_url or "").startswith("http"):
            return self.resolve_filename(str(local), context)
        return None


@lru_cache(maxsize=None)
def _schema(relative: str) -> etree.XMLSchema:
    parser = etree.XMLParser(no_network=True)
    parser.resolvers.add(_LocalResolver())
    return etree.XMLSchema(etree.parse(str(SCHEMAS / relative), parser))


def _namespace(tag: str) -> str:
    return tag[1:].split("}", 1)[0] if isinstance(tag, str) and tag.startswith("{") else ""


def resolve_markup_compatibility(root: etree._Element) -> etree._Element:
    """Rewrite a part, in place, into what a consumer without extensions sees."""
    ignorable: set = set()
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        declared = node.attrib.pop(f"{{{MC}}}Ignorable", "")
        for prefix in declared.split():
            uri = node.nsmap.get(prefix)
            if uri:
                ignorable.add(uri)
        for name in [name for name in node.attrib if _namespace(name) == MC]:
            del node.attrib[name]
    for node in list(root.iter(f"{{{MC}}}AlternateContent")):
        parent = node.getparent()
        if parent is None:
            continue
        fallback = node.find(f"{{{MC}}}Fallback")
        index = parent.index(node)
        for offset, child in enumerate(list(fallback) if fallback is not None else []):
            parent.insert(index + offset, child)
        parent.remove(node)
    for node in list(root.iter()):
        if not isinstance(node.tag, str) or node is root:
            continue
        if _namespace(node.tag) in ignorable:
            node.getparent().remove(node)
            continue
        for name in [name for name in node.attrib if _namespace(name) in ignorable]:
            del node.attrib[name]
    return root


def validate_part(name: str, data: bytes) -> List[Finding]:
    """Validate one XML part."""
    try:
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as error:
        return [Finding("xsd", name, "", f"not well-formed XML: {error}")]
    relative = SCHEMA_FOR_NAMESPACE.get(_namespace(root.tag))
    if relative is None:
        return [Finding("xsd", name, "", f"no schema for root element {root.tag}")]
    schema = _schema(relative)
    resolved = resolve_markup_compatibility(root)
    if schema.validate(resolved):
        return []
    return [Finding("xsd", name, f"line {entry.line}", entry.message) for entry in schema.error_log]


def validate(pptx: Path) -> List[Finding]:
    """Validate every XML part of a package against its schema."""
    findings: List[Finding] = []
    try:
        with zipfile.ZipFile(pptx) as package:
            for name in package.namelist():
                if name.lower().endswith(XML_SUFFIXES):
                    findings.extend(validate_part(name, package.read(name)))
    except (zipfile.BadZipFile, OSError) as error:
        return [Finding("xsd", "", "", f"cannot read package: {error}")]
    return findings
