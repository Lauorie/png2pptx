"""Run every per-image check over a corpus and collect the rows of the acceptance report."""
from __future__ import annotations

import hashlib
import logging
import shutil
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from svgpptx import Converter

from . import libreoffice, validate_opc, validate_sdk, validate_xsd
from .findings import Finding, ValidatorUnavailableError
from .metrics_image import ssim_report
from .metrics_text import match_boxes, spacing_report, text_recall
from .pptx_inventory import inventory
from .render_chromium import Error as ChromiumError
from .render_chromium import chromium, render_svg
from .thresholds import Thresholds

logger = logging.getLogger(__name__)


@dataclass
class ImageRow:
    """Everything measured for one SVG of the corpus."""

    name: str
    converted: bool = False
    error: Optional[str] = None
    seconds: float = 0.0
    warnings: List[str] = field(default_factory=list)
    unsupported: List[str] = field(default_factory=list)
    xsd: List[Finding] = field(default_factory=list)
    opc: List[Finding] = field(default_factory=list)
    sdk: Optional[List[Finding]] = None          # None: the validator could not run
    reference_error: Optional[str] = None
    svg_parsed_as_xml: Optional[bool] = None
    text_recall: Optional[float] = None
    spaces_checked: Optional[int] = None          # word boundaries inside single SVG lines
    spaces_glued: List[str] = field(default_factory=list)   # "left|right": the space between them is gone in the PPTX
    text_missing: List[str] = field(default_factory=list)
    svg_text_count: int = 0
    native_shapes: Optional[int] = None
    pictures: Optional[int] = None
    svg_images: Optional[int] = None             # images Chromium actually draws
    svg_images_broken: int = 0                   # images in the SVG whose data does not decode
    frame_ious: List[float] = field(default_factory=list)   # from XML frames, not from an office renderer
    lo_ssim: Optional[float] = None
    lo_tile_min: Optional[float] = None
    lo_edge_recall: Optional[float] = None
    lo_edge_precision: Optional[float] = None
    upstream_ssim: Optional[float] = None         # original PNG vs Chromium rendering of the SVG: the PNG→SVG stage
    upstream_edge_recall: Optional[float] = None
    e2e_lo_ssim: Optional[float] = None           # original PNG vs LibreOffice rendering of the PPTX
    e2e_lo_edge_recall: Optional[float] = None

    @property
    def extra_pictures(self) -> Optional[int]:
        if self.pictures is None or self.svg_images is None:
            return None
        return self.pictures - self.svg_images

    def to_record(self) -> Dict[str, Any]:
        record = asdict(self)
        record["extra_pictures"] = self.extra_pictures
        return record


def corpus_digest(svgs: Sequence[Path]) -> str:
    """A hash of the corpus content (names and bytes), first 12 hex characters."""
    digest = hashlib.sha256()
    for path in sorted(svgs, key=lambda item: item.name):
        digest.update(path.name.encode("utf-8"))
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:12]


def _convert(svgs: Sequence[Path], out: Path) -> Dict[str, ImageRow]:
    rows: Dict[str, ImageRow] = {}
    with Converter() as converter:
        for svg in svgs:
            result = converter.convert_file(svg, out / "pptx" / f"{svg.stem}.pptx")
            row = ImageRow(name=svg.stem, converted=result.ok, seconds=result.seconds,
                           error=None if result.ok else f"{result.error_code.value if result.error_code else ''}: {result.error_message}",
                           warnings=[warning.value for warning in result.warnings],
                           unsupported=list(result.stats.get("unsupported", [])) if result.ok else [])
            rows[svg.stem] = row
            logger.info("converted %s ok=%s %.1fs", svg.stem, result.ok, result.seconds)
    return rows


