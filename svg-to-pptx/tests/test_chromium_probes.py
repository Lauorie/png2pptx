"""The Chromium observations the geometry tests rely on still reproduce (skipped when headless Chromium is not available)."""
from __future__ import annotations

import pytest

from features.chromium_probes import PROBES, close, render_probes
from features.chromium_fix1_probes import FIX1_PROBES, PAINTED_PROBES
from features.chromium_paint_probes import PAINT_PROBES, PAINT_TEXT_PROBES, colours, same_colours
from features.chromium_text_probes import TEXT_PROBES, differences, transform_differences


def test_recorded_chromium_observations_reproduce() -> None:
    try:
        found = render_probes(PROBES)
    except Exception as error:  # noqa: BLE001 - no browser on this machine
        pytest.skip(f"headless Chromium unavailable: {error!r}")
    wrong = [(p[0], found[p[0]], p[4]) for p in PROBES if not close(found[p[0]], p[4])]
    assert wrong == []


def test_recorded_chromium_text_observations_reproduce() -> None:
    try:
        wrong = differences(TEXT_PROBES) + transform_differences()
    except Exception as error:  # noqa: BLE001 - no browser on this machine
        pytest.skip(f"headless Chromium unavailable: {error!r}")
    assert wrong == []


def test_recorded_chromium_observations_of_fix_round_1_reproduce() -> None:
    try:
        wrong = differences(FIX1_PROBES)
        painted = render_probes(PAINTED_PROBES)
    except Exception as error:  # noqa: BLE001 - no browser on this machine
        pytest.skip(f"headless Chromium unavailable: {error!r}")
    assert wrong == []
    assert [(p[0], painted[p[0]], p[4]) for p in PAINTED_PROBES if not close(painted[p[0]], p[4])] == []


def test_recorded_chromium_observations_of_paint_and_order_reproduce() -> None:
    try:
        wrong = differences(PAINT_TEXT_PROBES)
        found = colours(PAINT_PROBES)
    except Exception as error:  # noqa: BLE001 - no browser on this machine
        pytest.skip(f"headless Chromium unavailable: {error!r}")
    assert wrong == []
    assert [(p[0], found[p[0]], p[3]) for p in PAINT_PROBES if not same_colours(found[p[0]], p[3])] == []
