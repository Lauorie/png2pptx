"""The parent's handle on one worker process: start it, give it a job, watch its time and memory, end it.

What the worker sends is read in bounded pieces: a line of the protocol longer than
``IsolationConfig.max_message_bytes`` ends the worker, and of a line it prints only the first ``STDERR_LINE``
bytes are kept, so the memory of the calling process does not depend on what a worker emits. The pipes are read
without buffering objects and with a time limit, so ending a worker never waits for a pipe that some other
process still holds open.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import worker_folders
from .config import ConverterConfig
from .placing import Source
from .results import ErrorCode, Failure
from .worker import FOLDER_VARIABLE, PARENT_VARIABLE

logger = logging.getLogger("svgpptx.isolation")
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
RELAYED_LOGGERS = ("", "svgpptx", "svg2ooxml")
STDERR_LINE = 2000        # bytes kept of one line a worker prints
STDERR_LINES = 200        # lines of one worker passed on between two jobs; the rest is counted
READ = 65536
LAUNCH = "import sys; sys.path[:] = [entry for entry in sys.path if entry]; from svgpptx.worker import main; main()"


class IsolationUnavailableError(RuntimeError):
    """The worker processes cannot be started with their limits in force."""


class WorkerDied(Exception):
    """The worker process ended (or had to be ended) without taking the job."""


def _memory(pid: int) -> Tuple[int, int]:
    """(resident, data) bytes of a process; zeros when it is gone."""
    try:
        fields = Path(f"/proc/{pid}/statm").read_text(encoding="ascii").split()
    except OSError:
        return 0, 0
    return int(fields[1]) * PAGE, int(fields[5]) * PAGE


def _relay_level() -> int:
    """The lowest level at which any of the loggers the worker feeds would emit."""
    return min(logging.getLogger(name).getEffectiveLevel() for name in RELAYED_LOGGERS)


def _relay(record: Dict[str, Any]) -> None:
    """Hand a worker's log record to the logger of the same name in this process."""
    target = logging.getLogger(str(record.get("name") or __name__))
    level = int(record.get("level", logging.INFO))
    if target.isEnabledFor(level):
        target.handle(logging.makeLogRecord({"name": target.name, "levelno": level, "levelname": logging.getLevelName(level),
                                             "msg": str(record.get("message", ""))}))


