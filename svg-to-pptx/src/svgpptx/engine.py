"""One conversion from the SVG bytes to a finished package beside the target; runs wherever it is called.

``Converter`` calls an ``Engine`` either in a worker process (``worker``, the default) or directly
(``IsolationConfig(enabled=False)``). The engine never touches the target itself: it writes the package to the
``partial`` path it is given (a file in a private folder), and the caller moves that into place (``placing``).
It checks the size and the markup of the bytes it is given itself: whatever was checked before, on whatever
copy, these are the bytes that are converted.
"""
from __future__ import annotations

import logging
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Tuple, Type

from svg2ooxml.common.boundary_types import DEFAULT_MAX_XML_BYTES
from svg2ooxml.core.pptx_exporter import SvgToPptxExporter

from .bitmaps import BitmapConfig
from .canvas import NothingToDrawError
from .complexity import TooComplexError
from .config import ConverterConfig
from .external_resources import private_font_cache
from .lenient import InvalidSvgError
from .nesting import NestingTooDeepError
from .package import read_slide, repair_package, summarize
from .precheck import markup_refusal
from .prepare import PrepareStats, prepare_svg
from .results import ConversionWarning, ErrorCode, Failure
from .slide_fixes import PROBE_SVG, ConverterQuirks, detect_quirks

logger = logging.getLogger(__name__)

POLICY_OVERRIDES: Mapping[str, Mapping[str, Any]] = MappingProxyType({
    # With Pillow installed the default normalisation drops the alpha channel of embedded bitmaps.
    "image": {"colorspace_normalization": "skip"},
    # The default simplification refits any path of 16+ segments with a 1-1.5px tolerance, which wrecks
    # small icons, and snaps near-matches to preset shapes within 2px. Keep the geometry as drawn.
    "geometry": {"simplify_paths": False, "detect_preset_shapes": False},
})
REFUSALS: Tuple[Tuple[Type[Exception], ErrorCode], ...] = (
    (InvalidSvgError, ErrorCode.INVALID_SVG), (TooComplexError, ErrorCode.TOO_COMPLEX),
    (NothingToDrawError, ErrorCode.EMPTY_SVG), (NestingTooDeepError, ErrorCode.NESTING_TOO_DEEP),
)


def side_files(partial: Path) -> Tuple[Path, ...]:
    """Everything a conversion may leave beside its target: the package, svg2ooxml's trace and the repair copy."""
    return partial, partial.with_suffix(".trace.json"), partial.with_name(partial.name + ".repair")


def warnings_of(stats: PrepareStats) -> List[ConversionWarning]:
    """The warnings a prepared SVG gives rise to."""
    found: List[ConversionWarning] = []
    if stats.xml_recovered:
        found.append(ConversionWarning.XML_RECOVERED)
    if stats.bitmaps.external_dropped:
        found.append(ConversionWarning.EXTERNAL_IMAGES_DROPPED)
    if stats.bitmaps.unreadable:
        found.append(ConversionWarning.UNREADABLE_BITMAPS)
    if stats.paths_truncated or stats.shapes_invalid or stats.transforms_ignored or stats.numbers_invalid:
        found.append(ConversionWarning.INVALID_GEOMETRY)
    if stats.text_clipped:
        found.append(ConversionWarning.TEXT_CLIPPED)
    if stats.unsupported:
        found.append(ConversionWarning.UNSUPPORTED_FEATURE)
    return found