def _validate(rows: Dict[str, ImageRow], out: Path) -> None:
    packages = [out / "pptx" / f"{row.name}.pptx" for row in rows.values() if row.converted]
    for package in packages:
        rows[package.stem].xsd = validate_xsd.validate(package)
        rows[package.stem].opc = validate_opc.validate(package)
    try:
        for package, findings in validate_sdk.validate_many(packages).items():
            rows[package.stem].sdk = findings
    except ValidatorUnavailableError as error:
        logger.error("Open XML SDK validation not run: %s", error)


def _measure(svgs: Sequence[Path], rows: Dict[str, ImageRow], out: Path, thresholds: Thresholds,
             originals: Optional[Path]) -> None:
    for folder in ("reference", "libreoffice", "heatmaps"):
        (out / folder).mkdir(parents=True, exist_ok=True)
    rendered = libreoffice.render_all([out / "pptx" / f"{row.name}.pptx" for row in rows.values() if row.converted],
                                      out / "libreoffice")
    with chromium() as browser:
        for svg in svgs:
            row = rows[svg.stem]
            reference = out / "reference" / f"{svg.stem}.png"
            try:
                facts = render_svg(svg, reference, thresholds.ssim.long_edge_px, browser)
            except (ChromiumError, ValueError, OSError) as error:
                row.reference_error = repr(error)[:300]
                logger.error("reference render failed for %s: %r", svg.stem, error)
                continue
            row.svg_parsed_as_xml, row.svg_images, row.svg_text_count = facts.parsed_as_xml, facts.images_rendered, len(facts.texts)
            row.svg_images_broken = facts.images_broken
            original = originals / f"{svg.stem}.png" if originals is not None else None
            if original is not None and original.is_file():
                (out / "original").mkdir(exist_ok=True)
                shutil.copyfile(original, out / "original" / f"{svg.stem}.png")
                upstream = ssim_report(original, reference, thresholds)
                row.upstream_ssim, row.upstream_edge_recall = upstream.score, upstream.edge_recall
            if not row.converted:
                continue
            package = out / "pptx" / f"{svg.stem}.pptx"
            found = inventory(package)
            row.native_shapes, row.pictures = found.native_shapes, found.pictures
            recall = text_recall([fact.text for fact in facts.texts], [fact.text for fact in found.text_boxes])
            row.text_recall, row.text_missing = recall.recall, list(recall.missing[:20])
            spacing = spacing_report(facts.lines, found.paragraphs)
            row.spaces_checked, row.spaces_glued = spacing.boundaries, list(spacing.glued[:50])
            row.frame_ious = match_boxes(facts.texts, found.text_boxes)
            picture = rendered.get(package)
            if picture is not None:
                report = ssim_report(reference, picture, thresholds, out / "heatmaps" / f"{svg.stem}.png")
                row.lo_ssim, row.lo_tile_min = report.score, report.tile_min
                row.lo_edge_recall, row.lo_edge_precision = report.edge_recall, report.edge_precision
                if original is not None and original.is_file():
                    whole = ssim_report(original, picture, thresholds)
                    row.e2e_lo_ssim, row.e2e_lo_edge_recall = whole.score, whole.edge_recall
            logger.info("measured %s recall=%s ssim(LO)=%s", svg.stem, row.text_recall, row.lo_ssim)


def run_corpus(svgs: Sequence[Path], out: Path, thresholds: Thresholds, originals: Optional[Path] = None) -> List[ImageRow]:
    """Convert, validate, render and measure every SVG; artefacts go under ``out``.

    ``originals`` is a directory of ``<name>.png`` pictures the SVGs were made from, for the end-to-end figures.
    """
    (out / "pptx").mkdir(parents=True, exist_ok=True)
    rows = _convert(svgs, out)
    _validate(rows, out)
    _measure(svgs, rows, out, thresholds, originals)
    return [rows[svg.stem] for svg in svgs]


def percentile(values: Sequence[float], q: float) -> float:
    """The q-th percentile (0-100) with linear interpolation."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    return statistics.quantiles(ordered, n=100, method="inclusive")[max(0, min(98, round(q) - 1))]
