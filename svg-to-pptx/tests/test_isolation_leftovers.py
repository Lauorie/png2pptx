"""Nothing is left behind, however a conversion, its worker or the process that asked for it ends (N2).

Every test has a temporary directory of its own (``private_tmp``) and looks at that and at the target's directory.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List

import pytest

from isolation_helpers import GOOD, alive, entries, fault, run_parent_and_kill_it, wait_until_gone
from svgpptx import Converter, ConverterConfig, ErrorCode, IsolationConfig, placing, worker_folders
from svgpptx.results import Failure

PREFIX = "svgpptx_worker_"


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM])
@pytest.mark.parametrize("name", ["litter", "sleep", "linger"])
def test_a_parent_killed_in_the_middle_of_a_job_leaves_nothing(faulty_python: str, tmp_path: Path, private_tmp: Path,
                                                                 sig: int, name: str) -> None:
    out = tmp_path / "out"
    out.mkdir()
    pids, status = run_parent_and_kill_it(fault(name), out / "a.pptx", faulty_python, private_tmp, sig)
    assert len(pids) == 1 and status == -sig
    assert wait_until_gone(pids, 3.0), "the worker ends with its parent, not at the end of the job or at the deadline"
    assert entries(private_tmp) == [], "no worker folder, and nothing the conversion wrote into it"
    assert entries(out) == [], "nothing beside the target"


def test_a_parent_killed_while_its_worker_is_idle_leaves_nothing(tmp_path: Path, private_tmp: Path) -> None:
    pids, status = run_parent_and_kill_it(GOOD, tmp_path / "a.pptx", "", private_tmp, signal.SIGKILL, busy=False)
    assert len(pids) == 1 and status == -signal.SIGKILL
    assert wait_until_gone(pids, 3.0) and entries(private_tmp) == []


def test_a_worker_stuck_in_native_code_dies_at_its_alarm_and_the_next_pool_sweeps_its_folder(
        faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    pids, _ = run_parent_and_kill_it(fault("cspin"), tmp_path / "a.pptx", faulty_python, private_tmp, signal.SIGKILL,
                                     deadline=1.0, grace=1.0)
    assert wait_until_gone(pids, 4.0), "the alarm ends it a second after the deadline although no Python code can run"
    left = entries(private_tmp)
    assert len(left) == 1 and left[0].startswith(PREFIX), "it could not clean up: the interpreter never got control"
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1))) as converter:
        assert [name for name in entries(private_tmp) if name == left[0]] == [], "swept when the next pool starts"
        assert converter.convert_text(GOOD, tmp_path / "b.pptx").ok
    assert entries(private_tmp) == [] and entries(tmp_path) == ["b.pptx"]


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM, signal.SIGHUP])
def test_a_worker_killed_in_the_middle_of_a_job_leaves_nothing(faulty_python: str, tmp_path: Path, private_tmp: Path, sig: int) -> None:
    isolation = IsolationConfig(workers=1, deadline_seconds=10.0, python=faulty_python)
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        (old,) = converter.worker_pids()
        (folder,) = entries(private_tmp)
        results = []
        thread = threading.Thread(target=lambda: results.append(converter.convert_text(fault("litter"), tmp_path / "a.pptx")))
        thread.start()
        time.sleep(0.5)
        assert len(entries(private_tmp / folder)) > 1, "the conversion's files are in the worker's folder"
        os.kill(old, sig)
        thread.join(timeout=5)
        assert results and results[0].error_code is ErrorCode.CONVERSION_FAILED and not alive(old)
        assert entries(tmp_path) == []
        assert folder not in entries(private_tmp) and len(entries(private_tmp)) == 1, "only the replacement's folder"
        assert converter.convert_text(GOOD, tmp_path / "b.pptx").ok
    assert entries(private_tmp) == [] and entries(tmp_path) == ["b.pptx"]


def test_the_worker_writes_only_into_its_own_folder_and_the_parent_moves_the_package(faulty_python: str, tmp_path: Path,
                                                                                         private_tmp: Path) -> None:
    out = tmp_path / "out"
    seen: List[List[str]] = []
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1, python=faulty_python))) as converter:
        thread = threading.Thread(target=converter.convert_text, args=(fault("linger"), out / "a.pptx"))
        thread.start()
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:  # the package is finished after a few milliseconds, the answer comes 1.5 s later
            seen.append(entries(out) if out.exists() else [])
            time.sleep(0.05)
        (folder,) = entries(private_tmp)
        assert "result.pptx" in entries(private_tmp / folder)
        thread.join(timeout=10)
        assert entries(private_tmp / folder) == [".owner"], "emptied after the job"
    assert all(names == [] for names in seen), "nothing beside the target while the worker is at it"
    assert entries(out) == ["a.pptx"] and (out / "a.pptx").stat().st_mode & 0o777 == 0o666 & ~_umask()


def _umask() -> int:
    current = os.umask(0)
    os.umask(current)
    return current


def _stale_folder(base: Path, owner: object) -> Path:
    folder = base / f"{PREFIX}{len(entries(base))}stale"
    folder.mkdir()
    (folder / "input.svg").write_text("x", encoding="ascii")
    if owner is not None:
        (folder / ".owner").write_text(json.dumps(owner), encoding="ascii")
    return folder


def test_starting_a_pool_sweeps_the_folders_of_dead_owners_and_no_others(tmp_path: Path, private_tmp: Path) -> None:
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    dead = _stale_folder(private_tmp, {"pid": gone.pid, "start": 1})
    reused = _stale_folder(private_tmp, {"pid": os.getpid(), "start": 1})  # the pid lives, but it is another process now
    unmarked = _stale_folder(private_tmp, None)
    garbled = _stale_folder(private_tmp, "not a record")
    link = private_tmp / f"{PREFIX}link"
    link.symlink_to(tmp_path)
    (tmp_path / "keep.txt").write_text("x", encoding="ascii")
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1))) as first:
        (own,) = [name for name in entries(private_tmp) if (private_tmp / name / ".owner").is_file() and name not in (dead.name, reused.name)
                  and name != garbled.name]
        with Converter(ConverterConfig(isolation=IsolationConfig(workers=1))) as second:
            assert (private_tmp / own).is_dir(), "the folder of a pool that runs is never touched"
            assert first.convert_text(GOOD, tmp_path / "a.pptx").ok and second.convert_text(GOOD, tmp_path / "b.pptx").ok
        assert not dead.exists() and not reused.exists()
        assert unmarked.is_dir() and garbled.is_dir() and link.is_symlink() and (tmp_path / "keep.txt").is_file()
    assert sorted(entries(private_tmp)) == sorted([unmarked.name, garbled.name, link.name])


def test_a_folder_of_another_user_is_not_swept(private_tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    foreign = _stale_folder(private_tmp, {"pid": 2 ** 22 + 1, "start": 1})
    monkeypatch.setattr(os, "getuid", lambda: os.stat(foreign).st_uid + 1)
    assert worker_folders.sweep(private_tmp) == 0 and foreign.is_dir()
    monkeypatch.undo()
    assert worker_folders.sweep(private_tmp) == 1 and not foreign.exists()


@pytest.mark.parametrize("unnamed", [True, False])
def test_the_package_is_moved_into_place_in_one_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unnamed: bool) -> None:
    if not unnamed:
        monkeypatch.delattr(os, "O_TMPFILE")  # a file system without unnamed files: the copy gets its hidden name first
    result = tmp_path / "work" / "result.pptx"
    result.parent.mkdir()
    result.write_bytes(b"new" * 100_000)
    target = tmp_path / "deep" / "er" / "a.pptx"
    placing.place(result, target, 0o640)
    assert target.read_bytes() == b"new" * 100_000 and target.stat().st_mode & 0o777 == 0o640
    target.write_bytes(b"old")
    placing.place(result, target, 0o600)
    assert target.read_bytes() == b"new" * 100_000 and entries(target.parent) == ["a.pptx"]


def test_a_target_that_cannot_be_written_keeps_its_old_content_and_gets_no_partial_file(tmp_path: Path, converter: Converter) -> None:
    result = tmp_path / "result.pptx"
    result.write_bytes(b"new")
    blocked = tmp_path / "file"
    blocked.write_text("a file where a directory is needed", encoding="ascii")
    with pytest.raises(Failure) as raised:
        placing.place(result, blocked / "a.pptx", 0o600)
    assert raised.value.code is ErrorCode.OUTPUT_NOT_WRITABLE
    folder = tmp_path / "is_a_directory.pptx"
    folder.mkdir()
    (folder / "inside").write_text("x", encoding="ascii")
    with pytest.raises(Failure):
        placing.place(result, folder, 0o600)  # the rename onto a directory fails: the hidden copy must go
    assert entries(tmp_path) == ["file", "is_a_directory.pptx", "result.pptx"] and entries(folder) == ["inside"]
    refused = converter.convert_text(GOOD, blocked / "a.pptx")
    assert refused.error_code is ErrorCode.OUTPUT_NOT_WRITABLE and blocked.read_text(encoding="ascii").startswith("a file")


def test_the_package_reaches_a_target_on_another_file_system(converter: Converter, tmp_path: Path) -> None:
    other = Path("/dev/shm")
    if not other.is_dir() or not os.access(other, os.W_OK) or other.stat().st_dev == tmp_path.stat().st_dev:
        pytest.skip("no second writable file system")
    folder = other / f"svgpptx_test_{os.getpid()}"
    try:
        result = converter.convert_text(GOOD, folder / "a.pptx")
        assert result.ok and entries(folder) == ["a.pptx"]
    finally:
        for item in folder.glob("*"):
            item.unlink()
        if folder.is_dir():
            folder.rmdir()
