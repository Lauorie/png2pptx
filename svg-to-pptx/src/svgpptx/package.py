"""Repair and inspect the PPTX packages written by svg2ooxml.

svg2ooxml 0.8.2 as published on PyPI ships its PPTX scaffold without the
package-level ``_rels/.rels`` part (the dot-file was dropped when the release
was built), so no reader can open the result. The part is fixed boilerplate and
is added here when missing. The slide parts are passed through
``slide_fixes.fix_slide`` on the way.
"""
from __future__ import annotations

import shutil
import zipfile
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Iterable, List, Sequence

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.shapes.base import BaseShape

from .bitmap_swap import Swaps, digest
from .emu_limits import clamp_numbers
from .results import ErrorCode, Failure
from .slide_fixes import ConverterQuirks, SlideFixes, fix_slide
from .text_marks import Plan

ROOT_RELS = "_rels/.rels"
SLIDE_PREFIX = "ppt/slides/slide"
MEDIA_PREFIX = "ppt/media/"
NO_SWAPS = Swaps({})
PRESENTATION = "ppt/presentation.xml"
_REL = "http://schemas.openxmlformats.org"
ROOT_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    f'<Relationships xmlns="{_REL}/package/2006/relationships">'
    f'<Relationship Id="rId1" Type="{_REL}/officeDocument/2006/relationships/officeDocument"'
    ' Target="ppt/presentation.xml"/>'
    f'<Relationship Id="rId2" Type="{_REL}/package/2006/relationships/metadata/core-properties"'
    ' Target="docProps/core.xml"/>'
    f'<Relationship Id="rId3" Type="{_REL}/officeDocument/2006/relationships/extended-properties"'
    ' Target="docProps/app.xml"/>'
    "</Relationships>"
)


@dataclass(frozen=True)
class Repairs:
    """What ``repair_package`` changed."""

    root_rels_added: bool
    slides: SlideFixes
    values_clamped: int = 0  # out-of-range attributes brought into the schema's range (``emu_limits``)
    bitmaps_restored: int = 0  # media parts that were stand-ins and hold their original bitmap again (``bitmap_swap``)


@dataclass(frozen=True)
class SlideSummary:
    """Object counts of the first slide, groups expanded."""

    shapes: int
    pictures: int
    text_shapes: int


def read_slide(pptx_path: Path) -> bytes:
    """Return the XML of the first slide part."""
    with zipfile.ZipFile(pptx_path) as package:
        return package.read(f"{SLIDE_PREFIX}1.xml")


def repair_package(pptx_path: Path, quirks: ConverterQuirks, text_plans: Sequence[Plan] = (), swaps: Swaps = NO_SWAPS) -> Repairs:
    """Rewrite a package in place, fixing what is wrong with it.

    Args:
        pptx_path: Package to repair.
        quirks: Converter defects to correct (found once per run by a probe conversion).
        text_plans: The plan table of the text marks in the slides (``PrepareStats.text_plans``).
        swaps: The bitmaps svg2ooxml was given stand-ins for (``PrepareStats.swaps``); they replace the stand-ins.

    Raises:
        zipfile.BadZipFile: When the file is not a zip package.
    """
    temporary = pptx_path.with_name(pptx_path.name + ".repair")
    totals = {field.name: 0 for field in fields(SlideFixes)}
    values_clamped = restored = 0
    found = set()
    with zipfile.ZipFile(pptx_path) as source, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
        names = source.namelist()
        for name in names:
            data = source.read(name)
            if name.startswith(SLIDE_PREFIX) and name.endswith(".xml"):
                data, fixes = fix_slide(data, quirks, text_plans)
                for field in fields(SlideFixes):
                    totals[field.name] += getattr(fixes, field.name)
            if name == PRESENTATION or (name.startswith(SLIDE_PREFIX) and name.endswith(".xml")):
                data, clamped = clamp_numbers(data)  # last: whatever the fixes above wrote is brought into range too
                values_clamped += clamped
            if swaps and name.startswith(MEDIA_PREFIX):
                original = swaps.originals.get(digest(data))
                if original is not None:
                    found.add(digest(data))
                    data, restored = original, restored + 1
                    target.writestr(name, data, zipfile.ZIP_STORED)  # a PNG or JPEG: compressing it again gains nothing
                    continue
            target.writestr(name, data)
        missing_rels = ROOT_RELS not in names
        if missing_rels:
            target.writestr(ROOT_RELS, ROOT_RELS_XML)
    shutil.move(temporary, pptx_path)
    if swaps and len(found) < len(swaps.originals):
        raise Failure(ErrorCode.CONVERSION_FAILED, f"{len(swaps.originals) - len(found)} of {len(swaps.originals)} large pictures "
                                                   f"did not come out of svg2ooxml as they went in")
    return Repairs(root_rels_added=missing_rels, slides=SlideFixes(**totals), values_clamped=values_clamped, bitmaps_restored=restored)


def _walk(shapes: Iterable[BaseShape]) -> List[BaseShape]:
    """Flatten a shape tree, descending into groups."""
    flat: List[BaseShape] = []
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            flat.extend(_walk(shape.shapes))
        else:
            flat.append(shape)
    return flat


def summarize(pptx_path: Path) -> SlideSummary:
    """Open a package with python-pptx and count what is on its first slide.

    Opening doubles as a validity check: a package python-pptx cannot read raises here.
    """
    slide = Presentation(str(pptx_path)).slides[0]
    flat = _walk(slide.shapes)
    pictures = sum(1 for shape in flat if shape.shape_type == MSO_SHAPE_TYPE.PICTURE)
    texts = sum(1 for shape in flat if shape.has_text_frame and shape.text_frame.text.strip())
    return SlideSummary(shapes=len(flat), pictures=pictures, text_shapes=texts)
