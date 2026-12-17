"""Bring a document to a worker and a finished package to its target, without ever leaving half a file.

The worker writes only inside its private folder. The process that asked for the conversion copies the finished
package to the target's directory as a file without a name (``O_TMPFILE``), gives it a hidden name once it is
complete and renames that onto the target - so the target is either the old file or the whole new one, and a
process killed at any moment leaves at most a complete, hidden ``.<name>.<token>.partial.pptx`` in the instant
between the two system calls. Where the file system has no unnamed files the copy is written under the hidden name
and removed on any failure.
"""
from __future__ import annotations

import errno
import logging
import os
import secrets
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

from .results import ErrorCode, Failure

logger = logging.getLogger(__name__)
CHUNK = 1024 * 1024
NO_UNNAMED_FILES = (errno.EOPNOTSUPP, errno.EISDIR, errno.EINVAL, errno.ENOENT, errno.ENOSYS)


def _copy(source: Path, descriptor: int) -> None:
    with open(source, "rb") as reader, os.fdopen(descriptor, "wb", closefd=False) as writer:
        shutil.copyfileobj(reader, writer, CHUNK)


def _name(descriptor: int, path: Path) -> None:
    """Give the unnamed file behind ``descriptor`` the name ``path`` (``linkat`` through /proc, following the link)."""
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:  # a directory descriptor makes Python use linkat(), which alone can follow the /proc link
        os.link(f"/proc/self/fd/{descriptor}", path.name, dst_dir_fd=folder, follow_symlinks=True)
    finally:
        os.close(folder)


def place(result: Path, target: Path, mode: int) -> None:
    """Copy the package at ``result`` to ``target`` (permissions ``mode``), replacing it in one step.

    Raises:
        Failure: ``output_not_writable`` when the target's directory cannot be made or written; nothing is left there.
    """
    hidden = target.with_name(f".{target.stem}.{secrets.token_hex(8)}.partial.pptx")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(target.parent, os.O_WRONLY | getattr(os, "O_TMPFILE", 0) | os.O_CLOEXEC, 0o600)
            named = False
        except OSError as error:
            if error.errno not in NO_UNNAMED_FILES:
                raise
            descriptor = os.open(hidden, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
            named = True
        try:
            _copy(result, descriptor)
            os.fchmod(descriptor, mode)
            if not named:
                _name(descriptor, hidden)
        finally:
            os.close(descriptor)
        os.replace(hidden, target)
    except OSError as error:
        try:
            hidden.unlink(missing_ok=True)
        except OSError:
            logger.warning("cannot remove %s", hidden)
        raise Failure(ErrorCode.OUTPUT_NOT_WRITABLE, f"cannot write {target}: {error}") from error


@dataclass(frozen=True)
class Source:
    """The document to convert: bytes in memory, or an open file that is read again from its start."""

    limit: int                       # more bytes than this are refused
    data: Optional[bytes] = None
    descriptor: Optional[int] = None
    label: str = "the SVG"

    def chunks(self) -> Iterator[bytes]:
        """The document a megabyte at a time; stops after ``limit + 1`` bytes."""
        if self.data is not None:
            yield self.data
            return
        assert self.descriptor is not None
        position = 0
        while position <= self.limit:
            chunk = os.pread(self.descriptor, min(CHUNK, self.limit + 1 - position), position)
            if not chunk:
                return
            position += len(chunk)
            yield chunk

    def read(self) -> bytes:
        """The whole document.

        Raises:
            Failure: ``input_too_large`` / ``input_not_found``.
        """
        try:
            data = b"".join(self.chunks())
        except OSError as error:
            raise Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {self.label}: {error}") from error
        if len(data) > self.limit:
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is more than {self.limit} bytes (max_svg_bytes)")
        return data

    def write_to(self, path: Path) -> None:
        """Write a private copy of the document to ``path`` (created, owner only).

        Raises:
            Failure: ``input_too_large`` / ``input_not_found``; the copy is removed.
        """
        written = 0
        try:
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600), "wb") as writer:
                for chunk in self.chunks():
                    written += len(chunk)
                    writer.write(chunk)
        except OSError as error:
            path.unlink(missing_ok=True)
            raise Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {self.label}: {error}") from error
        if written > self.limit:
            path.unlink(missing_ok=True)
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is more than {self.limit} bytes (max_svg_bytes)")


def open_regular(path: Path) -> int:
    """Open a file for reading without ever blocking; only a regular file is accepted.

    Raises:
        Failure: ``input_not_found`` when the path is missing, unreadable, or a directory, FIFO, socket or device.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOCTTY)
    except OSError as error:
        raise Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {path}: {error}") from error
    kind = os.fstat(descriptor).st_mode
    if not stat.S_ISREG(kind):
        os.close(descriptor)
        what = ("a directory" if stat.S_ISDIR(kind) else "a FIFO" if stat.S_ISFIFO(kind) else "a socket" if stat.S_ISSOCK(kind)
                else "a device")
        raise Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {path}: it is {what}, not a regular file")
    return descriptor
