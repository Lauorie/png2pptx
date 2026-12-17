"""Run the acceptance checks over a corpus and write the report.

    python -m acceptance run --corpus corpora/dev

Exit status: 0 PASS, 1 FAIL, 2 PROVISIONAL (some gate is not verified yet).
"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

from . import gates
from .checks import verdict
from .report import write_report
from .runner import corpus_digest, run_corpus
from .thresholds import load_thresholds, thresholds_digest

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
EXIT = {"PASS": 0, "FAIL": 1, "PROVISIONAL": 2}


def _git(*arguments: str) -> str:
    done = subprocess.run(["git", "-C", str(ROOT), *arguments], capture_output=True, text=True, check=False)
    return done.stdout.strip()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line; returns the process exit status."""
    from .memory_guard import require_memory_cap
    require_memory_cap("python -m acceptance")
    parser = argparse.ArgumentParser(prog="python -m acceptance", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="run every check over a corpus and write the report")
    run.add_argument("--corpus", type=Path, required=True, help="directory holding svg/*.svg and, optionally, png/<same name>.png originals")
    run.add_argument("--out", type=Path, help="report directory (default reports/<corpus>_<timestamp>)")
    run.add_argument("--win-results", type=Path, help="results brought back from the Windows machine")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("svg2ooxml").setLevel(logging.ERROR)

    svgs = sorted((args.corpus / "svg").glob("*.svg"))
    if not svgs:
        logger.error("no SVG files in %s", args.corpus / "svg")
        return 2
    thresholds_path = ROOT / "acceptance" / "thresholds.toml"
    thresholds = load_thresholds(thresholds_path)
    out = args.out or ROOT / "reports" / f"{args.corpus.name}_{time.strftime('%Y%m%d_%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    originals = args.corpus / "png"
    rows = run_corpus(svgs, out, thresholds, originals if originals.is_dir() else None)
    checks = [*gates.external_checks(rows, thresholds), *gates.libreoffice_checks(rows, thresholds),
              *gates.unverified_checks(thresholds, str(args.win_results) if args.win_results else None)]
    result = verdict(checks, thresholds)
    freeze = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True, check=False)
    (out / "requirements.txt").write_text(freeze.stdout, encoding="utf-8")
    meta = {"语料": f"{args.corpus.name}（{len(svgs)} 张，哈希 {corpus_digest(svgs)}）",
            "代码提交": _git("rev-parse", "--short", "HEAD") + ("（工作区有未提交改动）" if _git("status", "--porcelain") else ""),
            "阈值": f"{thresholds_digest(thresholds_path)}（frozen={thresholds.status.frozen}）",
            "生成时间": time.strftime("%Y-%m-%d %H:%M:%S")}
    report = write_report(out, rows, checks, result, meta)
    logger.info("%s -> %s", result, report)
    return EXIT[result]


if __name__ == "__main__":
    raise SystemExit(main())
