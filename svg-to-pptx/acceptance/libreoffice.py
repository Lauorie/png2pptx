"""Render PPTX files with LibreOffice. Results from here are never gate evidence."""
from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, Sequence

logger = logging.getLogger(__name__)


def render_all(pptx_files: Sequence[Path], target_dir: Path, timeout: int = 1800) -> Dict[Path, Path]:
    """Rasterise the first slide of each package; returns the pictures that were produced."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if not pptx_files:
        return {}
    with tempfile.TemporaryDirectory(prefix="lo_profile_") as profile:
        command = ["nice", "-n", "10", "ionice", "-c2", "-n7", "soffice", "--headless",
                   f"-env:UserInstallation=file://{profile}", "--convert-to", "png", "--outdir", str(target_dir),
                   *[str(path) for path in pptx_files]]
        try:
            subprocess.run(command, check=False, capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            logger.error("LibreOffice did not finish: %r", error)
    rendered = {path: target_dir / f"{path.stem}.png" for path in pptx_files}
    return {path: picture for path, picture in rendered.items() if picture.is_file()}
