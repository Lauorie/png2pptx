"""Run every conversion in a child process that is killed when it takes too long or too much memory.

One broken or hostile document must not hang, exhaust or slow the service for everybody else, and no count of
shapes or bytes can promise that for a third-party converter. So the conversion itself happens in one of a few
pre-started worker processes (``worker``; ``worker_process`` is the parent's handle on one), and this module
shares them out:

* one budget of ``IsolationConfig.deadline_seconds`` runs from the moment the caller asks and covers the wait for
  a free worker and the conversion; when it is used up the worker's process group is killed (``timeout``);
* callers are served in the order they came; one that gets no worker within ``queue_seconds`` is told so at once
  (``busy``) instead of waiting for conversions that are not its own;
* memory: while the parent waits it reads the worker's resident memory from ``/proc/<pid>/statm`` every few
  milliseconds and kills it above the allowance; the worker also lives under an ``RLIMIT_DATA`` the kernel
  enforces at once, for an allocation too sudden to be seen by polling (``out_of_memory``);
* a killed or dead worker is replaced at once; the new one warms up in a thread of its own and is handed out only
  when it is ready, so nobody's budget is spent on a start that is slow.

Linux only: without ``/proc`` and ``resource`` the limits cannot be applied and ``WorkerPool`` refuses to start.
"""
from __future__ import annotations

import collections
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set

from . import worker_folders
from .config import ConverterConfig
from .placing import Source
from .results import ErrorCode, Failure
from .worker_process import IsolationUnavailableError, Worker, WorkerDied

__all__ = ["IsolationUnavailableError", "WorkerPool"]
logger = logging.getLogger(__name__)
Deliver = Callable[[Path], None]   # takes the finished package out of the worker's folder; may raise ``Failure``


class _Closed(Exception):
    """The pool was closed while a caller waited."""


class _Ticket:
    """A caller's place in the queue."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.worker: Optional[Worker] = None


class _Line:
    """Idle workers and the callers waiting for one, first come first served."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle: Deque[Worker] = collections.deque()
        self._waiting: Deque[_Ticket] = collections.deque()
        self._closed = False

    def take(self, wait: float) -> Optional[Worker]:
        """An idle worker, None when none became free within ``wait`` seconds.

        Raises:
            _Closed: When the pool is closed before a worker is free.
        """
        with self._lock:
            if self._closed:
                raise _Closed
            if self._idle and not self._waiting:
                return self._idle.popleft()
            ticket = _Ticket()
            self._waiting.append(ticket)
        ticket.event.wait(max(wait, 0.0))
        with self._lock:
            if ticket.worker is None and ticket in self._waiting:
                self._waiting.remove(ticket)
            if ticket.worker is None and self._closed:
                raise _Closed
            return ticket.worker

    def give(self, worker: Worker) -> bool:
        """Hand a ready worker to the caller that waited longest, or keep it. False when the pool is closed."""
        with self._lock:
            if self._closed:
                return False
            if self._waiting:
                ticket = self._waiting.popleft()
                ticket.worker = worker
                ticket.event.set()
            else:
                self._idle.append(worker)
            return True

    def close(self) -> None:
        """Wake everybody who waits."""
        with self._lock:
            self._closed = True
            self._idle.clear()
            for ticket in self._waiting:
                ticket.event.set()
            self._waiting.clear()


