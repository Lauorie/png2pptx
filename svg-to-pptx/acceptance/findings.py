"""What a validator reports about one PPTX package."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    """One defect found in a package."""

    tool: str      # "xsd", "opc" or "sdk:<FileFormatVersion>"
    part: str      # the package part, e.g. "ppt/slides/slide1.xml" ("" for the package itself)
    path: str      # where in the part (line number or XPath), "" when not applicable
    message: str


class ValidatorUnavailableError(RuntimeError):
    """An external validator could not be run at all (missing runtime or binary).

    Callers must report the affected gate as unverified, never as passed.
    """
