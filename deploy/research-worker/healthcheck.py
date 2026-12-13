"""F23 (independent audit 2026-12-13): Docker healthcheck of the research worker. Standard library only; it reads ONE
file and never touches the database, the launcher or the network.

    python /opt/research-worker/healthcheck.py      # compose.research-worker.yaml healthcheck

Healthy (exit 0) only when the heartbeat file written by ``research_worker.heartbeat`` (``techi-worker-heartbeat/1``)
exists, parses, is at most ``TECHI_WORKER_HEARTBEAT_MAX_AGE_SECONDS`` old (default ``MAX_AGE_DEFAULT``), is not dated
in the future beyond ``CLOCK_SKEW_SECONDS``, is not ``stopped`` and reports fewer than
``TECHI_WORKER_MAX_CONSECUTIVE_ERRORS`` job-loop errors in a row. Anything else: exit 1 with one line saying why (Docker
keeps it in ``.State.Health.Log``). A healthy worker is a live loop, never evidence that a backtest succeeded; stuck jobs
are reported separately from the database (``maq_api.research.worker_status``, ``GET /research/overview``).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

FORMAT = "techi-worker-heartbeat/1"
DEFAULT_PATH = "/tmp/techi-research-worker.heartbeat.json"  # noqa: S108 (the container's private tmpfs)
#: the longest legitimate pass without a beat: a lifecycle tick or the staging of one job (the launcher wait beats)
MAX_AGE_DEFAULT = 900
MAX_ERRORS_DEFAULT = 30  # about five minutes of failing passes (10 s poll)
CLOCK_SKEW_SECONDS = 60
MAX_BYTES = 4096


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else default


def check(
    path: Path, *, max_age: int, max_errors: int, now: float | None = None
) -> tuple[bool, str]:
    """(healthy, reason) for the heartbeat file at ``path``."""
    now = time.time() if now is None else now
    try:
        raw = path.read_bytes()[: MAX_BYTES + 1]
    except OSError as error:
        return False, f"no heartbeat ({error.__class__.__name__})"
    if len(raw) > MAX_BYTES:
        return False, "heartbeat too large"
    try:
        body: Any = json.loads(raw)
    except ValueError:
        return False, "heartbeat unreadable"
    if not isinstance(body, dict) or body.get("format") != FORMAT:
        return False, "heartbeat has another format"
    at = body.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return False, "heartbeat has no time"
    age = now - float(at)
    if age < -CLOCK_SKEW_SECONDS:
        return False, f"heartbeat dated {-age:.0f} s in the future"
    if age > max_age:
        return (
            False,
            f"heartbeat stale: {age:.0f} s old (limit {max_age} s, phase {body.get('phase')})",
        )
    if body.get("phase") == "stopped":
        return False, "worker stopped"
    errors = body.get("consecutive_errors", 0)
    if isinstance(errors, int) and errors >= max_errors:
        return False, f"{errors} job-loop errors in a row"
    return True, f"ok: {age:.0f} s old, phase {body.get('phase')}, job {body.get('job')}"


def main() -> int:
    path = Path(os.environ.get("TECHI_WORKER_HEARTBEAT") or DEFAULT_PATH)
    healthy, reason = check(
        path,
        max_age=_int_env("TECHI_WORKER_HEARTBEAT_MAX_AGE_SECONDS", MAX_AGE_DEFAULT),
        max_errors=_int_env("TECHI_WORKER_MAX_CONSECUTIVE_ERRORS", MAX_ERRORS_DEFAULT),
    )
    print(reason)
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
