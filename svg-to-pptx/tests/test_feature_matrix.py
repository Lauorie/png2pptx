"""Meta-tests of the SVG feature-support matrix (``acceptance/features.toml``).

Every cell must name tests that exist, every feature test must back a cell, statuses must be
consistent with their tests, every SVG 1.1 name and every construct of the development corpus
must map to a row, and unsupported rows must be detected by the product.
Each checker is first shown to fail on a synthetic case, then run on the real data.
"""
from __future__ import annotations

import ast
import os
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

import pytest

from acceptance import Feature, load_features
from acceptance.corpus_inventory import default_corpus, inventory
from acceptance.inventory_doc import DOC_PATH, render
from acceptance.matrix_checks import (
    collect_test_ids,
    in_reverse_scope,
    missing_tests,
    orphan_tests,
    pending_rows,
    status_problems,
    undetected_unsupported_rows,
    unknown_detector_ids,
    unknown_vocabulary_rows,
    unmapped_corpus,
    unmapped_w3c,
)
from acceptance.vocabulary import load_svg11_index, load_vocabulary
from svgpptx import unsupported

ROOT = Path(__file__).resolve().parents[1]
CORPUS_BASE = Path(os.environ.get("SVGPPTX_CORPUS_BASE", ROOT.parent))

# Baseline tests in the reverse-checked files that exercise a row but do not assert what the brief
# demands of a cell (DrawingML structure and the geometry/colour numbers the feature determines).
# Their rows stay pending. Later Task 2 dispatches strengthen or replace each one, list it in its row
# and delete the entry; an entry whose row is no longer pending fails test_legacy_entries_are_consistent.
# node id (or function id) -> (row it exercises, what is missing)
LEGACY_TOO_WEAK: Mapping[str, tuple[str, str]] = MappingProxyType({
    "tests/test_bitmaps.py::test_transparency_of_an_embedded_png_is_kept":
        ("bitmaps.transparency", "reads only ppt/media (stored mode, one alpha pixel); the picture on the slide is never asserted"),
    "tests/test_bitmaps.py::test_slice_fitting_crops_the_bitmap_to_the_box":
        ("bitmaps.par-slice", "stored aspect and one pixel; the picture frame (20,20,100x100) is not asserted"),
    "tests/test_bitmaps.py::test_meet_fitting_keeps_the_aspect_ratio_inside_the_box":
        ("bitmaps.par-meet", "frame aspect only; frame position (centred in the box) and size not asserted"),
    "tests/test_bitmaps.py::test_rectangular_clip_path_crops_the_bitmap":
        ("bitmaps.clip", "frame width and stored aspect; frame position and height not asserted"),
    "tests/test_bitmaps.py::test_bitmap_placed_through_use_is_drawn":
        ("bitmaps.via-use", "picture count only; the use offset (100,100) is not asserted"),
    "tests/test_bitmaps.py::test_skewed_bitmap_is_baked_with_transparent_corners":
        ("bitmaps.transform-skew", "baked count and one alpha pixel; the frame (bounding box of the skew) not asserted"),
    "tests/test_bitmaps.py::test_oversized_bitmap_is_resampled_to_its_display_size":
        ("bitmaps.resample", "upper bound only; a bitmap shrunk far too much would pass; frame not asserted"),
    "tests/test_bitmaps.py::test_image_that_is_not_embedded_is_dropped_with_a_warning":
        ("bitmaps.external-href", "EXTERNAL_IMAGES_DROPPED, not UNSUPPORTED_FEATURE/stats['unsupported']; rest-intact not asserted"),
    "tests/test_units.py::test_css_cascade_orders_by_specificity_then_inline_then_important":
        ("css.cascade", "unit test of the rewrite step; no DrawingML"),
    "tests/test_units.py::test_css_child_combinator_does_not_match_grandchildren":
        ("css.combinator-child", "unit test of the rewrite step; no DrawingML"),
    "tests/test_units.py::test_css_rules_it_cannot_apply_stay_in_the_sheet":
        ("css.selector-pseudo-class", "unit test of the rewrite step; no DrawingML, and no warning for the unapplied rules"),
    "tests/test_units.py::test_well_formed_svg_is_not_flagged_as_recovered":
        ("parsing.broken-attributes", "unit test of the parser; no DrawingML"),
    "tests/test_units.py::test_lenient_parse_keeps_element_and_attribute_case":
        ("parsing.broken-attributes", "unit test of the parser; no DrawingML"),
})


