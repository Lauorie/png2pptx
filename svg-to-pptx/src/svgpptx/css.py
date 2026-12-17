"""Resolve the CSS of an SVG into plain presentation attributes.

svg2ooxml applies styles reliably only when they are presentation attributes.
Given through a ``<style>`` rule or a ``style`` attribute, ``text-anchor`` is
ignored (centred text becomes left-aligned at its anchor) and a parent's
``font-size`` overrides a tspan's own. The SVGs produced upstream style almost
everything through classes, so the cascade is resolved here: every element gets
the declarations that apply to it as attributes, the rules that were applied
are removed from the style sheet, and whatever cannot be expressed as an
attribute stays in ``style``.

Supported selectors: type, ``.class``, ``#id``, compounds of those, and the
descendant and child combinators. Rules with other selectors, and at-rules
(``@import``, ``@font-face``), are left in the style sheet untouched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import tinycss2
from lxml import etree

from .css_font import as_attributes
from .geometry import tag

PRESENTATION_ATTRIBUTES = frozenset("""
    alignment-baseline baseline-shift clip-path clip-rule color cursor direction display dominant-baseline fill
    fill-opacity fill-rule filter flood-color flood-opacity font-family font-size font-size-adjust font-stretch
    font-style font-variant font-weight letter-spacing lighting-color marker-end marker-mid marker-start mask opacity
    overflow paint-order pointer-events shape-rendering stop-color stop-opacity stroke stroke-dasharray
    stroke-dashoffset stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor
    text-decoration text-rendering unicode-bidi vector-effect visibility word-spacing writing-mode
