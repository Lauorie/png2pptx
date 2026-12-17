"""Settings of a ``Converter``; plain frozen dataclasses that also travel to the worker processes as JSON."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Mapping, Optional

from .limits import Limits


@dataclass(frozen=True)
class IsolationConfig:
    """How conversions are kept from harming the process that asks for them (see ``isolation``).

    Every conversion runs in one of ``workers`` pre-started child processes. A call that has no answer
    ``deadline_seconds`` after it was made (waiting for a free worker included), or whose conversion needs more
    memory than ``memory_bytes``, has its worker killed, the caller gets ``ErrorCode.TIMEOUT`` /
    ``ErrorCode.OUT_OF_MEMORY``, and a fresh process takes its place. A call that gets no worker within
    ``queue_seconds`` ends with ``ErrorCode.BUSY``. The defaults leave
    the slowest and the hungriest real document more than five times their need (measured over the 50 development
    files: 2.6 s; 256 MB in a fresh worker, 310 MB in one that has converted the others before).
    """

    enabled: bool = True              # False converts inside the calling process, one at a time and WITHOUT limits
    workers: int = 2                  # child processes, which is also how many conversions run at the same time
    deadline_seconds: float = 30.0    # wall-clock limit of one call: waiting for a worker and converting
    queue_seconds: float = 10.0       # a caller that has no worker after this long is told ``busy``
    memory_bytes: int = 2048 * 1024 * 1024   # resident memory one conversion's process may reach
    recycle_bytes: int = 384 * 1024 * 1024   # a worker still holding more than this after a conversion is replaced
    startup_seconds: float = 120.0    # a worker that is not ready (libraries loaded, probe converted) by then failed to start
    poll_seconds: float = 0.05        # how often the memory of a busy worker is read
    kill_grace_seconds: float = 5.0   # a worker stuck in native code is ended by the kernel this long after the deadline should its parent be gone
    restart_seconds: float = 1.0      # after a replacement worker failed to start: the wait before the next try (doubling)
    max_message_bytes: int = 4 * 1024 * 1024   # a longer line from a worker (results are a few kilobytes) ends that worker
    python: Optional[str] = None      # the interpreter of the workers; None is ``sys.executable``

    def __post_init__(self) -> None:
        if self.workers < 1 or self.deadline_seconds <= 0 or self.memory_bytes <= 0 or self.poll_seconds <= 0:
            raise ValueError("workers, deadline_seconds, memory_bytes and poll_seconds must be positive")
        if self.queue_seconds < 0 or self.restart_seconds <= 0 or self.max_message_bytes < 65536:
            raise ValueError("queue_seconds must not be negative, restart_seconds positive, max_message_bytes at least 65536")


@dataclass(frozen=True)
class ConverterConfig:
    """Settings of a ``Converter``."""

    pixels_per_unit: float = 3.0   # embedded bitmap pixels kept per SVG user unit of display size
    jpeg_quality: int = 90         # quality of re-encoded JPEG bitmaps
    max_svg_bytes: int = 256 * 1024 * 1024  # larger inputs are refused unread; files of the model reach 100 MB, nearly all of it bitmaps
    isolation: IsolationConfig = field(default_factory=IsolationConfig)
    limits: Limits = field(default_factory=Limits)   # what a document may ask for (see ``limits``)

    def to_json(self) -> Dict[str, Any]:
        """The settings as plain JSON-able values."""
        return asdict(self)

    @classmethod
    def from_json(cls, values: Mapping[str, Any]) -> "ConverterConfig":
        """The settings ``to_json`` wrote."""
        plain = dict(values)
        isolation = IsolationConfig(**plain.pop("isolation"))
        limits = Limits(**plain.pop("limits"))
        return cls(isolation=isolation, limits=limits, **plain)
