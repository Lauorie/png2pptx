"""Score finished slides against their originals, for any set of images and any number of variants.

python -m svgrefine.evaluate RUN_DIR --variant NAME=PPTX_DIR [--variant ...] [--config FILE]

Per slide: fidelity of the LibreOffice rendering to the padded original (the same standard the refiner holds
every part to, each place judged as the refiner's slide check judges it: share reproduced, largest flaw, whether
it passes), the share of the slide that is bitmap, how many objects there are, and how much of the slide the
largest top-level object spans (what one click selects). Writes RUN_DIR/eval/{slides.csv,summary.json}.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import shutil
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import numpy as np
from lxml import etree
from PIL import Image

from .config import DEFAULT, Fidelity, load as load_config
from .deliver import render
from .fidelity import flaws
from .svgdoc import Renderer, canvas_of, load as load_svg, local
from .verify import reproduced

logger = logging.getLogger(__name__)
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
OBJECTS = {"sp", "grpSp", "pic", "graphicFrame", "cxnSp"}


def structure(pptx: Path) -> Dict[str, float]:
    with zipfile.ZipFile(pptx) as z:
        slide = etree.fromstring(z.read("ppt/slides/slide1.xml"))
        pres = etree.fromstring(z.read("ppt/presentation.xml"))
    size = pres.find(f"{P}sldSz")
    area = float(size.get("cx")) * float(size.get("cy"))
    tree = slide.find(f"{P}cSld/{P}spTree")

    def extent(node) -> float:
        ext = node.find(f"./*/{A}xfrm/{A}ext")
        return float(ext.get("cx")) * float(ext.get("cy")) / area if ext is not None else 0.0

    top = [c for c in tree if etree.QName(c).localname in OBJECTS]
    pics = list(tree.iter(f"{P}pic"))
    leaves = [n for n in tree.iter() if isinstance(n.tag, str) and etree.QName(n).localname in OBJECTS - {"grpSp"}]
    return {"objects": len(leaves), "top_level": len(top), "pictures": len(pics),
            "picture_share": round(min(1.0, sum(extent(p) for p in pics)), 3),
            "largest_top": round(max((extent(c) for c in top), default=0.0), 3)}


def raster_area(svg: Path, size: Tuple[int, int]) -> np.ndarray:
    """Where the model's SVG paints rasters: the part of the slide the refiner rebuilds."""
    root = load_svg(svg)
    renderer = Renderer(root, canvas_of(root, size))
    images = [i for i, el in enumerate(renderer.drawn) if local(el) == "image"]
    if not images:
        return np.zeros((size[1], size[0]), bool)
    return renderer.render(images)[:, :, 3] > 127


def coarse_areas(path: Path) -> Dict[float, np.ndarray]:
    """Where the refiner judged kept elements at a coarser scale (text, strokes, dashes), if it recorded it."""
    if not path.exists():
        return {}
    with np.load(path) as saved:
        return {float(k): saved[k] for k in saved.files}


def _judged(ok: np.ndarray, mask: np.ndarray, standard: Fidelity) -> Tuple[float, int]:
    h, w = mask.shape
    vh, vw = ok.shape
    view = mask[np.ix_(np.arange(vh) * h // vh, np.arange(vw) * w // vw)]
    _, areas = flaws(~ok & view)
    return float(ok[view].mean()) if view.any() else 1.0, int(areas[1:].max()) if len(areas) > 1 else 0


def fidelity(png: Path, original: np.ndarray, rasters: np.ndarray, standard: Fidelity,
             coarse: Dict[float, np.ndarray]) -> Dict[str, float]:
    """Judged as the refiner judges a slide: each place by the standard for what is drawn there."""
    seen = np.asarray(Image.open(png).convert("RGB"))
    seen = cv2.resize(seen, (original.shape[1], original.shape[0]), interpolation=cv2.INTER_AREA)
    ok = reproduced(seen, original, standard, coarse)
    share, flaw = _judged(ok, np.ones(original.shape[:2], bool), standard)
    passes = share >= standard.min_share and flaw <= standard.max_flaw_px
    out = {"fidelity": round(share, 4), "flaw": flaw, "passes": int(passes),
           "raster_share": round(float(rasters.mean()), 3)}
    if rasters.any():
        share, flaw = _judged(ok, rasters, standard)
        out.update(raster_fidelity=round(share, 4), raster_flaw=flaw,
                   raster_passes=int(share >= standard.min_share and flaw <= standard.max_flaw_px))
    return out


def summarise(rows: List[dict]) -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {}
    for variant in sorted({r["variant"] for r in rows}):
        mine = [r for r in rows if r["variant"] == variant]
        with_rasters = [r for r in mine if "raster_fidelity" in r]
        out[variant] = {"slides": len(mine),
                        "passing": sum(r["passes"] for r in mine),
                        "slides_with_rasters": len(with_rasters),
                        "rasters_passing": sum(r["raster_passes"] for r in with_rasters),
                        "raster_fidelity_mean": round(float(np.mean([r["raster_fidelity"] for r in with_rasters])), 4)
                        if with_rasters else None,
                        **{f"{k}_mean": round(float(np.mean([r[k] for r in mine])), 4) for k in
                           ("fidelity", "flaw", "picture_share", "objects", "largest_top")},
                        "fidelity_min": round(min(r["fidelity"] for r in mine), 4),
                        "worst": min(mine, key=lambda r: r["fidelity"])["name"]}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path)
    ap.add_argument("--variant", action="append", required=True, help="NAME=DIR of NAME.pptx decks")
    ap.add_argument("--config", type=Path, default=DEFAULT)
    ap.add_argument("--render-timeout", type=int, default=600)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if not shutil.which("soffice"):
        raise SystemExit("soffice (LibreOffice) is needed to render the slides")
    standard = load_config(args.config).fidelity
    rows, rasters = [], {}
    for spec in args.variant:
        variant, folder = spec.split("=", 1)
        for pptx in sorted(Path(folder).glob("*.pptx")):
            original = np.asarray(Image.open(args.run / "padded" / f"{pptx.stem}.png").convert("RGB"))
            if pptx.stem not in rasters:
                rasters[pptx.stem] = raster_area(args.run / "model" / "svg" / f"{pptx.stem}.svg",
                                                 (original.shape[1], original.shape[0]))
            png = render(pptx, args.run / "eval" / "render" / variant, args.render_timeout)
            coarse = coarse_areas(args.run / "refined" / pptx.stem / "coarse.npz")
            rows.append({"variant": variant, "name": pptx.stem,
                         **fidelity(png, original, rasters[pptx.stem], standard, coarse), **structure(pptx)})
            logger.info("%s", rows[-1])
    out = args.run / "eval"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "slides.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)
    summary = summarise(rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
