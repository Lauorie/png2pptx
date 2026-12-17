"""Frozen acceptance thresholds: typed loader for ``thresholds.toml``.

Every gate reads its limits from a :class:`Thresholds` instance; no other module may
define numeric gate constants (enforced by a meta-test).
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar, get_type_hints

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_PATH",
    "Thresholds",
    "load_thresholds",
    "max_verdict",
    "thresholds_digest",
]

DEFAULT_PATH = Path(__file__).with_name("thresholds.toml")

T = TypeVar("T")


@dataclass(frozen=True)
class Status:
    frozen: bool


@dataclass(frozen=True)
class Schema:
    ecma376_xsd_errors_max: int
    openxml_sdk_errors_max: int
    opc_errors_max: int


@dataclass(frozen=True)
class Open:
    powerpoint_repair_prompts_max: int
    wps_repair_prompts_max: int
    open_failures_max: int
    positive_controls_detected_min: float


@dataclass(frozen=True)
class Text:
    recall_min: float


@dataclass(frozen=True)
class Raster:
    extra_pictures_max: int


@dataclass(frozen=True)
class Ssim:
    long_edge_px: int
    min: float
    p5: float
    tile_grid: int
    tile_min: float
    edge_recall_min: float


@dataclass(frozen=True)
class TextBox:
    iou_median_min: float
    iou_p5_min: float


@dataclass(frozen=True)
class Tests:
    fix_ledger_caught_min: float
    feature_cells_with_test_min: float
    branch_coverage_min: float
    mutation_score_min: float


@dataclass(frozen=True)
class Robustness:
    crashes_max: int
    hangs_max: int
    deadline_seconds: int
    leftover_files_max: int
    writes_outside_target_max: int
    reads_outside_allowed_max: int
    network_calls_max: int
    fuzz_cases_min: int


@dataclass(frozen=True)
class Performance:
    p95_seconds_max: float
    peak_rss_mb_max: int
    soak_workers: int
    soak_minutes: int
    soak_failures_max: int
    soak_rss_growth_max: float
    soak_nondeterministic_outputs_max: int


@dataclass(frozen=True)
class Thresholds:
    """All acceptance limits; one nested dataclass per toml section."""

    status: Status
    schema: Schema
    open: Open
    text: Text
    raster: Raster
    ssim: Ssim
    text_box: TextBox
    tests: Tests
    robustness: Robustness
    performance: Performance


def _check_type(where: str, value: object, typ: type) -> None:
    """Raise ValueError unless ``value`` fits ``typ`` (bool/int/float; bool never counts as a number)."""
    if typ is bool:
        ok = isinstance(value, bool)
    elif typ is float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    else:
        ok = isinstance(value, int) and not isinstance(value, bool)
    if not ok:
        raise ValueError(f"{where}: expected {typ.__name__}, got {type(value).__name__} ({value!r})")


def _build_section(name: str, cls: type[T], raw: object) -> T:
    if not isinstance(raw, dict):
        raise ValueError(f"[{name}]: expected a table, got {type(raw).__name__}")
    hints = get_type_hints(cls)
    fields = {f.name: hints[f.name] for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
    for key in raw:
        if key not in fields:
            raise ValueError(f"[{name}] unknown key: {key}")
    kwargs: dict[str, Any] = {}
    for key, typ in fields.items():
        if key not in raw:
            raise ValueError(f"[{name}] missing key: {key}")
        _check_type(f"[{name}] {key}", raw[key], typ)
        kwargs[key] = float(raw[key]) if typ is float else raw[key]
    return cls(**kwargs)


def load_thresholds(path: Path) -> Thresholds:
    """Load and strictly validate a thresholds file.

    Args:
        path: Path to the toml file.

    Returns:
        Immutable thresholds.

    Raises:
        ValueError: On unknown/missing section or key, or a value of the wrong type
            (the message names the offending key).
    """
    with Path(path).open("rb") as fh:
        data = tomllib.load(fh)
    sections = get_type_hints(Thresholds)
    for name in data:
        if name not in sections:
            raise ValueError(f"unknown section: [{name}]")
    built: dict[str, Any] = {}
    for name, cls in sections.items():
        if name not in data:
            raise ValueError(f"missing section: [{name}]")
        built[name] = _build_section(name, cls, data[name])
    logger.debug("loaded thresholds from %s", path)
    return Thresholds(**built)


def thresholds_digest(path: Path) -> str:
    """Return the first 12 hex chars of the file's sha256."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def max_verdict(t: Thresholds) -> Literal["PASS", "PROVISIONAL"]:
    """Best verdict an acceptance run may report: PASS only when thresholds are frozen."""
    return "PASS" if t.status.frozen else "PROVISIONAL"
