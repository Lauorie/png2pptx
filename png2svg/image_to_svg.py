"""Image -> editable layered SVG with Gemini Nano Banana 3 (Interactions API, task=svg_layering).

Follows Google's cookbook (quickstarts/Get_Started_Nano_Banana.ipynb). The API key is read
from the GEMINI_API_KEY environment variable and must belong to a paid-tier project.
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from PIL import Image

logger = logging.getLogger(__name__)

API_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
MODEL = "gemini-nano-banana-3"
DEFAULT_PROMPT = "Convert this image into a faithful, editable layered SVG."
# The API accepts only these aspect ratios; the closest one to the input is used.
ASPECT_RATIOS = {"1:1": 1.0, "2:3": 2 / 3, "3:2": 3 / 2, "3:4": 3 / 4, "4:3": 4 / 3, "4:5": 4 / 5,
                 "5:4": 5 / 4, "9:16": 9 / 16, "16:9": 16 / 9, "21:9": 21 / 9, "1:4": 1 / 4,
                 "4:1": 4.0, "1:8": 1 / 8, "8:1": 8.0}
MIME_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
# 429/5xx are transient; prohibited_content was seen to pass on an unchanged retry.
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_ERROR_CODES = {"prohibited_content"}


@dataclass(frozen=True)
class SvgConfig:
    """Request settings."""

    prompt: str = DEFAULT_PROMPT
    thinking_level: str = "medium"
    image_size: str = "2K"
    timeout: int = 600  # the cookbook asks for >= 300 s
    max_attempts: int = 3
    retry_wait: int = 20


@dataclass(frozen=True)
class SvgResult:
    """What one conversion returned."""

    svg: Optional[bytes]
    preview_png: Optional[bytes]
    usage: Dict[str, Any]
    aspect_ratio: str
    seconds: float
    attempts: int
    error: Optional[str] = None


def nearest_aspect_ratio(width: int, height: int) -> str:
    """Return the supported aspect ratio closest to width/height."""
    return min(ASPECT_RATIOS, key=lambda name: abs(ASPECT_RATIOS[name] - width / height))


def build_request(image_bytes: bytes, mime_type: str, aspect_ratio: str, cfg: SvgConfig) -> Dict[str, Any]:
    """Build the Interactions API body. svg_layering is single-turn and takes no tools."""
    return {
        "model": MODEL,
        "input": [
            {"type": "image", "mime_type": mime_type, "data": base64.b64encode(image_bytes).decode()},
            {"type": "text", "text": cfg.prompt},
        ],
        "generation_config": {"image_config": {"task": "svg_layering"}, "thinking_level": cfg.thinking_level},
        "response_format": {"type": "image", "aspect_ratio": aspect_ratio, "image_size": cfg.image_size},
    }


def parse_outputs(data: Dict[str, Any]) -> Dict[str, Optional[bytes]]:
    """Pick the SVG and the flattened PNG preview out of interaction.steps."""
    found: Dict[str, Optional[bytes]] = {"svg": None, "preview": None}
    for step in data.get("steps") or []:
        for block in step.get("content") or []:
            if block.get("type") != "image" or not block.get("data"):
                continue
            raw = base64.b64decode(block["data"])
            is_svg = "svg" in (block.get("mime_type") or "") or b"<svg" in raw[:800]
            found["svg" if is_svg else "preview"] = raw
    return found


def image_to_svg(image_bytes: bytes, mime_type: str, width: int, height: int,
                 cfg: SvgConfig = SvgConfig(), api_key: Optional[str] = None) -> SvgResult:
    """Convert one image; retries transient failures. Never raises on API errors."""
    ratio = nearest_aspect_ratio(width, height)
    headers = {"x-goog-api-key": api_key or os.environ["GEMINI_API_KEY"], "Content-Type": "application/json"}
    body = build_request(image_bytes, mime_type, ratio, cfg)
    started = time.time()
    error = "no attempt made"
    for attempt in range(1, cfg.max_attempts + 1):
        retryable = True
        try:
            response = requests.post(API_URL, headers=headers, json=body, timeout=cfg.timeout)
        except requests.RequestException as exc:
            error = f"network: {exc!r}"
        else:
            if response.ok:
                data = response.json()
                outputs = parse_outputs(data)
                if outputs["svg"]:
                    return SvgResult(outputs["svg"], outputs["preview"], data.get("usage") or {},
                                     ratio, round(time.time() - started, 1), attempt)
                error = f"no SVG in response (status={data.get('status')})"
            else:
                error = f"HTTP {response.status_code}: {response.text[:400]}"
                try:
                    code = (response.json().get("error") or {}).get("code")
                except ValueError:
                    code = None
                retryable = response.status_code in RETRY_STATUS or code in RETRY_ERROR_CODES
        logger.warning("attempt %d/%d failed: %s", attempt, cfg.max_attempts, error)
        if not retryable:
            break
        if attempt < cfg.max_attempts:
            time.sleep(cfg.retry_wait * attempt)
    return SvgResult(None, None, {}, ratio, round(time.time() - started, 1), attempt, error)


def convert_file(image: Path, out: Path, cfg: SvgConfig) -> Dict[str, Any]:
    """Convert one file and write <out>/svg/<name>.svg and <out>/preview/<name>.png."""
    with Image.open(image) as opened:
        width, height = opened.size
    mime_type = MIME_TYPES.get(image.suffix.lower(), "image/png")
    result = image_to_svg(image.read_bytes(), mime_type, width, height, cfg)
    record: Dict[str, Any] = {"name": image.stem, "ok": result.svg is not None, "seconds": result.seconds,
                              "attempts": result.attempts, "aspect_ratio": result.aspect_ratio,
                              "usage": result.usage, "error": result.error}
    if result.svg:
        (out / "svg" / f"{image.stem}.svg").write_bytes(result.svg)
        record["svg_bytes"] = len(result.svg)
    if result.preview_png:
        (out / "preview" / f"{image.stem}.png").write_bytes(result.preview_png)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="output directory")
    parser.add_argument("images", type=Path, nargs="+", help="image files (png/jpg/webp)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--thinking-level", default="medium")
    parser.add_argument("--image-size", default="2K", choices=["1K", "2K", "4K", "8K"])
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = SvgConfig(prompt=args.prompt, thinking_level=args.thinking_level, image_size=args.image_size,
                    timeout=args.timeout, max_attempts=args.max_attempts)
    for sub in ("svg", "preview"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)
    todo: List[Path] = [p for p in args.images if not (args.out / "svg" / f"{p.stem}.svg").exists()]
    logger.info("%d to convert, %d already done", len(todo), len(args.images) - len(todo))
    with ThreadPoolExecutor(args.workers) as pool, (args.out / "records.jsonl").open("a") as log:
        for record in pool.map(lambda p: convert_file(p, args.out, cfg), todo):
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.flush()
            logger.info("%s", json.dumps(record, ensure_ascii=False))


if __name__ == "__main__":
    main()
