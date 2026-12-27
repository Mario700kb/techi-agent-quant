"""What the dashboard may show of the A7 decision scorecard: one file, written by the host command, read by the api.

The operator allowed this read-only display on 2026-12-27 as an addition to OD-07 (``DISPLAY_DECISION``). It changes nothing that was
registered: the protocol, its sha256, the recorded scope ("no dashboard" included) and every record stay as they are, because a changed
scope would close the measurement. The addition is about who may SEE the figures, never about how they are measured or used.

``scorecard-update --display FILE`` calls ``build`` in its own process after it recorded the finished sessions. The figures are those of
``scorecard_live.status`` and ``scorecard_live.report``, copied field by field and never computed again here. The report reads records
only, so it is made again only when another session was recorded or another release runs (without the fusion rules: the page shows no figure
that needs them, and reading every answer again would only cost the api container memory). The api serves the file (``services.scorecard_view``) and imports none
of this: opening a page measures nothing, reads no quote and costs the engines nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.intelligence import scorecard as sc
from maq_api.intelligence import scorecard_live as live

SCHEMA: Final = "techi-scorecard-display/1"
DISPLAY_DECISION: Final = "OD-07 addition, operator 2026-12-27: read-only display of progress and recorded results in the dashboard"
#: a changed projection below makes the kept report again
PROJECTION: Final = 1
#: below this count a figure would tell the result of single decisions: the count is shown, the figure is not
MIN_CELL: Final = 10
_SKILL: Final = ("verdict", "since", "sessions", "strength", "answers", "with_probability", "measured", "calls_on_the_stated_side",
                 "distinct_values", "rose", "brier", "brier_of_the_base_probability", "brier_of_one_half", "brier_skill",
                 "better_than_the_base_by", "calibration_gap", "calibration")  # fmt: skip
_CALLS: Final = ("verdict", "since", "sessions", "strength", "calls", "edge_net_atr")
_DIRECTION: Final = ("votes", "sessions", "hit_rate", "hit_rate_to_pay_costs")
_VERSION: Final = ("version", "first", "last", "answers", "votes", "sessions", "hit_rate")
_REPORT: Final = ("decisions", "sessions", "sessions_recorded", "scheduled_runs", "runs_without_result", "warming_up", "without_outcome",
                  "sessions_with_pruned_quotes", "runs_left_out", "unreadable_runs")  # fmt: skip
_STATUS: Final = ("registered", "from", "protocol_sha256", "protocol_unchanged", "sessions_recorded", "last_session", "sessions_waiting",
                  "waiting_beyond_the_quote_history", "retention_is_enough")  # fmt: skip


def _only(source: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    return {k: source[k] for k in names if k in source}


def _shown(
    source: Mapping[str, Any], names: Sequence[str], count: str, always: Sequence[str]
) -> dict[str, Any]:
    """The named figures; of a small cell only the counts and the verdict. An interval of fewer sessions than the method asks for is not
    an interval yet (of one session it has no width): its estimate stays, its ends do not."""
    found = _only(source, names if (source.get(count) or 0) >= MIN_CELL else always)
    few = sc.PROTOCOL["statistics"]["min_sessions"]
    return {k: {x: y for x, y in v.items() if x not in ("ci_low", "ci_high")} if isinstance(v, dict) and "ci_low" in v and v["sessions"] < few else v
            for k, v in found.items()}  # fmt: skip


def _skill(source: Mapping[str, Any]) -> dict[str, Any]:
    out = _shown(
        source,
        _SKILL,
        "measured",
        ("verdict", "since", "sessions", "answers", "with_probability", "measured"),
    )
    if "calibration" in out:
        out["calibration"] = [
            _shown(
                c, ("from", "to", "answers", "stated", "rose"), "answers", ("from", "to", "answers")
            )
            for c in out["calibration"]
        ]
    return out


def still_missing(session: Session, run: Mapping[str, Any]) -> dict[str, Any]:
    """A second start at the same time may have recorded the session that failed here: then nothing is missing."""
    done = set(live._recorded(session))
    return {
        **run,
        "failed": [f for f in run["failed"] if f["session"] not in done],
        "sessions_recorded": len(done),
    }


def _short(value: Any) -> str | None:
    return str(value)[:8] if value else None


def _versions(seen: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """The versions by name: hashes and model names, no snapshot content."""
    out: dict[str, list[dict[str, Any]]] = {}
    for subject, rows in seen.items():
        named = []
        for row in rows:
            detail, base = (
                row["detail"],
                _only(row, ("version", "first", "last", "answers", "came_back", "changed")),
            )
            if subject == sc.FUSION:
                base |= {
                    "fusion": _short(detail.get("fusion_config_sha256")),
                    "epoch": detail.get("decision_epoch"),
                }
            else:
                fields = json.dumps(detail.get("snapshot_fields")).encode()
                base |= {"model": detail.get("model"), "prompt": _short(detail.get("prompt_sha256")), "context": detail.get("request_epoch"),
                         "context_fields": hashlib.sha256(fields).hexdigest()[:8]}  # fmt: skip
            named.append(base)
        out[subject] = named
    return out


def _status(found: Mapping[str, Any]) -> dict[str, Any]:
    days = found["last_7_days"]
    versions = _versions(days["versions_seen"])
    last = [v["last"] for rows in versions.values() for v in rows]
    return {"from": None, "protocol_unchanged": False, "sessions_recorded": 0, "last_session": None, "sessions_waiting": [],
            "waiting_beyond_the_quote_history": [], **_only(found, _STATUS), "last_decision_at": max(last, default=None),
            "last_7_days": {**_only(days, ("decisions", "unreadable_runs", "runs_left_out", "probability")), "versions": versions}}  # fmt: skip


def _report(found: Mapping[str, Any]) -> dict[str, Any]:
    subjects = {}
    for name, block in found["subjects"].items():
        subjects[name] = {
            "calls": _shown(block, _CALLS, "calls", ("verdict", "since", "sessions", "calls")),
            "direction_60": _shown(block["direction"][str(sc.PRIMARY)], _DIRECTION, "votes", ("votes", "sessions")),
            "skill": _skill(block["skill"]) if "skill" in block else None,
            "versions": [_shown(v, _VERSION, "votes", ("version", "first", "last", "answers", "votes", "sessions")) for v in block["versions"]["each"]],
        }  # fmt: skip
    views = {
        view: [{"from": row["from"], "subjects": {s: _shown(x, ("calls", "sessions", "hit_rate"), "calls", ("calls", "sessions"))
                                                  for s, x in row["subjects"].items()}} for row in rows]
        for view, rows in found["views"].items()
    }  # fmt: skip
    return {
        **_only(found, _REPORT),
        "subjects": subjects,
        "views": views,
        "versions_seen": _versions(found["versions_seen"]),
    }


def build(session: Session, now: datetime, retention: int, replay: sc.Replay | None, run: Mapping[str, Any],
          kept: Mapping[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    """``run``: what this start of the command recorded. ``kept``: the file as it was: the same records give the same report."""
    status = live.status(session, now, retention, replay)
    measured = status["registered"] and status["protocol_unchanged"]
    key = (
        [
            PROJECTION,
            os.environ.get("MAQ_BUILD_COMMIT"),  # corrected code makes the report again
            sc.protocol_sha256(),
            status.get("sessions_recorded", 0),
            status.get("last_session"),
        ]
        if measured
        else None
    )
    if key is None:
        report = None
    elif (
        kept is not None
        and kept.get("schema") == SCHEMA
        and kept.get("report_key") == key
        and kept.get("report")
    ):
        report = kept["report"]
    else:
        report = _report(live.report(session, None))
    return {"schema": SCHEMA, "authorization": DISPLAY_DECISION, "written_at": now.isoformat(), "min_sessions": sc.PROTOCOL["statistics"]["min_sessions"],
            "run": {"at": now.isoformat(), "recorded": [r["session"] for r in run["recorded"]], "failed": list(run["failed"])},
            "status": _status(status), "report_key": key, "report": report}  # fmt: skip


def read(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def write(path: Path, content: Mapping[str, Any]) -> None:
    """At once: a reader sees the earlier file or the new one, never a part."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".scorecard-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(content, out, sort_keys=True, default=str)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
