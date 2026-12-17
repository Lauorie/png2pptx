"""What crosses between the caller's process and a worker is bounded and exact (N7, N8, N9)."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import slide_root, svg_document, text_of, text_shapes
from isolation_helpers import GOOD, RECT, SOURCE, alive, entries, fault
from svgpptx import Converter, ConverterConfig, ErrorCode, IsolationConfig, Limits
from svgpptx.engine import Engine

MEASURE = """
import logging, sys
from pathlib import Path
from svgpptx import Converter, ConverterConfig, IsolationConfig
logging.basicConfig(level=logging.CRITICAL)


def peak():   # of this process since it was started: ru_maxrss would carry over what the test process had when it forked
    return next(int(line.split()[1]) for line in Path("/proc/self/status").read_text().splitlines() if line.startswith("VmHWM"))


with Converter(ConverterConfig(isolation=IsolationConfig(workers=1, deadline_seconds=20.0, python=sys.argv[1]))) as converter:
    before = peak()
    result = converter.convert_text(sys.argv[2], Path(sys.argv[3]))
    after = converter.convert_text(sys.argv[4], Path(sys.argv[3]))
print(result.error_code.value if result.error_code else "ok", after.ok, before, peak())
"""


@pytest.mark.parametrize("name", ["flood", "flood_protocol"])
def test_whatever_a_worker_emits_the_callers_process_stays_small(faulty_python: str, tmp_path: Path, private_tmp: Path, name: str) -> None:
    done = subprocess.run([sys.executable, "-c", MEASURE, faulty_python, fault(name), str(tmp_path / "a.pptx"), GOOD],
                          check=True, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": str(SOURCE), "TMPDIR": str(private_tmp)})
    code, after_ok, before_kb, peak_kb = done.stdout.split()
    assert int(peak_kb) < 100 * 1024, f"the parent's peak memory was {int(peak_kb) // 1024} MB (it was {int(before_kb) // 1024} MB before)"
    assert code == ("ok" if name == "flood" else "conversion_failed") and after_ok == "True"
    assert entries(private_tmp) == []


def test_a_process_that_escaped_and_holds_the_pipes_does_not_block_the_caller(faulty_python: str, tmp_path: Path, private_tmp: Path,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    pidfile = tmp_path / "grandchild.pid"
    monkeypatch.setenv("SVGPPTX_TEST_PIDFILE", str(pidfile))
    isolation = IsolationConfig(workers=1, deadline_seconds=2.0, python=faulty_python)
    converter = Converter(ConverterConfig(isolation=isolation))
    try:
        started = time.monotonic()
        result = converter.convert_text(fault("grandchild"), tmp_path / "a.pptx")
        assert result.error_code is ErrorCode.TIMEOUT and time.monotonic() - started < 2.0 + 5.0
        assert alive(int(pidfile.read_text(encoding="ascii"))), "the test needs the escaped process to be still there"
        assert converter.convert_text(GOOD, tmp_path / "b.pptx").ok
        started = time.monotonic()
        converter.close()
        assert time.monotonic() - started < 5.0
        assert entries(private_tmp) == []
    finally:
        converter.close()
        if pidfile.is_file():
            os.kill(int(pidfile.read_text(encoding="ascii")), 9)


def test_starting_and_using_the_workers_logs_nothing(tmp_path: Path, private_tmp: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        with Converter(ConverterConfig(isolation=IsolationConfig(workers=1))) as converter:
            assert converter.convert_text(GOOD, tmp_path / "a.pptx").ok
            time.sleep(0.3)  # what a worker prints arrives through a thread
    noise = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert noise == [], "no RuntimeWarning of runpy, nor anything else, when all is well"


def test_the_message_of_a_dead_worker_holds_no_interpreter_output(faulty_python: str, tmp_path: Path, private_tmp: Path,
                                                                   caplog: pytest.LogCaptureFixture) -> None:
    isolation = IsolationConfig(workers=1, python=faulty_python)
    with caplog.at_level(logging.WARNING), Converter(ConverterConfig(isolation=isolation)) as converter:
        result = converter.convert_text(fault("crash_loudly"), tmp_path / "a.pptx")
    assert result.error_code is ErrorCode.CONVERSION_FAILED
    assert result.error_message == "the conversion process died (exit status -11)"
    assert any("Traceback" in record.getMessage() for record in caplog.records), "what it printed is in the log, for the operator"


@pytest.mark.parametrize("kind", ["fifo", "directory", "device"])
def test_an_input_that_is_not_a_regular_file_is_refused_at_once(converter: Converter, tmp_path: Path, kind: str) -> None:
    path = tmp_path / "in.svg"
    if kind == "fifo":
        os.mkfifo(path)
    elif kind == "directory":
        path.mkdir()
    else:
        path = Path("/dev/zero")
    started = time.monotonic()
    result = converter.convert_file(path, tmp_path / "out" / "a.pptx")
    assert time.monotonic() - started < 1.0, "nobody will ever write to that FIFO"
    assert result.error_code is ErrorCode.INPUT_NOT_FOUND and "not a regular file" in (result.error_message or "")
    assert not (tmp_path / "out").exists()


def _swap_after_check(converter: Converter, path: Path, replacement: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the file at ``path`` replaced the moment the converter has finished checking it."""
    check = converter._check_markup

    def check_then_swap(*arguments: object) -> None:
        check(*arguments)  # type: ignore[arg-type]
        other = path.with_name("other.svg")
        other.write_text(replacement, encoding="utf-8")
        os.replace(other, path)
    monkeypatch.setattr(converter, "_check_markup", check_then_swap)


