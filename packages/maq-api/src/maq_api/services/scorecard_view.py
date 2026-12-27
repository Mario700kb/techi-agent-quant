"""The A7 decision scorecard for the dashboard: reads the file that the host command writes (``scorecard-update --display``), nothing else.

No database, no quote, no calculation, and no import of the measurement: the page can never start one. A missing, damaged or foreign
file is said; an old one is ``overdue``, which is also how a timer that stopped becomes visible.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

SCHEMA: Final = "techi-scorecard-view/1"
SOURCE: Final = "techi-scorecard-display/1"
MAX_BYTES: Final = 4 * 1024 * 1024
#: the timer runs every hour; two missed starts are a fault
OVERDUE: Final = timedelta(hours=2, minutes=15)
_SHOWN: Final = ("authorization", "written_at", "min_sessions", "run", "status", "report")


def _load(path: Path) -> dict[str, Any]:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError("not a scorecard file")
        found = json.loads(handle.read(MAX_BYTES))
    if (
        not isinstance(found, dict)
        or found.get("schema") != SOURCE
        or not {*_SHOWN} <= found.keys()
    ):
        raise ValueError("not a scorecard file")
    return found


def view(path: Path | None, now: datetime) -> dict[str, Any]:
    out: dict[str, Any] = {"schema": SCHEMA, "available": False, "reason": "not_written", "overdue": False, "written_at": None,
                           "min_sessions": 20, "authorization": None, "run": None, "status": None, "report": None}  # fmt: skip
    if path is None:
        return out
    try:
        found = _load(path)
        written = datetime.fromisoformat(found["written_at"])
        age = now - (written if written.tzinfo else written.replace(tzinfo=UTC))
    except FileNotFoundError:
        return out
    except (OSError, ValueError, TypeError):
        return {**out, "reason": "unreadable"}
    return {
        **out,
        **{k: found[k] for k in _SHOWN},
        "available": True,
        "reason": None,
        "overdue": age > OVERDUE,
    }
