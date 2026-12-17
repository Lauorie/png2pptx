"""Refine model SVGs against their padded originals.

python -m svgrefine.pipeline RUN_DIR NAME... [--config FILE]
RUN_DIR holds padded/NAME.png, padded/NAME.pad.json and model/svg/NAME.svg; results go to RUN_DIR/refined/NAME/.
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import time
from pathlib import Path
from typing import Dict

import numpy as np
from lxml import etree
from PIL import Image

from .build import assemble
from .dashes import dashed_lines
from .config import DEFAULT, Config, load as load_config
from .deliver import delivered
from .fonts import content_of
from .names import name_regions
from .labelstyle import agreed_styles
from .overlays import clean_plate, decide
from .partition import partition
from .photos import photographs, pictures_of
from .reading import located, reader, repeated
from .lines import straight_lines
from .shadegrounds import gradient_footprints, shaded_grounds, stacked
from .regions import fill_regions, line_regions, rebuild
from .scene import analyse, content, grounds
from .segment import segmenter
from .svgdoc import Renderer, canvas_of, load, local, over_one_raster
from .verify import check, render_slide

logger = logging.getLogger(__name__)


def refine(run: Path, name: str, cfg: Config) -> Dict:
    started = time.monotonic()
    out = run / "refined" / name
    out.mkdir(parents=True, exist_ok=True)
    original = np.asarray(Image.open(run / "padded" / f"{name}.png").convert("RGB"))
    padding = tuple(json.loads((run / "padded" / f"{name}.pad.json").read_text())["colour"])
    root = load(run / "model" / "svg" / f"{name}.svg")
    over_one_raster(root, (original.shape[1], original.shape[0]), padding)
    renderer = Renderer(root, canvas_of(root, (original.shape[1], original.shape[0])))
    scene = analyse(original, padding, renderer, cfg)
    report: Dict = {"name": name, "images": len(scene.images), "raster_share": round(float(scene.raster.mean()), 3)}

    lines = reader(cfg.reader.kind)(cfg.reader.params, original)
    texts = {i: (content_of(renderer.drawn[i]), scene.boxes[i]) for i in scene.boxes if local(renderer.drawn[i]) == "text"}
    hints = located(lines, texts, original.shape[:2], cfg.reader)
    ghosts = repeated(texts, hints)
    if ghosts:
        for i in ghosts:
            renderer.drawn[i].getparent().remove(renderer.drawn[i])
        renderer = Renderer(root, canvas_of(root, (original.shape[1], original.shape[0])))
        scene = analyse(original, padding, renderer, cfg)
        texts = {i: (content_of(renderer.drawn[i]), scene.boxes[i]) for i in scene.boxes if local(renderer.drawn[i]) == "text"}
        hints = located(lines, texts, original.shape[:2], cfg.reader)
    report["reader"] = {"lines": len(lines), "labels": len(texts), "located": len(hints), "repeated": len(ghosts)}
    plan = decide(scene, cfg, hints)
    styles, usual_weight = agreed_styles(plan.decisions, cfg.fidelity, cfg.glyphs)
    if styles:
        plan = decide(scene, cfg, hints, styles, usual_weight)
    report["usual_weight"] = round(usual_weight, 3)
    report["styles"] = {v: sum(1 for s in styles.values() if s == v) for v in sorted(set(styles.values()))}
    clean = clean_plate(scene, plan, cfg)
    Image.fromarray(clean).save(out / "clean.png")
    # Photographs first: what is one is neither ground, line nor drawing.
    shots = photographs(segmenter(cfg.photos.kind)(cfg.photos.params, run / "padded" / f"{name}.png", out / "photos"),
                        scene.raster, cfg.photos)
    drawn = scene.raster & (shots == 0)
    # Shaded grounds first: of an area shaded from one colour to another, a flat ground would take a strip.
    # Off for now: lines found over a shaded ground come out too wide and too pale (image9, dev, 2026-12-17).
    guesses = gradient_footprints(scene, cfg.shading.min_area) if cfg.shading.grounds else []
    shades, ramps, shaded_under = shaded_grounds(clean, scene.under, drawn & cfg.shading.grounds, guesses,
                                                 cfg.content_faint_distance, cfg.content_faint_area, cfg.fidelity,
                                                 cfg.shading)
    fills, colours, under = grounds(clean, shaded_under, drawn, cfg.content_faint_distance, cfg.content_distance,
                                   cfg.content_faint_area, cfg.content_faint_seed, cfg.content_faint_depth, cfg.fidelity)
    fills, colours, under = stacked(clean, shades, ramps, shaded_under, fills, colours, under, cfg.content_faint_distance)
    strokes, lined = straight_lines(clean, under, drawn, cfg.content_distance, cfg.lines, cfg.fidelity)
    dashed, dotted = dashed_lines(clean, under, drawn, lined, cfg.content_distance, cfg.lines, cfg.fidelity)
    strokes, lined = strokes + dashed, lined | dotted
    plate = clean.copy()
    plate[lined] = under[lined]          # what is left to trace: the lines are drawn as strokes
    todo = content(plate, under, drawn, cfg.content_distance, cfg.content_min_area) & ~plan.hidden
    labels, regions = np.zeros(scene.raster.shape, np.int32), {}
    if todo.any():
        masks = segmenter(cfg.segmenter.kind)(cfg.segmenter.params, out / "clean.png", out / "segments")
        labels, regions = partition(todo, plate, masks, cfg.partition)
    fill_regions(fills, colours, labels, regions)
    line_regions(strokes, labels, regions)
    written = sum(1 for d in plan.decisions.values() if d.is_text) + int(shots.max())
    parts, pictures = rebuild(plate, under, scene, labels, regions, written, cfg)
    pictures += pictures_of(shots, clean, scene.images[0])
    region_names = name_regions(labels, regions, scene, plan, cfg.naming)
    background = "%02X%02X%02X" % padding   # what the rebuilt parts leave transparent showed this colour
    refined, names = assemble(scene, plan, regions, parts, pictures, region_names, background)
    verdict = check(render_slide(refined, scene), scene, labels, parts, cfg.fidelity, plan.coarse)
    report["slide_check"] = verdict.summary
    # The slide as delivered is drawn and judged for the record only: nothing on it is turned into pixels for
    # looking a little unlike the original (see regions.trace_region and overlays.decide).
    try:
        shown = delivered(refined, names, (original.shape[1], original.shape[0]), cfg.converter)
        report["delivered_check"] = check(shown, scene, labels, parts, cfg.fidelity, plan.coarse).summary
    except (subprocess.SubprocessError, OSError) as e:
        logger.error("%s: the delivered slide could not be made or drawn: %s", name, e)
        report["delivered_check"] = {"error": str(e)[-500:]}

    (out / f"{name}.svg").write_bytes(etree.tostring(refined, xml_declaration=True, encoding="UTF-8"))
    (out / f"{name}.names.json").write_text(json.dumps(names, ensure_ascii=False, indent=1))
    preview(labels, out / "regions.png")
    # Where kept elements are seen at a coarser scale: the evaluation judges those places the same way.
    np.savez_compressed(out / "coarse.npz", **{f"{blur:g}": area for blur, area in plan.coarse.items()})
    picture_px = sum(int((p.rgba[:, :, 3] > 0).sum()) for p in pictures if p.image >= 0)
    report.update(
        elements={group: {a: sum(plan.decisions[i].action == a for i in members) for a in ("keep", "refit", "drop")}
                  for group, members in (("over_rasters", scene.overlays), ("elsewhere", scene.vectors))},
        texts={a: sum(1 for d in plan.decisions.values() if d.is_text and d.action == a) for a in ("keep", "refit", "drop")},
        patches={"traced": sum(1 for p in parts.values() if p.image == -1 and p.paths),
                 "pixels": sum(1 for p in pictures if p.image == -1)},
        coarser=sum(1 for r in regions.values() if r.get("coarser")),
        regions=len(regions), lines=len(strokes), dashed=len(dashed), arrowheads=sum(len(line.heads) for line in strokes), photographs=int(shots.max()), traced=sum(1 for p in parts.values() if p.paths and p.image >= 0),
        paths=sum(len(p.paths) for p in parts.values()), pictures=sum(1 for p in pictures if p.image >= 0),
        picture_share_of_raster=round(picture_px / max(1, int(scene.raster.sum())), 3),
        named=sorted({names[f"r{k}"] for k in region_names if f"r{k}" in names}),
        decisions={i: {"action": d.action, "text": d.label[:40], "score": d.score, "variant": d.variant,
                       "box": [int(v) for v in d.box] if d.box else None} for i, d in plan.decisions.items()},
        attempts={k: {"kind": r["kind"], "area": r["area"], "tried": r["attempts"]} for k, r in regions.items()
                  if "attempts" in r},
        failed_regions={k: r["failed"] for k, r in regions.items() if "failed" in r},
        seconds=round(time.monotonic() - started, 1))
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    logger.info("%s: %s", name, {k: v for k, v in report.items() if k not in {"decisions", "failed_regions", "named", "attempts"}})
    return report


def preview(labels: np.ndarray, path: Path) -> None:
    rng = np.random.default_rng(0)
    colours = rng.integers(40, 255, size=(int(labels.max()) + 1, 3)).astype(np.uint8)
    colours[0] = 255
    Image.fromarray(colours[labels]).save(path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path)
    ap.add_argument("names", nargs="+")
    ap.add_argument("--config", type=Path, default=DEFAULT, help="JSON with every tunable (default: the packaged one)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    cfg = load_config(args.config)
    for name in args.names:
        try:
            refine(args.run, name, cfg)
        except Exception:
            logger.exception("%s failed", name)


if __name__ == "__main__":
    main()
