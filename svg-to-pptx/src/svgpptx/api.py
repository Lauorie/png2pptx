"""The public interface: build one ``Converter`` and call it once per SVG.

    from svgpptx import Converter
    converter = Converter()
    result = converter.convert_file(Path("figure.svg"), Path("out/figure.pptx"))
    if not result.ok:
        log.error("%s: %s", result.error_code, result.error_message)

Converting never raises for a bad input: every outcome is a ``ConversionResult``. Each conversion runs in a
worker process under a time and a memory limit (``isolation``); a converter may be shared between threads, and
as many conversions run at once as it has workers. Call ``close()`` (or use ``with``) to stop the workers.

The input is opened once and checked; the worker gets a private copy made from that same open file, and checks
it again where it converts it. The package is written in the worker's private folder and moved to the target in
one step by this process (``placing``), so nothing half-written ever stands beside the target.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
import weakref
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Any, Dict, Iterable, Optional, Type

from .config import ConverterConfig, IsolationConfig
from .engine import Engine
from .isolation import IsolationUnavailableError, WorkerPool
from .limits import Limits
from .placing import Source, open_regular, place
from .precheck import markup_refusal
from .results import ConversionResult, ConversionWarning, ErrorCode, Failure
from .slide_fixes import ConverterQuirks
from .worker_folders import RESULT_NAME

__all__ = ["ConversionResult", "ConversionWarning", "Converter", "ConverterConfig", "ErrorCode", "IsolationConfig",
           "IsolationUnavailableError", "Limits"]
logger = logging.getLogger(__name__)


class Converter:
    """Converts SVG documents to single-slide editable PPTX files."""

    def __init__(self, config: Optional[ConverterConfig] = None) -> None:
        """Start the conversion workers (or, with isolation switched off, load the converter into this process).

        Raises:
            IsolationUnavailableError: When the workers cannot be started with their limits in force.
        """
        self._config = config or ConverterConfig()
        self._umask = _umask()
        self._lock = threading.Lock()
        self._engine: Optional[Engine] = None
        self._pool: Optional[WorkerPool] = None
        if self._config.isolation.enabled:
            self._pool = WorkerPool(self._config)
            self._quirks = ConverterQuirks(**self._pool.quirks)
            self._finalizer = weakref.finalize(self, self._pool.close)
        else:
            logger.warning("process isolation is switched off: conversions run in this process without time or memory limits")
            self._engine = Engine(self._config)
            self._quirks = self._engine.quirks

    def __enter__(self) -> "Converter":
        return self

    def __exit__(self, kind: Optional[Type[BaseException]], error: Optional[BaseException], trace: Optional[TracebackType]) -> None:
        self.close()

    def close(self) -> None:
        """Stop the worker processes and remove their temporary directories; later conversions fail."""
        if self._pool is not None:
            self._finalizer()

    @property
    def quirks(self) -> ConverterQuirks:
        """The defects found in the installed svg2ooxml (all True for 0.8.2)."""
        return self._quirks

    def worker_pids(self) -> tuple[int, ...]:
        """The process ids of the conversion workers (empty without isolation)."""
        return tuple(self._pool.pids()) if self._pool is not None else ()

    def convert_file(self, svg: Path, target: Path) -> ConversionResult:
        """Convert an SVG file (UTF-8) to ``target``; the record is named after the file."""
        started = time.monotonic()
        name, source = svg.stem, str(svg)
        try:
            descriptor = open_regular(svg)
        except Failure as failure:
            return self._failed(name, source, target, started, failure.outcome())
        try:
            document = Source(limit=self._config.max_svg_bytes, descriptor=descriptor, label=source)
            try:
                self._check_size(os.fstat(descriptor).st_size)
                self._check_markup(document.chunks())
            except OSError as error:
                return self._failed(name, source, target, started,
                                    Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {svg}: {error}").outcome())
            except Failure as failure:
                return self._failed(name, source, target, started, failure.outcome())
            return self._run(document, target, name, source, started)
        finally:
            os.close(descriptor)

    def convert_text(self, svg_text: str, target: Path, name: Optional[str] = None) -> ConversionResult:
        """Convert SVG markup to ``target``; ``name`` (default: the target's stem) labels the record."""
        started = time.monotonic()
        label = name or target.stem
        try:
            self._check_size(len(svg_text))  # characters never outnumber bytes: no copy is made of an oversized text
            try:
                data = svg_text.encode("utf-8")
            except UnicodeEncodeError as error:
                raise Failure(ErrorCode.NOT_UTF8, f"the SVG text cannot be written as UTF-8: {error}") from error
            self._check_size(len(data))
            self._check_markup((data,))
        except Failure as failure:
            return self._failed(label, None, target, started, failure.outcome())
        return self._run(Source(limit=self._config.max_svg_bytes, data=data, label=label), target, label, None, started)

    def _check_size(self, size: int) -> None:
        if size > self._config.max_svg_bytes:
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is {size} bytes, over the limit of {self._config.max_svg_bytes} (max_svg_bytes)")

    def _check_markup(self, chunks: Iterable[bytes]) -> None:
        """Refuse a document with more markup than any drawing needs, before anything parses it (``precheck``)."""
        refusal = markup_refusal(chunks, self._config.limits.max_markup_bytes)
        if refusal is not None:
            raise refusal

    def _failed(self, name: str, source: Optional[str], target: Path, started: float, outcome: Dict[str, Any]) -> ConversionResult:
        code = ErrorCode(outcome["code"])
        logger.error("%s FAILED [%s] %s", name, code.value, outcome["message"])
        return ConversionResult(name=name, source=source, target=str(target), ok=False,
                                seconds=round(time.monotonic() - started, 2), error_code=code,
                                error_message=str(outcome["message"])[:500])

    def _run(self, document: Source, target: Path, name: str, source: Optional[str], started: float) -> ConversionResult:
        """Convert ``document`` in a private folder and move the finished package onto the target."""
        destination = Path(os.path.abspath(target))  # a worker has its own working directory
        mode = 0o666 & ~self._umask  # the package is created private to the owner
        label = source or name
        if self._pool is not None:
            outcome = self._pool.run(label, document, lambda package: place(package, destination, mode), started)
        else:
            outcome = self._in_process(document, destination, mode, label)
        if not outcome["ok"]:
            return self._failed(name, source, target, started, outcome)
        stats = outcome["stats"]
        seconds = round(time.monotonic() - started, 2)
        logger.info("%s ok %.1fs shapes=%d pictures=%d text=%d", name, seconds,
                    stats["shapes"], stats["pictures"], stats["text_shapes"])
        return ConversionResult(name=name, source=source, target=str(target), ok=True, seconds=seconds,
                                warnings=tuple(ConversionWarning(value) for value in outcome["warnings"]),
                                stats=MappingProxyType(dict(stats)))

    def _in_process(self, document: Source, destination: Path, mode: int, label: str) -> Dict[str, Any]:
        """Convert in this process (isolation switched off): the same steps, without the limits."""
        assert self._engine is not None
        try:
            data = document.read()
            with tempfile.TemporaryDirectory(prefix="svgpptx_inprocess_") as folder:
                with self._lock:  # svg2ooxml's exporter is not known to be thread-safe
                    outcome = self._engine.convert(data, Path(folder) / RESULT_NAME, label)
                if outcome["ok"]:
                    place(Path(folder) / RESULT_NAME, destination, mode)
        except Failure as failure:
            return failure.outcome()
        return outcome


def _umask() -> int:
    """The process umask (reading it requires setting it)."""
    current = os.umask(0)
    os.umask(current)
    return current
