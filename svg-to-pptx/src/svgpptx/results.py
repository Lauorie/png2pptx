"""What a conversion returns: the result record, the error codes and the warnings."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Tuple


class ErrorCode(str, Enum):
    """Why a conversion produced no PPTX."""

    INPUT_NOT_FOUND = "input_not_found"        # the SVG file is missing, unreadable, or not a regular file
    INPUT_TOO_LARGE = "input_too_large"        # larger than ``max_svg_bytes``, or more markup than ``max_markup_bytes``
    NOT_UTF8 = "not_utf8"                      # the SVG is not UTF-8 text
    INVALID_SVG = "invalid_svg"                # not an SVG document at all
    EMPTY_SVG = "empty_svg"                    # nothing to draw: empty, truncated, or only definitions
    TOO_COMPLEX = "too_complex"                # more work than can be done in reasonable time (see ``complexity``)
    NESTING_TOO_DEEP = "nesting_too_deep"      # elements nest too deeply (see ``nesting``)
    OUTPUT_NOT_WRITABLE = "output_not_writable"  # the target directory cannot be created or written
    BUSY = "busy"                              # no worker became free within ``IsolationConfig.queue_seconds``: try again later
    TIMEOUT = "timeout"                        # no answer ``IsolationConfig.deadline_seconds`` after the call: the conversion was killed
    OUT_OF_MEMORY = "out_of_memory"            # the conversion needed more than ``IsolationConfig.memory_bytes`` and was killed
    CONVERSION_FAILED = "conversion_failed"    # the converter itself failed; see the message


class ConversionWarning(str, Enum):
    """Things worth telling the user about a PPTX that was produced."""

    XML_RECOVERED = "xml_recovered"                      # the SVG was not well-formed and was parsed leniently
    EXTERNAL_IMAGES_DROPPED = "external_images_dropped"  # images given by path/URL instead of embedded were removed
    UNREADABLE_BITMAPS = "unreadable_bitmaps"            # embedded bitmaps whose data is corrupt
    INVALID_GEOMETRY = "invalid_geometry"                # invalid shape/path/transform values: part of the drawing was dropped or left untransformed
    TEXT_CLIPPED = "text_clipped"                        # characters of a text on a path lie off the path and are not drawn (as in a browser); see stats["text_clipped"]
    UNSUPPORTED_FEATURE = "unsupported_feature"          # the SVG uses features the converter cannot draw; see stats["unsupported"]


@dataclass(frozen=True)
class ConversionResult:
    """The outcome of converting one SVG."""

    name: str
    target: str
    ok: bool
    seconds: float
    source: Optional[str] = None
    error_code: Optional[ErrorCode] = None
    error_message: Optional[str] = None
    warnings: Tuple[ConversionWarning, ...] = ()
    stats: Mapping[str, Any] = field(default_factory=dict)

    def to_record(self) -> Dict[str, Any]:
        """A flat, JSON-serialisable record of the result."""
        return {
            "name": self.name, "source": self.source, "target": self.target, "ok": self.ok, "seconds": self.seconds,
            "error_code": self.error_code.value if self.error_code else None, "error_message": self.error_message,
            "warnings": [warning.value for warning in self.warnings], **self.stats,
        }


class Failure(Exception):
    """A conversion that ends with an error code."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code

    def outcome(self) -> Dict[str, Any]:
        """The failure as the plain dictionary that crosses the process boundary."""
        return {"ok": False, "code": self.code.value, "message": str(self)[:500]}
