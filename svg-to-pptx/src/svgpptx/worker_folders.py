"""The private temporary folders of the conversion workers: made, emptied, removed, and swept when their owner died.

Every worker gets one folder ``$TMPDIR/svgpptx_worker_*``: its working directory, its ``TMPDIR``, where the parent
puts the document and where the worker writes the package. The folder records the process that owns the pool
(``.owner``: its pid and start time), so that a later pool on the same machine can tell a folder that was left
behind - its owner was killed and the worker could not clean up - from the folder of a pool that is running.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FOLDER_PREFIX = "svgpptx_worker_"
OWNER_FILE = ".owner"
INPUT_NAME = "input.svg"      # the document, written by the parent
RESULT_NAME = "result.pptx"   # the package, written by the worker and fetched by the parent


def process_start(pid: int) -> Optional[int]:
    """The start time of a live process in clock ticks since boot; None when it is gone or a zombie."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace").rsplit(")", 1)[1].split()
    except (OSError, IndexError):
        return None
    if fields[0] in ("Z", "X"):
        return None
    try:
        return int(fields[19])
    except (IndexError, ValueError):
        return None


def create(owner: int) -> Path:
    """Make a worker folder owned by the pool of process ``owner``."""
    folder = Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX))
    try:
        (folder / OWNER_FILE).write_text(json.dumps({"pid": owner, "start": process_start(owner)}), encoding="ascii")
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def owner_is_dead(folder: Path) -> bool:
    """True only when the folder names its owner and that process no longer runs (a reused pid has another start time)."""
    try:
        record = json.loads((folder / OWNER_FILE).read_text(encoding="ascii"))
        pid, start = int(record["pid"]), record["start"]
    except (OSError, ValueError, KeyError, TypeError):
        return False  # no record: not ours to judge (a folder being made right now, or one of an older version)
    return process_start(pid) != start or start is None


def clear(folder: Path) -> None:
    """Remove whatever a conversion left in a worker folder; the owner record stays."""
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for item in entries:
        if item.name == OWNER_FILE:
            continue
        if item.is_dir(follow_symlinks=False):
            shutil.rmtree(item.path, ignore_errors=True)
        else:
            Path(item.path).unlink(missing_ok=True)


def remove(folder: Path) -> None:
    """Remove a worker folder with everything in it."""
    shutil.rmtree(folder, ignore_errors=True)


def sweep(directory: Optional[Path] = None) -> int:
    """Remove the worker folders of this user in ``directory`` whose owner is dead. Returns how many went.

    A folder whose owner runs, that has no owner record or that belongs to another user is never touched: other
    converters may be at work on the same machine.
    """
    base = Path(directory or tempfile.gettempdir())
    removed = 0
    try:
        entries = [item for item in os.scandir(base) if item.name.startswith(FOLDER_PREFIX)]
    except OSError:
        return 0
    for item in entries:
        try:
            info = os.lstat(item.path)
        except OSError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or not owner_is_dead(Path(item.path)):
            continue
        shutil.rmtree(item.path, ignore_errors=True)
        removed += not os.path.lexists(item.path)
    if removed:
        logger.warning("removed %d temporary folders left behind by conversion workers whose owner was killed", removed)
    return removed
