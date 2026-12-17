"""Tests for the frozen acceptance thresholds and their loader."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from acceptance.thresholds import Thresholds, load_thresholds, max_verdict, thresholds_digest

ROOT = Path(__file__).resolve().parents[2]
TOML = ROOT / "acceptance" / "thresholds.toml"
PKG = ROOT / "acceptance"
FROZEN_DIGEST = "f7ef86c5fd7f"


def _text() -> str:
    return TOML.read_text(encoding="utf-8")


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "t.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_shipped_file_loads_with_expected_values() -> None:
    t = load_thresholds(TOML)
    assert t.status.frozen is True
    assert t.ssim.tile_min == 0.60
    assert t.ssim.tile_grid == 8
    assert t.robustness.deadline_seconds == 60
    assert t.performance.soak_rss_growth_max == 0.10
    assert t.open.positive_controls_detected_min == 1.0
    assert t.text.recall_min == 1.0


def test_thresholds_are_frozen() -> None:
    t = load_thresholds(TOML)
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.ssim.min = 0.0  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.status = t.status  # type: ignore[misc]


def test_digest_pins_shipped_file() -> None:
    """Tamper alarm: changing thresholds.toml must turn this red."""
    assert thresholds_digest(TOML) == FROZEN_DIGEST


def test_unknown_key_rejected(tmp_path: Path) -> None:
    p = _write(tmp_path, _text().replace("[ssim]\n", "[ssim]\nbogus_key = 1\n"))
    with pytest.raises(ValueError, match="bogus_key"):
        load_thresholds(p)


def test_unknown_section_rejected(tmp_path: Path) -> None:
    p = _write(tmp_path, _text() + "\n[mystery]\nx = 1\n")
    with pytest.raises(ValueError, match="mystery"):
        load_thresholds(p)


def test_missing_key_rejected(tmp_path: Path) -> None:
    p = _write(tmp_path, re.sub(r"^tile_min = .*$", "", _text(), flags=re.M))
    with pytest.raises(ValueError, match="tile_min"):
        load_thresholds(p)


def test_missing_section_rejected(tmp_path: Path) -> None:
    text = re.sub(r"^\[robustness\]\n.*?(?=^\[performance\])", "", _text(), flags=re.M | re.S)
    assert "[robustness]" not in text
    p = _write(tmp_path, text)
    with pytest.raises(ValueError, match=r"missing section: \[robustness\]"):
        load_thresholds(p)


def test_wrong_type_rejected(tmp_path: Path) -> None:
    p = _write(tmp_path, re.sub(r"^tile_grid = \d+", 'tile_grid = "eight"', _text(), flags=re.M))
    with pytest.raises(ValueError, match="tile_grid"):
        load_thresholds(p)


def test_bool_is_not_a_number(tmp_path: Path) -> None:
    p = _write(tmp_path, re.sub(r"^tile_grid = \d+", "tile_grid = true", _text(), flags=re.M))
    with pytest.raises(ValueError, match="tile_grid"):
        load_thresholds(p)


def test_number_is_not_a_bool(tmp_path: Path) -> None:
    p = _write(tmp_path, _text().replace("frozen = true", "frozen = 1"))
    with pytest.raises(ValueError, match="frozen"):
        load_thresholds(p)


def test_float_field_rejects_string(tmp_path: Path) -> None:
    p = _write(tmp_path, re.sub(r"^min = 0.90", 'min = "0.9"', _text(), flags=re.M))
    with pytest.raises(ValueError, match="min"):
        load_thresholds(p)


def test_unfrozen_caps_verdict_at_provisional(tmp_path: Path) -> None:
    assert max_verdict(load_thresholds(TOML)) == "PASS"
    p = _write(tmp_path, _text().replace("frozen = true", "frozen = false"))
    t = load_thresholds(p)
    assert t.status.frozen is False
    assert max_verdict(t) == "PROVISIONAL"


def test_sections_match_dataclass_fields() -> None:
    names = {f.name for f in dataclasses.fields(Thresholds)}
    assert names == {"status", "schema", "open", "text", "raster", "ssim", "text_box", "tests", "robustness", "performance"}


# ---- meta-test: no numeric gate literal outside thresholds.py -----------------

from acceptance._meta import find_gate_literals  # noqa: E402


def test_checker_flags_synthetic_constants() -> None:
    assert find_gate_literals("SSIM_MIN = 0.9\n") == ["SSIM_MIN"]
    assert find_gate_literals("CRASHES_MAX: int = 0\n") == ["CRASHES_MAX"]
    assert find_gate_literals("MY_THRESHOLD = 3\n") == ["MY_THRESHOLD"]
    assert find_gate_literals("X_MIN = -1\n") == ["X_MIN"]


def test_checker_ignores_innocent_code() -> None:
    assert find_gate_literals("NAME = 'a'\nX_MIN = compute()\n") == []
    assert find_gate_literals("def f():\n    LOCAL_MIN = 1\n") == []


def test_no_gate_literals_outside_thresholds_py() -> None:
    offenders = {}
    for path in PKG.rglob("*.py"):
        if path.name == "thresholds.py" and path.parent == PKG:
            continue
        found = find_gate_literals(path.read_text(encoding="utf-8"))
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert offenders == {}
