"""Segmenters: name -> function(params, image, out_dir) returning a directory of masks (predictions.json) or None."""
from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from . import sam

logger = logging.getLogger(__name__)
Segment = Callable[[Mapping[str, Any], Path, Path], Optional[Path]]
SEGMENTERS: Dict[str, Segment] = {}


def register(name: str) -> Callable[[Segment], Segment]:
    def add(fn: Segment) -> Segment:
        SEGMENTERS[name] = fn
        return fn
    return add


def segmenter(name: str) -> Segment:
    if name not in SEGMENTERS:
        raise KeyError(f"unknown segmenter {name!r}; registered: {sorted(SEGMENTERS)}")
    return SEGMENTERS[name]


@register("none")
def no_masks(params: Mapping[str, Any], image: Path, out: Path) -> Optional[Path]:
    """Regions come from connected pieces of content only."""
    return None


@register("sam3-remote")
def sam3_remote(params: Mapping[str, Any], image: Path, out: Path) -> Optional[Path]:
    """SAM3 on a GPU server reached over ssh; results are reused while the image is byte-identical."""
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    stamp = out / "image.sha256"
    if stamp.exists() and stamp.read_text() == digest and (out / "out" / "predictions.json").exists():
        return out / "out"
    if out.exists():
        shutil.rmtree(out)
    remote = sam.SamRemote(params["ssh_target"], int(params["ssh_port"]), params["remote_dir"], params["url"],
                           params["categories"], params["weights"], float(params["threshold"]), int(params["timeout"]))
    result = sam.segment(remote, image, out)
    stamp.write_text(digest)
    return result
