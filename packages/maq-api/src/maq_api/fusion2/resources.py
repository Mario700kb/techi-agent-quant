"""Storage and load guard of the prospective collection. In memory; no database access.

No experiment stores raw quotes: the shared stream is the poll the baseline already makes, handed over in memory. What is
written is bounded (a few rows per trade or plan, one S0 aggregate per hour). Below ``PAUSE_FREE_GB`` of free disk nothing
new is written until ``RESUME_FREE_GB`` are free again; the gap then makes open pairs not comparable instead of wrong.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from collections import defaultdict
from typing import Any, Final

PAUSE_FREE_GB: Final = 5.0
RESUME_FREE_GB: Final = 6.0
CHECK_SECONDS: Final = 60.0
MAX_VALUES: Final = 5000


class Metrics:
    """Bounded lists of durations since the last ``drain`` (one S0 hour)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, list[float]] = defaultdict(list)

    def add(self, name: str, value: float) -> None:
        with self._lock:
            if len(self._values[name]) < MAX_VALUES:
                self._values[name].append(value)

    def drain(self) -> dict[str, list[float]]:
        with self._lock:
            out, self._values = dict(self._values), defaultdict(list)
            return out


METRICS: Final = Metrics()


class _Disk:
    checked_at: float = -CHECK_SECONDS
    free_gb: float | None = None
    paused: bool = False


_DISK = _Disk()


def free_gb() -> float | None:
    try:
        return round(shutil.disk_usage("/").free / 2**30, 2)
    except OSError:
        return None


def collection_paused() -> bool:
    """True while the disk is too full, or its state cannot be read."""
    now = time.monotonic()
    if now - _DISK.checked_at >= CHECK_SECONDS:
        _DISK.checked_at, _DISK.free_gb = now, free_gb()
        limit = RESUME_FREE_GB if _DISK.paused else PAUSE_FREE_GB
        _DISK.paused = _DISK.free_gb is None or _DISK.free_gb < limit
    return _DISK.paused


def memory_mb() -> float | None:
    """Resident memory of this process now (Linux), else its peak."""
    try:
        with open("/proc/self/statm", encoding="ascii") as file:
            return round(int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20, 1)
    except (OSError, ValueError, IndexError):
        pass
    try:
        import resource
    except ImportError:  # Windows development machine
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (2**20 if sys.platform == "darwin" else 2**10), 1)


def view() -> dict[str, Any]:
    paused = collection_paused()
    return {"disk_free_gb": _DISK.free_gb, "pause_below_gb": PAUSE_FREE_GB, "resume_above_gb": RESUME_FREE_GB,
            "collection_paused": paused, "api_memory_mb": memory_mb()}  # fmt: skip
