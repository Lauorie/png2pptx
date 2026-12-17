"""Every conversion runs in a worker process that is killed when it takes too long or too much memory (R6).

The misbehaving conversions come from ``isolation_faults`` (a worker with a patched engine, started through the
``IsolationConfig.python`` setting); everything else here is the real worker.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Dict, Iterator, List, Set

import pytest

from conftest import slide_root, svg_document, text_of, text_shapes
from isolation_helpers import GOOD, MIB, RECT, SOURCE, children_of, entries, fault
from svgpptx import ConversionResult, ConversionWarning, Converter, ConverterConfig, ErrorCode, IsolationConfig, IsolationUnavailableError

DEADLINE = 2.0
GUID = re.compile(rb"\{[0-9A-Fa-f-]{36}\}")
ROOT = Path(__file__).resolve().parents[1]


def _stats(result: ConversionResult) -> Dict[str, object]:
    """The statistics without the package size (the theme's random GUIDs compress differently)."""
    return {key: value for key, value in result.stats.items() if key != "pptx_bytes"}


@pytest.fixture()
def faulty(faulty_python: str, private_tmp: Path) -> Iterator[Converter]:
    """One worker with a 2 s deadline and a 300 MiB allowance, in a temporary directory of the test's own."""
    isolation = IsolationConfig(workers=1, deadline_seconds=DEADLINE, memory_bytes=300 * MIB, python=faulty_python)
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        yield converter


@pytest.mark.parametrize("name", ["sleep", "spin", "litter"])
def test_a_conversion_past_the_deadline_is_killed_and_the_next_one_works(faulty: Converter, tmp_path: Path, private_tmp: Path,
                                                                           name: str) -> None:
    (old,) = faulty.worker_pids()
    (folder,) = entries(private_tmp)
    started = time.monotonic()
    result = faulty.convert_text(fault(name), tmp_path / "out" / "a.pptx")
    elapsed = time.monotonic() - started
    assert (result.ok, result.error_code) == (False, ErrorCode.TIMEOUT), result.error_message
    assert DEADLINE <= elapsed < DEADLINE + 1.5
    assert not Path(f"/proc/{old}").exists(), "the stuck worker must be gone"
    assert [item.name for item in (tmp_path / "out").iterdir()] == [] if (tmp_path / "out").exists() else True
    after = faulty.convert_text(GOOD, tmp_path / "out" / "b.pptx")
    assert after.ok and (tmp_path / "out" / "b.pptx").is_file()
    assert [item.name for item in (tmp_path / "out").iterdir()] == ["b.pptx"]
    (new,) = faulty.worker_pids()
    assert new != old
    (replacement,) = entries(private_tmp)
    assert replacement.startswith("svgpptx_worker_") and replacement != folder, "the killed worker's folder is gone with all it held"
    assert entries(private_tmp / replacement) == [".owner"]


def test_a_conversion_that_keeps_allocating_is_killed_at_the_memory_limit(faulty: Converter, tmp_path: Path) -> None:
    (old,) = faulty.worker_pids()
    started = time.monotonic()
    result = faulty.convert_text(fault("grow"), tmp_path / "a.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.OUT_OF_MEMORY), result.error_message
    assert "was stopped" in (result.error_message or ""), "killed by the parent that watches its resident memory"
    assert time.monotonic() - started < DEADLINE, "stopped by the memory limit, not by the clock"
    assert not Path(f"/proc/{old}").exists() and list(tmp_path.iterdir()) == []
    assert faulty.convert_text(GOOD, tmp_path / "b.pptx").ok


def test_one_allocation_over_the_limit_fails_inside_the_worker_which_is_then_replaced(faulty: Converter, tmp_path: Path) -> None:
    (old,) = faulty.worker_pids()
    result = faulty.convert_text(fault("grab"), tmp_path / "a.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.OUT_OF_MEMORY), result.error_message
    assert "ran out of memory" in (result.error_message or ""), "refused by the kernel limit inside the worker"
    assert list(tmp_path.iterdir()) == []
    assert faulty.convert_text(GOOD, tmp_path / "b.pptx").ok
    assert faulty.worker_pids() != (old,)


def test_a_worker_that_dies_is_reported_and_replaced(faulty: Converter, tmp_path: Path) -> None:
    result = faulty.convert_text(fault("crash"), tmp_path / "a.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.CONVERSION_FAILED)
    assert "died" in (result.error_message or "") and list(tmp_path.iterdir()) == []
    assert faulty.convert_text(GOOD, tmp_path / "b.pptx").ok


def test_a_worker_killed_while_idle_costs_no_conversion(faulty: Converter, tmp_path: Path) -> None:
    (old,) = faulty.worker_pids()
    os.kill(old, 9)
    time.sleep(0.2)
    assert faulty.convert_text(GOOD, tmp_path / "a.pptx").ok
    assert faulty.worker_pids() != (old,)


def test_what_the_worker_logs_and_prints_reaches_the_loggers_of_the_parent(faulty: Converter, tmp_path: Path,
                                                                             caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        result = faulty.convert_text(fault("chatter"), tmp_path / "a.pptx")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not any("written to stderr" in record.getMessage() for record in caplog.records):
            time.sleep(0.05)  # stderr arrives through a reader thread
    assert result.ok, "a library that prints must not corrupt the protocol"
    messages = {(record.name, record.levelno, record.getMessage()) for record in caplog.records}
    assert ("svgpptx.fault", logging.WARNING, "a warning from the worker") in messages
    printed = [message for name, _, message in messages if name == "svgpptx.isolation"]
    assert any("written to stderr by a library" in message for message in printed)
    assert any("printed to stdout by a library" in message for message in printed)
    assert any("raw bytes on descriptor 1" in message for message in printed)


def test_close_leaves_no_process_and_no_directory(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    before_children = children_of(os.getpid())
    converter = Converter(ConverterConfig(isolation=IsolationConfig(workers=3, python=faulty_python)))
    pids = converter.worker_pids()
    assert len(pids) == 3 and set(pids) <= children_of(os.getpid())
    assert len(entries(private_tmp)) == 3
    assert converter.convert_text(GOOD, tmp_path / "a.pptx").ok
    converter.close()
    assert children_of(os.getpid()) == before_children
    assert entries(private_tmp) == []
    after = converter.convert_text(GOOD, tmp_path / "b.pptx")
    assert (after.ok, after.error_code) == (False, ErrorCode.CONVERSION_FAILED) and "closed" in (after.error_message or "")
    converter.close()  # a second close is harmless


def test_eight_threads_share_one_converter(faulty_python: str, tmp_path: Path) -> None:
    isolation = IsolationConfig(workers=2, python=faulty_python)
    failures: List[str] = []

    def work(thread: int, converter: Converter) -> None:
        for round_ in range(5):
            word = f"thread{thread}round{round_}"
            target = tmp_path / f"{word}.pptx"
            result = converter.convert_text(svg_document(f'<text x="10" y="40" font-size="20">{word}</text>'), target, name=word)
            texts = [text_of(shape) for shape in text_shapes(slide_root(target))] if result.ok else []
            if not result.ok or texts != [word] or result.name != word:
                failures.append(f"{word}: {result.error_code} {texts}")

    with Converter(ConverterConfig(isolation=isolation)) as converter:
        threads = [threading.Thread(target=work, args=(number, converter)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        assert not failures and not any(thread.is_alive() for thread in threads)
        assert sorted(item.name for item in tmp_path.iterdir()) == sorted(f"thread{t}round{r}.pptx" for t in range(8) for r in range(5))
        started = time.monotonic()
        naps = [threading.Thread(target=converter.convert_text, args=(fault("nap"), tmp_path / f"nap{n}.pptx")) for n in range(2)]
        for thread in naps:
            thread.start()
        for thread in naps:
            thread.join(timeout=30)
        assert time.monotonic() - started < 1.8, "two one-second conversions on two workers run side by side"


def test_a_stuck_conversion_does_not_hold_up_the_other_worker(faulty_python: str, tmp_path: Path) -> None:
    isolation = IsolationConfig(workers=2, deadline_seconds=3.0, python=faulty_python)
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        stuck = threading.Thread(target=converter.convert_text, args=(fault("spin"), tmp_path / "stuck.pptx"))
        stuck.start()
        time.sleep(0.3)
        started = time.monotonic()
        assert all(converter.convert_text(GOOD, tmp_path / f"{n}.pptx").ok for n in range(5))
        assert time.monotonic() - started < 2.0
        stuck.join(timeout=10)


def test_limits_that_cannot_be_applied_fail_loudly_at_construction(faulty_python: str, private_tmp: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    children = children_of(os.getpid())
    monkeypatch.setenv("SVGPPTX_TEST_NO_RLIMIT", "1")
    with pytest.raises(IsolationUnavailableError, match="limit"):
        Converter(ConverterConfig(isolation=IsolationConfig(workers=2, python=faulty_python)))
    assert entries(private_tmp) == [] and children_of(os.getpid()) == children  # nothing half-started is left
    with pytest.raises(IsolationUnavailableError):
        Converter(ConverterConfig(isolation=IsolationConfig(python="/nonexistent/python")))
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(IsolationUnavailableError, match="Linux"):
        Converter()


def test_the_workers_end_when_their_parent_is_killed(tmp_path: Path) -> None:
    script = ("import os, sys\nfrom svgpptx import Converter\nconverter = Converter()\n"
              "print(*converter.worker_pids(), flush=True)\nos.kill(os.getpid(), 9)\n")
    done = subprocess.run([sys.executable, "-c", script], check=False, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": str(SOURCE), "TMPDIR": str(tmp_path)})
    pids = [int(word) for word in done.stdout.split()]
    assert len(pids) == 2 and done.returncode == -9
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and any(Path(f"/proc/{pid}").exists() for pid in pids):
        time.sleep(0.05)
    assert not any(Path(f"/proc/{pid}").exists() for pid in pids)
    assert list(tmp_path.glob("svgpptx_*")) == [], "a worker whose parent is gone removes its own folder: nobody else will"


def test_results_cross_the_process_boundary_intact(converter: Converter, inprocess_converter: Converter, tmp_path: Path) -> None:
    documents = {
        "plain": GOOD,
        "recovered": svg_document('<text x="10" y="20" font-size="12">K &times; N</text>' + RECT),
        "invalid_geometry": svg_document('<path d="M0 0 L10 10 X" stroke="red"/><rect width="-1" height="5"/>' + RECT),
        "unsupported": svg_document('<text x="10" y="40" font-size="20" word-spacing="9">a b</text>' + RECT),
        "not_svg": "<html><body/></html>",
        "empty": "",
        "only_defs": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"></svg>',
    }
    seen_warnings: Set[ConversionWarning] = set()
    for name, document in documents.items():
        isolated = converter.convert_text(document, tmp_path / f"{name}-a.pptx", name=name)
        direct = inprocess_converter.convert_text(document, tmp_path / f"{name}-b.pptx", name=name)
        assert (isolated.ok, isolated.error_code, isolated.error_message, isolated.warnings) == \
               (direct.ok, direct.error_code, direct.error_message, direct.warnings), name
        assert _stats(isolated) == _stats(direct), name
        assert all(isinstance(warning, ConversionWarning) for warning in isolated.warnings)
        seen_warnings.update(isolated.warnings)
    assert {ConversionWarning.XML_RECOVERED, ConversionWarning.INVALID_GEOMETRY, ConversionWarning.UNSUPPORTED_FEATURE} <= seen_warnings


def _members(package: Path) -> Dict[str, bytes]:
    """Every part of a package; svg2ooxml gives the theme two random GUIDs per conversion, which are blanked."""
    with zipfile.ZipFile(package) as archive:
        return {name: GUID.sub(b"{}", archive.read(name)) if name == "ppt/theme/theme1.xml" else archive.read(name)
                for name in archive.namelist()}


def test_the_package_is_the_same_bytes_as_without_isolation(converter: Converter, inprocess_converter: Converter, tmp_path: Path) -> None:
    corpus = sorted((ROOT / "corpora" / "dev" / "svg").glob("*.svg"), key=lambda path: path.stat().st_size)[:10]
    assert len(corpus) == 10
    for svg in corpus:
        first = converter.convert_file(svg, tmp_path / "a" / f"{svg.stem}.pptx")
        again = converter.convert_file(svg, tmp_path / "a2" / f"{svg.stem}.pptx")
        direct = inprocess_converter.convert_file(svg, tmp_path / "b" / f"{svg.stem}.pptx")
        assert first.ok and again.ok and direct.ok
        assert _members(Path(first.target)) == _members(Path(direct.target)) == _members(Path(again.target)), svg.name
        assert _stats(first) == _stats(direct)


def test_a_relative_path_means_the_callers_directory(converter: Converter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "in.svg").write_text(GOOD, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = converter.convert_file(Path("in.svg"), Path("out") / "a.pptx")
    assert result.ok and (result.source, result.target) == ("in.svg", "out/a.pptx") and (tmp_path / "out" / "a.pptx").is_file()


def test_text_that_is_not_encodable_is_a_result_not_an_exception(converter: Converter, tmp_path: Path) -> None:
    result = converter.convert_text(svg_document('<text x="1" y="9">\ud800</text>'), tmp_path / "a.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.NOT_UTF8) and list(tmp_path.iterdir()) == []


def test_isolation_is_the_default_and_the_defaults_leave_real_documents_five_times_their_need() -> None:
    defaults = ConverterConfig().isolation
    assert defaults.enabled and defaults.workers >= 1
    assert defaults.deadline_seconds >= 5 * 2.6 and defaults.memory_bytes >= 5 * 310 * MIB  # slowest / largest corpus file, measured
