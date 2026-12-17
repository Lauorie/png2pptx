"""Corpus-mutation fuzzing of the converter with fixed seeds.

Every case is one mutated corpus SVG converted with ``Converter.convert_file`` in a worker process. A case fails when
the worker dies (crash), makes no progress within the deadline or is stopped by the converter's own time limit (hang),
is stopped by the converter's memory limit, the converter lets an exception escape, an
``ok`` result has no valid package, a failed result leaves a file behind, or anything else appears in the output or
temporary directory. ``conversion_failed`` results are not failures but are collected: each is an internal error
the converter caught, to be triaged.

    python -m acceptance.fuzz --corpus corpora/dev corpora/dev_unofficial --cases 20000 --workers 6 --out reports/fuzz
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from random import Random
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
MAX_SEED_BYTES = 400_000     # larger corpus files are skipped as seeds: they make each case slow without adding variety
WORKER_PREFIX = "svgpptx_worker_"   # the private directories of the converter's worker processes, removed when it is closed
KILLED = {"timeout": "hang", "out_of_memory": "memory"}   # results of a conversion the converter had to kill, and how they count


def seeds(corpora: Sequence[Path]) -> List[Path]:
    """Corpus files small enough to mutate quickly, in a stable order."""
    files = sorted(path for corpus in corpora for path in (corpus / "svg").glob("*.svg"))
    return [path for path in files if path.stat().st_size <= MAX_SEED_BYTES]


def case_bytes(files: Sequence[Path], seed: int, index: int) -> bytes:
    """The input of case ``index``: fully determined by the corpus, the seed and the index."""
    from .fuzz_mutators import mutate_bytes
    rng = Random(seed * 1_000_003 + index)
    return mutate_bytes(files[index % len(files)].read_bytes(), rng)


def _check(result: Any, target: Path, folder: Path) -> Optional[str]:
    """The invariant a finished conversion broke, if any."""
    from . import validate_opc, validate_xsd
    extras = sorted(item.name for item in folder.iterdir() if item.name not in ("in.svg", target.name))
    if extras:
        return f"extra files in the output directory: {extras[:3]}"
    if not result.ok:
        return f"failed result but the target exists ({result.error_code})" if target.exists() else None
    if not target.is_file():
        return "ok result but no target file"
    findings = [*validate_xsd.validate(target), *validate_opc.validate(target)]
    return f"ok result but invalid package: {findings[0].tool} {findings[0].part} {findings[0].message[:160]}" if findings else None


def work(corpora: Sequence[Path], seed: int, first: int, last: int, log: Path) -> None:
    """Run cases ``first`` .. ``last - 1`` in this process, one JSON line per event appended to ``log``."""
    logging.disable(logging.CRITICAL)
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 3000))
    from svgpptx.api import Converter, ConverterConfig, IsolationConfig
    files = seeds(corpora)
    converter = Converter(ConverterConfig(isolation=IsolationConfig(workers=1)))  # cases run one after another
    with log.open("a", encoding="utf-8") as out, tempfile.TemporaryDirectory(prefix="fuzz-") as base:
        scratch = Path(tempfile.gettempdir())
        for index in range(first, last):
            out.write(json.dumps({"start": index}) + "\n")
            out.flush()
            folder = Path(base) / str(index)
            folder.mkdir()
            (folder / "in.svg").write_bytes(case_bytes(files, seed, index))
            target = folder / "out.pptx"
            before = {item.name for item in scratch.iterdir()}
            started = time.monotonic()
            event: Dict[str, Any] = {"done": index}
            try:
                result = converter.convert_file(folder / "in.svg", target)
            except BaseException as error:   # noqa: BLE001 - the property under test is that nothing escapes
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                event["problem"] = f"exception escaped: {type(error).__name__}: {str(error)[:200]}"
            else:
                event["ok"] = result.ok
                event["code"] = result.error_code.value if result.error_code else None
                if event["code"] == "conversion_failed":
                    event["message"] = (result.error_message or "")[:200]
                after = {item.name for item in scratch.iterdir()}
                leftovers = sorted(name for name in after - before - {Path(base).name} if not name.startswith(WORKER_PREFIX))
                if sum(name.startswith(WORKER_PREFIX) for name in after) != len(converter.worker_pids()):
                    leftovers.append("a conversion worker's directory")  # a replaced worker brings a new one: only the count is fixed
                problem = f"temporary files left behind: {leftovers[:3]}" if leftovers else _check(result, target, folder)
                if event["code"] in KILLED:  # the converter stopped it; for the fuzzer that is a finding, not an outcome
                    problem, event["kind"] = f"{KILLED[event['code']]}: stopped by the converter's own limit ({event['code']})", KILLED[event["code"]]
                if problem:
                    event["problem"] = problem
            event["seconds"] = round(time.monotonic() - started, 3)
            out.write(json.dumps(event) + "\n")
            out.flush()
            for item in folder.iterdir():
                if item.is_dir():
                    item.rmdir()
                else:
                    item.unlink()
            folder.rmdir()


def _spawn(corpora: Sequence[Path], seed: int, first: int, last: int, log: Path, tmp: Path) -> "subprocess.Popen[bytes]":
    environment = {**os.environ, "TMPDIR": str(tmp), "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)])}
    command = ["nice", "-n", "10", sys.executable, "-m", "acceptance.fuzz", "--worker", str(first), str(last), "--seed", str(seed),
               "--log", str(log), "--corpus", *map(str, corpora)]
    return subprocess.Popen(command, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _progress(log: Path) -> Dict[str, Any]:
    done, started = -1, -1
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            done, started = max(done, event.get("done", -1)), max(started, event.get("start", -1))
    return {"done": done, "started": started, "changed": log.stat().st_mtime if log.is_file() else 0.0}


def run(corpora: Sequence[Path], cases: int, workers: int, seed: int, out: Path, deadline: float) -> Dict[str, Any]:
    """Run ``cases`` cases over ``workers`` processes; restart a worker past the case that killed or stalled it."""
    out.mkdir(parents=True, exist_ok=True)
    share = -(-cases // workers)
    slots = []
    for number in range(workers):
        first, last = number * share, min(cases, (number + 1) * share)
        log, tmp = out / f"worker{number}.jsonl", out / f"tmp{number}"
        log.unlink(missing_ok=True)
        tmp.mkdir(exist_ok=True)
        slots.append({"first": first, "last": last, "log": log, "tmp": tmp, "extra": [],
                      "process": _spawn(corpora, seed, first, last, log, tmp) if first < last else None})
    while any(slot["process"] is not None for slot in slots):
        time.sleep(2.0)
        for slot in slots:
            process = slot["process"]
            if process is None:
                continue
            state = _progress(slot["log"])
            code = process.poll()
            stalled = code is None and state["changed"] and time.time() - state["changed"] > deadline
            if code is None and not stalled:
                continue
            if stalled:
                process.kill()
                process.wait()
            if state["done"] >= slot["last"] - 1 and code == 0:
                slot["process"] = None
                continue
            culprit = state["started"] if state["started"] > state["done"] else state["done"] + 1
            kind = "hang" if stalled else "crash"
            slot["extra"].append({"done": culprit, "problem": f"{kind}: worker exit {process.returncode}", "kind": kind})
            slot["process"] = _spawn(corpora, seed, culprit + 1, slot["last"], slot["log"], slot["tmp"]) if culprit + 1 < slot["last"] else None
    return summarise(slots, cases, seed, out)


def summarise(slots: Sequence[Dict[str, Any]], cases: int, seed: int, out: Path) -> Dict[str, Any]:
    """Collect the worker logs into ``summary.json``."""
    events: Dict[int, Dict[str, Any]] = {}
    for slot in slots:
        for line in slot["log"].read_text(encoding="utf-8").splitlines() if slot["log"].is_file() else []:
            event = json.loads(line)
            if "done" in event:
                events[event["done"]] = event
        for event in slot["extra"]:
            events[event["done"]] = event
    problems = [event for event in events.values() if "problem" in event]
    internal: Dict[str, List[int]] = {}
    for event in events.values():
        if event.get("code") == "conversion_failed":
            internal.setdefault(event.get("message", "")[:120], []).append(event["done"])
    times = sorted(event["seconds"] for event in events.values() if "seconds" in event)
    codes: Dict[str, int] = {}
    for event in events.values():
        key = "ok" if event.get("ok") else str(event.get("code") or event.get("kind") or "problem")
        codes[key] = codes.get(key, 0) + 1
    summary = {
        "cases_requested": cases, "cases_finished": len(events), "seed": seed,
        "crashes": sum(1 for event in problems if event.get("kind") == "crash" or event["problem"].startswith("exception escaped")),
        "hangs": sum(1 for event in problems if event.get("kind") == "hang"),
        "memory_kills": sum(1 for event in problems if event.get("kind") == "memory"),
        "invariant_failures": sum(1 for event in problems if "kind" not in event and not event["problem"].startswith("exception escaped")),
        "problems": sorted(problems, key=lambda event: event["done"])[:200],
        "internal_errors": {message: {"count": len(ids), "examples": ids[:5]} for message, ids in sorted(internal.items(), key=lambda kv: -len(kv[1]))},
        "outcomes": codes,
        "seconds_p50": times[len(times) // 2] if times else None, "seconds_max": times[-1] if times else None,
        # a killed worker cannot remove its own ``fuzz-*`` base directory; that is the harness, not the converter
        "leftover_tmp": sorted(item.name for slot in slots for item in slot["tmp"].iterdir() if not item.name.startswith("fuzz-")),
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Command line; see the module docstring."""
    from .memory_guard import require_memory_cap
    require_memory_cap("python -m acceptance.fuzz")
    parser = argparse.ArgumentParser(prog="python -m acceptance.fuzz")
    parser.add_argument("--corpus", type=Path, nargs="+", required=True)
    parser.add_argument("--cases", type=int, default=20000)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "fuzz")
    parser.add_argument("--deadline", type=float, default=60.0)
    parser.add_argument("--worker", type=int, nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--log", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--replay", type=int, help="write the input of one case to OUT/case-<n>.svg and exit")
    args = parser.parse_args(argv)
    if args.worker:
        work(args.corpus, args.seed, args.worker[0], args.worker[1], args.log)
        return
    if args.replay is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / f"case-{args.replay}.svg").write_bytes(case_bytes(seeds(args.corpus), args.seed, args.replay))
        return
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    summary = run(args.corpus, args.cases, min(args.workers, 8), args.seed, args.out, args.deadline)
    logger.info(json.dumps({key: summary[key] for key in ("cases_finished", "crashes", "hangs", "memory_kills", "invariant_failures",
                                                          "outcomes", "seconds_p50", "seconds_max")}, ensure_ascii=False))
    sys.exit(1 if summary["crashes"] or summary["hangs"] or summary["memory_kills"] or summary["invariant_failures"] else 0)


if __name__ == "__main__":
    main()