@pytest.fixture(scope="module")
def features() -> tuple[Feature, ...]:
    return load_features()


@pytest.fixture(scope="module")
def collected() -> frozenset[str]:
    """Node ids of the whole suite, from a real ``pytest --collect-only`` run."""
    return collect_test_ids(ROOT)


def _row(status: str = "supported", tests: tuple[str, ...] = ("tests/test_units.py::test_transform_list_applies_right_to_left",),
         row_id: str = "transform.list") -> Feature:
    return Feature(id=row_id, group=row_id.split(".", maxsplit=1)[0], status=status, tests=tests, note="synthetic")  # type: ignore[arg-type]


# --- every cell names an existing test -------------------------------------------------------

def test_existing_test_checker_flags_a_test_that_does_not_exist(collected: frozenset[str]) -> None:
    good = _row()
    parametrised = _row(tests=("tests/test_arrows.py::test_arrowhead_shape_is_recognised",))
    ghost = _row(tests=("tests/test_units.py::test_no_such_test",), row_id="transform.matrix")
    assert missing_tests((good, parametrised), collected) == []
    assert missing_tests((good, ghost), collected) == ["transform.matrix: tests/test_units.py::test_no_such_test"]


def test_every_cell_names_an_existing_test(features: tuple[Feature, ...], collected: frozenset[str]) -> None:
    assert missing_tests(features, collected) == []


# --- statuses ----------------------------------------------------------------------------------

def test_status_checker_flags_inconsistent_rows() -> None:
    assert status_problems((_row(), _row("pending", ()))) == []
    assert status_problems((_row("pending"), _row("supported", ()), _row("partial"))) == [
        "transform.list: pending but names tests", "transform.list: supported without a test",
        "transform.list: unknown status 'partial'"]


def test_status_values(features: tuple[Feature, ...]) -> None:
    assert status_problems(features) == []


@pytest.mark.xfail(strict=True, reason="Task 2 in progress: rows still pending")
def test_no_pending_rows(features: tuple[Feature, ...]) -> None:
    assert pending_rows(features) == []


# --- every feature test is listed in a cell ----------------------------------------------------

def test_reverse_scope_covers_feature_tests_and_the_four_baseline_files() -> None:
    assert in_reverse_scope("tests/features/test_shapes.py::test_rect[a]")
    assert in_reverse_scope("tests/test_text.py::test_semi_bold_weight_is_bold")
    for exempt in ("tests/acceptance/test_features.py::test_x", "tests/test_cli.py::test_x", "tests/test_robustness.py::test_x",
                   "tests/test_feature_matrix.py::test_x", "tests/test_unsupported.py::test_x"):
        assert not in_reverse_scope(exempt)


def test_orphan_checker_flags_an_unlisted_feature_test() -> None:
    collected = frozenset({"tests/features/test_shapes.py::test_rect", "tests/features/test_shapes.py::test_circle[r=0]",
                           "tests/test_cli.py::test_exit_codes"})
    rows = (_row(tests=("tests/features/test_shapes.py::test_rect",), row_id="shapes.rect"),)
    assert orphan_tests(rows, collected, accounted=()) == ["tests/features/test_shapes.py::test_circle[r=0]"]
    assert orphan_tests(rows, collected, accounted=("tests/features/test_shapes.py::test_circle",)) == []


def test_every_feature_test_is_listed_in_a_cell(features: tuple[Feature, ...], collected: frozenset[str]) -> None:
    assert orphan_tests(features, collected, accounted=tuple(LEGACY_TOO_WEAK)) == []


