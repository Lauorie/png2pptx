"""Static checker used by the meta-test: numeric gate constants belong in thresholds.py only."""

from __future__ import annotations

import ast

__all__ = ["find_gate_literals"]


def _is_numeric_literal(node: ast.expr | None) -> bool:
    """True for int/float literals, optionally negated or positive-signed (bools excluded)."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _is_numeric_literal(node.operand)
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool)


def _is_gate_name(name: str) -> bool:
    return name.endswith(("_MIN", "_MAX")) or "THRESHOLD" in name


def find_gate_literals(source: str) -> list[str]:
    """Return module-level constant names that look like gates and are bound to a numeric literal.

    Args:
        source: Python source text.

    Returns:
        Offending names, in source order.
    """
    found: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            value: ast.expr | None = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target]
            value = node.value
        else:
            continue
        if _is_numeric_literal(value):
            found.extend(t.id for t in targets if _is_gate_name(t.id))
    return found
