"""The verdict and the report must keep the three kinds of evidence apart."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import List

import pytest

from acceptance import gates
from acceptance.checks import Check, verdict
from acceptance.findings import Finding
from acceptance.report import write_report
from acceptance.runner import ImageRow, percentile
from acceptance.thresholds import Thresholds, load_thresholds

THRESHOLDS = load_thresholds(Path(__file__).resolve().parents[2] / "acceptance" / "thresholds.toml")


def check(evidence: str, passed: object, gate: object = "≥ 1") -> Check:
    return Check(f"{evidence}-{passed}", f"title {evidence} {passed}", gate, "value", passed, evidence)  # type: ignore[arg-type]


def clean_row(name: str = "a") -> ImageRow:
    return ImageRow(name=name, converted=True, sdk=[], text_recall=1.0, native_shapes=3, pictures=1, svg_images=1,
                    lo_ssim=0.95, lo_tile_min=0.8, lo_edge_recall=0.99, lo_edge_precision=0.99, frame_ious=[0.6, 0.7])


def test_all_gates_passed_on_external_evidence_is_a_pass() -> None:
    assert verdict([check("external", True), check("external", True)], THRESHOLDS) == "PASS"


def test_a_gate_seen_only_in_libreoffice_can_never_make_a_pass() -> None:
    assert verdict([check("external", True), check("libreoffice", True)], THRESHOLDS) == "PROVISIONAL"


def test_an_unverified_gate_keeps_the_verdict_provisional() -> None:
    assert verdict([check("external", True), check("unverified", None)], THRESHOLDS) == "PROVISIONAL"


def test_an_external_failure_is_a_fail_even_with_unverified_gates() -> None:
    assert verdict([check("external", False), check("unverified", None)], THRESHOLDS) == "FAIL"


def test_report_only_figures_do_not_decide_the_verdict() -> None:
    assert verdict([check("external", True), check("libreoffice", None, gate=None)], THRESHOLDS) == "PASS"


def test_no_gate_at_all_is_not_a_pass() -> None:
    assert verdict([], THRESHOLDS) == "PROVISIONAL"


def test_unfrozen_thresholds_cap_the_verdict() -> None:
    unfrozen = dataclasses.replace(THRESHOLDS, status=dataclasses.replace(THRESHOLDS.status, frozen=False))
    assert verdict([check("external", True)], unfrozen) == "PROVISIONAL"


def sections(document: str) -> List[str]:
    """The report split at its three evidence headings and the per-image heading."""
    marks = ['<h2 class="external">', '<h2 class="libreoffice">', '<h2 class="unverified">', "<h2>逐图结果"]
    positions = [document.index(mark) for mark in marks]
    assert positions == sorted(positions)
    return [document[positions[index]:positions[index + 1]] for index in range(3)]


def test_report_lists_each_check_only_under_its_own_evidence(tmp_path: Path) -> None:
    checks = [check("external", True), check("libreoffice", True), check("unverified", None)]
    document = write_report(tmp_path, [clean_row()], checks, "PROVISIONAL", {"语料": "t"}).read_text(encoding="utf-8")
    external, office, unverified = sections(document)
    assert "title external True" in external and "title libreoffice True" not in external and "title unverified" not in external
    assert "title libreoffice True" in office and "title external True" not in office
    assert "title unverified None" in unverified and "title libreoffice" not in unverified
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["verdict"] == "PROVISIONAL" and [item["evidence"] for item in summary["checks"]] == ["external", "libreoffice", "unverified"]
    assert json.loads((tmp_path / "per_image.jsonl").read_text(encoding="utf-8").splitlines()[0])["name"] == "a"


def by_id(checks: List[Check]) -> dict:
    return {item.id: item for item in checks}


def test_external_gates_pass_on_clean_rows() -> None:
    found = by_id(gates.external_checks([clean_row("a"), clean_row("b")], THRESHOLDS))
    assert all(found[key].passed is True and found[key].evidence == "external"
               for key in ("convert", "xsd", "opc", "sdk", "text_recall", "raster"))


@pytest.mark.parametrize("change, failing", [
    ({"converted": False, "error": "x"}, "convert"),
    ({"xsd": [Finding("xsd", "p", "", "m")]}, "xsd"),
    ({"opc": [Finding("opc", "p", "", "m")]}, "opc"),
    ({"sdk": [Finding("sdk", "p", "", "m")]}, "sdk"),
    ({"text_recall": 0.99}, "text_recall"),
    ({"pictures": 2}, "raster"),
])
def test_each_external_gate_fails_on_its_own_defect(change: dict, failing: str) -> None:
    rows = [clean_row("a"), dataclasses.replace(clean_row("b"), **change)]
    found = by_id(gates.external_checks(rows, THRESHOLDS))
    assert found[failing].passed is False
    assert verdict(list(found.values()), THRESHOLDS) == "FAIL"


def test_sdk_that_could_not_run_is_unverified_not_passed() -> None:
    found = by_id(gates.external_checks([dataclasses.replace(clean_row(), sdk=None)], THRESHOLDS))
    assert found["sdk"].evidence == "unverified" and found["sdk"].passed is None


def test_a_row_that_was_not_measured_fails_the_text_gate() -> None:
    rows = [clean_row("a"), dataclasses.replace(clean_row("b"), text_recall=None)]
    assert by_id(gates.external_checks(rows, THRESHOLDS))["text_recall"].passed is False


def test_lost_pictures_are_reported() -> None:
    found = by_id(gates.external_checks([dataclasses.replace(clean_row(), pictures=0)], THRESHOLDS))
    assert "1 张少了图片" in (found["pictures_lost"].value or "")


def test_libreoffice_figures_are_never_marked_passed() -> None:
    assert all(item.passed is None and item.gate is None and item.evidence == "libreoffice"
               for item in gates.libreoffice_checks([clean_row()], THRESHOLDS))


def test_everything_not_yet_measured_is_listed_as_unverified() -> None:
    found = gates.unverified_checks(THRESHOLDS, None)
    assert all(item.evidence == "unverified" and item.passed is None for item in found)
    assert {"pp_repair", "wps_repair", "ssim", "text_box_iou", "holdout", "mutation", "fuzz", "performance"} <= set(by_id(found))


def test_percentile_interpolates() -> None:
    assert percentile([0.0, 1.0], 50) == pytest.approx(0.5)
    assert percentile([3.0], 5) == 3.0
    assert percentile(list(range(101)), 5) == pytest.approx(5.0)


def test_thresholds_type_is_what_gates_take() -> None:
    assert isinstance(THRESHOLDS, Thresholds)


def test_original_png_figures_are_reported_without_a_gate_and_in_the_right_column() -> None:
    row = dataclasses.replace(clean_row(), upstream_edge_recall=0.4, e2e_lo_edge_recall=0.3)
    upstream = by_id(gates.external_checks([row], THRESHOLDS))["upstream"]
    whole = by_id(gates.libreoffice_checks([row], THRESHOLDS))["lo_end_to_end"]
    assert (upstream.gate, upstream.passed, upstream.evidence) == (None, None, "external") and "0.40" in upstream.value
    assert (whole.gate, whole.passed, whole.evidence) == (None, None, "libreoffice") and "0.30" in whole.value
    assert verdict(gates.external_checks([row], THRESHOLDS), THRESHOLDS) == "PASS"   # a poor upstream SVG is not this tool's failure
    assert "upstream" not in by_id(gates.external_checks([clean_row()], THRESHOLDS))