def test_legacy_entries_are_consistent(features: tuple[Feature, ...], collected: frozenset[str]) -> None:
    """Each weak baseline test exists, is in scope, backs no cell and points at a pending row."""
    by_id = {row.id: row for row in features}
    named = {test for row in features for test in row.tests}
    for test, (row_id, missing) in LEGACY_TOO_WEAK.items():
        assert missing_tests((_row(tests=(test,)),), collected) == [], test
        assert in_reverse_scope(test) and test not in named, test
        assert row_id in by_id and by_id[row_id].status == "pending", f"{test}: row {row_id} is not pending any more"
        assert missing


# --- detectors of unsupported features -----------------------------------------------------------

def test_detector_checkers_flag_unknown_ids_and_undetected_rows(features: tuple[Feature, ...]) -> None:
    assert unknown_detector_ids(("no.such-row", "shapes.rect"), features) == ["no.such-row"]
    unsupported_row = _row("unsupported", row_id="filters.feTurbulence")
    assert undetected_unsupported_rows((unsupported_row,), ()) == ["filters.feTurbulence"]
    assert undetected_unsupported_rows((unsupported_row,), ("filters.feTurbulence",)) == []


def test_every_detector_id_is_a_feature_row(features: tuple[Feature, ...]) -> None:
    assert unknown_detector_ids(tuple(unsupported.DETECTORS), features) == []


def test_every_unsupported_row_has_a_detector(features: tuple[Feature, ...]) -> None:
    """An unsupported feature must be reported, never dropped silently."""
    assert undetected_unsupported_rows(features, tuple(unsupported.DETECTORS)) == []


def test_product_does_not_import_acceptance() -> None:
    offenders = []
    for source in sorted((ROOT / "src" / "svgpptx").glob("*.py")):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            offenders += [f"{source.name}: {name}" for name in names if name.split(".")[0] == "acceptance"]
    assert offenders == []


# --- vocabulary: W3C SVG 1.1 and the development corpus ----------------------------------------

def test_vocabulary_checkers_flag_unmapped_names(features: tuple[Feature, ...]) -> None:
    vocabulary = load_vocabulary()
    index = load_svg11_index()
    shrunk = vocabulary.without("element", "feTurbulence").without("property", "kerning")
    assert unmapped_w3c(index, shrunk) == ["element feTurbulence", "property kerning"]
    assert unknown_vocabulary_rows(vocabulary.with_entry("element", "blink", ("nonrendered.blink",)), features) == [
        "element blink -> nonrendered.blink"]
    fake = {"elements": {"rect": {"count": 1, "files": 1}, "blink": {"count": 2, "files": 1}}, "units": {"furlong": {"count": 1, "files": 1}}}
    assert unmapped_corpus(fake, vocabulary) == ["elements blink", "units furlong"]


def test_every_w3c_element_attribute_and_property_maps_to_a_row(features: tuple[Feature, ...]) -> None:
    vocabulary = load_vocabulary()
    assert unmapped_w3c(load_svg11_index(), vocabulary) == []
    assert unknown_vocabulary_rows(vocabulary, features) == []


@pytest.fixture(scope="module")
def corpus_inventory() -> dict:
    files = default_corpus(CORPUS_BASE)
    if not files:
        pytest.skip(f"development corpus not found under {CORPUS_BASE} (set SVGPPTX_CORPUS_BASE)")
    return inventory(files)


def test_every_corpus_construct_maps_to_a_row(corpus_inventory: dict) -> None:
    assert unmapped_corpus(corpus_inventory, load_vocabulary()) == []


def test_feature_inventory_doc_is_current(corpus_inventory: dict, features: tuple[Feature, ...]) -> None:
    expected = render(corpus_inventory, features, load_vocabulary(), load_svg11_index())
    assert DOC_PATH.read_text(encoding="utf-8") == expected, "regenerate: .venv/bin/python -m acceptance.inventory_doc"
