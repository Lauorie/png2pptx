"""``font-size`` given as a CSS math expression: ``calc()``, ``min()``, ``max()``, ``clamp()``.

Chromium computes ``font-size: calc(10px + 20px)`` to 30 px, as a declaration and as a presentation attribute
(``tests/features/chromium_fix1_probes.py``); svg2ooxml and the length parser of this package read no expressions,
so the text came out at the default 16 px. The expressions are evaluated here, right after the CSS is resolved:
sums, differences, products and quotients of numbers and lengths in px / pt / pc / in / cm / mm / Q / em / rem / ex
and percentages (``em`` and ``%`` refer to the parent's font size), nested as deep as written.

* An expression with a syntax error is no declaration (the inherited size applies), as in Chromium.
* An expression this module cannot know the value of (viewport units ``vw`` / ``vh`` ..., ``var()``, ``attr()``,
  trigonometry) falls back to the inherited size too, and is reported: detector ``text.font-size-expression``.
"""
from __future__ import annotations

import math
import re
from typing import List, Optional, Tuple

from lxml import etree

from .lengths import ABSOLUTE, DEFAULT_FONT_PX, EX_IN_EM, fmt_number, font_size_px

_TOKEN = re.compile(r"\s*(?:(?P<number>[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(?P<unit>[a-z%]*)|(?P<name>[a-z-]+)\(|(?P<symbol>[-+*/(),]))", re.IGNORECASE)
_GROUPING = ("calc", "")
_CHOICES = ("min", "max", "clamp")
MAX_TOKENS = 200
_BROWSER_ONLY = re.compile(r"\b(var|attr|env)\(", re.IGNORECASE)


class InvalidExpressionError(ValueError):
    """The expression is not valid CSS: a browser ignores the declaration."""


class UnresolvableExpressionError(ValueError):
    """The expression is valid but its value cannot be known here (viewport units, custom properties, ...)."""


def _tokens(text: str) -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    position, text = 0, text.strip()
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None or len(found) > MAX_TOKENS:
            raise InvalidExpressionError(text)
        position = match.end()
        after_value = bool(found) and found[-1][0] in ("unit", ")")
        if match.group("number") is not None:
            if after_value:
                raise InvalidExpressionError(text)  # "10px +20px": two values and no operator (CSS wants spaces around + and -)
            found += [("value", match.group("number")), ("unit", match.group("unit").lower())]
        elif match.group("name") is not None:
            found.append(("call", match.group("name").lower()))
        else:
            symbol = match.group("symbol")
            spaced = text[match.end("symbol") - 2:match.end("symbol") - 1].isspace() and text[match.end("symbol"):match.end("symbol") + 1].isspace()
            if symbol in "+-" and after_value and not spaced:
                raise InvalidExpressionError(text)
            found.append((symbol, ""))
    return found


