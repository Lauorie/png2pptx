"""The command line: outputs, records, exit codes."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import svg_document

import svgpptx

GOOD = svg_document('<rect x="10" y="10" width="50" height="30" fill="#336699"/>')


def run(*arguments: object) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "svgpptx", *map(str, arguments)], capture_output=True, text=True, timeout=120)


def records(out: Path):
    return [json.loads(line) for line in (out / "pptx_records.jsonl").read_text(encoding="utf-8").splitlines()]


def test_converts_a_directory_and_exits_zero(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    for name in ("a", "b"):
        (source / f"{name}.svg").write_text(GOOD, encoding="utf-8")
    done = run(tmp_path / "out", source)
    assert done.returncode == 0, done.stderr
    assert sorted(path.name for path in (tmp_path / "out" / "pptx").iterdir()) == ["a.pptx", "b.pptx"]
    assert [record["ok"] for record in records(tmp_path / "out")] == [True, True]


def test_one_bad_file_gives_exit_one_and_the_rest_still_convert(tmp_path):
    (tmp_path / "good.svg").write_text(GOOD, encoding="utf-8")
    (tmp_path / "bad.svg").write_text("hello", encoding="utf-8")
    done = run(tmp_path / "out", tmp_path / "bad.svg", tmp_path / "good.svg")
    assert done.returncode == 1
    assert [path.name for path in (tmp_path / "out" / "pptx").iterdir()] == ["good.pptx"]
    by_name = {record["name"]: record for record in records(tmp_path / "out")}
    assert by_name["bad"]["error_code"] == "invalid_svg" and by_name["good"]["ok"] is True


def test_existing_output_is_skipped_unless_forced(tmp_path):
    (tmp_path / "a.svg").write_text(GOOD, encoding="utf-8")
    assert run(tmp_path / "out", tmp_path / "a.svg").returncode == 0
    assert run(tmp_path / "out", tmp_path / "a.svg").returncode == 0
    assert len(records(tmp_path / "out")) == 1
    assert run(tmp_path / "out", tmp_path / "a.svg", "--force").returncode == 0
    assert len(records(tmp_path / "out")) == 2


def test_no_input_found_is_an_error(tmp_path):
    done = run(tmp_path / "out", tmp_path / "missing_dir")
    assert done.returncode == 2


def test_version_flag_prints_the_package_version():
    done = run("--version")
    assert done.returncode == 0 and svgpptx.__version__ in done.stdout
