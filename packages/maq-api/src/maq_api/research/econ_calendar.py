"""MCI (2026-12-14): the historical US macro release SCHEDULE registry ``techi-econ-calendar/1`` (2010-2017).

Data: ``econ_events_2010_2017.json`` (``techi-econ-calendar-source/1``), collected 2026-12-14 from public pages only
(ALFRED vintage dates for CPI-U NSA and PAYEMS, FRASER CPI Detailed Reports for the announced CPI times, the Federal
Reserve FOMC historical and press-release pages, the BLS shutdown reschedule table as reproduced publicly). Every event
names its source URL. bls.gov answered 403 to automated clients and was never bypassed.

Rules:
* SCHEDULE metadata only (dates, times, reschedules, press conferences): no released value, consensus or revision is
  stored (``VALUE_FIELDS`` refused); values and revisions would be a separate register.
* Times are the actual historical release times in America/New_York, converted to UTC with the historical DST rules
  (``zoneinfo``); never a modern recurring time. ``time_basis``: ``official`` (stated by a source for that release),
  ``derived`` (from a documented rule, e.g. FOMC about 14:15 ET before 2013-03-20) or ``standard`` (the agency's
  standard time; no source restated it for that release).
* FOMC publication-time regimes: 14:15 ET (derived) for non-press-conference meetings before 2013-03-20; the
  press-conference pages give 12:20-12:35 ET in 2011-2012; 14:00 ET from 2013-03-20 (press release 2013-03-13).
* 2013 shutdown: Employment Situation Sep -> 2013-10-22, CPI Sep -> 2013-10-30, Employment Situation Oct ->
  2013-11-08, CPI Oct -> 2013-11-20 (``rescheduled``; ``scheduled_date`` when the original date is sourced).
* ``completeness()`` checks 12 CPI + 12 NFP releases and 8 scheduled FOMC statements per year, the reschedules and
  the FOMC time regimes; any deviation is reported, never filled.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Collection
from datetime import UTC, date, datetime, time
from functools import lru_cache
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

FORMAT: Final = "techi-econ-calendar/1"
SOURCE_FORMAT: Final = "techi-econ-calendar-source/1"
DATA: Final = Path(__file__).with_name("econ_events_2010_2017.json")
DATA_SHA256: Final = "708deef2ff261d6877ce42112b7b1722544e670ef3adf2fc5bb09beec579ec06"
NEW_YORK: Final = ZoneInfo("America/New_York")
KINDS: Final = ("CPI", "NFP", "FOMC")
YEARS: Final = range(2010, 2018)
EXPECTED: Final = {"CPI": 12, "NFP": 12, "FOMC": 8}  # FOMC: scheduled meetings with a statement
VALUE_FIELDS: Final = frozenset({"actual", "value", "consensus", "forecast", "previous", "revision", "surprise"})
FOMC_14_00_FROM: Final = date(2013, 3, 20)
SHUTDOWN_2013: Final = {("NFP", "2013-09"): "2013-10-22", ("CPI", "2013-09"): "2013-10-30",
                        ("NFP", "2013-10"): "2013-11-08", ("CPI", "2013-10"): "2013-11-20"}  # fmt: skip


class CalendarError(ValueError):
    pass


@lru_cache(maxsize=1)
def _raw() -> dict[str, Any]:
    data = DATA.read_bytes()
    if hashlib.sha256(data).hexdigest() != DATA_SHA256:
        raise CalendarError("the reviewed calendar file changed: a new file is a reviewed change of DATA_SHA256")
    body = json.loads(data)
    if body.get("format") != SOURCE_FORMAT:
        raise CalendarError(f"format {SOURCE_FORMAT} expected")
    return dict(body)


def _event(e: dict[str, Any], kinds: Collection[str] = KINDS) -> dict[str, Any]:
    if VALUE_FIELDS & set(e):
        raise CalendarError(f"schedule metadata only: value fields {sorted(VALUE_FIELDS & set(e))} refused")
    if e["kind"] not in kinds or e["tz"] != "America/New_York":
        raise CalendarError(f"unknown kind or time zone: {e['kind']} {e['tz']}")
    day = date.fromisoformat(e["release_date"])
    hh, mm = (int(x) for x in e["local_time"].split(":"))
    local = datetime.combine(day, time(hh, mm), tzinfo=NEW_YORK)
    return {"id": f"{e['kind'].lower()}-{e['release_date']}" + ("-u" if e.get("unscheduled") else ""),
            "kind": e["kind"], "reference_period": e.get("reference_period"), "release_date": e["release_date"],
            "local_time": e["local_time"], "tz": e["tz"], "utc": local.astimezone(UTC).isoformat(),
            "utc_offset_hours": local.utcoffset().total_seconds() / 3600,  # type: ignore[union-attr]
            "time_basis": e["time_basis"], "scheduled_date": e.get("scheduled_date"),
            "rescheduled": bool(e.get("rescheduled")), "press_conference": e.get("press_conference"),
            "unscheduled": bool(e.get("unscheduled")), "source_url": e["source_url"]}  # fmt: skip


@lru_cache(maxsize=1)
def events() -> tuple[dict[str, Any], ...]:
    rows = sorted((_event(e) for e in _raw()["events"]), key=lambda r: (r["utc"], r["kind"]))
    ids = Counter(r["id"] for r in rows)
    if any(n > 1 for n in ids.values()):
        raise CalendarError(f"duplicate events: {[k for k, n in ids.items() if n > 1]}")
    return tuple(rows)


def between(start: datetime, end: datetime, kinds: tuple[str, ...] = KINDS) -> list[dict[str, Any]]:
    """Events with release UTC in [start, end) (schedule metadata only; no market data)."""
    return [e for e in events() if e["kind"] in kinds and start <= datetime.fromisoformat(e["utc"]) < end]


def completeness() -> dict[str, Any]:
    rows = events()
    counts = {k: dict.fromkeys(YEARS, 0) for k in KINDS}
    for e in rows:
        if e["kind"] == "FOMC" and e["unscheduled"]:
            continue
        counts[e["kind"]][int(e["release_date"][:4])] += 1
    problems = [f"{k} {y}: {n} (expected {EXPECTED[k]})" for k in KINDS for y, n in counts[k].items()
                if n != EXPECTED[k]]  # fmt: skip
    for (kind, ref), when in SHUTDOWN_2013.items():
        hit = [e for e in rows if e["kind"] == kind and e["reference_period"] == ref]
        if not hit or hit[0]["release_date"] != when or not hit[0]["rescheduled"]:
            problems.append(f"2013 shutdown reschedule missing: {kind} {ref} -> {when}")
    for e in rows:
        d = date.fromisoformat(e["release_date"])
        if e["kind"] in ("CPI", "NFP") and e["local_time"] != "08:30":
            problems.append(f"{e['id']}: {e['local_time']} (08:30 expected)")
        if e["kind"] == "FOMC" and not e["unscheduled"]:
            if d >= FOMC_14_00_FROM and e["local_time"] != "14:00":
                problems.append(f"{e['id']}: {e['local_time']} (14:00 from 2013-03-20)")
            if d < FOMC_14_00_FROM and not (e["local_time"] == "14:15" or (e["press_conference"]
                                                                           and "12:15" <= e["local_time"] <= "12:45")):
                problems.append(f"{e['id']}: {e['local_time']} (14:15, or 12:15-12:45 with a press conference)")
    basis = Counter((e["kind"], e["time_basis"]) for e in rows)
    return {"format": FORMAT, "data_sha256": DATA_SHA256, "events": len(rows), "complete": not problems,
            "problems": problems, "counts": {k: {str(y): n for y, n in v.items()} for k, v in counts.items()},
            "unscheduled_fomc": [e["id"] for e in rows if e["unscheduled"]],
            "time_basis": {f"{k}/{b}": n for (k, b), n in sorted(basis.items())},
            "gaps": list(_raw().get("gaps") or []),
            "scope": "schedule metadata only; no released values, consensus or revisions"}  # fmt: skip


# --------------------------------------------------------------------------- the published schedule (live context)
#: ``techi-econ-calendar-live/1`` (2026-12-26): the official 2027 release dates (OMB schedule for BLS, the Federal Reserve,
#: BEA, Census). Dates the agencies published, so they can still move: a new file is a reviewed change of LIVE_SHA256.
LIVE_FORMAT: Final = "techi-econ-calendar-live/1"
LIVE_DATA: Final = Path(__file__).with_name("econ_events_2027.json")
LIVE_SHA256: Final = "3541edeffd457822928a574495732ec20ad8acce17f66ff0899eb651a62ced89"
LIVE_KINDS: Final = ("CPI", "NFP", "FOMC", "PPI", "PCE", "GDP", "RETAIL")
#: after this many days the dates must be compared with the agencies again
LIVE_REVIEW_DAYS: Final = 120


@lru_cache(maxsize=1)
def live() -> dict[str, Any]:
    """``events`` with their coverage. A changed or unreadable file raises: never "no events"."""
    data = LIVE_DATA.read_bytes()
    if hashlib.sha256(data).hexdigest() != LIVE_SHA256:
        raise CalendarError("the reviewed 2027 calendar changed: a new file is a reviewed change of LIVE_SHA256")
    body = json.loads(data)
    if body.get("format") != "techi-econ-calendar-source/2":
        raise CalendarError("format techi-econ-calendar-source/2 expected")
    rows = sorted((_event(e, LIVE_KINDS) for e in body["events"]), key=lambda r: (r["utc"], r["kind"]))
    if len({r["id"] for r in rows}) != len(rows):
        raise CalendarError("duplicate events in the 2027 calendar")
    return {"format": LIVE_FORMAT, "data_sha256": LIVE_SHA256, "collected_at": body["collected_at"],
            "covers_from": body["covers_from"], "covers_until": body["covers_until"], "events": tuple(rows),
            "gaps": list(body["gaps"])}  # fmt: skip
