"""Unit tests of the in-band text marks (``svgpptx.text_marks``): what is written before conversion is read back exactly."""
from __future__ import annotations

import pytest

from lxml import etree

from svgpptx.text_marks import ESC, NO_BREAK, SPACE, ParagraphPlan, Piece, PlanTable, RunPlan, decode, has_marks, plan_mark, protect
from svgpptx.text_runs import A_NS, P_NS, apply_text_marks


@pytest.mark.parametrize("characters", ["plain", "a  b", " lead and trail ", "A  B", "em thin ideographic　x",
                                        "tab\tnewline\nreturn\r", f"reserved {ESC}{SPACE}{NO_BREAK} kept", " private use", ""])
def test_protected_characters_come_back_unchanged(characters: str) -> None:
    protected = protect(characters)
    assert not any(character.isspace() for character in protected)  # nothing left for the converter to collapse or trim
    assert decode(protected) == [Piece(characters)]


def test_a_plan_mark_starts_a_new_piece_that_refers_to_its_table_entry() -> None:
    table = PlanTable()
    run, paragraph = RunPlan(spacing=-38, east_asian="微软雅黑", no_fill=True, baseline=30000), ParagraphPlan(align="l", right_to_left=False)
    encoded = "before" + table.mark(run, paragraph) + protect("after it") + table.mark() + "plain" + table.mark(run, paragraph)
    assert len(table.mark(run, paragraph)) == 3  # short: the converter sizes the frame by the number of characters
    assert decode(encoded) == [Piece("before"), Piece("after it", 1), Piece("plain", 0), Piece("", 1)]
    assert table.plans == ((RunPlan(), ParagraphPlan()), (run, paragraph))


def test_a_string_that_begins_with_a_mark_has_no_unplanned_piece() -> None:
    assert decode(plan_mark(3) + "Abc") == [Piece("Abc", 3)]
    assert decode(plan_mark(0) + plan_mark(2)) == [Piece("", 0), Piece("", 2)]


def test_damaged_marks_never_raise_and_lose_only_themselves() -> None:
    assert decode(f"a{ESC}b") == [Piece("ab")]                                    # no closing partner
    assert decode(f"a{ESC}c=zz{ESC}b") == [Piece("ab")]                           # not a code point
    assert decode(f"a{ESC}c=ffffffffff{ESC}b") == [Piece("ab")]                   # beyond Unicode
    assert decode(f"a{ESC}sp=1{ESC}b") == [Piece("ab")]                           # neither a number nor a character


def test_a_mark_outside_the_table_is_ignored_by_the_slide_pass() -> None:
    slide = etree.fromstring(
        f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}"><p:sp><p:txBody><a:p><a:r><a:rPr sz="1500"/><a:t>{plan_mark(7)}A{SPACE}b</a:t></a:r></a:p></p:txBody></p:sp></p:sld>')
    fixes = apply_text_marks(slide, ())
    assert (fixes.runs_decoded, fixes.runs_planned) == (1, 0)
    assert [(node.text) for node in slide.iter(f"{{{A_NS}}}t")] == ["A b"]


def test_has_marks() -> None:
    assert not has_marks("plain  text") and has_marks(protect("a b")) and has_marks(plan_mark(0))
