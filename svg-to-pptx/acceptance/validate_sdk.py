"""Validate PPTX packages with the Open XML SDK (``tools/oxml-validate``).

The tool runs ``OpenXmlValidator`` for Office2016, Office2019 and Microsoft365 and
prints JSON lines; a package is clean only when all three runs completed with no
finding.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Dict, List, Sequence

from .findings import Finding, ValidatorUnavailableError

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
DOTNET = ROOT / ".dotnet" / "dotnet"
TOOL = ROOT / "tools" / "oxml-validate" / "bin" / "Release" / "net8.0" / "oxml-validate.dll"
VERSIONS = ("Office2016", "Office2019", "Microsoft365")
BATCH = 40


def _run(paths: Sequence[Path], timeout: int) -> List[dict]:
    """Run the tool on some packages and return its JSON rows."""
    if not DOTNET.is_file() or not TOOL.is_file():
        raise ValidatorUnavailableError(f"Open XML SDK validator not built: need {DOTNET} and {TOOL}")
    env = {**os.environ, "DOTNET_ROOT": str(DOTNET.parent), "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}
    command = ["nice", "-n", "10", str(DOTNET), str(TOOL), *[str(path) for path in paths]]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValidatorUnavailableError(f"Open XML SDK validator did not run: {error!r}") from error
    if done.returncode != 0:
        raise ValidatorUnavailableError(f"Open XML SDK validator exited {done.returncode}: {done.stderr[:300]}")
    return [json.loads(line) for line in done.stdout.splitlines() if line.strip()]


def validate_many(paths: Sequence[Path], timeout: int = 600) -> Dict[Path, List[Finding]]:
    """Validate several packages; every path gets an entry.

    Raises:
        ValidatorUnavailableError: When the validator cannot be run.
    """
    results: Dict[Path, List[Finding]] = {Path(path): [] for path in paths}
    completed: Dict[Path, set] = {Path(path): set() for path in paths}
    ordered = list(results)
    for start in range(0, len(ordered), BATCH):
        for row in _run(ordered[start:start + BATCH], timeout):
            path = Path(row["file"])
            if "open_error" in row:
                results[path].append(Finding("sdk", "", "", f"cannot open: {row['open_error']}"))
            elif row.get("done"):
                completed[path].add(row["version"])
            else:
                results[path].append(Finding(f"sdk:{row['version']}", (row.get("part") or "").lstrip("/"),
                                             row.get("path") or "", f"{row.get('id')}: {row.get('description')}"))
    for path, versions in completed.items():
        missing = [version for version in VERSIONS if version not in versions]
        if missing and not any(finding.message.startswith("cannot open") for finding in results[path]):
            results[path].append(Finding("sdk", "", "", f"validation did not complete for {', '.join(missing)}"))
    return results


def validate(pptx: Path) -> List[Finding]:
    """Validate one package with the Open XML SDK."""
    return validate_many([pptx])[Path(pptx)]
