"""Small typed helpers for reading and editing XML in the text modules (lxml's own signatures are looser than the stubs)."""
from __future__ import annotations

from typing import Dict, Optional

from lxml import etree


def drop_attribute(node: etree._Element, name: str) -> bool:
    """Remove an attribute; True when the element had it."""
    if name not in node.attrib:
        return False
    del node.attrib[name]
    return True


def number(node: etree._Element, name: str, default: float = 0.0) -> float:
    """An attribute as a float; ``default`` when it is missing or not a number."""
    try:
        return float(node.get(name) or default)
    except ValueError:
        return default


def parent_of(node: etree._Element) -> etree._Element:
    """The parent of an element that is known to have one.

    Raises:
        ValueError: When the element is the root.
    """
    parent = node.getparent()
    if parent is None:
        raise ValueError(f"<{etree.QName(node).localname}> has no parent")
    return parent


def attributes(node: etree._Element) -> Dict[str, str]:
    """The attributes of an element as a plain ``str`` dictionary."""
    return {str(key): str(value) for key, value in node.attrib.items()}


def child(node: Optional[etree._Element], path: str) -> Optional[etree._Element]:
    """``node.find(path)`` that also accepts no node."""
    return node.find(path) if node is not None else None
