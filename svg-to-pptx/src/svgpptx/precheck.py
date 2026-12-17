"""Look at the bytes of an SVG before anything parses them: is there more markup than any drawing needs?

A file is mostly embedded data (bitmaps and fonts as ``data:`` URIs; the largest development file is 44.9 MB with
27 KB of markup) or it is hostile: 50 MB of ``<g><rect/></g>`` took 1.7 GB to parse before it was refused, and
megabytes of declarations in ``style`` attributes took 13 s to resolve. So the bytes of markup are counted while
the file streams by, without building the document, and a file over ``Limits.max_markup_bytes`` is refused before
the parser sees it.

Every byte counts - tags, attribute names and values (``style`` included), text, comments - except the payload of
a ``data:`` URI, and what a payload is is decided by the grammar of the URI where it stands, not by the letters
``data:``:

* it follows ``href="`` / ``xlink:href='`` / ``src="`` (the value begins with it) or ``url(``, optionally quoted;
* it has the form ``data:<type and parameters>,`` - a comma within 200 bytes and before any quote, bracket or
  parenthesis;
* and the payload itself is only what base64 (or its URL-safe and percent-encoded spellings) is made of: letters,
  digits, ``+ / = % . _ ~ -`` and white space. It ends at the first other byte.

So whatever is not counted cannot hold a ``<``, a quote, a ``:`` or a ``;``: neither elements nor attributes nor
style declarations can hide in it, wherever a parser thinks it stands - at worst an opaque run of letters that
costs what the same bytes of a bitmap cost. (A tokenizer of the whole XML grammar gives the same guarantee and no
more, at 2 s for 4 MiB of dense markup in Python; this scan takes about 10 ms for it and 60 ms for a 45 MB file.)
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Iterator, Optional

from .results import ErrorCode, Failure

CHUNK = 1024 * 1024
MARK = b"data:"
BEFORE = re.compile(rb"(?:(?:href|src)\s{0,20}=\s{0,20}[\"']|url\(\s{0,20}[\"']?)\s{0,20}$")   # what must precede ``data:``
HEADER = re.compile(rb"[^,\"'<>()]{0,200},")        # the media type and parameters, up to the comma
PAYLOAD = re.compile(rb"[A-Za-z0-9+/=%._~\-\s]*")
LOOK_BEHIND = 72    # bytes before ``data:`` that BEFORE may need
KEEP = LOOK_BEHIND + len(MARK) + 201   # the end of a piece that is judged only when the next piece is there


class MarkupCounter:
    """Counts the bytes of a document that are not the payload of a ``data:`` URI; feed it the document in pieces."""

    def __init__(self) -> None:
        self.count = 0
        self._carry = b""
        self._behind = b""          # the last counted bytes before the carry, for BEFORE
        self._in_payload = False

    def feed(self, chunk: bytes, final: bool = False) -> None:
        """Count the next piece of the document; ``final`` says that nothing follows."""
        buffer = self._carry + chunk if self._carry else chunk
        position = 0
        if self._in_payload:
            position = PAYLOAD.match(buffer).end()  # type: ignore[union-attr]  # the pattern matches the empty string
            if position == len(buffer) and not final:
                self._carry = b""
                return
            self._in_payload = False
        horizon = len(buffer) if final else max(position, len(buffer) - KEEP)   # where judging stops for now
        while True:
            found = buffer.find(MARK, position, horizon + len(MARK) - 1 if not final else len(buffer))
            if found < 0:
                break
            start = found + len(MARK)
            context = buffer[max(0, found - LOOK_BEHIND):found]
            if len(context) < LOOK_BEHIND:
                context = (self._behind + context)[-LOOK_BEHIND:]
            header = HEADER.match(buffer, start) if BEFORE.search(context) else None
            if header is None:
                self.count += start - position
                self._remember(buffer, position, start)
                position = start
                continue
            end = PAYLOAD.match(buffer, header.end()).end()  # type: ignore[union-attr]
            self.count += header.end() - position
            self._behind = b""
            position = end
            if end == len(buffer) and not final:
                self._in_payload, self._carry = True, b""
                return
        stop = max(position, horizon)
        self.count += stop - position
        self._remember(buffer, position, stop)
        self._carry = buffer[stop:]

    def _remember(self, buffer: bytes, start: int, end: int) -> None:
        """Keep the end of what was just counted: the bytes before the next piece's first ``data:``."""
        if end > start:
            self._behind = (self._behind + buffer[max(start, end - LOOK_BEHIND):end])[-LOOK_BEHIND:]


def markup_bytes(chunks: Iterable[bytes], limit: Optional[int] = None) -> int:
    """The number of bytes of markup in a document (see the module).

    Args:
        chunks: The document in pieces of any size, in order.
        limit: When given, counting stops once it is over this (the exact number no longer matters then).
    """
    counter = MarkupCounter()
    for chunk in chunks:
        counter.feed(chunk)
        if limit is not None and counter.count > limit:
            return counter.count
    counter.feed(b"", final=True)
    return counter.count


def markup_refusal(chunks: Iterable[bytes], limit: int) -> Optional[Failure]:
    """The refusal for a document with more than ``limit`` bytes of markup, None when it is within the limit."""
    count = markup_bytes(chunks)
    if count <= limit:
        return None
    return Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG has {count} bytes of markup (embedded data: URIs not counted), over the "
                                              f"limit of {limit} (max_markup_bytes); no drawing needs that much")


def read_chunks(path: Path) -> Iterator[bytes]:
    """The bytes of a file, a megabyte at a time."""
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                return
            yield chunk
