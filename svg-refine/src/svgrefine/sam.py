"""SAM3 on the GPU server. The service reads and writes server-side paths, so files travel over ssh."""
from __future__ import annotations

import json
import logging
import shlex
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SamRemote:
    ssh_target: str          # user@host
    ssh_port: int
    remote_dir: str          # a directory of ours on the server, outside the service's own run directories
    url: str                 # the service as seen from the server
    categories: object       # "all" or a list of names; any name is a text prompt
    weights: str             # "finetuned" (shape categories) or "original" (the released model)
    threshold: float
    timeout: int


def _ssh(remote: SamRemote, command: str) -> str:
    done = subprocess.run(["ssh", "-o", "ConnectTimeout=20", "-p", str(remote.ssh_port), remote.ssh_target, command],
                          capture_output=True, text=True, timeout=remote.timeout, check=True)
    return done.stdout


def segment(remote: SamRemote, image: Path, local_out: Path) -> Path:
    """Run one segmentation; return the local copy of the service's output directory (predictions.json, masks)."""
    job = f"{image.stem}_{uuid.uuid4().hex[:8]}"
    rdir = f"{remote.remote_dir}/{job}"
    _ssh(remote, f"mkdir -p {shlex.quote(rdir)}")
    subprocess.run(["scp", "-q", "-o", "ConnectTimeout=20", "-P", str(remote.ssh_port), str(image),
                    f"{remote.ssh_target}:{rdir}/input.png"], check=True, timeout=remote.timeout)
    body = json.dumps({"image": f"{rdir}/input.png", "output": f"{rdir}/out",
                       "categories": remote.categories, "threshold": remote.threshold, "weights": remote.weights})
    # 503 means the service is busy with another client's request; the request itself is fine.
    script = (f"for i in $(seq 1 600); do code=$(curl -s --noproxy '*' -o {shlex.quote(rdir)}/response.json "
              f"-w '%{{http_code}}' -X POST {shlex.quote(remote.url)}/v1/segment -H 'Content-Type: application/json' "
              f"-d {shlex.quote(body)}); [ \"$code\" != 503 ] && break; sleep 1; done; echo $code")
    code = _ssh(remote, script).strip()
    if code != "200":
        raise RuntimeError(f"SAM3 returned HTTP {code} for {image.name}: {_ssh(remote, f'head -c 2000 {rdir}/response.json')}")
    local_out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["scp", "-q", "-r", "-o", "ConnectTimeout=20", "-P", str(remote.ssh_port),
                    f"{remote.ssh_target}:{rdir}/out", str(local_out)], check=True, timeout=remote.timeout)
    result = local_out / "out"
    count = len(json.loads((result / "predictions.json").read_text())["predictions"])
    logger.info("SAM3: %d masks for %s (server dir %s)", count, image.name, rdir)
    return result
