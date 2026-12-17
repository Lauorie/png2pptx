"""Tests for the feature-matrix loaders: rows, the SVG vocabulary index and the W3C snapshot."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from acceptance import Feature, load_features
from acceptance.features import GROUPS, STATUSES
from acceptance.vocabulary import KINDS, load_svg11_index, load_vocabulary

ROW = """
[[feature]]
id = "shapes.rect"
group = "shapes"
status = "pending"
tests = []
note = "x, y, width, height"
"""


def _write(tmp_path: Path, text: str, name: str = "f.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_shipped_matrix_loads_into_frozen_rows() -> None:
    rows = load_features()
    assert rows and all(isinstance(row, Feature) for row in rows)
    assert {row.group for row in rows} == set(GROUPS)
    with pytest.raises(dataclasses.FrozenInstanceError):
        rows[0].status = "supported"  # type: ignore[misc]


def test_groups_are_the_brief_groups() -> None:
    assert list(GROUPS.values()) == ["画布与单位", "基本形状", "路径命令", "变换", "描边", "填充", "标记", "文字", "位图", "结构",
                                     "裁剪与蒙版", "滤镜", "CSS", "容错解析", "不渲染项"]
    assert STATUSES == ("supported", "approximate", "unsupported", "pending")


def test_minimal_row_round_trips(tmp_path: Path) -> None:
    (row,) = load_features(_write(tmp_path, ROW))
    assert row == Feature(id="shapes.rect", group="shapes", status="pending", tests=(), note="x, y, width, height")


def test_unknown_key_names_the_row(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"shapes\.rect.*unknown key: colour"):
        load_features(_write(tmp_path, ROW + 'colour = "red"\n'))


def test_missing_key_names_the_row(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"shapes\.rect.*missing key: note"):
        load_features(_write(tmp_path, ROW.replace('note = "x, y, width, height"\n', "")))


def test_bad_status_names_the_row(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"shapes\.rect.*status 'partial'"):
        load_features(_write(tmp_path, ROW.replace('"pending"', '"partial"')))


def test_duplicate_id_names_the_row(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"duplicate id: shapes\.rect"):
        load_features(_write(tmp_path, ROW + ROW))


def test_unknown_group_names_the_row(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"shapes\.rect.*unknown group 'shape'"):
        load_features(_write(tmp_path, ROW.replace('group = "shapes"', 'group = "shape"')))


def test_id_must_start_with_its_group(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"shapes\.rect.*must start with 'path\.'"):
        load_features(_write(tmp_path, ROW.replace('group = "shapes"', 'group = "path"')))


def test_row_without_id_is_reported_by_position(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"row 1.*missing key: id"):
        load_features(_write(tmp_path, ROW.replace('id = "shapes.rect"\n', "")))


@pytest.mark.parametrize("tests, message", [
    ('"tests/test_x.py"', "list"),
    ('["test_x.py::test_a"]', "node id"),
    ('["tests/test_x.py::test_a", "tests/test_x.py::test_a"]', "twice"),
])
def test_tests_must_be_a_list_of_distinct_node_ids(tmp_path: Path, tests: str, message: str) -> None:
    with pytest.raises(ValueError, match=rf"shapes\.rect.*{message}"):
        load_features(_write(tmp_path, ROW.replace("tests = []", f"tests = {tests}")))


def test_empty_note_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"shapes\.rect.*note"):
        load_features(_write(tmp_path, ROW.replace('"x, y, width, height"', '""')))


def test_unknown_top_level_table_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown top-level key: features"):
        load_features(_write(tmp_path, ROW.replace("[[feature]]", "[[features]]")))


def test_vocabulary_loads_every_kind_with_row_tuples() -> None:
    vocabulary = load_vocabulary()
    assert set(vocabulary.names) == set(KINDS)
    assert vocabulary.rows("element", "rect") == ("shapes.rect",)
    assert all(isinstance(rows, tuple) and rows for kind in KINDS for rows in vocabulary.names[kind].values())


@pytest.mark.parametrize("text, message", [
    ('[elements]\nrect = "shapes.rect"\n', "unknown section"),
    ("[element]\nrect = 3\n", r"\[element\] rect"),
    ("[element]\nrect = []\n", r"\[element\] rect"),
])
def test_vocabulary_is_strict(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_vocabulary(_write(tmp_path, text))


def test_corpus_lookup_tells_attributes_from_css_properties() -> None:
    vocabulary = load_vocabulary()
    # fill="red" is the presentation attribute; <animate fill="freeze"> is accounted for by the animate element
    assert vocabulary.rows("attribute", "fill") == ()
    assert vocabulary.rows_for_corpus("attributes", "fill") == ("fill.solid",)
    # rx as an attribute is geometry; rx in a style sheet is an SVG 2 geometry property
    assert vocabulary.rows_for_corpus("attributes", "rx") == ("shapes.rect-rounded", "shapes.ellipse")
    assert vocabulary.rows_for_corpus("css_properties", "rx") == ("shapes.geometry-properties",)


def test_svg11_snapshot_has_the_w3c_counts() -> None:
    index = load_svg11_index()
    assert (len(index.elements), len(index.attributes), len(index.properties)) == (80, 214, 61)
    assert index.retrieved == "2026-12-11"
    assert all(url.startswith("https://www.w3.org/TR/SVG11/") for url in index.urls)
