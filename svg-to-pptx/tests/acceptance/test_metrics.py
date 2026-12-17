"""The measurements themselves: known pictures and known texts must give known numbers."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from acceptance.facts import TextFact
from acceptance.metrics_image import ssim_report
from acceptance.metrics_text import box_iou, match_boxes, normalise, text_recall
from acceptance.thresholds import load_thresholds

THRESHOLDS = load_thresholds(Path(__file__).resolve().parents[2] / "acceptance" / "thresholds.toml")


def picture(path: Path, kind: str = "blocks", blank_right_half: bool = False) -> Path:
    """A test picture: filled blocks, thin line art, or dense noise; optionally with its right half wiped."""
    image = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(image)
    if kind == "blocks":
        for index in range(16):
            x = 20 + index * 48
            draw.rectangle([x, 40, x + 30, 160], fill=(30 + index * 12, 80, 160), outline="black")
            draw.ellipse([x, 220, x + 34, 340], fill=(200, 60 + index * 8, 40))
    elif kind == "lines":
        for index in range(8):
            x = 30 + index * 95
            draw.rectangle([x, 60, x + 70, 110], outline="black", width=2)
            draw.line([x + 70, 85, x + 95, 85], fill="black", width=2)
            for row in range(4):
                draw.line([x + 8, 250 + row * 14, x + 62, 250 + row * 14], fill="black", width=1)
    else:
        noise = np.random.default_rng(42).integers(0, 255, (400, 800, 3), dtype=np.uint8)
        image = Image.fromarray(noise)
        draw = ImageDraw.Draw(image)
    if blank_right_half:
        draw.rectangle([400, 0, 800, 400], fill="white")
    image.save(path)
    return path


def test_identical_pictures_score_one(tmp_path: Path) -> None:
    reference = picture(tmp_path / "a.png")
    report = ssim_report(reference, picture(tmp_path / "b.png"), THRESHOLDS)
    assert report.score == pytest.approx(1.0) and report.tile_min == pytest.approx(1.0)
    assert report.edge_recall == pytest.approx(1.0) and report.edge_precision == pytest.approx(1.0)


def test_a_missing_half_of_a_dense_picture_fails_both_ssim_gates(tmp_path: Path) -> None:
    reference = picture(tmp_path / "a.png", "dense")
    heatmap = tmp_path / "heat.png"
    report = ssim_report(reference, picture(tmp_path / "b.png", "dense", blank_right_half=True), THRESHOLDS, heatmap)
    assert report.tile_min < THRESHOLDS.ssim.tile_min and report.score < THRESHOLDS.ssim.min
    assert report.worst_tile[0] >= THRESHOLDS.ssim.tile_grid // 2  # the damage is in the right half
    assert heatmap.is_file()


@pytest.mark.parametrize("kind", ["blocks", "lines"])
def test_a_missing_half_of_a_sparse_picture_passes_the_ssim_gates_but_not_edge_recall(tmp_path: Path, kind: str) -> None:
    """Measured, not assumed: on diagram-like pictures the frozen SSIM gates do not see half the drawing vanish.

    The blank pixels of the two pictures agree, so SSIM stays high. Edge recall is the measurement that sees it.
    """
    reference = picture(tmp_path / "a.png", kind)
    report = ssim_report(reference, picture(tmp_path / "b.png", kind, blank_right_half=True), THRESHOLDS)
    assert report.score >= THRESHOLDS.ssim.min and report.tile_min >= THRESHOLDS.ssim.tile_min
    assert 0.4 < report.edge_recall < 0.6
    assert report.edge_recall < THRESHOLDS.ssim.edge_recall_min  # the gate added for exactly this case
    assert report.edge_precision > 0.95


def test_candidate_of_another_size_is_scaled_to_the_reference(tmp_path: Path) -> None:
    reference = picture(tmp_path / "a.png")
    Image.open(reference).resize((1600, 800), Image.LANCZOS).save(tmp_path / "big.png")
    assert ssim_report(reference, tmp_path / "big.png", THRESHOLDS).score > 0.97


def test_box_iou_of_a_box_shifted_by_half_its_width_is_one_third() -> None:
    assert box_iou((0.0, 0.0, 0.2, 0.1), (0.1, 0.0, 0.3, 0.1)) == pytest.approx(1 / 3)
    assert box_iou((0.0, 0.0, 0.2, 0.1), (0.5, 0.5, 0.6, 0.6)) == 0.0


@pytest.mark.parametrize("svg, pptx, expected", [
    (["Hello world"], ["Hello world"], 1.0),
    (["Hello world"], ["Hello", "world"], 1.0),                      # split into two boxes
    (["Hello", "world"], ["Hello"], 0.5),                            # one text lost
    (["模型 训练"], ["模型训练"], 1.0),                                # CJK, white space ignored
    (["école"], ["école"], 1.0),                           # combining mark vs precomposed
    (["ﬁne"], ["fine"], 1.0),                                        # ligature (NFKC)
    (["ok 👍"], ["ok👍"], 1.0),                                       # emoji
    (["שלום"], ["שלום"], 1.0),                                        # right-to-left
    (["ab", "ab"], ["ab"], 0.5),                                     # a PPTX text is used once
    ([], ["anything"], 1.0),
])
def test_text_recall(svg: list, pptx: list, expected: float) -> None:
    assert text_recall(svg, pptx).recall == pytest.approx(expected)


def test_text_recall_lists_what_is_missing() -> None:
    report = text_recall(["alpha", "beta"], ["alpha"])
    assert report.missing == ("beta",) and report.svg_chars == 9


def test_normalise_drops_all_white_space() -> None:
    assert normalise(" a b\n\tc ") == "abc"


def test_match_boxes_scores_same_text_by_position_and_lost_text_as_zero() -> None:
    svg = [TextFact("A", (0.0, 0.0, 0.2, 0.1)), TextFact("A", (0.5, 0.5, 0.7, 0.6)), TextFact("gone", (0.1, 0.8, 0.3, 0.9))]
    pptx = [TextFact("A", (0.5, 0.5, 0.7, 0.6)), TextFact("A", (0.1, 0.0, 0.3, 0.1))]
    assert sorted(match_boxes(svg, pptx)) == pytest.approx([0.0, 1 / 3, 1.0])


def test_match_boxes_unions_the_boxes_of_a_split_text() -> None:
    svg = [TextFact("line one line two", (0.1, 0.1, 0.5, 0.3))]
    pptx = [TextFact("line one", (0.1, 0.1, 0.5, 0.2)), TextFact("line two", (0.1, 0.2, 0.5, 0.3))]
    assert match_boxes(svg, pptx) == pytest.approx([1.0])


def test_spacing_report_sees_a_lost_space_that_text_recall_cannot() -> None:
    from acceptance.metrics_text import spacing_report
    svg_lines, good, bad = ["send it back post haste"], ["send it back post haste"], ["send it backpost haste"]
    assert text_recall(svg_lines, bad).recall == 1.0                      # the blind spot
    assert spacing_report(svg_lines, good).glued == () and spacing_report(svg_lines, good).kept == 4
    report = spacing_report(svg_lines, bad)
    assert report.glued == ("back|post",) and (report.boundaries, report.kept, report.unknown) == (4, 3, 0)


def test_spacing_report_accepts_no_break_spaces_and_does_not_guess_across_lines() -> None:
    from acceptance.metrics_text import spacing_report
    assert spacing_report(["a b"], ["a  b"]).kept == 1
    split = spacing_report(["alpha beta"], ["alpha", "beta"])              # a line break is not a lost space
    assert split.glued == () and split.unknown == 1


def test_directional_controls_stored_around_a_text_do_not_count_as_characters() -> None:
    from acceptance.metrics_text import spacing_report
    stored = "‮ab cd‬"                                           # RLO … PDF as the converter stores an override
    assert text_recall(["ab cd"], [stored]).recall == 1.0 and text_recall(["ab cd"], [stored]).missing == ()
    assert spacing_report(["ab cd"], [stored]).kept == 1
    assert text_recall(["⁧ab⁩"], ["ab"]).recall == 1.0