class _Parser:
    """Recursive descent over the tokens of one expression; every value is in px."""

    def __init__(self, tokens: List[Tuple[str, str]], em: float) -> None:
        self._tokens, self._at, self._em = tokens, 0, em

    def _peek(self) -> str:
        return self._tokens[self._at][0] if self._at < len(self._tokens) else "end"

    def _take(self) -> Tuple[str, str]:
        if self._at >= len(self._tokens):
            raise InvalidExpressionError("unexpected end")
        self._at += 1
        return self._tokens[self._at - 1]

    def finished(self) -> bool:
        """True when every token has been read."""
        return self._at >= len(self._tokens)

    def sum(self) -> float:
        """Read a sum of products; its value in px."""
        value = self._product()
        while self._peek() in ("+", "-"):
            sign = self._take()[0]
            other = self._product()
            value = value + other if sign == "+" else value - other
        return value

    def _product(self) -> float:
        value = self._unit()
        while self._peek() in ("*", "/"):
            sign = self._take()[0]
            other = self._unit()
            if sign == "/" and other == 0:
                raise InvalidExpressionError("division by zero")
            value = value * other if sign == "*" else value / other
        return value

    def _length(self, number: str, unit: str) -> float:
        value = float(number)
        if unit in ABSOLUTE:
            return value * ABSOLUTE[unit]
        relative = {"em": self._em, "%": self._em / 100.0, "rem": DEFAULT_FONT_PX, "ex": self._em * EX_IN_EM}.get(unit)
        if relative is None:
            if re.fullmatch(r"[a-z]+", unit):
                raise UnresolvableExpressionError(unit)  # vw, vh, ch, lh, ...: valid, unknown here
            raise InvalidExpressionError(unit)
        return value * relative

    def _unit(self) -> float:
        kind, text = self._take()
        if kind == "value":
            return self._length(text, self._take()[1])
        if kind in ("(", "call"):
            name = text if kind == "call" else ""
            if name not in _GROUPING + _CHOICES:
                raise UnresolvableExpressionError(name)
            arguments = [self.sum()]
            while self._peek() == ",":
                self._take()
                arguments.append(self.sum())
            if not self.finished() and self._take()[0] != ")":  # CSS closes what is open at the end of the value
                raise InvalidExpressionError("missing )")
            if name in _GROUPING:
                if len(arguments) != 1:
                    raise InvalidExpressionError("calc takes one value")
                return arguments[0]
            if name == "clamp":
                if len(arguments) != 3:
                    raise InvalidExpressionError("clamp takes three values")
                return max(arguments[0], min(arguments[1], arguments[2]))
            return min(arguments) if name == "min" else max(arguments)
        if kind in ("+", "-"):
            value = self._unit()
            return value if kind == "+" else -value
        raise InvalidExpressionError(kind)


def is_expression(value: Optional[str]) -> bool:
    """True for a value written as a function call (``calc(...)``, ``max(...)``, ...)."""
    return value is not None and "(" in value


def evaluate(expression: str, em: float) -> float:
    """The value of a font-size expression in px (never negative).

    Args:
        expression: The expression as written, e.g. ``calc(1em + 4px)``.
        em: The parent's font size in px, which ``em`` and ``%`` refer to.

    Raises:
        InvalidExpressionError: When it is not valid CSS.
        UnresolvableExpressionError: When it is valid but uses something only a browser knows.
    """
    if _BROWSER_ONLY.search(expression):
        raise UnresolvableExpressionError(expression)
    parser = _Parser(_tokens(expression), em)
    value = parser.sum()
    if not parser.finished() or not math.isfinite(value):
        raise InvalidExpressionError(expression)
    return max(0.0, value)


def _parent_size(node: etree._Element) -> float:
    parent = node.getparent()
    return font_size_px(parent) if parent is not None else DEFAULT_FONT_PX


def resolve_font_size_expressions(root: etree._Element) -> int:
    """Write every ``font-size`` expression as its value in px (parents first). Returns attributes rewritten or dropped."""
    changed = 0
    for node in root.iter():
        value = node.get("font-size") if isinstance(node.tag, str) else None
        if not is_expression(value):
            continue
        try:
            node.set("font-size", f"{fmt_number(round(evaluate(str(value), _parent_size(node)), 4))}px")
        except (InvalidExpressionError, UnresolvableExpressionError):
            del node.attrib["font-size"]  # no declaration: the inherited size applies
        changed += 1
    return changed


def unresolvable(root: etree._Element, values: Optional[List[Tuple[etree._Element, str]]] = None) -> bool:
    """True when a document sizes text with an expression whose value cannot be known here (detector ``text.font-size-expression``).

    Args:
        root: The parsed SVG.
        values: The (element, font-size value) pairs to judge; by default every ``font-size`` attribute.
    """
    pairs = values if values is not None else [(node, str(node.get("font-size"))) for node in root.iter()
                                               if isinstance(node.tag, str) and node.get("font-size")]
    for node, value in pairs:
        if not is_expression(value):
            continue
        try:
            evaluate(value, _parent_size(node))
        except UnresolvableExpressionError:
            return True
        except InvalidExpressionError:
            continue
    return False
