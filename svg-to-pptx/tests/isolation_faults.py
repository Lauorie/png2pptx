"""A conversion worker whose engine misbehaves on command; ``test_isolation`` starts it through a wrapper interpreter.

The document's first bytes select the fault (``<!--FAULT:sleep-->`` ...); any other document is converted normally,
so the real worker loop, its limits and its protocol are what is under test.
"""
from __future__ import annotations

import itertools
import logging
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

PREFIX = b"<!--FAULT:"
CHANNEL: List[Any] = []  # the worker's protocol channel, once it has sent something


def _fault(name: str, partial: Path) -> None:
    """Misbehave in the way ``name`` asks for."""
    if name == "sleep":
        time.sleep(3600)
    elif name == "spin":
        while True:
            pass
    elif name == "linger":
        return
    elif name == "litter":  # what a conversion has on disk when it is killed half-way
        partial.parent.mkdir(parents=True, exist_ok=True)
        for path in (partial, partial.with_suffix(".trace.json"), partial.with_name(partial.name + ".repair")):
            path.write_bytes(b"half")
        tempfile.mkdtemp(prefix="svgpptx_fonts_")
        Path(tempfile.mkstemp(prefix="stray_")[1]).write_bytes(b"x")
        time.sleep(3600)
    elif name == "grow":  # touch memory steadily, 16 MiB at a time
        hoard: List[bytearray] = []
        while True:
            hoard.append(bytearray(os.urandom(1024)) * (16 * 1024))
            time.sleep(0.002)
    elif name == "grab":  # one allocation over the allowance that the machine itself would grant (untouched, it costs nothing)
        bytearray(1024 * 1024 * 1024)
    elif name == "crash":
        os.kill(os.getpid(), signal.SIGSEGV)
    elif name == "crash_loudly":
        sys.stderr.write("Traceback (most recent call last):\n  RuntimeWarning: interpreter noise\n")
        sys.stderr.flush()
        os.kill(os.getpid(), signal.SIGSEGV)
    elif name == "chatter":
        print("printed to stdout by a library")  # noqa: T201 - the point of the fault
        os.write(1, b"raw bytes on descriptor 1 from a C library\n")
        sys.stderr.write("written to stderr by a library\n")
        sys.stderr.flush()
        logging.getLogger("svgpptx.fault").warning("a warning from %s", "the worker")
    elif name == "nap":
        time.sleep(1.0)
    elif name == "blink":
        time.sleep(0.2)
    elif name == "cspin":  # a loop inside C code: the interpreter never gets to run a signal handler
        sum(itertools.repeat(0))
    elif name == "flood":  # one line of 300 MB on stderr, and as much on what was stdout
        block = b"x" * (1024 * 1024)
        for descriptor in (2, 1):
            for _ in range(300):
                os.write(descriptor, block)
            os.write(descriptor, b"\n")
    elif name == "flood_protocol":  # 300 MB without a line end where the parent expects an answer
        block = "y" * (1024 * 1024)
        for _ in range(300):
            CHANNEL[0].write(block)
        CHANNEL[0].flush()
        time.sleep(3600)
    elif name == "grandchild":  # a process that leaves the worker's session and keeps its pipes open
        if os.fork() == 0:
            os.setsid()
            Path(os.environ["SVGPPTX_TEST_PIDFILE"]).write_text(str(os.getpid()), encoding="ascii")
            time.sleep(120)
            os._exit(0)
        time.sleep(3600)


def main() -> None:
    """Patch the engine and serve as ``svgpptx.worker`` does."""
    from svgpptx import engine, worker
    real = engine.Engine.convert

    def convert(self: Any, data: bytes, partial: Path, label: str) -> Dict[str, Any]:
        if data.startswith(PREFIX):
            _fault(data[len(PREFIX):data.index(b"-->")].decode("ascii"), partial)
        outcome: Dict[str, Any] = real(self, data, partial, label)
        if data.startswith(PREFIX + b"linger"):
            time.sleep(1.5)  # the package is written; the answer is not sent yet
        return outcome

    engine.Engine.convert = convert  # type: ignore[method-assign]
    send = worker.send

    def remember(channel: Any, message: Dict[str, Any]) -> None:
        CHANNEL[:] = [channel]
        send(channel, message)

    worker.send = remember
    if os.environ.get("SVGPPTX_TEST_NO_RLIMIT") == "1":
        import resource

        def refuse(*_: Any) -> None:
            raise OSError("setrlimit is not permitted here")
        resource.setrlimit = refuse  # type: ignore[assignment]
    worker.main()


if __name__ == "__main__":
    main()
