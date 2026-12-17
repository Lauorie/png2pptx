"""The fuzzer must be deterministic, and its runner must notice crashes, hangs and broken invariants."""
from __future__ import annotations

import json
from pathlib import Path
from random import Random
from types import SimpleNamespace

import pytest

from acceptance import fuzz
from acceptance.fuzz_mutators import BYTE_MUTATORS, TREE_MUTATORS, mutate_bytes

SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><g id="a"><rect x="1" y="2" width="30" height="20" fill="red"/>'
       b'<text x="5" y="50">hello</text></g></svg>')


def test_mutation_is_a_pure_function_of_the_seed() -> None:
    assert [mutate_bytes(SVG, Random(n)) for n in range(40)] == [mutate_bytes(SVG, Random(n)) for n in range(40)]
    assert len({mutate_bytes(SVG, Random(n)) for n in range(40)}) > 30


@pytest.mark.parametrize("mutator", [*BYTE_MUTATORS, *TREE_MUTATORS])
def test_every_mutator_returns_bytes_and_usually_changes_the_document(mutator) -> None:
    results = [mutator(SVG, Random(n)) for n in range(30)]
    assert all(isinstance(item, bytes) for item in results)
    assert sum(item != SVG for item in results) >= 15


def test_tree_mutators_survive_input_that_is_not_xml() -> None:
    assert all(isinstance(mutator(b"\x00\xff not xml <<<", Random(1)), bytes) for mutator in TREE_MUTATORS)


def test_case_bytes_depend_only_on_corpus_seed_and_index(tmp_path: Path) -> None:
    (tmp_path / "svg").mkdir()
    for name in ("a", "b"):
        (tmp_path / "svg" / f"{name}.svg").write_bytes(SVG.replace(b"hello", name.encode()))
    files = fuzz.seeds([tmp_path])
    assert [path.name for path in files] == ["a.svg", "b.svg"]
    assert fuzz.case_bytes(files, 7, 3) == fuzz.case_bytes(files, 7, 3)
    assert fuzz.case_bytes(files, 7, 3) != fuzz.case_bytes(files, 8, 3)


def result(ok: bool) -> SimpleNamespace:
    return SimpleNamespace(ok=ok, error_code="invalid_svg")


def test_invariants(tmp_path: Path) -> None:
    target = tmp_path / "out.pptx"
    (tmp_path / "in.svg").write_bytes(SVG)
    assert fuzz._check(result(False), target, tmp_path) is None
    assert "no target" in fuzz._check(result(True), target, tmp_path)
    target.write_bytes(b"not a zip")
    assert "target exists" in fuzz._check(result(False), target, tmp_path)
    (tmp_path / "stray.tmp").write_bytes(b"x")
    assert "extra files" in fuzz._check(result(False), target, tmp_path)


def slot(tmp_path: Path, lines: list, extra: list) -> dict:
    log = tmp_path / "w.jsonl"
    log.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    (tmp_path / "tmp").mkdir(exist_ok=True)
    return {"log": log, "tmp": tmp_path / "tmp", "extra": extra}


def test_summary_counts_each_kind_of_failure_separately(tmp_path: Path) -> None:
    lines = [{"start": 0}, {"done": 0, "ok": True, "code": None, "seconds": 0.2},
             {"done": 1, "ok": False, "code": "conversion_failed", "message": "ZeroDivisionError", "seconds": 0.1},
             {"done": 2, "problem": "exception escaped: KeyError: 'x'", "seconds": 0.1},
             {"done": 3, "ok": True, "code": None, "problem": "ok result but invalid package: xsd …", "seconds": 0.3}]
    extra = [{"done": 4, "problem": "hang: worker exit -9", "kind": "hang"}, {"done": 5, "problem": "crash: worker exit -11", "kind": "crash"}]
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "left.tmp").write_bytes(b"")
    (tmp_path / "tmp" / "fuzz-abc").mkdir()
    summary = fuzz.summarise([slot(tmp_path, lines, extra)], 6, 1, tmp_path)
    assert (summary["cases_finished"], summary["crashes"], summary["hangs"], summary["invariant_failures"]) == (6, 2, 1, 1)
    assert summary["internal_errors"] == {"ZeroDivisionError": {"count": 1, "examples": [1]}}
    assert summary["leftover_tmp"] == ["left.tmp"]
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["hangs"] == 1
