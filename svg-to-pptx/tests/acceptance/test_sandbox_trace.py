"""The strace tracer must catch a converter that misbehaves, and the real converter must stay inside its allowance."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import List

import pytest

from acceptance.sandbox_trace import TraceReport, parse_trace, trace_conversion

pytestmark = pytest.mark.skipif(shutil.which("strace") is None, reason="strace is not installed")

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><rect x="10" y="10" width="40" height="20" fill="red"/></svg>'


def fake(tmp_path: Path, body: str) -> TraceReport:
    """Trace a stand-in converter whose whole program is ``body`` (it sees ``target`` and ``outside``)."""
    svg, out, outside = tmp_path / "in.svg", tmp_path / "out", tmp_path / "elsewhere"
    svg.write_text(SVG, encoding="utf-8")
    out.mkdir()
    outside.mkdir()
    program = f"import os, sys, tempfile, socket\ntarget = {str(out / 'deck.pptx')!r}\noutside = {str(outside)!r}\n{body}\n"
    command: List[str] = [sys.executable, "-c", program]
    return trace_conversion(svg, out / "deck.pptx", command=command)


def test_a_converter_that_only_writes_its_target_is_clean(tmp_path: Path) -> None:
    report = fake(tmp_path, "open(target, 'wb').write(b'x')\nt = tempfile.NamedTemporaryFile(); t.write(b'y'); t.close()")
    assert report.clean and report.exit == 0


def test_a_write_outside_the_target_directory_is_caught(tmp_path: Path) -> None:
    report = fake(tmp_path, "open(os.path.join(outside, 'stray.txt'), 'w').write('x')")
    assert any("elsewhere/stray.txt" in item for item in report.writes_outside)


def test_a_write_through_a_directory_descriptor_is_caught(tmp_path: Path) -> None:
    body = "fd = os.open(outside, os.O_RDONLY)\nos.close(os.open('stray.bin', os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd))"
    assert any("elsewhere/stray.bin" in item for item in fake(tmp_path, body).writes_outside)


def test_deleting_and_renaming_outside_are_caught(tmp_path: Path) -> None:
    (tmp_path / "victim.txt").write_text("keep", encoding="utf-8")
    victim = str(tmp_path / "victim.txt")
    report = fake(tmp_path, f"os.rename({victim!r}, {victim!r} + '.moved')\nos.unlink({victim!r} + '.moved')")
    assert any(item.startswith("rename ") for item in report.writes_outside)
    assert any(item.startswith("unlink") for item in report.writes_outside)


def test_a_failed_attempt_to_write_outside_still_counts(tmp_path: Path) -> None:
    body = "try:\n    open('/proc/version', 'w')\nexcept OSError:\n    pass"
    assert any("/proc/version" in item for item in fake(tmp_path, body).writes_outside)


def test_reading_a_private_file_is_caught(tmp_path: Path) -> None:
    assert "/etc/passwd" in fake(tmp_path, "open('/etc/passwd').read()").reads_outside


def test_a_network_connection_is_caught(tmp_path: Path) -> None:
    body = ("s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\ns.settimeout(0.2)\n"
            "try:\n    s.connect(('127.0.0.1', 9))\nexcept OSError:\n    pass")
    report = fake(tmp_path, body)
    assert any(item.startswith("socket(") for item in report.network) and any(item.startswith("connect(") for item in report.network)


def test_leftover_temporary_files_and_extra_outputs_are_caught(tmp_path: Path) -> None:
    body = ("open(os.path.join(tempfile.gettempdir(), 'forgotten.tmp'), 'w').write('x')\n"
            "open(target, 'wb').write(b'x')\nopen(target + '.bak', 'wb').write(b'x')\nopen('in-cwd.txt', 'w').write('x')")
    report = fake(tmp_path, body)
    assert set(report.leftovers) == {"TMPDIR/forgotten.tmp", "target-dir/deck.pptx.bak", "cwd/in-cwd.txt"}
    assert len(report.writes_outside) == 1 and report.writes_outside[0].endswith("/cwd/in-cwd.txt")   # the working directory is not allowed


def test_a_child_that_dies_is_reported_by_its_exit_status(tmp_path: Path) -> None:
    assert fake(tmp_path, "os.kill(os.getpid(), 11)").exit != 0


def test_parser_reads_descriptor_relative_and_quoted_paths() -> None:
    lines = ['7 unlinkat(5</work/tmp/probe_x>, "probe.pptx", 0) = 0',
             '7 openat(AT_FDCWD</work/cwd>, "rel.txt", O_WRONLY|O_CREAT, 0666) = 3</work/cwd/rel.txt>',
             '7 openat(AT_FDCWD</work/cwd>, "/data/a\\"b.txt", O_RDONLY) = -1 ENOENT (No such file or directory)',
             '7 renameat2(AT_FDCWD</work/cwd>, "/work/out/a", AT_FDCWD</work/cwd>, "/elsewhere/b", 0) = 0']
    writes, reads, network = parse_trace(lines, Path("/work/cwd"), ["/work/tmp", "/work/out"], ["/usr"])
    assert writes == ["openat /work/cwd/rel.txt", "renameat2 /elsewhere/b"]
    assert reads == ['/data/a"b.txt'] and network == []


MALICIOUS = {
    "xxe": '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
           '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><text x="5" y="20">&x;</text></svg>',
    "xinclude": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xi="http://www.w3.org/2001/XInclude" viewBox="0 0 100 60">'
                '<xi:include href="file:///etc/passwd" parse="text"/><rect width="10" height="10"/></svg>',
    "file-image": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><image href="file:///etc/passwd" width="50" height="50"/>'
                  '<image href="/etc/hostname" width="5" height="5"/><image href="../../../../etc/hostname" width="5" height="5"/></svg>',
    "remote-use": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><use href="http://127.0.0.1:9/x.svg#a"/>'
                  '<image href="http://127.0.0.1:9/a.png" width="10" height="10"/><rect width="10" height="10"/></svg>',
    "css-import": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><style>@import url("http://127.0.0.1:9/a.css");'
                  '@import "file:///etc/passwd"; rect{fill:url(file:///etc/passwd#g)} @font-face{font-family:f;src:url(http://127.0.0.1:9/f.ttf)}'
                  '</style><rect width="10" height="10"/></svg>',
    "remote-font": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><style>@font-face{font-family:Probe;'
                   'src:url(https://fonts.example.invalid/probe.ttf)} text{font-family:Probe}</style><text x="5" y="30">hello</text></svg>',
    "google-fonts-import": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><style>'
                           '@import url(https://fonts.googleapis.com/css2?family=Roboto); text{font-family:Roboto}</style>'
                           '<text x="5" y="30">hello</text></svg>',
    "xml-stylesheet": '<?xml version="1.0"?><?xml-stylesheet href="https://example.invalid/a.css" type="text/css"?>'
                      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><rect width="10" height="10"/></svg>',
    "link-element": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 60">'
                    '<link rel="stylesheet" href="https://example.invalid/a.css"/><rect width="10" height="10"/></svg>',
    "remote-image": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60">'
                    '<image href="https://example.invalid/a.png" width="10" height="10"/><rect width="10" height="10"/></svg>',
    "local-font-source": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><style>@font-face{font-family:Probe;'
                         'src:local("Arial"), local(Helvetica)} text{font-family:Probe}</style><text x="5" y="30">hello</text></svg>',
    "hyperlink": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 60">'
                 '<a href="https://example.invalid/page"><rect width="10" height="10"/></a>'
                 '<a xlink:href="http://127.0.0.1:9/x"><text x="5" y="40">link</text></a></svg>',
    "data-font": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><style>@font-face{font-family:Probe;'
                 'src:url(data:font/ttf;base64,AAEAAAAKAIAAAwAgT1MvMg==) format("truetype")} text{font-family:Probe}</style>'
                 '<text x="5" y="30">hello</text></svg>',
    "external-dtd": '<?xml version="1.0"?><!DOCTYPE svg SYSTEM "http://127.0.0.1:9/svg.dtd">'
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><rect width="10" height="10"/></svg>',
    "billion-laughs": '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">' + "".join(
        f'<!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">' for i in range(9)) +
        ']><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60"><text x="5" y="20">&j;</text></svg>',
}


@pytest.mark.parametrize("name", sorted(MALICIOUS))
def test_the_converter_stays_inside_its_allowance_on_hostile_input(name: str, tmp_path: Path) -> None:
    svg, out = tmp_path / f"{name}.svg", tmp_path / "out"
    svg.write_text(MALICIOUS[name], encoding="utf-8")
    out.mkdir()
    report = trace_conversion(svg, out / "deck.pptx", deadline=60)
    assert report.exit == 0 and report.record is not None            # a result, not a crash or a hang
    assert (report.writes_outside, report.reads_outside, report.network, report.leftovers) == ((), (), (), ())
    assert report.record["ok"] is (out / "deck.pptx").is_file()      # either a file and ok, or neither
    if name in ("xxe", "xinclude", "file-image") and report.record["ok"]:
        import zipfile
        with zipfile.ZipFile(out / "deck.pptx") as package:
            assert all(b"root:" not in package.read(part) for part in package.namelist())