class WorkerPool:
    """A fixed number of workers shared by any number of threads."""

    def __init__(self, config: ConverterConfig) -> None:
        """Remove what dead pools left behind, start the workers and wait until all are ready.

        Raises:
            IsolationUnavailableError: When the platform cannot apply the limits or a worker does not start.
        """
        if not sys.platform.startswith("linux") or not Path("/proc/self/statm").is_file():
            raise IsolationUnavailableError("process isolation needs Linux (/proc and resource limits); on another system "
                                            "pass IsolationConfig(enabled=False) and accept conversions without limits")
        self._config = config
        self._owner = os.getpid()
        self._lock = threading.Lock()
        self._closed = False
        self._numbers = 0
        self._workers: Set[Worker] = set()
        self._line = _Line()
        self._jobs = 0
        worker_folders.sweep()
        try:
            started = [self._spawn() for _ in range(config.isolation.workers)]
            deadline = time.monotonic() + config.isolation.startup_seconds
            for worker in started:
                worker.wait_ready(deadline)
                self._line.give(worker)
        except (IsolationUnavailableError, OSError) as error:
            self.close()
            raise IsolationUnavailableError(str(error)) from error
        self.quirks: Dict[str, Any] = dict((started[0].ready or {}).get("quirks", {}))

    def _spawn(self) -> Worker:
        with self._lock:
            if self._closed:
                raise IsolationUnavailableError("the converter is closed")
            self._numbers += 1
            worker = Worker(self._config, self._numbers)
            self._workers.add(worker)
        return worker

    def _retire(self, worker: Worker) -> None:
        with self._lock:
            self._workers.discard(worker)
        worker.destroy()

    def pids(self) -> List[int]:
        """The process ids of the workers alive now."""
        with self._lock:
            return sorted(worker.pid for worker in self._workers if worker.alive())

    def run(self, label: str, source: Source, deliver: Deliver, started: float) -> Dict[str, Any]:
        """Convert one document in a worker and hand the package to ``deliver``. Never raises for a bad document.

        Args:
            label: What messages call the document.
            source: The document.
            deliver: Called with the path of the finished package while the worker's folder is still there.
            started: When the caller asked (``time.monotonic()``); the deadline and the queue wait count from then.
        """
        isolation = self._config.isolation
        if os.getpid() != self._owner:
            return Failure(ErrorCode.CONVERSION_FAILED, "this Converter was created in another process (before a fork); "
                                                        "create one Converter per process").outcome()
        closed = Failure(ErrorCode.CONVERSION_FAILED, "the converter is closed").outcome()
        give_up = started + min(isolation.queue_seconds, isolation.deadline_seconds)
        while True:
            try:
                worker = self._line.take(give_up - time.monotonic())
            except _Closed:
                return closed
            queued = time.monotonic() - started
            if worker is None:
                return Failure(ErrorCode.BUSY, f"all {isolation.workers} conversion workers were busy for {queued:.1f} seconds "
                                               "(queue_seconds); try again later").outcome()
            if not worker.alive():  # it died while idle: no conversion is lost, the caller waits for the next one
                self._release(worker, False)
                continue
            with self._lock:
                self._jobs += 1
                job = {"label": label, "id": self._jobs}
            reusable = False
            try:
                outcome, reusable = worker.run(job, source, started, queued)
                if outcome["ok"]:
                    try:
                        deliver(worker.result_path())
                    except Failure as failure:
                        outcome = failure.outcome()
                return closed if self._closed and not outcome["ok"] else outcome
            except WorkerDied:
                continue  # it was gone before it got the job
            finally:
                self._release(worker, reusable)

    def _release(self, worker: Worker, reusable: bool) -> None:
        """Give the slot back: with the same worker, or with a new one once that is ready."""
        if reusable and not self._closed:
            worker.clear_folder()
            if self._line.give(worker):
                return
        self._retire(worker)
        self._replace()

    def _replace(self, delay: float = 0.0) -> None:
        """Start a new worker for an emptied slot and hand it out when it is ready; try again when it does not start."""
        if self._closed:
            return
        worker: Optional[Worker] = None
        try:
            worker = self._spawn()  # at once: the pool always has its number of processes
        except (OSError, IsolationUnavailableError) as error:
            logger.error("cannot start a replacement conversion worker: %s", error)
            delay = self._config.isolation.restart_seconds
        threading.Thread(target=self._warm_up, args=(worker, delay), name="svgpptx-worker-start", daemon=True).start()

    def _warm_up(self, worker: Optional[Worker], delay: float) -> None:
        isolation = self._config.isolation
        while not self._closed:
            try:
                if worker is None:
                    if self._wait_closed(delay):
                        return
                    worker = self._spawn()
                worker.wait_ready(time.monotonic() + isolation.startup_seconds)
                if not self._line.give(worker):
                    self._retire(worker)
                return
            except (OSError, IsolationUnavailableError) as error:
                if self._closed:
                    break
                logger.error("a replacement conversion worker did not start: %s", error)
                if worker is not None:
                    self._retire(worker)
                worker, delay = None, min(max(isolation.restart_seconds, delay * 2), isolation.startup_seconds)
        if worker is not None:
            self._retire(worker)

    def _wait_closed(self, seconds: float) -> bool:
        """Sleep ``seconds``; True when the pool was closed meanwhile."""
        end = time.monotonic() + seconds
        while not self._closed and time.monotonic() < end:
            time.sleep(min(0.1, max(0.0, end - time.monotonic())))
        return self._closed

    def close(self) -> None:
        """Kill every worker and remove their folders; conversions under way and callers in the queue end as failed."""
        with self._lock:
            self._closed = True
            workers = list(self._workers)
            self._workers.clear()
        self._line.close()
        if os.getpid() != self._owner:
            return  # a forked copy must not kill its parent's workers
        for worker in workers:
            worker.destroy()
