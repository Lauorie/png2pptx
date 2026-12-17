"""Tokenise SVG path data the way a browser does, and write it back in a form svg2ooxml reads correctly.

svg2ooxml drops a whole path on one bad token, rejects arc flags written without separators (``a40 40 0 01 80 0``),
draws data that does not start with a moveto from the origin, and draws a spurious half circle for an arc whose end
point is its start point. Chromium (the reference renderer) draws the path up to the last complete segment before an
error, reads packed flags, draws nothing when the data does not start with a moveto, and omits the zero-length arc
(SVG 1.1 F.6.2). ``normalise_path_data`` gives the converter data it handles identically.

Grammar differences from the SVG 1.1 text that Chromium shows and this module follows: a number needs a digit after
its decimal point (``10.`` is the number 10 followed by a stray dot, an error), a comma may not follow a command
letter, and a number after ``Z`` is an error.
"""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass
from typing import List, Optional, Tuple

NUMBER = re.compile(r"[-+]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
SPACE = " \t\r\n\f"
NUMBER_START = "0123456789+-."


@dataclass(frozen=True)
class Segment:
    """One path command with its arguments (an implicit repetition is its own segment)."""

    cmd: str
    args: Tuple[float, ...] = ()


@dataclass(frozen=True)
class ParsedPath:
    """The segments read before the first error, and what was irregular about the text."""

    segments: Tuple[Segment, ...]
    error: bool  # reading stopped at a token that is not path data
    packed_flags: bool  # an arc flag was written without a separator after it


@dataclass(frozen=True)
class PathFix:
    """Replacement path data."""

    data: str
    truncated: bool  # the original had an error and was cut before it
    arcs_dropped: int  # zero-length arcs left out
    empty: bool  # nothing drawable is left


class _Reader:
    """A cursor over the text of path data."""

    def __init__(self, text: str) -> None:
        self.text, self.pos, self.packed = text, 0, False

    def skip_space(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in SPACE:
            self.pos += 1

    def skip_separator(self) -> None:
        """White space with at most one comma."""
        self.skip_space()
        if self.pos < len(self.text) and self.text[self.pos] == ",":
            self.pos += 1
            self.skip_space()

    def number(self) -> Optional[float]:
        match = NUMBER.match(self.text, self.pos)
        if not match:
            return None
        value = float(match.group())
        if not math.isfinite(value):
            return None  # 1e309 overflows: an error in the data, as in Chromium
        self.pos = match.end()
        return value

    def flag(self) -> Optional[float]:
        if self.pos >= len(self.text) or self.text[self.pos] not in "01":
            return None
        value = float(self.text[self.pos])
        self.pos += 1
        if self.pos < len(self.text) and self.text[self.pos] not in SPACE + ",":
            self.packed = True
        return value

    def at_number(self) -> bool:
        return self.pos < len(self.text) and self.text[self.pos] in NUMBER_START

    def group(self, cmd: str, first: bool) -> Optional[Tuple[float, ...]]:
        """One argument set of a command; None when it is incomplete or malformed."""
        values: List[float] = []
        for index in range(ARITY[cmd.upper()]):
            if index or not first:
                self.skip_separator()
            else:
                self.skip_space()
            value = self.flag() if cmd.upper() == "A" and index in (3, 4) else self.number()
            if value is None:
                return None
            values.append(value)
        return tuple(values)


def parse_path(text: str) -> ParsedPath:
    """Read path data up to the first error."""
    reader = _Reader(text)
    segments: List[Segment] = []
    error = False
    reader.skip_space()
    while reader.pos < len(text) and not error:
        cmd = text[reader.pos]
        if cmd.upper() not in ARITY or (not segments and cmd not in "Mm"):
            error = True
            break
        reader.pos += 1
        if cmd in "Zz":
            segments.append(Segment(cmd))
            reader.skip_separator()
            if reader.at_number():
                error = True
            continue
        first, current = True, cmd
        while True:
            args = reader.group(current, first)
            if args is None:
                error = True
                break
            segments.append(Segment(current, args))
            first = False
            current = {"M": "L", "m": "l"}.get(current, current)
            reader.skip_separator()
            if not reader.at_number():
                break
    return ParsedPath(tuple(segments), error, reader.packed)


def _end_point(segment: Segment, current: Tuple[float, float]) -> Tuple[float, float]:
    """The absolute end point of a segment that is not a moveto or close."""
    cmd, a = segment.cmd, segment.args
    relative = cmd.islower()
    ox, oy = current if relative else (0.0, 0.0)
    kind = cmd.upper()
    if kind == "H":
        return (ox + a[0] if relative else a[0]), current[1]
    if kind == "V":
        return current[0], (oy + a[0] if relative else a[0])
    return ox + a[-2], oy + a[-1]


def _float32(value: float) -> float:
    """A coordinate as the browser stores it (single precision); huge values stay as they are."""
    try:
        return float(struct.unpack("f", struct.pack("f", value))[0])
    except OverflowError:
        return value


def drop_zero_length_arcs(segments: Tuple[Segment, ...]) -> Tuple[Tuple[Segment, ...], int]:
    """Leave out every arc whose end point is its start point (SVG 1.1 F.6.2), compared in single precision as Chromium does. Returns the segments and how many went."""
    kept: List[Segment] = []
    current, start = (0.0, 0.0), (0.0, 0.0)
    dropped = 0
    for segment in segments:
        kind = segment.cmd.upper()
        if kind == "Z":
            current = start
        elif kind == "M":
            current = start = _end_point(segment, current) if segment.cmd == "m" else (segment.args[0], segment.args[1])
        else:
            end = _end_point(segment, current)
            if kind == "A" and _float32(end[0]) == _float32(current[0]) and _float32(end[1]) == _float32(current[1]):
                dropped += 1
                continue
            current = end
        kept.append(segment)
    return tuple(kept), dropped


def _number(value: float) -> str:
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


def serialise(segments: Tuple[Segment, ...]) -> str:
    """Path data with every command written out and every argument separated by a space."""
    return " ".join(" ".join([s.cmd, *(_number(v) for v in s.args)]) for s in segments)


def normalise_path_data(text: str) -> Optional[PathFix]:
    """Path data as svg2ooxml reads it correctly, or None when the text can stay as written."""
    parsed = parse_path(text)
    segments, dropped = drop_zero_length_arcs(parsed.segments)
    if not (parsed.error or parsed.packed_flags or dropped):
        return None
    empty = not any(s.cmd.upper() not in "MZ" for s in segments)
    return PathFix(serialise(segments), parsed.error, dropped, empty)


def points_list(text: str) -> Optional[Tuple[float, ...]]:
    """The numbers of a ``points`` attribute; None when any token is not a number (Chromium then draws nothing)."""
    reader = _Reader(text)
    values: List[float] = []
    reader.skip_space()
    while reader.pos < len(text):
        value = reader.number()
        if value is None:
            return None
        values.append(value)
        reader.skip_separator()
    return tuple(values)
