"""Helpers of the isolation tests: fault documents, process and folder inspection, a parent process to kill."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Set, Tuple

import svgpptx
from conftest import svg_document

RECT = '<rect x="10" y="10" width="50" height="30" fill="#336699"/>'
GOOD = svg_document(RECT)
MIB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(svgpptx.__file__).resolve().parents[1]  # the tree under test (a guard run points this elsewhere)


def fault(name: str) -> str:
    """A document that makes the fault-injecting worker misbehave in the way ``name`` says."""
    return f"<!--FAULT:{name}-->" + GOOD


def children_of(pid: int) -> Set[int]:
    """Every live process whose parent is ``pid`` (from /proc)."""
    found: Set[int] = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text(encoding="ascii", errors="replace").rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[1]) == pid and fields[0] != "Z":
            found.add(int(entry.name))
    return found


def alive(pid: int) -> bool:
    """Whether a process runs (a zombie does not)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace").rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError:
        return False


def entries(folder: Path) -> List[str]:
    """The names in a folder, sorted."""
    return sorted(item.name for item in folder.iterdir())


def write_wrapper(path: Path, before: str = "") -> str:
    """An 'interpreter' that starts the fault-injecting worker whatever it is asked to run; ``before`` is shell run first."""
    path.write_text(f'#!/bin/sh\n{before}\nexec "{sys.executable}" "{ROOT / "tests" / "isolation_faults.py"}"\n', encoding="ascii")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def wait_until_gone(pids: List[int], seconds: float) -> bool:
    """Wait for processes to end; True when all are gone within ``seconds``."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and any(alive(pid) for pid in pids):
        time.sleep(0.05)
    return not any(alive(pid) for pid in pids)


PARENT = """
import os, signal, sys, threading, time
from pathlib import Path
from svgpptx import Converter, ConverterConfig, IsolationConfig
document, target, python, deadline, grace, sig, busy = sys.argv[1:8]
config = ConverterConfig(isolation=IsolationConfig(workers=1, deadline_seconds=float(deadline), kill_grace_seconds=float(grace),
                                                   python=python or None))
converter = Converter(config)
print(*converter.worker_pids(), flush=True)
if busy == "busy":
    threading.Thread(target=converter.convert_text, args=(document, Path(target)), daemon=True).start()
    time.sleep(0.6)
os.kill(os.getpid(), int(sig))
time.sleep(30)
"""


def run_parent_and_kill_it(document: str, target: Path, python: str, tmp: Path, sig: int, deadline: float = 20.0,
                           grace: float = 1.0, busy: bool = True) -> Tuple[List[int], int]:
    """Start a process with a one-worker converter, have it convert ``document`` and signal itself half a second in.

    Returns:
        The worker's process ids and the exit status of the parent.
    """
    done = subprocess.run([sys.executable, "-c", PARENT, document, str(target), python, str(deadline), str(grace), str(sig),
                           "busy" if busy else "idle"], check=False, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": str(SOURCE), "TMPDIR": str(tmp)})
    return [int(word) for word in done.stdout.split()], done.returncode
