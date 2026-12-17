"""The SVG feature-support matrix: typed, strict loader for ``features.toml``.

Each row is one feature (or a family, e.g. one filter primitive) with its support status and the
pytest node ids that prove the status. ``pending`` marks a row whose tests are not written yet; it
exists only while Task 2 of the acceptance plan is in progress (a meta-test fails while any is left).
A test id may name a parametrised test without its ``[...]`` suffix to cover every case.
"""

from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, cast

logger = logging.getLogger(__name__)

__all__ = ["FEATURES_PATH", "GROUPS", "STATUSES", "Feature", "Status", "load_features"]

FEATURES_PATH = Path(__file__).with_name("features.toml")

Status = Literal["supported", "approximate", "unsupported", "pending"]
STATUSES: tuple[Status, ...] = ("supported", "approximate", "unsupported", "pending")

# group id -> the group's name in the Task 2 brief
GROUPS = MappingProxyType({
    "canvas": "画布与单位", "shapes": "基本形状", "path": "路径命令", "transform": "变换", "stroke": "描边",
    "fill": "填充", "markers": "标记", "text": "文字", "bitmaps": "位图", "structure": "结构",
    "clip_mask": "裁剪与蒙版", "filters": "滤镜", "css": "CSS", "parsing": "容错解析", "nonrendered": "不渲染项",
})

KEYS = ("id", "group", "status", "tests", "note")
ROW_ID = re.compile(r"^[a-z_]+\.[A-Za-z0-9-]+$")
NODE_ID = re.compile(r"^tests/[\w/.-]+\.py::\S.*$")


@dataclass(frozen=True)
class Feature:
    """One row of the matrix."""

    id: str
    group: str
    status: Status
    tests: tuple[str, ...]
    note: str


def _require_text(where: str, key: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: {key} must be a non-empty string, got {value!r}")
    return value


def _tests(where: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{where}: tests must be a list of node ids, got {type(value).__name__}")
    for test in value:
        if not isinstance(test, str) or not NODE_ID.match(test):
            raise ValueError(f"{where}: {test!r} is not a node id like tests/<file>.py::<test>")
    if len(set(value)) != len(value):
        raise ValueError(f"{where}: a test is listed twice")
    return tuple(value)


def _row(index: int, raw: object) -> Feature:
    """Validate one ``[[feature]]`` table."""
    if not isinstance(raw, dict):
        raise ValueError(f"row {index}: expected a table, got {type(raw).__name__}")
    row_id = raw.get("id")
    where = f"row {index} ({row_id})" if isinstance(row_id, str) else f"row {index}"
    for key in raw:
        if key not in KEYS:
            raise ValueError(f"{where}: unknown key: {key}")
    for key in KEYS:
        if key not in raw:
            raise ValueError(f"{where}: missing key: {key}")
    row_id = _require_text(where, "id", row_id)
    if not ROW_ID.match(row_id):
        raise ValueError(f"{where}: id must look like <group>.<name>")
    group = _require_text(where, "group", raw["group"])
    if group not in GROUPS:
        raise ValueError(f"{where}: unknown group {group!r}")
    if not row_id.startswith(group + "."):
        raise ValueError(f"{where}: id must start with {group + '.'!r}")
    status = raw["status"]
    if status not in STATUSES:
        raise ValueError(f"{where}: status {status!r} is not one of {', '.join(STATUSES)}")
    return Feature(id=row_id, group=group, status=cast(Status, status), tests=_tests(where, raw["tests"]),
                   note=_require_text(where, "note", raw["note"]))


def load_features(path: Path = FEATURES_PATH) -> tuple[Feature, ...]:
    """Load and strictly validate the feature matrix.

    Args:
        path: The toml file (default: the shipped ``features.toml``).

    Returns:
        The rows, in file order.

    Raises:
        ValueError: On an unknown or missing key, a bad status, group, id or test list, or a
            duplicate id; the message names the row.
    """
    with Path(path).open("rb") as handle:
        data: dict[str, Any] = tomllib.load(handle)
    for key in data:
        if key != "feature":
            raise ValueError(f"unknown top-level key: {key}")
    rows = tuple(_row(index, raw) for index, raw in enumerate(data.get("feature", []), start=1))
    seen: set[str] = set()
    for row in rows:
        if row.id in seen:
            raise ValueError(f"duplicate id: {row.id}")
        seen.add(row.id)
    logger.debug("loaded %d feature rows from %s", len(rows), path)
    return rows
