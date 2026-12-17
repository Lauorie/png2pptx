"""Refuse to run heavy work outside a memory-capped cgroup.

This machine is shared and has no swap. On 2026-12-11/12 a runaway test process (a conversion that built a string of
billions of characters) exhausted memory twice: once the machine froze and had to be rebooted, once the kernel's
OOM killer took the user's tmux session down. Everything that converts, renders or fuzzes therefore runs through
``bin/capped`` (``systemd-run --user --scope -p MemoryMax=…``), and the entry points check that they really are capped.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

ALLOW_ENV = "SVGPPTX_ALLOW_UNCAPPED"
CGROUP_ROOT = Path("/sys/fs/cgroup")


def memory_cap_bytes() -> Optional[int]:
    """The tightest ``memory.max`` on this process's cgroup path; None when there is no limit (or no cgroup v2)."""
    try:
        relative = Path("/proc/self/cgroup").read_text(encoding="ascii").strip().split("::", 1)[1].lstrip("/")
    except (OSError, IndexError):
        return None
    tightest: Optional[int] = None
    node = CGROUP_ROOT / relative
    while node != CGROUP_ROOT and CGROUP_ROOT in node.parents:
        try:
            text = (node / "memory.max").read_text(encoding="ascii").strip()
        except OSError:
            text = "max"
        if text != "max":
            tightest = int(text) if tightest is None else min(tightest, int(text))
        node = node.parent
    return tightest


def require_memory_cap(what: str) -> None:
    """Exit with an explanation unless this process is memory-capped (or the check is explicitly waived)."""
    if os.environ.get(ALLOW_ENV) == "1" or memory_cap_bytes() is not None:
        return
    raise SystemExit(f"{what}: refusing to run without a memory cap on this shared machine.\n"
                     f"Run it as:  bin/capped {what} …   (or set {ALLOW_ENV}=1 on a machine where that is safe)")
