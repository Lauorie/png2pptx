"""Trace one conversion with strace and report every file or network access outside what is allowed.

Python audit hooks do not see file access made by C libraries (libxml2, Pillow codecs), so the
conversion runs in a child process under ``strace -f`` and the system calls themselves are checked.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .findings import ValidatorUnavailableError

ROOT = Path(__file__).resolve().parents[1]
CALL = re.compile(r"^\d+\s+(\w+)\((.*)\)\s+=\s+(-?\d+|\?)")
SPLIT = re.compile(r'(?P<cwd>AT_FDCWD)(?:<[^>]*>)?|\b\d+<(?P<fd>/[^>]*)>|"(?P<name>(?:[^"\\]|\\.)*)"')
WRITE_CALLS = {"mkdir", "mkdirat", "unlink", "unlinkat", "rmdir", "rename", "renameat", "renameat2", "link", "linkat",
               "symlink", "symlinkat", "chmod", "fchmodat", "chown", "fchownat", "truncate", "creat", "mknod", "mknodat",
               "utimensat", "setxattr"}
OPEN_CALLS = {"open", "openat", "openat2"}
WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND")
NETWORK_CALLS = {"connect", "bind", "sendto", "sendmsg", "listen", "accept", "accept4"}
HARMLESS_WRITES = ("/dev/null", "/dev/tty")
WORKER_MEMORY = re.compile(r"^/proc/\d+/statm?$")   # the converter reads the memory use of its own worker processes, and when the owner of a worker folder started
UNNAMED_FILE = re.compile(r"^/proc/self/fd/\d+$")   # the source of the linkat() that names the finished package (``placing``): not written to
SYSTEM_READS = ("/usr/lib", "/lib", "/usr/share/fonts", "/usr/local/share/fonts", "/usr/share/locale", "/usr/share/zoneinfo",
                "/usr/share/fontconfig", "/etc/fonts", "/etc/ld.so.cache", "/etc/localtime", "/proc/self", "/proc/meminfo",
                "/proc/cpuinfo", "/sys/devices/system/cpu", "/sys/fs/cgroup", "/dev/urandom", "/dev/null", "/var/cache/fontconfig",
                "/usr/share/mime", "/etc/mime.types", "/usr/lib/locale", "/etc/locale.alias", "/etc/ssl/openssl.cnf",
                "/usr/lib/ssl", "/proc/sys/vm/overcommit_memory")


@dataclass(frozen=True)
class TraceReport:
    """What one traced conversion touched outside its allowance, and how it ended."""

    writes_outside: Tuple[str, ...]
    reads_outside: Tuple[str, ...]
    network: Tuple[str, ...]
    leftovers: Tuple[str, ...]
    exit: int
    seconds: float
    record: Optional[Dict[str, object]] = None

    @property
    def clean(self) -> bool:
        """True when nothing outside the allowance was touched and nothing was left behind."""
        return not (self.writes_outside or self.reads_outside or self.network or self.leftovers)


def default_command(svg: Path, target: Path) -> List[str]:
    """The child process that converts ``svg`` to ``target`` with the installed converter."""
    return [sys.executable, "-m", "acceptance.sandbox_child", str(svg), str(target)]


def _within(path: str, roots: Sequence[str]) -> bool:
    return any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots)


def _read_roots(svg: Path, home: str) -> List[str]:
    paths = sysconfig.get_paths()
    executable = Path(sys.executable)
    hops = [executable]
    while hops[-1].is_symlink() and len(hops) < 8:   # venv python → versioned alias → real interpreter
        hops.append((hops[-1].parent / os.readlink(hops[-1])))
    interpreter = {sys.prefix, sys.base_prefix, sys.exec_prefix, paths["stdlib"], paths["purelib"], paths["platlib"],
                   *(os.path.normpath(str(hop.parent.parent)) for hop in hops), str(executable.resolve().parent.parent)}
    fonts = [f"{home}/.fonts", f"{home}/.local/share/fonts", f"{home}/.cache/fontconfig", f"{home}/.config/fontconfig",
             f"{home}/.fonts.conf", f"{home}/.fonts.conf.d"]
    return [str(svg), str(ROOT / "src"), str(ROOT / "acceptance"), *sorted(interpreter), *SYSTEM_READS, *fonts]


def _absolute(text: str, cwd: Path) -> str:
    raw = text.encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1", "ignore").decode("utf-8", "replace")
    return os.path.normpath(raw if raw.startswith("/") else str(cwd / raw))


def _paths(arguments: str, cwd: Path) -> List[str]:
    """The path arguments of one call, each resolved against its directory descriptor (strace -y prints ``5</dir>``)."""
    found: List[str] = []
    base = cwd
    for part in SPLIT.finditer(arguments):
        if part.group("fd") is not None:
            base = Path(part.group("fd"))
        elif part.group("cwd") is not None:
            base = cwd
        else:
            found.append(_absolute(part.group("name"), base))
    return found


def parse_trace(lines: Sequence[str], cwd: Path, write_roots: Sequence[str],
                read_roots: Sequence[str]) -> Tuple[List[str], List[str], List[str]]:
    """Sort the traced calls into writes outside, reads outside and network use (attempts count, not only successes)."""
    writes: List[str] = []
    reads: List[str] = []
    network: List[str] = []
    for line in lines:
        match = CALL.match(line)
        if not match:
            continue
        call, arguments = match.group(1), match.group(2)
        if call == "socket":
            if "AF_INET" in arguments or "AF_PACKET" in arguments:
                network.append(f"socket({arguments})")
            continue
        if call in NETWORK_CALLS:
            network.append(f"{call}({arguments[:120]})")
            continue
        names = _paths(arguments, cwd)
        if not names:
            continue
        if call in OPEN_CALLS:
            writing = any(flag in arguments for flag in WRITE_FLAGS)
            path = names[0]
            if writing and not _within(path, [*write_roots, *HARMLESS_WRITES]):
                writes.append(f"{call} {path}")
            elif (not writing and path not in (str(cwd), str(ROOT)) and not _within(path, [*read_roots, *write_roots])
                  and not WORKER_MEMORY.match(path)):
                reads.append(path)
        elif call in WRITE_CALLS:
            writes.extend(f"{call} {path}" for path in names
                          if not _within(path, write_roots) and not (call == "linkat" and UNNAMED_FILE.match(path)))
    return sorted(set(writes)), sorted(set(reads)), sorted(set(network))


def trace_conversion(svg: Path, target: Path, command: Optional[Sequence[str]] = None,
                     deadline: float = 120.0) -> TraceReport:
    """Run one conversion under strace; writes may only land in the target's directory and a private TMPDIR."""
    if shutil.which("strace") is None:
        raise ValidatorUnavailableError("strace is not installed")
    svg, target = svg.resolve(), target.resolve()
    before = {item.name for item in target.parent.iterdir()}
    with tempfile.TemporaryDirectory(prefix="trace-") as work:
        scratch, cwd, log = Path(work) / "tmp", Path(work) / "cwd", Path(work) / "strace.log"
        scratch.mkdir()
        cwd.mkdir()
        environment = {**os.environ, "TMPDIR": str(scratch), "PYTHONDONTWRITEBYTECODE": "1",
                       "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)])}
        child = list(command) if command is not None else default_command(svg, target)
        started = time.monotonic()
        try:
            done = subprocess.run(["strace", "-f", "-y", "-qq", "-e", "trace=%file,%network", "-o", str(log), *child],
                                  cwd=cwd, env=environment, capture_output=True, text=True, timeout=deadline)
            status, output = done.returncode, done.stdout
        except subprocess.TimeoutExpired:
            status, output = -9, ""
        seconds = time.monotonic() - started
        if not log.is_file():
            raise ValidatorUnavailableError("strace produced no log (ptrace not permitted?)")
        lines = log.read_text(encoding="latin-1").splitlines()
        home = os.path.expanduser("~")
        writes, reads, network = parse_trace(lines, cwd, [str(target.parent), str(scratch)], _read_roots(svg, home))
        leftovers = [f"TMPDIR/{item.name}" for item in scratch.iterdir()] + [f"cwd/{item.name}" for item in cwd.iterdir()]
    leftovers += sorted(f"target-dir/{name}" for name in {item.name for item in target.parent.iterdir()} - before - {target.name})
    record = None
    for text in reversed(output.splitlines()):
        try:
            record = json.loads(text)
            break
        except ValueError:
            continue
    return TraceReport(tuple(writes), tuple(reads), tuple(network), tuple(leftovers), status, seconds, record)