def test_the_worker_converts_the_bytes_that_were_checked_not_what_the_path_names_later(tmp_path: Path, private_tmp: Path,
                                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    limits = Limits(max_markup_bytes=20_000)
    path = tmp_path / "in.svg"
    path.write_text(svg_document('<text x="10" y="40" font-size="20">checked</text>'), encoding="utf-8")
    heavy = svg_document('<text x="10" y="40" font-size="20">swapped</text>' + RECT * 1000)
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1), limits=limits)) as converter:
        assert converter.convert_text(heavy, tmp_path / "heavy.pptx").error_code is ErrorCode.INPUT_TOO_LARGE
        _swap_after_check(converter, path, heavy, monkeypatch)
        result = converter.convert_file(path, tmp_path / "a.pptx")
    assert "swapped" in path.read_text(encoding="utf-8"), "the swap happened"
    assert result.ok and [text_of(shape) for shape in text_shapes(slide_root(tmp_path / "a.pptx"))] == ["checked"]


def test_a_file_rewritten_in_place_after_the_check_is_checked_again_where_it_is_converted(tmp_path: Path, private_tmp: Path,
                                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    limits = Limits(max_markup_bytes=20_000)
    path = tmp_path / "in.svg"
    path.write_text(GOOD, encoding="utf-8")
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1), limits=limits)) as converter:
        check = converter._check_markup

        def check_then_rewrite(*arguments: object) -> None:
            check(*arguments)  # type: ignore[arg-type]
            path.write_text(svg_document(RECT * 1000), encoding="utf-8")  # the same file, new content
        monkeypatch.setattr(converter, "_check_markup", check_then_rewrite)
        result = converter.convert_file(path, tmp_path / "a.pptx")
    assert result.error_code is ErrorCode.INPUT_TOO_LARGE and "max_markup_bytes" in (result.error_message or "")


def test_the_engine_checks_the_markup_of_what_it_is_given(tmp_path: Path) -> None:
    engine = Engine(ConverterConfig(isolation=IsolationConfig(enabled=False), limits=Limits(max_markup_bytes=20_000)))
    outcome = engine.convert(svg_document(RECT * 1000).encode("utf-8"), tmp_path / "a.pptx", "a")
    assert (outcome["ok"], outcome["code"]) == (False, "input_too_large") and entries(tmp_path) == []


def test_a_conversion_does_not_hold_the_callers_file_open_afterwards(converter: Converter, tmp_path: Path) -> None:
    path = tmp_path / "in.svg"
    path.write_text(GOOD, encoding="utf-8")
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(5):
        assert converter.convert_file(path, tmp_path / "a.pptx").ok
    assert converter.convert_file(tmp_path / "missing.svg", tmp_path / "b.pptx").error_code is ErrorCode.INPUT_NOT_FOUND
    assert len(os.listdir("/proc/self/fd")) == before


def test_many_threads_and_a_closing_converter_leave_no_thread_behind(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    before = threading.active_count()
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=2, deadline_seconds=1.0, python=faulty_python))) as converter:
        assert converter.convert_text(fault("spin"), tmp_path / "a.pptx").error_code is ErrorCode.TIMEOUT
        assert converter.convert_text(GOOD, tmp_path / "b.pptx").ok
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and threading.active_count() > before:
        time.sleep(0.05)
    assert threading.active_count() == before
