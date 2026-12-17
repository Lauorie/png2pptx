"""Render converted PPTX files with LibreOffice and compare each with a reference picture.

Usage: svgpptx-check OUT_DIR [--reference-dirs render preview]

Reads OUT_DIR/pptx/*.pptx, writes OUT_DIR/pptx_render/<name>.png, a side-by-side
sheet OUT_DIR/pptx_compare/<name>.png (reference left, PPTX right) and one line per
file in OUT_DIR/pptx_render_scores.jsonl. The reference is the first existing
OUT_DIR/<reference dir>/<name>.png. The score only flags gross breakage: the two
pictures come from different renderers, so fonts and anti-aliasing always differ.
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageStat

logger = logging.getLogger(__name__)
SHEET_HEIGHT = 700
SCORE_WIDTH = 600
LABEL = 22


def render_all(pptx_files: Sequence[Path], target_dir: Path, timeout: int) -> None:
    """Rasterise the first slide of every package in one LibreOffice run.

    Raises:
        subprocess.CalledProcessError: When LibreOffice exits with an error.
        subprocess.TimeoutExpired: When LibreOffice does not finish in time.
    """
    with tempfile.TemporaryDirectory(prefix="lo_profile_") as profile:
        command = ["nice", "-n", "10", "soffice", "--headless", f"-env:UserInstallation=file://{profile}",
                   "--convert-to", "png", "--outdir", str(target_dir), *[str(p) for p in pptx_files]]
        subprocess.run(command, check=True, capture_output=True, timeout=timeout)


def flatten(path: Path) -> Image.Image:
    """Load a picture as RGB on a white background."""
    image = Image.open(path).convert("RGBA")
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.split()[3])
    return flat


def similarity(reference: Image.Image, rendered: Image.Image) -> float:
    """1 minus the mean absolute grey difference after scaling both to a common size."""
    size = (SCORE_WIDTH, max(1, round(reference.height * SCORE_WIDTH / reference.width)))
    a = reference.convert("L").resize(size, Image.LANCZOS)
    b = rendered.convert("L").resize(size, Image.LANCZOS)
    return round(1.0 - ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255.0, 4)


def sheet(name: str, reference: Image.Image, rendered: Image.Image, target: Path) -> None:
    """Write the side-by-side picture used for eyeballing."""
    panels: List[Image.Image] = []
    for label, image in (("REFERENCE", reference), ("PPTX (LibreOffice)", rendered)):
        scaled = image.resize((round(image.width * SHEET_HEIGHT / image.height), SHEET_HEIGHT), Image.LANCZOS)
        panel = Image.new("RGB", (scaled.width, SHEET_HEIGHT + LABEL), "white")
        ImageDraw.Draw(panel).text((6, 4), f"{name} {label}", fill="black")
        panel.paste(scaled, (0, LABEL))
        panels.append(panel)
    out = Image.new("RGB", (sum(p.width for p in panels) + 12, SHEET_HEIGHT + LABEL), "white")
    out.paste(panels[0], (0, 0))
    out.paste(panels[1], (panels[0].width + 12, 0))
    out.save(target)


def find_reference(out: Path, name: str, reference_dirs: Sequence[str]) -> Optional[Path]:
    """First existing reference picture for a file name."""
    for directory in reference_dirs:
        candidate = out / directory / f"{name}.png"
        if candidate.is_file():
            return candidate
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="output directory of the svgpptx command")
    parser.add_argument("--reference-dirs", nargs="+", default=["render", "preview"],
                        help="sub-directories of OUT_DIR searched for <name>.png, in order")
    parser.add_argument("--timeout", type=int, default=900, help="seconds allowed for the LibreOffice run")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    render_dir, compare_dir = args.out / "pptx_render", args.out / "pptx_compare"
    for directory in (render_dir, compare_dir):
        directory.mkdir(exist_ok=True)
    pptx_files = sorted((args.out / "pptx").glob("*.pptx"))
    if not pptx_files:
        raise SystemExit(f"no PPTX files in {args.out / 'pptx'}")
    render_all(pptx_files, render_dir, args.timeout)

    missing = 0
    with (args.out / "pptx_render_scores.jsonl").open("w", encoding="utf-8") as log:
        for pptx in pptx_files:
            rendered_path = render_dir / f"{pptx.stem}.png"
            row = {"name": pptx.stem, "rendered": rendered_path.is_file(), "similarity": None}
            if not rendered_path.is_file():
                missing += 1
                logger.error("%s NOT RENDERED by LibreOffice", pptx.stem)
            else:
                reference_path = find_reference(args.out, pptx.stem, args.reference_dirs)
                if reference_path is not None:
                    reference, rendered = flatten(reference_path), flatten(rendered_path)
                    row["similarity"] = similarity(reference, rendered)
                    sheet(pptx.stem, reference, rendered, compare_dir / f"{pptx.stem}.png")
                logger.info("%s rendered, similarity %s", pptx.stem, row["similarity"])
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
    raise SystemExit(1 if missing else 0)


if __name__ == "__main__":
    main()
