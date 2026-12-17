"""The worker process of ``isolation``: converts the documents its parent sends, under limits it cannot lift.

Started by ``worker_process.Worker``. The parent writes one JSON line with the settings, then one JSON line per job;
the worker answers with JSON lines on what was its standard output: ``{"ready": ...}`` once, then for every job any
number of ``{"log": ...}`` and one ``{"result": ...}``. Only plain JSON crosses the boundary. The document of a job
is the file ``input.svg`` the parent put into the worker's private folder, and the package is written there as
``result.pptx``: the worker writes nowhere else.

Limits (Linux): after the libraries are loaded and the probe is converted, ``RLIMIT_DATA`` is set to the data size
reached plus the memory allowance, so the kernel refuses any further growth (``RLIMIT_AS`` would not do: the
libraries reserve about 700 MB of address space they never touch); core dumps are off. The parent additionally
watches the clock and the resident memory and kills the process itself (``isolation``).

The worker ends with its parent and takes its folder with it: the kernel signals it when the parent dies
(``PR_SET_PDEATHSIG``), it then removes the folder and exits, as it does on ``SIGTERM``/``SIGHUP``, when the pipe
to the parent closes, and on every other way out of ``main``. Should it be stuck inside native code at that
moment - no Python code can run - an alarm with the default action ends it shortly after the job's deadline; only
then does its folder stay, until the next pool that starts on the machine sweeps it (``worker_folders.sweep``).
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import mmap
import os
import resource
import signal
import sys
from dataclasses import asdict
from pathlib import Path
from types import FrameType
from typing import IO, Any, Dict, Optional

from . import worker_folders
from .results import ErrorCode, Failure

PROBE_EXTRA = 1024 * 1024  # the test mapping is this much larger than the allowance
PARENT_VARIABLE = "SVGPPTX_PARENT_PID"   # the process that owns the pool, set by it
FOLDER_VARIABLE = "SVGPPTX_WORKER_FOLDER"
PR_SET_PDEATHSIG = 1
PARENT_DIED = signal.SIGUSR1   # sent by the kernel whenever the parent thread or process ends
ENDING = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, PARENT_DIED)


def data_bytes() -> int:
    """The size of this process's private writable memory, which is what ``RLIMIT_DATA`` limits (``VmData``), in bytes."""
    for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
        if line.startswith("VmData:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("/proc/self/status has no VmData")


def apply_memory_limit(allowance: int) -> int:
    """Forbid this process to grow its data by more than ``allowance`` bytes from now on. Returns the limit set.

    Raises:
        RuntimeError: When the limit cannot be set or the kernel does not enforce it on anonymous memory.
    """
    limit = data_bytes() + allowance
    try:
        resource.setrlimit(resource.RLIMIT_DATA, (limit, limit))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError) as error:
        raise RuntimeError(f"cannot set the memory limit: {error}") from error
    try:  # a mapping larger than the whole allowance must be refused (kernels before 4.7 only limited the heap)
        probe = mmap.mmap(-1, allowance + PROBE_EXTRA, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    except (OSError, MemoryError):
        return limit
    probe.close()
    raise RuntimeError("the kernel does not enforce RLIMIT_DATA on anonymous memory")


def _parent() -> int:
    """The process that owns this worker (0 when it was started by hand)."""
    try:
        return int(os.environ.get(PARENT_VARIABLE, "0"))
    except ValueError:
        return 0


def _parent_is_gone() -> bool:
    return bool(_parent()) and os.getppid() != _parent()


def _remove_own_folder() -> None:
    """Remove this worker's private folder on the way out: if the parent was killed, nobody else will."""
    folder = Path(os.environ.get(FOLDER_VARIABLE, ""))
    if folder.name.startswith(worker_folders.FOLDER_PREFIX) and folder.is_dir():
        os.chdir("/")
        worker_folders.remove(folder)


def _end(signum: int, frame: Optional[FrameType]) -> None:
    """Asked to end, or the parent died: remove the folder and go, as the signal would have ended the process."""
    if signum == PARENT_DIED and not _parent_is_gone():
        return  # only the thread that started this worker ended; the parent process lives
    _remove_own_folder()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def die_with_parent() -> None:
    """Have the kernel tell this process when its parent dies, and clean up on every signal that ends it.

    Raises:
        RuntimeError: When the kernel refuses; SystemExit when the parent is already gone.
    """
    for signum in ENDING:
        signal.signal(signum, _end)
    signal.signal(signal.SIGALRM, signal.SIG_DFL)  # the last resort ends the process without needing the interpreter
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_PDEATHSIG, int(PARENT_DIED), 0, 0, 0) != 0:
        raise RuntimeError(f"cannot ask to be told of the parent's death: {os.strerror(ctypes.get_errno())}")
    if _parent_is_gone():  # it died before the request was made: no signal will come
        raise SystemExit(1)


