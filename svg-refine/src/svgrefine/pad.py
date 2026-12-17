"""Pad a figure to the supported aspect ratio that needs the least added area, so the model's canvas and the
original share one coordinate system (the model otherwise redraws content into its own ratio, shifted)."""
from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

PAPER = (255, 255, 255)
RATIOS: Dict[str, float] = {"1:1": 1.0, "2:3": 2 / 3, "3:2": 3 / 2, "3:4": 3 / 4, "4:3": 4 / 3, "4:5": 4 / 5,
                            "5:4": 5 / 4, "9:16": 9 / 16, "16:9": 16 / 9, "21:9": 21 / 9, "1:4": 1 / 4,
                            "4:1": 4.0, "1:8": 1 / 8, "8:1": 8.0}


@dataclass(frozen=True)
class Padding:
    ratio: str
    width: int          # padded size
    height: int
    left: int           # where the original sits inside the padded image
    top: int
    original_width: int
    original_height: int
    colour: Tuple[int, int, int]


def plan(width: int, height: int) -> Tuple[str, int, int]:
    def padded(r: float) -> Tuple[int, int]:
        return max(width, round(height * r)), max(height, round(width / r))
    name = min(RATIOS, key=lambda n: padded(RATIOS[n])[0] * padded(RATIOS[n])[1])
    return (name, *padded(RATIOS[name]))


def edge_colour_values(image: np.ndarray) -> np.ndarray:
    """The pixels of the two outermost rows and columns, one per row."""
    c = image.shape[2]
    return np.concatenate([image[:2].reshape(-1, c), image[-2:].reshape(-1, c), image[:, :2].reshape(-1, c),
                           image[:, -2:].reshape(-1, c)])


def edge_colour(rgb: np.ndarray) -> Tuple[int, int, int]:
    return tuple(int(v) for v in np.median(edge_colour_values(rgb), axis=0))


def flatten(image: Image.Image) -> np.ndarray:
    """The figure as it shows on a slide: transparent pixels show the slide's paper, not the colour stored under
    them (often black)."""
    canvas = Image.new("RGBA", image.size, PAPER + (255,))
    canvas.alpha_composite(image.convert("RGBA"))
    return np.asarray(canvas.convert("RGB"))


def pad_image(image: Image.Image) -> Tuple[Image.Image, Padding]:
    rgb = flatten(image)
    h, w = rgb.shape[:2]
    ratio, pw, ph = plan(w, h)
    alpha = np.asarray(image.convert("RGBA"))[:, :, 3:]
    # Where the figure's own edge is transparent, what lies beyond it is the slide.
    colour = PAPER if (np.asarray(edge_colour_values(alpha)) == 0).any() else edge_colour(rgb)
    left, top = (pw - w) // 2, (ph - h) // 2
    canvas = Image.new("RGB", (pw, ph), colour)
    canvas.paste(Image.fromarray(rgb), (left, top))
    return canvas, Padding(ratio, pw, ph, left, top, w, h, colour)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("images", type=Path, nargs="+")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args.out.mkdir(parents=True, exist_ok=True)
    for path in args.images:
        padded, info = pad_image(Image.open(path))
        padded.save(args.out / f"{path.stem}.png")
        (args.out / f"{path.stem}.pad.json").write_text(json.dumps(asdict(info)))
        logger.info("%s %dx%d -> %s %dx%d", path.name, info.original_width, info.original_height, info.ratio, info.width, info.height)


if __name__ == "__main__":
    main()
