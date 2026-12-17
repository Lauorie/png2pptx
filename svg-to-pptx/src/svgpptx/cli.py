"""Convert SVG files into editable PPTX files (one slide each).

Writes OUT_DIR/pptx/<name>.pptx and appends one JSON line per file to
OUT_DIR/pptx_records.jsonl. Files whose PPTX already exists are skipped unless
--force is given.

Exit status: 0 when every file converted, 1 when at least one failed (the
others are still converted), 2 when no SVG file was found.
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from . import __version__
from .api import Converter, ConverterConfig, IsolationConfig

logger = logging.getLogger(__name__)
EXIT_OK, EXIT_SOME_FAILED, EXIT_NO_INPUT = 0, 1, 2


def collect(inputs: Iterable[Path]) -> List[Path]:
    """Expand the command-line inputs into a list of SVG files (directories are not searched recursively)."""
    found: List[Path] = []
    for item in inputs:
        if item.is_dir():
            found.extend(sorted(item.glob("*.svg")))
        elif item.suffix.lower() == ".svg" and item.is_file():
            found.append(item)
        else:
            logger.warning("skipped (not an SVG file or directory): %s", item)
    return found


def build_parser() -> argparse.ArgumentParser:
    """The command-line interface."""
    defaults = ConverterConfig()
    parser = argparse.ArgumentParser(prog="svgpptx", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="output directory")
    parser.add_argument("inputs", type=Path, nargs="+", help="SVG files or directories containing them")
    parser.add_argument("--force", action="store_true", help="reconvert files whose PPTX already exists")
    parser.add_argument("--pixels-per-unit", type=float, default=defaults.pixels_per_unit,
                        help="embedded bitmap pixels kept per SVG user unit of display size (default %(default)s)")
    parser.add_argument("--max-svg-mb", type=float, default=defaults.max_svg_bytes / 2**20,
                        help="refuse SVG files larger than this many MiB (default %(default)g)")
    parser.add_argument("--timeout-seconds", type=float, default=defaults.isolation.deadline_seconds,
                        help="stop a conversion that runs longer than this (default %(default)g)")
    parser.add_argument("--memory-mb", type=float, default=defaults.isolation.memory_bytes / 2**20,
                        help="stop a conversion that needs more than this many MiB (default %(default)g)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Run the command line; ends the process with the exit status described in the module docstring."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("svg2ooxml").setLevel(logging.ERROR)

    sources = collect(args.inputs)
    if not sources:
        logger.error("no SVG file found in: %s", ", ".join(str(item) for item in args.inputs))
        raise SystemExit(EXIT_NO_INPUT)
    pptx_dir = args.out / "pptx"
    pptx_dir.mkdir(parents=True, exist_ok=True)
    isolation = IsolationConfig(workers=1, deadline_seconds=args.timeout_seconds, memory_bytes=int(args.memory_mb * 2**20))
    config = ConverterConfig(pixels_per_unit=args.pixels_per_unit, max_svg_bytes=int(args.max_svg_mb * 2**20), isolation=isolation)
    done = failed = skipped = 0
    with Converter(config) as converter, (args.out / "pptx_records.jsonl").open("a", encoding="utf-8") as log:
        logger.info("svgpptx %s, %s", __version__, converter.quirks)
        for svg in sources:
            target = pptx_dir / f"{svg.stem}.pptx"
            if target.exists() and not args.force:
                skipped += 1
                continue
            result = converter.convert_file(svg, target)
            log.write(json.dumps(result.to_record(), ensure_ascii=False) + "\n")
            log.flush()
            done += result.ok
            failed += not result.ok
    logger.info("converted %d, failed %d, skipped %d -> %s", done, failed, skipped, pptx_dir)
    raise SystemExit(EXIT_SOME_FAILED if failed else EXIT_OK)