""".split())
COMPOUND = re.compile(r"^(?P<type>[a-zA-Z][\w-]*|\*)?(?P<rest>(?:[.#][\w-]+)*)$")
Declaration = Tuple[str, str, bool]  # name, value, important


@dataclass(frozen=True)
class _Compound:
    """One simple-selector sequence such as ``text.label``."""

    type: Optional[str]
    classes: Tuple[str, ...]
    id: Optional[str]
    combinator: str  # how it relates to the compound on its left: "" (first), " " or ">"


@dataclass(frozen=True)
class _Rule:
    """One selector with its declarations and its place in the cascade."""

    compounds: Tuple[_Compound, ...]
    specificity: Tuple[int, int, int]
    order: int
    declarations: Tuple[Declaration, ...]


def _parse_selector(text: str) -> Optional[Tuple[_Compound, ...]]:
    """Parse one selector; None when it uses anything beyond the supported subset."""
    parts = re.sub(r"\s*>\s*", " > ", text.strip()).split()
    compounds: List[_Compound] = []
    combinator = ""
    for part in parts:
        if part == ">":
            if combinator == ">" or not compounds:
                return None
            combinator = ">"
            continue
        match = COMPOUND.match(part)
        if not match or (not match.group("type") and not match.group("rest")):
            return None
        pieces = re.findall(r"[.#][\w-]+", match.group("rest"))
        ids = [piece[1:] for piece in pieces if piece[0] == "#"]
        kind = match.group("type") if match.group("type") != "*" else None
        relation = combinator or (" " if compounds else "")
        compounds.append(_Compound(kind, tuple(p[1:] for p in pieces if p[0] == "."), ids[0] if ids else None, relation))
        combinator = ""
    return tuple(compounds) if compounds and not combinator else None


def _declarations(content: list) -> Tuple[Declaration, ...]:
    """The declarations of a rule body or a ``style`` attribute."""
    found = []
    for item in tinycss2.parse_declaration_list(content, skip_comments=True, skip_whitespace=True):
        if item.type == "declaration":
            found.append((item.lower_name, tinycss2.serialize(item.value).strip(), bool(item.important)))
    return tuple(found)


def _collect_rules(root: etree._Element) -> List[_Rule]:
    """Read every style sheet, removing from it the rules that will be applied as attributes."""
    rules: List[_Rule] = []
    for sheet in root.iter(tag("style")):
        kept: List[str] = []
        for item in tinycss2.parse_stylesheet(sheet.text or "", skip_comments=True, skip_whitespace=True):
            if item.type != "qualified-rule":
                if item.type == "at-rule":
                    kept.append(item.serialize())
                continue
            declarations = _declarations(item.content)
            unsupported: List[str] = []
            for selector in tinycss2.serialize(item.prelude).split(","):
                compounds = _parse_selector(selector)
                if compounds is None:
                    unsupported.append(selector.strip())
                    continue
                specificity = (sum(c.id is not None for c in compounds), sum(len(c.classes) for c in compounds),
                               sum(c.type is not None for c in compounds))
                rules.append(_Rule(compounds, specificity, len(rules), declarations))
            if unsupported:
                kept.append(f"{', '.join(unsupported)} {{{tinycss2.serialize(item.content)}}}")
        sheet.text = "\n".join(kept)
    return rules


def _matches_compound(node: etree._Element, compound: _Compound) -> bool:
    """True when an element satisfies one simple-selector sequence."""
    if not isinstance(node.tag, str):
        return False
    if compound.type is not None and etree.QName(node).localname != compound.type:
        return False
    if compound.id is not None and node.get("id") != compound.id:
        return False
    return not compound.classes or set(compound.classes) <= set((node.get("class") or "").split())


def _matches(node: etree._Element, compounds: Tuple[_Compound, ...]) -> bool:
    """True when an element is selected by a (possibly combined) selector."""
    if not _matches_compound(node, compounds[-1]):
        return False
    if len(compounds) == 1:
        return True
    rest = compounds[:-1]
    if compounds[-1].combinator == ">":
        parent = node.getparent()
        return parent is not None and _matches(parent, rest)
    return any(_matches(ancestor, rest) for ancestor in node.iterancestors())


def inline_css(root: etree._Element) -> int:
    """Write the style-sheet rules and ``style`` attributes of a parsed SVG as presentation attributes.

    Returns:
        The number of elements whose attributes were set from CSS.
    """
    rules = _collect_rules(root)
    styled = 0
    for node in root.iter():
        if not isinstance(node.tag, str) or node.tag == tag("style"):
            continue
        applicable = [rule for rule in rules if _matches(node, rule.compounds)]
        inline = _declarations(tinycss2.parse_component_value_list(node.get("style"))) if node.get("style") else ()
        if not applicable and not inline:
            continue
        # Cascade: rules by specificity then source order, the style attribute above them, !important above all.
        ordered: List[Tuple[Tuple[int, Tuple[int, int, int], int], Declaration]] = []
        for rule in applicable:
            ordered.extend(((0, rule.specificity, rule.order), declaration) for declaration in rule.declarations)
        ordered.extend(((1, (0, 0, 0), index), declaration) for index, declaration in enumerate(inline))
        ordered.sort(key=lambda entry: (entry[1][2], entry[0]))
        resolved: Dict[str, str] = {}
        for _, (name, value, _important) in ordered:
            mapped = as_attributes(name, value)  # shorthands and CSS-only text properties, in cascade order
            if mapped is None:
                resolved[name] = value
                continue
            for key, longhand in mapped.items():
                resolved.pop(key, None)
                resolved[key] = longhand
        leftover = []
        for name, value in resolved.items():
            if name in PRESENTATION_ATTRIBUTES or name.startswith("data-s2p-"):
                node.set(name, value)  # CSS outranks a presentation attribute already on the element
            else:
                leftover.append(f"{name}:{value}")
        if leftover:
            node.set("style", ";".join(leftover))
        else:
            node.attrib.pop("style", None)
        styled += 1
    return styled


def normalise_font_weights(root: etree._Element) -> int:
    """Write semi-bold weights (600-699) as 700. Returns attributes changed.

    A presentation run is either bold or not, and svg2ooxml only makes 700 and
    above bold; a 600 label drawn bold-ish by a browser would come out regular.
    """
    changed = 0
    for node in root.iter():
        weight = node.get("font-weight") if isinstance(node.tag, str) else None
        if weight and weight.strip().isdigit() and 600 <= int(weight) < 700:
            node.set("font-weight", "700")
            changed += 1
    return changed
