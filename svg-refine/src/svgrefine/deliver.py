"""The slide as it is delivered: the refined SVG converted to PowerPoint by svg2ooxml and drawn by LibreOffice.

The refiner judges with cairo; LibreOffice anti-aliases, joins and lays out a little differently, enough to push a
flaw the cairo check tolerated over the limit. The last check of a slide is made on this drawing.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Dict, Tuple

import cv2
import numpy as np
from lxml import etree
from PIL import Image

from .config import Converter

HERE = Path(__file__).resolve().parent
RENDER_DPI = 150
EMU_PER_INCH = 914400
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
PROJECT = HERE.parents[1]


def _without_autospace(odp: Path) -> None:
    """LibreOffice gives an imported deck its own default of extra space between Chinese and Latin characters;
    PowerPoint has no such setting and the originals show none."""
    with zipfile.ZipFile(odp) as z:
        entries = [(i, z.read(i.filename)) for i in z.infolist()]
    with zipfile.ZipFile(odp, "w") as z:
        for info, data in entries:
            if info.filename in ("styles.xml", "content.xml"):
                data = data.replace(b'text-autospace="ideograph-alpha"', b'text-autospace="none"')
            z.writestr(info, data)     # info keeps each entry's compression: mimetype stays stored, first


def render(pptx: Path, out: Path, timeout: int) -> Path:
    """The first slide of pptx drawn by LibreOffice, as out/NAME.png."""
    out.mkdir(parents=True, exist_ok=True)
    png = out / f"{pptx.stem}.png"
    # The slide's faces are drawn with the same metric-compatible files the refiner judges with.
    env = {**os.environ, "FONTCONFIG_FILE": str(HERE / "fonts.conf")}
    with tempfile.TemporaryDirectory() as profile, tempfile.TemporaryDirectory() as work:
        def soffice(kind: str, source: Path, folder: Path) -> None:
            subprocess.run(["soffice", f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", kind,
                            "--outdir", str(folder), str(source)], check=True, capture_output=True, timeout=timeout,
                           env=env)
        soffice("odp", pptx, Path(work))
        odp = Path(work) / f"{pptx.stem}.odp"
        _without_autospace(odp)
        # Pictures exported as they are: by default the PDF filter recompresses them as JPEG and lowers their
        # resolution, which the slide itself never does.
        soffice('pdf:impress_pdf_Export:{"UseLosslessCompression":{"type":"boolean","value":"true"},'
                '"ReduceImageResolution":{"type":"boolean","value":"false"}}', odp, out)
    pdf = out / f"{pptx.stem}.pdf"
    # cairo, as the refiner's judge: pdftoppm draws every picture shifted by half of its own pixel.
    subprocess.run(["pdftocairo", "-r", str(RENDER_DPI), "-png", "-singlefile", str(pdf), str(out / pptx.stem)],
                   check=True, timeout=timeout)
    pdf.unlink()
    # The page ends inside its last row and column of pixels, which the paper tints: only whole pixels are kept.
    with zipfile.ZipFile(pptx) as deck:
        slide_size = etree.fromstring(deck.read("ppt/presentation.xml")).find(f"{{{P_NS}}}sldSz")
    whole = [int(int(slide_size.get(a)) / EMU_PER_INCH * RENDER_DPI) for a in ("cx", "cy")]
    drawn = Image.open(png)
    drawn.crop((0, 0, min(whole[0], drawn.width), min(whole[1], drawn.height))).save(png)
    return png


def convert(svgs: list, out: Path, converter: Converter) -> None:
    """svg2ooxml, with the refiner's patches, in its own environment; NAME.names.json beside each SVG names groups."""
    python = Path(converter.python)
    python = python if python.is_absolute() else PROJECT / python
    subprocess.run([str(python), "-I", str(HERE / "convert.py"), str(out), *map(str, svgs),
                    "--max-path-cost", str(converter.max_path_cost), "--max-markup-bytes",
                    str(converter.max_markup_bytes), "--text-raise-em", str(converter.text_raise_em)],
                   check=True, capture_output=True, timeout=converter.timeout_s)


def delivered(refined, names: Dict[str, str], size: Tuple[int, int], converter: Converter) -> np.ndarray:
    """The refined document as the delivered slide shows it, at size (width, height)."""
    with tempfile.TemporaryDirectory() as work:
        svg = Path(work) / "slide.svg"
        svg.write_bytes(etree.tostring(refined, xml_declaration=True, encoding="UTF-8"))
        svg.with_suffix(".names.json").write_text(json.dumps(names, ensure_ascii=False))
        convert([svg], Path(work) / "pptx", converter)
        png = render(Path(work) / "pptx" / "slide.pptx", Path(work) / "png", converter.timeout_s)
        shown = np.asarray(Image.open(png).convert("RGB"))
    return cv2.resize(shown, size, interpolation=cv2.INTER_AREA)