class Engine:
    """Prepares, converts, repairs and checks SVG documents; not thread-safe (svg2ooxml's exporter is not known to be)."""

    def __init__(self, config: ConverterConfig) -> None:
        self._config = config
        self._bitmaps = BitmapConfig(pixels_per_unit=config.pixels_per_unit, jpeg_quality=config.jpeg_quality)
        self._exporter = SvgToPptxExporter()
        self._quirks = self._probe()

    @property
    def quirks(self) -> ConverterQuirks:
        """The defects found in the installed svg2ooxml (all True for 0.8.2)."""
        return self._quirks

    def _probe(self) -> ConverterQuirks:
        """Convert a probe SVG and see which defects the installed converter has."""
        with tempfile.TemporaryDirectory(prefix="svgpptx_probe_") as folder:
            probe = Path(folder) / "probe.pptx"
            self._exporter.convert_string(PROBE_SVG, probe)
            return detect_quirks(read_slide(probe))

    def convert(self, data: bytes, partial: Path, label: str) -> Dict[str, Any]:
        """Convert SVG bytes into a package at ``partial``.

        Args:
            data: The SVG document as stored (UTF-8, a byte order mark is accepted).
            partial: Where the finished package is written; must not exist. Nothing is left there on failure.
            label: What error messages and svg2ooxml's diagnostics call the document.

        Returns:
            ``{"ok": True, "warnings": [...], "stats": {...}}`` or ``{"ok": False, "code": ..., "message": ...}``;
            plain JSON-able values only. Never raises for a bad document.
        """
        try:
            try:
                stats, warnings = self._convert(data, partial, label)
            except MemoryError as error:
                raise Failure(ErrorCode.OUT_OF_MEMORY, "the conversion ran out of memory") from error
        except Failure as failure:
            for leftover in side_files(partial):
                leftover.unlink(missing_ok=True)
            return failure.outcome()
        return {"ok": True, "warnings": [warning.value for warning in warnings], "stats": stats}

    def _prepare(self, data: bytes, label: str) -> Tuple[str, PrepareStats]:
        if len(data) > self._config.max_svg_bytes:
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is {len(data)} bytes, over the limit of {self._config.max_svg_bytes} (max_svg_bytes)")
        refusal = markup_refusal((data,), self._config.limits.max_markup_bytes)
        if refusal is not None:
            raise refusal
        try:
            svg_text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise Failure(ErrorCode.NOT_UTF8, f"{label} is not UTF-8 text: {error}") from error
        if not svg_text.strip():
            raise Failure(ErrorCode.EMPTY_SVG, "the SVG is empty")
        try:
            prepared, stats = prepare_svg(svg_text, self._bitmaps, self._config.limits)
        except tuple(kind for kind, _ in REFUSALS) as error:
            code = next(code for kind, code in REFUSALS if isinstance(error, kind))
            raise Failure(code, str(error)) from error
        except MemoryError:
            raise
        except Exception as error:  # noqa: BLE001 - whatever a hostile document triggers must become a result
            raise Failure(ErrorCode.CONVERSION_FAILED, f"preparing the SVG failed: {error!r}") from error
        if len(prepared) > DEFAULT_MAX_XML_BYTES // 4 and len(prepared.encode("utf-8")) > DEFAULT_MAX_XML_BYTES:
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is over {DEFAULT_MAX_XML_BYTES} bytes once its bitmaps are shrunk; "
                                                     "svg2ooxml refuses documents that large")
        return prepared, stats

    def _convert(self, data: bytes, partial: Path, label: str) -> Tuple[Dict[str, Any], List[ConversionWarning]]:
        """Prepare, convert, repair and check one SVG."""
        prepared, prepare_stats = self._prepare(data, label)
        try:
            partial.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except OSError as error:
            raise Failure(ErrorCode.OUTPUT_NOT_WRITABLE, f"cannot write to {partial.parent}: {error}") from error
        try:
            with private_font_cache():  # svg2ooxml caches embedded fonts under ~/.cache otherwise
                self._exporter.convert_string(prepared, partial, source_path=label, policy_overrides=dict(POLICY_OVERRIDES))
            repairs = repair_package(partial, self._quirks, prepare_stats.text_plans, prepare_stats.swaps)
            summary = summarize(partial)
            if summary.shapes == 0 and prepare_stats.drawn:
                raise Failure(ErrorCode.CONVERSION_FAILED, f"svg2ooxml wrote an empty slide for a document that draws "
                                                           f"{prepare_stats.drawn} pictures and texts")
            if summary.shapes == 0:
                raise Failure(ErrorCode.EMPTY_SVG, "the SVG has nothing to draw (empty, truncated or only definitions)")
            size = partial.stat().st_size
        except (Failure, MemoryError):
            raise
        except OSError as error:
            raise Failure(ErrorCode.OUTPUT_NOT_WRITABLE, f"cannot write {partial}: {error}") from error
        except Exception as error:  # noqa: BLE001 - svg2ooxml raises many kinds of errors; all become a result
            raise Failure(ErrorCode.CONVERSION_FAILED, repr(error)) from error
        finally:
            for leftover in side_files(partial)[1:]:
                leftover.unlink(missing_ok=True)  # the trace is svg2ooxml's debug output, written beside its file
        bitmaps = asdict(prepare_stats.bitmaps)
        stats: Dict[str, Any] = {
            "svg_bytes": prepare_stats.bytes_before, "prepared_bytes": prepare_stats.bytes_after, "pptx_bytes": size,
            "images": bitmaps["images"], "images_cropped": bitmaps["cropped"], "images_shrunk": bitmaps["shrunk"],
            "image_uses_inlined": bitmaps["uses_inlined"], "images_baked": bitmaps["baked"],
            "images_external_dropped": bitmaps["external_dropped"], "images_unreadable": bitmaps["unreadable"],
            "css_styled": prepare_stats.css_styled, "markers_inherited": prepare_stats.markers_inherited,
            "texts_split": prepare_stats.texts_split, "texts_rotation_tagged": prepare_stats.texts_rotated,
            "script_runs_marked": prepare_stats.script_runs, "xml_recovered": prepare_stats.xml_recovered,
            "unsupported": list(prepare_stats.unsupported), "text_clipped": prepare_stats.text_clipped,
            "shapes_removed": prepare_stats.shapes_removed, "paths_truncated": prepare_stats.paths_truncated,
            "geometry_rewritten": prepare_stats.geometry_rewritten, "rects_as_paths": prepare_stats.rects_as_paths,
            "transforms_rewritten": prepare_stats.transforms_rewritten, "transforms_ignored": prepare_stats.transforms_ignored,
            "external_fonts_dropped": prepare_stats.external_dropped, "groups_collapsed": prepare_stats.groups_collapsed,
            "numbers_invalid": prepare_stats.numbers_invalid, "numbers_clamped": prepare_stats.numbers_clamped,
            "canvas_scaled": prepare_stats.canvas_scaled, "dashes_dropped": prepare_stats.dashes_dropped,
            "values_clamped": repairs.values_clamped, "shapes_invalid": prepare_stats.shapes_invalid,
            "unsupported_check_errors": prepare_stats.unsupported_check_errors,
            "bitmaps_restored": repairs.bitmaps_restored, "root_rels_added": repairs.root_rels_added, **asdict(repairs.slides), **asdict(summary),
        }
        return stats, warnings_of(prepare_stats)
