"""The measured bounds of the approximate text rows hold (review round 1, T12).

``BOUNDS`` are the numbers written into the notes of ``text.text-length`` and ``text.text-path-curved``: the largest
deviation from Chromium over the probe set of ``text_bounds`` (kerned pairs, faces without a table, 12 / 20 / 36 px),
measured on 2026-12-12 and rounded up. They are large where a browser kerns: the tables hold plain advances.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Sequence, Tuple

import pytest
from lxml import etree

from conftest import Converted
from features import text_bounds
from features.text_bounds import TABULATED, UNTABULATED, Deviation

Convert = Callable[..., Converted]
Measure = Callable[[Callable[[str], etree._Element], Sequence[str]], List[Deviation]]

# (row, faces) -> (bound in em, the measured maximum in em it was rounded up from)
BOUNDS: Dict[Tuple[str, str], Tuple[float, float]] = {
    ("text.text-length", "tabulated"): (0.72, 0.706),        # 'AVATAR WAVE', Times New Roman 36 px: 25.4 px over 11 characters
    ("text.text-length", "untabulated"): (0.95, 0.927),      # 'Year To Date Total', Verdana (drawn in Chromium's default serif here): 18.5 px at 20 px
    ("text.text-path-curved", "tabulated"): (0.50, 0.479),   # 'AVATAR WAVE', Times New Roman 36 px: 17.2 px at the last piece
    ("text.text-path-curved", "untabulated"): (0.88, 0.853),  # 'Tea Table To Wave', Verdana 36 px: 30.7 px
}
MEASURES: Dict[str, Measure] = {"text.text-length": text_bounds.text_length_deviations, "text.text-path-curved": text_bounds.curved_deviations}
FACES = {"tabulated": TABULATED, "untabulated": UNTABULATED}
UNKERNED = ("Hello world", "illicit fjord")


def _measured(convert: Convert, row: str, faces: str) -> List[Deviation]:
    try:
        return MEASURES[row](lambda body: convert(body)[1], FACES[faces])
    except AssertionError:
        raise
    except Exception as error:  # noqa: BLE001 - no browser on this machine
        pytest.skip(f"headless Chromium unavailable: {error!r}")


@pytest.mark.parametrize("row,faces", sorted(BOUNDS))
def test_the_stated_bound_holds_over_the_whole_probe_set(convert: Convert, row: str, faces: str) -> None:
    found = _measured(convert, row, faces)
    bound, recorded = BOUNDS[(row, faces)]
    _, em, top = text_bounds.worst(found)
    assert em <= bound, f"{row} / {faces}: {em:.3f} em at {top.label!r} in {top.face} {top.size} px exceeds the stated {bound} em"
    assert em >= recorded * 0.8, f"{row} / {faces}: the largest deviation is now {em:.3f} em: the note states {recorded}; tighten BOUNDS and the note"


def test_without_kerning_a_tabulated_face_is_exact(convert: Convert) -> None:
    """The whole deviation of a tabulated face is kerning: unkerned labels and the monospaced face are within 0.01 em."""
    found = _measured(convert, "text.text-length", "tabulated")
    plain = [item for item in found if item.label in UNKERNED or item.face == "Courier New"]
    assert len(plain) >= 30 and max(item.em for item in plain) <= 0.01


def test_the_probe_set_is_the_stated_one() -> None:
    """The set the bounds are stated for: it may grow, not shrink."""
    assert {"Te", "AV", "To", "Wa"} <= set(text_bounds.KERNED) and len(text_bounds.KERNED) >= 9
    assert set(UNTABULATED) >= {"Verdana", "Georgia", "DejaVu Sans", "Noto Sans CJK SC"} and text_bounds.SIZES == (12, 20, 36)
    assert len(text_bounds.CURVED_LABELS) >= 4
