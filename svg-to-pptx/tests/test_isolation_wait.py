"""How long a caller waits is bounded: the queue, the start of a worker and the conversion share one budget (N1)."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

from isolation_helpers import GOOD, entries, fault, write_wrapper
from svgpptx import ConversionResult, Converter, ConverterConfig, ErrorCode, IsolationConfig

DEADLINE, QUEUE = 2.0, 1.0
SECONDS = re.compile(r"after (\d+(?:\.\d+)?) seconds")
Call = Tuple[float, float, ConversionResult]   # when it started, how long the caller waited, what it got


def _call(converter: Converter, document: str, target: Path, into: Dict[str, Call], key: str, origin: float) -> None:
    started = time.monotonic()
    result = converter.convert_text(document, target, name=key)
    into[key] = (started - origin, time.monotonic() - started, result)


def _threads(converter: Converter, jobs: List[Tuple[str, str]], folder: Path, into: Dict[str, Call], gap: float = 0.0) -> List[threading.Thread]:
    origin = time.monotonic()
    threads = []
    for key, document in jobs:
        thread = threading.Thread(target=_call, args=(converter, document, folder / f"{key}.pptx", into, key, origin))
        thread.start()
        threads.append(thread)
        if gap:
            time.sleep(gap)
    return threads


def test_no_caller_waits_longer_than_the_deadline_plus_the_queue_wait(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    isolation = IsolationConfig(workers=2, deadline_seconds=DEADLINE, queue_seconds=QUEUE, python=faulty_python)
    calls: Dict[str, Call] = {}
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        threads = _threads(converter, [(f"hostile{n}", fault("spin")) for n in range(6)], tmp_path, calls)
        time.sleep(0.3)
        threads += _threads(converter, [(f"plain{n}", GOOD) for n in range(2)], tmp_path, calls)
        for thread in threads:
            thread.join(timeout=60)
        assert not any(thread.is_alive() for thread in threads) and len(calls) == 8
        walls = {key: round(wall, 2) for key, (_, wall, _) in calls.items()}
        assert max(walls.values()) <= DEADLINE + QUEUE + 2.0, walls
        codes = {key: result.error_code for key, (_, _, result) in calls.items()}
        assert set(codes.values()) <= {ErrorCode.TIMEOUT, ErrorCode.BUSY}, codes
        assert sum(code is ErrorCode.TIMEOUT for code in codes.values()) == 2, "two workers, two conversions killed at the deadline"
        for key, (_, wall, result) in calls.items():
            message = result.error_message or ""
            if result.error_code is ErrorCode.BUSY:
                assert QUEUE - 0.1 <= wall <= QUEUE + 0.7 and "busy" in message and "2" in message, (key, wall, message)
            else:
                told = SECONDS.search(message)
                assert told is not None and abs(float(told.group(1)) - wall) < 0.5, (key, wall, message)
        time.sleep(0.2)
        assert converter.convert_text(GOOD, tmp_path / "later.pptx").ok, "the workers were replaced"
    assert entries(private_tmp) == [] and entries(tmp_path) == ["later.pptx"]


def test_the_time_spent_queueing_is_taken_from_the_conversions_budget(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    isolation = IsolationConfig(workers=1, deadline_seconds=3.0, queue_seconds=2.0, python=faulty_python)
    calls: Dict[str, Call] = {}
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        threads = _threads(converter, [("nap", fault("nap")), ("spin", fault("spin"))], tmp_path, calls, gap=0.2)
        for thread in threads:
            thread.join(timeout=30)
    assert calls["nap"][2].ok
    _, wall, result = calls["spin"]
    assert result.error_code is ErrorCode.TIMEOUT and 2.8 <= wall <= 3.6, (wall, result.error_message)
    assert "waiting" in (result.error_message or ""), "the message says how much of the time went into waiting for a worker"


def test_plain_jobs_are_not_delayed_while_a_worker_is_free(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    isolation = IsolationConfig(workers=2, deadline_seconds=3.0, queue_seconds=QUEUE, python=faulty_python)
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        stuck = threading.Thread(target=converter.convert_text, args=(fault("spin"), tmp_path / "stuck.pptx"))
        stuck.start()
        time.sleep(0.3)
        waits = []
        for number in range(6):
            started = time.monotonic()
            assert converter.convert_text(GOOD, tmp_path / f"{number}.pptx").ok
            waits.append(time.monotonic() - started)
        stuck.join(timeout=10)
    assert max(waits) < 0.5, waits


def test_callers_are_served_in_the_order_they_came(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    isolation = IsolationConfig(workers=1, deadline_seconds=20.0, queue_seconds=10.0, python=faulty_python)
    calls: Dict[str, Call] = {}
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        threads = _threads(converter, [(f"job{n}", fault("blink")) for n in range(7)], tmp_path, calls, gap=0.05)
        for thread in threads:
            thread.join(timeout=30)
    assert all(result.ok for _, _, result in calls.values())
    finished = sorted(calls, key=lambda key: calls[key][0] + calls[key][1])
    assert finished == [f"job{n}" for n in range(7)]


def test_a_replacement_worker_that_is_slow_to_start_does_not_stretch_the_wait(tmp_path: Path, private_tmp: Path) -> None:
    flag = tmp_path / "slow"
    python = write_wrapper(tmp_path / "python", before=f'[ -e "{flag}" ] && sleep 3')
    isolation = IsolationConfig(workers=1, deadline_seconds=DEADLINE, queue_seconds=QUEUE, python=python)
    (tmp_path / "out").mkdir()
    with Converter(ConverterConfig(isolation=isolation)) as converter:
        flag.touch()
        assert converter.convert_text(fault("spin"), tmp_path / "out" / "a.pptx").error_code is ErrorCode.TIMEOUT
        started = time.monotonic()
        result = converter.convert_text(GOOD, tmp_path / "out" / "b.pptx")
        waited = time.monotonic() - started
        assert result.error_code is ErrorCode.BUSY and waited <= QUEUE + 0.7, (result.error_code, waited)
        time.sleep(3.5)
        started = time.monotonic()
        assert converter.convert_text(GOOD, tmp_path / "out" / "c.pptx").ok and time.monotonic() - started < 1.0
    assert entries(tmp_path / "out") == ["c.pptx"] and entries(private_tmp) == []


def test_close_answers_the_callers_that_wait_in_the_queue(faulty_python: str, tmp_path: Path, private_tmp: Path) -> None:
    isolation = IsolationConfig(workers=1, deadline_seconds=20.0, queue_seconds=15.0, python=faulty_python)
    calls: Dict[str, Call] = {}
    converter = Converter(ConverterConfig(isolation=isolation))
    threads = _threads(converter, [("running", fault("sleep")), *((f"queued{n}", GOOD) for n in range(3))], tmp_path, calls, gap=0.1)
    time.sleep(0.3)
    started = time.monotonic()
    converter.close()
    for thread in threads:
        thread.join(timeout=10)
    assert time.monotonic() - started < 3.0 and len(calls) == 4
    for key, (_, _, result) in calls.items():
        assert result.error_code is ErrorCode.CONVERSION_FAILED and "closed" in (result.error_message or ""), (key, result.error_message)
    assert entries(private_tmp) == [] and entries(tmp_path) == []


def test_the_queue_wait_is_a_setting_and_must_not_be_negative() -> None:
    assert IsolationConfig().queue_seconds == 10.0
    with pytest.raises(ValueError):
        IsolationConfig(queue_seconds=-1.0)
