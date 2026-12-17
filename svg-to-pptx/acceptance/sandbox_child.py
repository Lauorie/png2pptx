"""Convert one SVG in a fresh process; used under strace by ``sandbox_trace``.

Usage: ``python -m acceptance.sandbox_child SVG TARGET``. Prints the result record as one JSON line.
Exit status 0 whenever the converter returned a result (successful or not); anything else is a crash.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from svgpptx.api import Converter


def main() -> None:
    """Run one conversion and print its record."""
    logging.disable(logging.CRITICAL)
    with Converter() as converter:  # the conversion itself runs in the converter's worker processes, which strace follows
        result = converter.convert_file(Path(sys.argv[1]), Path(sys.argv[2]))
    sys.stdout.write(json.dumps(result.to_record(), default=str) + "\n")


if __name__ == "__main__":
    main()