class Worker:
    """One child process and its private folder; used by one thread at a time."""

    def __init__(self, config: ConverterConfig, number: int) -> None:
        self._isolation = config.isolation
        self.number = number
        self.folder = worker_folders.create(os.getpid())
        self.ready: Optional[Dict[str, Any]] = None
        self._buffer = b""
        self._printed = 0
        self._stop = threading.Event()
        self._in_use = threading.Lock()   # held while a thread reads the worker's answers: the pipes are not closed under it
        self._poll = select.poll()
        package_parent = str(Path(__file__).resolve().parents[1])
        environment = {**os.environ, "TMPDIR": str(self.folder), "PYTHONDONTWRITEBYTECODE": "1",
                       FOLDER_VARIABLE: str(self.folder), PARENT_VARIABLE: str(os.getpid()),
                       "PYTHONPATH": os.pathsep.join([package_parent, *(entry for entry in sys.path if entry)])}
        try:
            self._process = subprocess.Popen(  # noqa: S603 - our own module, no shell
                [self._isolation.python or sys.executable, "-c", LAUNCH], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=environment, cwd=self.folder, start_new_session=True, bufsize=0)
        except OSError:
            worker_folders.remove(self.folder)
            raise
        assert self._process.stdin is not None and self._process.stdout is not None and self._process.stderr is not None
        self._descriptors = [self._process.stdin.fileno(), self._process.stdout.fileno(), self._process.stderr.fileno()]
        self._poll.register(self._descriptors[1], select.POLLIN)  # poll, not select: descriptors above 1023 work
        self._reader = threading.Thread(target=self._drain_stderr, name=f"svgpptx-worker-{number}-stderr", daemon=True)
        self._reader.start()
        with contextlib.suppress(WorkerDied):  # reported when the ready message is awaited
            self._write({"config": config.to_json()})

    @property
    def pid(self) -> int:
        """The process id of the worker."""
        return self._process.pid

    def alive(self) -> bool:
        """Whether the process is still running."""
        return self._process.poll() is None

    def _drain_stderr(self) -> None:
        """Pass what the worker (or a library in it) prints on to the log, a bounded piece of every line."""
        descriptor = self._descriptors[2]
        poll = select.poll()
        poll.register(descriptor, select.POLLIN)
        line, overflow = b"", False
        while not self._stop.is_set():
            if not poll.poll(200):
                continue
            try:
                chunk = os.read(descriptor, READ)
            except OSError:
                return
            if not chunk:
                return
            pieces = chunk.split(b"\n")
            for index, piece in enumerate(pieces):
                if not overflow:
                    line += piece[:STDERR_LINE - len(line)]
                if index < len(pieces) - 1:
                    self._print(line)
                    line, overflow = b"", False
                else:
                    overflow = len(line) >= STDERR_LINE
        if line:
            self._print(line)

    def _print(self, raw: bytes) -> None:
        text = raw.decode("utf-8", "replace").rstrip()
        if not text:
            return
        self._printed += 1
        if self._printed <= STDERR_LINES:
            logger.warning("worker %d (pid %d): %s", self.number, self.pid, text)
        elif self._printed == STDERR_LINES + 1:
            logger.warning("worker %d (pid %d) prints more than %d lines; the rest is dropped", self.number, self.pid, STDERR_LINES)

    def _write(self, message: Dict[str, Any]) -> None:
        data = json.dumps(message).encode("utf-8") + b"\n"
        try:
            while data:
                data = data[os.write(self._descriptors[0], data):]
        except (BrokenPipeError, ValueError, OSError) as error:
            raise WorkerDied(str(error)) from error

    def _next(self, wait: float) -> Optional[Dict[str, Any]]:
        """The next message of the worker, None when none arrives within ``wait`` seconds.

        Raises:
            WorkerDied: When the worker closed its end (it is gone) or sends something that is no message.
        """
        while b"\n" not in self._buffer:
            if len(self._buffer) > self._isolation.max_message_bytes:
                self._buffer = b""
                raise WorkerDied(f"an answer of more than {self._isolation.max_message_bytes} bytes")
            if not self._poll.poll(max(wait, 0.0) * 1000.0):
                return None
            try:
                chunk = os.read(self._descriptors[1], READ)
            except OSError as error:
                raise WorkerDied(str(error)) from error
            if not chunk:
                raise WorkerDied("the worker closed its pipe")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        try:
            message = json.loads(line)
        except ValueError as error:
            raise WorkerDied(f"unreadable answer: {line[:80]!r}") from error
        if not isinstance(message, dict):
            raise WorkerDied("unreadable answer")
        return message

    def wait_ready(self, deadline: float) -> Dict[str, Any]:
        """Wait until the worker has loaded its libraries and set its limits (at most until ``deadline``, monotonic).

        Raises:
            IsolationUnavailableError: When the worker does not come up, or cannot apply its limits.
        """
        with self._in_use:
            return self._wait_ready(deadline)

    def _wait_ready(self, deadline: float) -> Dict[str, Any]:
        while self.ready is None:
            if self._stop.is_set():
                raise IsolationUnavailableError("the converter is closed")
            try:
                message = self._next(min(0.2, deadline - time.monotonic()))
            except WorkerDied as error:
                self.kill()
                raise IsolationUnavailableError(f"a conversion worker did not start (exit {self._process.returncode}): "
                                                f"{error}; see the log for what it printed") from error
            if message is None:
                if time.monotonic() >= deadline:
                    raise IsolationUnavailableError("a conversion worker was not ready in time")
                continue
            if "fatal" in message:
                raise IsolationUnavailableError(f"a conversion worker cannot apply its limits: {message['fatal']}")
            if "log" in message:
                _relay(message["log"])
            self.ready = message.get("ready")
        return self.ready

    def run(self, job: Dict[str, Any], source: Source, started: float, queued: float) -> Tuple[Dict[str, Any], bool]:
        """Have the worker convert one document. Returns the outcome and whether the worker can be used again.

        Args:
            job: ``id`` and ``label``.
            source: The document; it is handed over as a file in the worker's own folder.
            started: When the caller asked (monotonic): the deadline counts from then.
            queued: The seconds the caller waited for this worker, for the message.

        Raises:
            WorkerDied: When the worker was already gone and never got the job.
        """
        with self._in_use:
            return self._run(job, source, started, queued)

    def _run(self, job: Dict[str, Any], source: Source, started: float, queued: float) -> Tuple[Dict[str, Any], bool]:
        limit, deadline = self._isolation.memory_bytes, started + self._isolation.deadline_seconds
        try:
            source.write_to(self.folder / worker_folders.INPUT_NAME)
        except Failure as failure:
            return failure.outcome(), True
        self._printed = 0
        alarm = deadline - time.monotonic() + self._isolation.kill_grace_seconds
        self._write({**job, "alarm": alarm, "log_level": _relay_level(), "log_disable": logging.root.manager.disable})
        peak_data, next_check, ended = 0, 0.0, False
        while True:
            now = time.monotonic()
            if self._stop.is_set():
                return Failure(ErrorCode.CONVERSION_FAILED, "the converter is closed").outcome(), False
            if now >= deadline:
                self.kill()
                return self._timeout(now - started, queued), False
            if now >= next_check:
                next_check = now + self._isolation.poll_seconds
                resident, held = _memory(self.pid)
                peak_data = max(peak_data, held)
                if resident > limit:
                    self.kill()
                    return Failure(ErrorCode.OUT_OF_MEMORY, f"the conversion needed more than {limit // 2**20} MiB of memory "
                                                            f"(memory_bytes) and was stopped after {now - started:.1f} seconds").outcome(), False
            try:
                message = self._next(min(deadline - now, self._isolation.poll_seconds))
            except WorkerDied as error:
                logger.warning("worker %d (pid %d) ended during a conversion: %s", self.number, self.pid, error)
                return self._died(time.monotonic() - started, queued, peak_data), False
            if message is None:
                if ended:  # the process is gone and so is everything it wrote, though somebody still holds its pipe
                    return self._died(time.monotonic() - started, queued, peak_data), False
                ended = not self.alive()
                continue
            if "log" in message:
                _relay(message["log"])
            elif message.get("id") == job["id"] and isinstance(message.get("result"), dict):
                resident, held = _memory(self.pid)
                baseline = int((self.ready or {}).get("data_limit", limit)) - limit
                reusable = (message["result"].get("code") != ErrorCode.OUT_OF_MEMORY.value
                            and max(resident, held - baseline) <= self._isolation.recycle_bytes)
                return message["result"], reusable

    def _timeout(self, elapsed: float, queued: float) -> Dict[str, Any]:
        waited = f", {queued:.1f} of them waiting for a free worker" if queued >= 0.1 else ""
        return Failure(ErrorCode.TIMEOUT, f"the conversion was stopped after {elapsed:.1f} seconds{waited} "
                                          f"(deadline_seconds is {self._isolation.deadline_seconds:g})").outcome()

    def _died(self, elapsed: float, queued: float, peak_data: int) -> Dict[str, Any]:
        """The outcome for a worker that ended without an answer: why is told from how it ended."""
        self.kill()
        status = self._process.returncode
        allowance = self._isolation.memory_bytes
        data_limit = int((self.ready or {}).get("data_limit", 0))
        if status == -signal.SIGALRM or elapsed >= self._isolation.deadline_seconds:
            return self._timeout(elapsed, queued)
        if data_limit and peak_data >= data_limit - allowance // 5:
            return Failure(ErrorCode.OUT_OF_MEMORY, f"the conversion needed more than {allowance // 2**20} MiB of memory "
                                                    "(memory_bytes) and its process died").outcome()
        return Failure(ErrorCode.CONVERSION_FAILED, f"the conversion process died (exit status {status})").outcome()

    def result_path(self) -> Path:
        """Where the worker wrote the package of the job it just finished."""
        return self.folder / worker_folders.RESULT_NAME

    def clear_folder(self) -> None:
        """Remove whatever a conversion left in the worker's folder."""
        worker_folders.clear(self.folder)

    def kill(self) -> None:
        """End the process (and anything it started in its session) and wait for it."""
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self._process.pid, signal.SIGKILL)
        try:
            self._process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            logger.error("worker %d (pid %d) did not end when killed", self.number, self.pid)

    def destroy(self) -> None:
        """Kill the worker, close its pipes and remove its folder; never waits for whoever else holds the pipes."""
        self.kill()
        self._reader.join(timeout=1.0)   # what it printed last is still read
        self._stop.set()                 # ... unless another process holds the pipe open: then the reader is told to stop
        self._reader.join(timeout=1.0)
        if not self._in_use.acquire(timeout=3.0):
            logger.error("worker %d is still being read; its pipes are left to the garbage collector", self.number)
            worker_folders.remove(self.folder)
            return
        for stream in (self._process.stdin, self._process.stdout, self._process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        self._in_use.release()
        worker_folders.remove(self.folder)