class _Relay(logging.Handler):
    """Sends log records to the parent as JSON lines."""

    def __init__(self, channel: IO[str]) -> None:
        super().__init__()
        self._channel = channel

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info:
                text += "\n" + logging.Formatter().formatException(record.exc_info)
            send(self._channel, {"log": {"name": record.name, "level": record.levelno, "message": text[:4000]}})
        except Exception:  # noqa: BLE001 - logging must never end a conversion
            self.handleError(record)


def send(channel: IO[str], message: Dict[str, Any]) -> None:
    """Write one message to the parent."""
    channel.write(json.dumps(message) + "\n")
    channel.flush()


def _run_job(engine: Any, job: Dict[str, Any], folder: Path) -> Dict[str, Any]:
    """Convert the document the parent put into ``folder``; an alarm ends the process ``job["alarm"]`` seconds from now."""
    logging.disable(int(job.get("log_disable", 0)))
    logging.getLogger().setLevel(int(job.get("log_level", logging.WARNING)))
    signal.setitimer(signal.ITIMER_REAL, max(0.001, float(job["alarm"])))
    try:
        try:
            data = (folder / worker_folders.INPUT_NAME).read_bytes()
        except OSError as error:
            return Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {job['label']}: {error}").outcome()
        outcome: Dict[str, Any] = engine.convert(data, folder / worker_folders.RESULT_NAME, job["label"])
        return outcome
    except MemoryError:
        return Failure(ErrorCode.OUT_OF_MEMORY, "the conversion ran out of memory").outcome()
    except Exception as error:  # noqa: BLE001 - the engine catches its own; this is the last line before the process dies
        return Failure(ErrorCode.CONVERSION_FAILED, repr(error)).outcome()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def _serve(source: IO[str], channel: IO[str]) -> None:
    """Load the converter, apply the limits, then convert what the parent sends until it closes the pipe."""
    try:
        die_with_parent()
        settings = json.loads(source.readline())
        root = logging.getLogger()
        root.handlers[:] = [_Relay(channel)]
        root.setLevel(logging.WARNING)
        from .config import ConverterConfig  # noqa: PLC0415 - a failing import must reach the parent as a message
        from .engine import Engine  # noqa: PLC0415
        config = ConverterConfig.from_json(settings["config"])
        engine = Engine(config)
        limit = apply_memory_limit(config.isolation.memory_bytes)
    except Exception as error:  # noqa: BLE001 - the parent must learn why its worker cannot serve
        send(channel, {"fatal": f"{type(error).__name__}: {error}"})
        raise SystemExit(1) from error
    folder = Path(os.environ.get(FOLDER_VARIABLE) or os.getcwd())
    send(channel, {"ready": {"pid": os.getpid(), "quirks": asdict(engine.quirks), "data_limit": limit}})
    for line in source:
        job = json.loads(line)
        outcome = _run_job(engine, job, folder)
        send(channel, {"result": outcome, "id": job["id"]})
        if outcome.get("code") == "out_of_memory" or _parent_is_gone():
            break  # what state the libraries are in after a failed allocation is unknown: the parent starts a new worker


def main(stdin: Optional[IO[str]] = None) -> None:
    """Serve conversions until the parent closes the pipe; the private folder is removed on every way out."""
    source = stdin or sys.stdin
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())  # whatever a library prints must not corrupt the protocol
    sys.stdout = sys.stderr  # and reaches the parent's log line by line
    try:
        _serve(source, channel)
    except BrokenPipeError:
        pass  # the parent is gone
    finally:
        _remove_own_folder()
        with contextlib.suppress(OSError):
            channel.close()


if __name__ == "__main__":
    main()
