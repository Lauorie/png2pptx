"""Which matrix rows account for each SVG name: ``feature_names.toml`` and the W3C SVG 1.1 snapshot.

``feature_names.toml`` maps every element, attribute, property, unit, transform function, path
command, selector kind, at-rule, colour syntax, writing system and XML syntax feature to the row(s)
that test it. ``svg11_index.toml`` is a snapshot of the W3C SVG 1.1 (Second Edition) element,
attribute and property indexes; a meta-test checks that every name in it maps to a row.
"""

from __future__ import annotations

import dataclasses
import logging
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["CORPUS_KINDS", "KINDS", "NAMES_PATH", "SVG11_PATH", "Svg11Index", "Vocabulary", "load_svg11_index",
           "load_vocabulary"]

NAMES_PATH = Path(__file__).with_name("feature_names.toml")
SVG11_PATH = Path(__file__).with_name("svg11_index.toml")
KINDS = ("element", "attribute", "property", "unit", "transform", "path_command", "selector", "at_rule", "color",
         "script", "syntax")
# corpus-inventory category -> vocabulary kinds looked up, in order. The [attribute] section leaves out
# the seven regular attributes named like a property (fill on animation elements, font-* on font-face;
# their elements' rows account for them), so fill="red" resolves to the property; rx="4" stays geometry
# while rx in a style sheet is the SVG 2 geometry property.
CORPUS_KINDS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "elements": ("element",), "attributes": ("attribute", "property"), "css_properties": ("property",),
    "css_selectors": ("selector",), "css_at_rules": ("at_rule",), "units": ("unit",), "transforms": ("transform",),
    "path_commands": ("path_command",), "colors": ("color",), "scripts": ("script",), "syntax": ("syntax",),
})

Names = Mapping[str, Mapping[str, tuple[str, ...]]]


@dataclass(frozen=True)
class Vocabulary:
    """kind -> name -> ids of the rows that account for it."""

    names: Names

    def rows(self, kind: str, name: str) -> tuple[str, ...]:
        """Rows of one name of one kind (empty when unmapped)."""
        return self.names[kind].get(name, ())

    def rows_for_corpus(self, category: str, name: str) -> tuple[str, ...]:
        """Rows of a construct of a corpus-inventory category (first kind that maps it)."""
        for kind in CORPUS_KINDS[category]:
            if name in self.names[kind]:
                return self.names[kind][name]
        return ()

    def without(self, kind: str, name: str) -> Vocabulary:
        """A copy with one name removed."""
        return self._replace(kind, {k: v for k, v in self.names[kind].items() if k != name})

    def with_entry(self, kind: str, name: str, rows: tuple[str, ...]) -> Vocabulary:
        """A copy with one name added or replaced."""
        return self._replace(kind, {**self.names[kind], name: rows})

    def _replace(self, kind: str, entries: dict[str, tuple[str, ...]]) -> Vocabulary:
        return dataclasses.replace(self, names=MappingProxyType({**self.names, kind: MappingProxyType(entries)}))


@dataclass(frozen=True)
class Svg11Index:
    """The W3C SVG 1.1 (Second Edition) indexes as retrieved on ``retrieved``."""

    retrieved: str
    urls: tuple[str, ...]
    elements: tuple[str, ...]
    attributes: tuple[str, ...]  # regular attributes (appendix M.1)
    properties: tuple[str, ...]  # properties (appendix N); all but 'font' and 'marker' are also presentation attributes


def _rows(where: str, value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise ValueError(f"{where}: expected a row id or a non-empty list of row ids, got {value!r}")
    return tuple(value)


def load_vocabulary(path: Path = NAMES_PATH) -> Vocabulary:
    """Load and strictly validate the name -> row index.

    Raises:
        ValueError: On an unknown section or a value that is not a row id / non-empty list of row ids.
    """
    with Path(path).open("rb") as handle:
        data: dict[str, Any] = tomllib.load(handle)
    for section in data:
        if section not in KINDS:
            raise ValueError(f"unknown section: [{section}]")
    names: dict[str, Mapping[str, tuple[str, ...]]] = {}
    for kind in KINDS:
        table = data.get(kind, {})
        if not isinstance(table, dict):
            raise ValueError(f"[{kind}]: expected a table")
        names[kind] = MappingProxyType({name: _rows(f"[{kind}] {name}", value) for name, value in table.items()})
    logger.debug("loaded vocabulary from %s", path)
    return Vocabulary(MappingProxyType(names))


def load_svg11_index(path: Path = SVG11_PATH) -> Svg11Index:
    """Load the W3C SVG 1.1 index snapshot."""
    with Path(path).open("rb") as handle:
        data: dict[str, Any] = tomllib.load(handle)
    source, index = data["source"], data["index"]
    return Svg11Index(retrieved=str(source["retrieved"]), urls=tuple(source["urls"]), elements=tuple(index["elements"]),
                      attributes=tuple(index["attributes"]), properties=tuple(index["properties"]))
