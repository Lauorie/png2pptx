"""Repository-wide pytest guard: the suite converts hostile inputs, so it only runs inside a memory-capped cgroup."""
from __future__ import annotations

from acceptance.memory_guard import require_memory_cap


def pytest_configure(config: object) -> None:
    """Abort before collection when the process has no memory cap (see ``acceptance/memory_guard.py``)."""
    require_memory_cap("pytest")
