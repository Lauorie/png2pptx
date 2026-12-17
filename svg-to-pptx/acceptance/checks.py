"""Gate results and the overall verdict of an acceptance run."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional, Sequence

from .thresholds import Thresholds, max_verdict

Evidence = Literal["external", "libreoffice", "unverified"]
Verdict = Literal["PASS", "FAIL", "PROVISIONAL"]


@dataclass(frozen=True)
class Check:
    """One measured quantity, the gate it is held to, and what kind of evidence backs it."""

    id: str
    title: str
    gate: Optional[str]          # the threshold in words, None for report-only figures
    value: Optional[str]         # what was measured, None when nothing was measured
    passed: Optional[bool]       # None when not measured or not gated
    evidence: Evidence
    detail: str = ""


def verdict(checks: Sequence[Check], thresholds: Thresholds) -> Verdict:
    """FAIL when an externally evidenced gate failed; PASS only when every gate passed on external evidence.

    A gate measured only in LibreOffice, or not measured at all, can never make a run pass.
    """
    gated = [check for check in checks if check.gate is not None]
    if any(check.evidence == "external" and check.passed is False for check in gated):
        return "FAIL"
    if all(check.evidence == "external" and check.passed is True for check in gated) and gated:
        return max_verdict(thresholds)
    return "PROVISIONAL"
