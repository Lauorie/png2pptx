"""Consistency checks of the feature matrix against the test suite, the product and the SVG vocabulary.

Every function returns a list of human-readable problems; an empty list means the check passes.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .features import STATUSES, Feature
from .vocabulary import CORPUS_KINDS, KINDS, Svg11Index, Vocabulary

logger = logging.getLogger(__name__)

__all__ = ["REVERSE_SCOPE", "collect_test_ids", "in_reverse_scope", "missing_tests", "orphan_tests", "pending_rows",
           "status_problems", "undetected_unsupported_rows", "unknown_detector_ids", "unknown_vocabulary_rows",
           "unmapped_corpus", "unmapped_w3c"]

# Tests that exist to back a cell, so each must be named by one: the per-group feature tests and
# the four baseline files that test SVG features. Other test files are exempt unless a row names them.
REVERSE_SCOPE = ("tests/features/", "tests/test_arrows.py::", "tests/test_text.py::", "tests/test_bitmaps.py::",
                 "tests/test_units.py::")


def collect_test_ids(root: Path) -> frozenset[str]:
    """Node ids of the suite under ``root/tests``, from a real ``pytest --collect-only -q`` run.

    Raises:
        RuntimeError: When collection fails.
    """
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests"]
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=300, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"pytest --collect-only failed ({done.returncode}):\n{done.stdout}\n{done.stderr}")
    ids = frozenset(line for line in done.stdout.splitlines() if "::" in line and not line.startswith(" "))
    logger.debug("collected %d test ids", len(ids))
    return ids


def _base(node_id: str) -> str:
    """A node id without its parametrisation suffix."""
    return node_id.split("[", 1)[0]


def _exists(test: str, collected: frozenset[str]) -> bool:
    return test in collected or any(c.startswith(test + "[") for c in collected)


def missing_tests(features: Iterable[Feature], collected: frozenset[str]) -> list[str]:
    """``row: test`` for every test a row names that the suite does not have."""
    return [f"{row.id}: {test}" for row in features for test in row.tests if not _exists(test, collected)]


def status_problems(features: Iterable[Feature]) -> list[str]:
    """Rows whose status is unknown or does not match their tests (pending <-> no tests)."""
    problems = []
    for row in features:
        if row.status not in STATUSES:
            problems.append(f"{row.id}: unknown status {row.status!r}")
        elif row.status == "pending" and row.tests:
            problems.append(f"{row.id}: pending but names tests")
        elif row.status != "pending" and not row.tests:
            problems.append(f"{row.id}: {row.status} without a test")
    return problems


def pending_rows(features: Iterable[Feature]) -> list[str]:
    """Ids of the rows that have no test yet."""
    return [row.id for row in features if row.status == "pending"]


def in_reverse_scope(node_id: str) -> bool:
    """Whether a test must be named by some cell."""
    return node_id.startswith(REVERSE_SCOPE)


def orphan_tests(features: Iterable[Feature], collected: frozenset[str], accounted: Iterable[str]) -> list[str]:
    """In-scope tests that no cell names (``accounted`` lists ids excused elsewhere), sorted."""
    listed = {test for row in features for test in row.tests} | set(accounted)
    return sorted(c for c in collected if in_reverse_scope(c) and c not in listed and _base(c) not in listed)


def unknown_detector_ids(detector_ids: Iterable[str], features: Iterable[Feature]) -> list[str]:
    """Detector ids that are not rows of the matrix."""
    rows = {row.id for row in features}
    return [feature for feature in detector_ids if feature not in rows]


def undetected_unsupported_rows(features: Iterable[Feature], detector_ids: Iterable[str]) -> list[str]:
    """Unsupported rows without a detector (they would be dropped silently)."""
    detected = set(detector_ids)
    return [row.id for row in features if row.status == "unsupported" and row.id not in detected]


def unmapped_w3c(index: Svg11Index, vocabulary: Vocabulary) -> list[str]:
    """SVG 1.1 elements, regular attributes and properties that no row accounts for."""
    problems = [f"element {n}" for n in index.elements if not vocabulary.rows("element", n)]
    problems += [f"attribute {n}" for n in index.attributes
                 if not (vocabulary.rows("attribute", n) or vocabulary.rows("property", n))]
    problems += [f"property {n}" for n in index.properties if not vocabulary.rows("property", n)]
    return problems


def unknown_vocabulary_rows(vocabulary: Vocabulary, features: Iterable[Feature]) -> list[str]:
    """``kind name -> row`` for every mapping to a row id the matrix does not have."""
    rows = {row.id for row in features}
    return [f"{kind} {name} -> {row}" for kind in KINDS for name, targets in vocabulary.names[kind].items()
            for row in targets if row not in rows]


def unmapped_corpus(inventory: dict[str, Any], vocabulary: Vocabulary) -> list[str]:
    """``category name`` for every construct of a corpus inventory that maps to no row."""
    return [f"{category} {name}" for category in CORPUS_KINDS for name in inventory.get(category, {})
            if not vocabulary.rows_for_corpus(category, name)]
