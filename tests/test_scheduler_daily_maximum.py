"""AQ #14: the scheduler check and the operator's daily maximum (``max_runs_per_day``, UTC day, 1 to 100).

A used-up maximum is no fault; a scheduler that really failed must still be reported, also during such a pause.
``_day`` replays the API's real gate minute by minute and asks the check every five minutes, like the timer.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from deploy.techi_ops import monitor
from deploy.techi_ops.common import Result
from deploy.techi_ops.monitor import Monitor
from maq_api.scheduling import gate
from maq_api.scheduling import settings as modes
from maq_api.scheduling.scanner import ScanEvent
from maq_api.scheduling.settings import DEFAULTS, Mode
from maq_api.services import analysis_schedule

HOUR = 3600
LIMIT = timedelta(hours=2)  # two periods of 60 minutes
DAY = datetime(2026, 12, 22, tzinfo=UTC)  # a Tuesday
HYBRID = {"mode": "ADAPTIVE_HYBRID", "dry_run": False, "periodic_context_minutes": 60, "max_cycles_per_hour": 3}  # fmt: skip


def _check(data: dict[str, Any], now: datetime = DAY + timedelta(hours=20), silent: bool = False) -> monitor.Check:  # fmt: skip
    return Monitor(["docker"], run=lambda _a: Result(0, "", ""), now=lambda: now).scheduler(data, silent)  # fmt: skip


def _used_up(**changes: Any) -> dict[str, Any]:
    """The maximum (44) is used up; the last scheduled run started 3 hours ago and the scheduler still ticks."""
    return {
        "schedule": {"enabled": True, "max_runs_per_day": 44},
        "mode": HYBRID,
        "last_scheduled_run_age_s": 3 * HOUR,
        "last_scheduled_request_age_s": 3 * HOUR + 1,
        "runs_today": 44,
        "runs_yesterday": 0,
        "schedule_changed_age_s": 90 * HOUR,
        "schedule_state_age_s": 3 * HOUR,
        "mode_state_age_s": 20,
        "open_request_age_s": None,
        "schedule_error": False,
        **changes,
    }


def _maximum(value: Any) -> dict[str, Any]:
    return {"enabled": True, "max_runs_per_day": value}


# ---------------------------------------------------------------------------------------------- one reading
@pytest.mark.parametrize("maximum", [1, 30, 44, 58, 60, 100])
def test_every_maximum_is_read_from_the_schedule(maximum: int) -> None:
    full = _check(_used_up(schedule=_maximum(maximum), runs_today=maximum))
    assert full.status == "ok" and f"({maximum}/{maximum} " in full.detail
    left = _check(_used_up(schedule=_maximum(maximum), runs_today=maximum - 1))
    assert left.status == "warn" and "no scheduled real run within 120 min" in left.detail


@pytest.mark.parametrize(
    "changes",
    [
        {"last_scheduled_run_age_s": None},  # nothing ever started
        {"last_scheduled_request_age_s": 60},  # requests go on, none of them starts
        {"last_scheduled_request_age_s": 2 * HOUR},  # only the newest one never started
        {"runs_today": 0, "runs_yesterday": 44, "last_scheduled_request_age_s": 2 * HOUR},
        {"open_request_age_s": 5401},  # an analysis hangs: every later one waits for it
        {"schedule": _maximum(None)},
        {"schedule": _maximum(float("inf"))},
        {"mode_state_age_s": 2 * HOUR + 1},  # the scheduler itself stopped during the pause
        {"mode_state_age_s": None},
        {"runs_today": None},
        {"last_scheduled_request_age_s": None},
        {"schedule": _maximum("many")},
        {"schedule": _maximum(0)},
        {"schedule": _maximum(500)},  # counts as 100, as in the API
        {"runs_today": 0, "runs_yesterday": 44},  # far from midnight
    ],
)
def test_the_maximum_never_hides_a_fault(changes: dict[str, Any]) -> None:
    assert _check(_used_up(**changes)).status == "warn"


def test_an_analysis_that_is_still_running_is_no_fault() -> None:
    assert _check(_used_up(open_request_age_s=600)).status == "ok"


def test_a_missing_reading_keeps_the_warning() -> None:
    for key in set(_used_up()) - {"schedule", "mode", "schedule_state_age_s", "schedule_error"}:  # the last two: FIXED_INTERVAL only
        data = _used_up()
        del data[key]
        assert _check(data).status == "warn", key


def test_fixed_interval_has_its_own_sign_of_life() -> None:
    fixed = {"schedule": {**_maximum(44), "interval_minutes": 30}, "mode": {"mode": "FIXED_INTERVAL"}}
    assert _check(_used_up(**fixed, schedule_state_age_s=29 * 60, mode_state_age_s=None)).status == "ok"  # fmt: skip
    assert _check(_used_up(**fixed, schedule_state_age_s=61 * 60)).status == "warn"
    failing = _used_up(**fixed, schedule_state_age_s=9, schedule_error=True)  # every tick raises and writes the row
    assert _check(failing).status == "warn"
    once = {**failing, "schedule_state_age_s": 15 * 60}  # one failed tick; the next interval writes the row again
    assert _check(once).status == "ok"


def _closed(**changes: Any) -> dict[str, Any]:
    """A holiday on a weekday: runs are left, the last one is nine hours old, the scheduler says itself that the market is closed."""
    return _used_up(**{"runs_today": 0, "last_scheduled_run_age_s": 9 * HOUR, "last_scheduled_request_age_s": 9 * HOUR + 1,
                       "market_closed_age_s": 12, **changes})  # fmt: skip


def test_a_closed_market_is_no_fault_and_ends_an_earlier_warning_only_while_it_lasts() -> None:
    for silent in (False, True):
        check = _check(_closed(), silent=silent)
        assert check.status == "ok" and "market closed" in check.detail and check.data["silent"] is False
        assert _check(_closed(market_closed_age_s=None), silent=silent).status == "warn"  # the opening, and still no run
    assert _check(_closed(market_closed_age_s=-0.4)).status == "ok"  # the clocks of the API and the database


@pytest.mark.parametrize("changes", [
    {"market_closed_age_s": 301},  # said once, not repeated: the scheduler stands still or something else stops it
    {"market_closed_age_s": -60}, {"market_closed_age_s": "soon"},
    {"mode_state_age_s": 2 * HOUR + 1}, {"mode_state_age_s": None},  # the scheduler stopped
    {"open_request_age_s": 5401},  # an analysis hangs
    {"last_scheduled_request_age_s": 60},  # requests that never start
    {"last_scheduled_run_age_s": None},  # nothing ever ran
    {"mode": {"mode": "FIXED_INTERVAL"}},  # its state does not carry the statement
])  # fmt: skip
def test_a_closed_market_never_hides_a_fault(changes: dict[str, Any]) -> None:
    assert _check(_closed(**changes)).status == "warn"


def test_a_changed_schedule_counts_from_the_change_and_never_clears_a_warning() -> None:
    raised = _used_up(schedule=_maximum(60), schedule_changed_age_s=60)
    assert _check(raised).status == "ok"
    assert _check(raised, silent=True).status == "warn"
    assert _check({**raised, "schedule_changed_age_s": 2 * HOUR + 1}).status == "warn"
    lowered = _used_up(schedule=_maximum(30), schedule_changed_age_s=60)
    assert "(44/30 " in _check(lowered).detail
    assert _check(lowered, silent=True).status == "warn"


def test_only_missing_runs_make_the_warning_last(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Through ``main`` and its state file: a busy database is forgotten at once, missing runs are not."""
    state, reply = tmp_path / "health.json", {"now": ""}
    m = Monitor(["docker"], run=lambda _a: Result(0, reply["now"], ""), now=lambda: DAY + timedelta(hours=20))
    skip = ("containers", "postgres", "readiness", "backup", "disk", "memory", "app_errors", "sandbox_image", "worker",
            "scalping", "terminals", "gateway_data")  # fmt: skip
    args = ["--state", str(state), *(word for name in skip for word in ("--skip", name))]

    def level(data: dict[str, Any] | None) -> str:
        reply["now"] = json.dumps(data) if data else ""
        monitor.main(args, m)
        return str(json.loads(state.read_text())["scheduler"])

    changed = _used_up(schedule_changed_age_s=HOUR)  # the operator saved the schedule after the last run
    assert [level(changed), level(None), level(changed)] == ["ok", "warn", "ok"]
    silent = _used_up(schedule=_maximum(60))
    assert level(silent) == "warn"
    assert [level(changed), level(None), level(changed)] == ["warn", "warn", "warn"]
    assert level({**changed, "last_scheduled_run_age_s": 60}) == "ok"
    assert level(changed) == "ok"
    # the scheduler stood still during the pause and ticks again: nothing is missing
    assert [level({**changed, "mode_state_age_s": 3 * HOUR}), level(changed)] == ["warn", "ok"]
    # switched off and on again by the operator: the new start has its two periods
    assert level(silent) == "warn"
    assert [level({**changed, "schedule": {"enabled": False}}), level(changed)] == ["ok", "ok"]


def test_the_constants_follow_the_api() -> None:
    assert analysis_schedule.DEFAULTS["max_runs_per_day"] == monitor.RUNS_DEFAULT
    assert analysis_schedule.MT5_RUNS_CAP == monitor.RUNS_CAP
    assert analysis_schedule.KEY_PREFIX == "sched-"
    assert monitor.OPS_QUERY.count("LIKE 'sched-%'") == 4
    assert "'start:market_closed'" in monitor.OPS_QUERY  # scheduling.runtime writes f"start:{result}"
    for key in (analysis_schedule.CONFIG_KEY, analysis_schedule.STATE_KEY, modes.SETTINGS_KEY, modes.STATE_KEY):
        assert f"'{key}'" in monitor.OPS_QUERY


# ---------------------------------------------------------------------------------------------- whole days
Limit = Callable[[datetime], int]


def _replay(maximum: Limit, hours: int, *, busy_market: bool = True, start: datetime = DAY,
            starts_fail: Callable[[datetime], bool] = lambda _t: False,
            stopped: Callable[[datetime], bool] = lambda _t: False,
            hangs: Callable[[datetime], bool] = lambda _t: False,
            creates: bool = False) -> list[tuple[datetime, str, str]]:  # fmt: skip
    """The levels of the check every five minutes. ``stopped``: no tick at all. ``starts_fail``: ticks go on, nothing
    starts; with ``creates`` the requests are still written. ``hangs``: a run that starts then never ends."""
    settings = {**DEFAULTS, **HYBRID}
    requests: list[datetime] = [start - timedelta(minutes=30)]
    runs = list(requests)
    alive, changed, known = start, start - timedelta(days=5), maximum(start)
    triggers: dict[str, str] = {}
    hanging: datetime | None = None
    silent, out = False, []
    for minute in range(hours * 60):
        now = start + timedelta(minutes=minute)
        midnight = now.replace(hour=0, minute=0)
        if maximum(now) != known:
            known, changed = maximum(now), now
        if minute % 5 == 0:  # before the tick: the worst order for a change of this minute
            data = {
                "schedule": _maximum(known), "mode": HYBRID,
                "last_scheduled_run_age_s": (now - runs[-1]).total_seconds(),
                "last_scheduled_request_age_s": (now - requests[-1]).total_seconds(),
                "runs_today": sum(r >= midnight for r in requests),
                "runs_yesterday": sum(midnight - timedelta(hours=24) <= r < midnight for r in requests),
                "schedule_changed_age_s": (now - changed).total_seconds(),
                "schedule_state_age_s": (now - runs[-1]).total_seconds(),
                "mode_state_age_s": (now - alive).total_seconds(),
                "open_request_age_s": (now - hanging).total_seconds() if hanging else None,
            }  # fmt: skip
            check = _check(data, now, silent)
            silent = check.data["silent"]
            out.append((now, check.status, check.detail))
        if stopped(now):
            continue
        alive = now
        kinds = ["candle_closed"] if minute % 15 == 0 else []
        if busy_market and minute % 10 == 5:
            kinds.append("breakout")
        events = [ScanEvent(symbol="XAUUSD", timeframe="M15", kind=kind, at=now, bar_time=now,
                            detail={"version_id": str(minute)}) for kind in kinds]  # fmt: skip
        decision = gate.decide(gate.GateInput(
            mode=Mode.ADAPTIVE_HYBRID, busy=hanging is not None, settings=settings, now=now, events=events, analysis_timeframe="M15",
            runs_today=sum(r >= midnight for r in requests), max_runs_per_day=known,
            starts=requests[-5:], last_periodic_at=requests[-1], recent_triggers=triggers))  # fmt: skip
        if decision.action != "start" or (starts_fail(now) and not creates):
            continue
        requests.append(now)
        if not starts_fail(now):
            runs.append(now)
            hanging = now if hangs(now) else None
    return out


def _bad(levels: list[tuple[datetime, str, str]]) -> list[tuple[datetime, str]]:
    return [(at, detail) for at, status, detail in levels if status != "ok"]


@pytest.mark.parametrize("maximum", [30, 44, 58, 60, 100])
def test_three_healthy_days_give_no_warning(maximum: int) -> None:
    levels = _replay(lambda _t: maximum, 72)
    assert _bad(levels) == []
    paused = any("daily maximum reached (" in detail for _, _, detail in levels)
    assert paused is (maximum <= 60)  # 3 an hour: at most 72 a day


@pytest.mark.parametrize(("before", "after"), [(44, 60), (30, 100), (60, 30), (58, 44), (100, 30)])
@pytest.mark.parametrize("hour", [3, 12, 19, 23])
def test_a_change_during_the_day_gives_no_warning(before: int, after: int, hour: int) -> None:
    at = DAY + timedelta(hours=hour, minutes=5)
    assert _bad(_replay(lambda t: before if t < at else after, 48)) == []


@pytest.mark.parametrize("maximum", [30, 44, 58, 60, 100])
@pytest.mark.parametrize("hour", [2, 11, 16, 20, 23])
def test_a_stopped_scheduler_is_reported_within_two_hours_also_during_the_pause(maximum: int, hour: int) -> None:  # fmt: skip
    at = DAY + timedelta(hours=hour)
    first = _bad(_replay(lambda _t: maximum, 48, stopped=lambda t: t >= at))[0][0]
    assert at < first <= at + LIMIT + timedelta(minutes=5)


@pytest.mark.parametrize("maximum", [30, 44, 58, 60, 100])
def test_a_run_that_hangs_is_reported_also_when_it_is_the_last_of_the_day(maximum: int) -> None:
    ends = [at for at, _, detail in _replay(lambda _t: maximum, 24) if "reached (" in detail]
    # the run before the pause; the pause text appears two hours after it
    at = ends[0] - LIMIT - timedelta(minutes=10) if ends else DAY + timedelta(hours=9)
    first = _bad(_replay(lambda _t: maximum, 48, hangs=lambda t: t >= at))[0][0]
    assert at < first <= at + LIMIT + timedelta(minutes=30)


@pytest.mark.parametrize("interval", [30, 60, 240])
@pytest.mark.parametrize("maximum", [3, 30, 44])
def test_fixed_interval_days(interval: int, maximum: int) -> None:
    """One run an interval until the maximum; at the maximum the state row is written once an interval. Then it stops."""
    step, end = timedelta(minutes=interval), DAY + timedelta(hours=60)
    schedule = {**_maximum(maximum), "interval_minutes": interval}
    runs, alive, silent, now, levels = [DAY - step], DAY - step, False, DAY, []
    while now < end + 2 * step + timedelta(minutes=10):
        midnight = now.replace(hour=0, minute=0)
        today = sum(r >= midnight for r in runs)
        check = _check(_used_up(
            schedule=schedule, mode={"mode": "FIXED_INTERVAL"}, runs_today=today,
            runs_yesterday=sum(midnight - timedelta(hours=24) <= r < midnight for r in runs),
            last_scheduled_run_age_s=(now - runs[-1]).total_seconds(),
            last_scheduled_request_age_s=(now - runs[-1]).total_seconds(),
            schedule_state_age_s=(now - alive).total_seconds(), mode_state_age_s=None), now, silent)  # fmt: skip
        silent = check.data["silent"]
        levels.append((now, check.status))
        if now < end and (now - DAY) % step == timedelta(0):
            alive = now
            if today < maximum:
                runs.append(now)
        now += timedelta(minutes=5)
    assert all(status == "ok" for at, status in levels if at < end)
    assert levels[-1][1] == "warn"


def test_a_new_maximum_never_ends_a_real_warning() -> None:
    fault, lowered = DAY + timedelta(hours=12), DAY + timedelta(hours=16)
    levels = _replay(lambda t: 60 if t < lowered else 30, 30, starts_fail=lambda t: t >= fault)
    assert all(status == "warn" for at, status, _ in levels if at >= fault + LIMIT + timedelta(minutes=5))


@pytest.mark.parametrize("creates", [False, True])
@pytest.mark.parametrize("maximum", [30, 44, 58, 60, 100])
@pytest.mark.parametrize("hour", [2, 11, 16, 20, 23])
def test_starts_that_fail_are_reported_two_hours_after_a_run_was_possible(maximum: int, hour: int, creates: bool) -> None:  # fmt: skip
    at = DAY + timedelta(hours=hour)
    levels = _replay(lambda _t: maximum, 48, starts_fail=lambda t: t >= at, creates=creates)
    first = _bad(levels)[0][0]
    paused = any(t >= at and "reached (" in detail for t, _, detail in levels if t < first)
    possible = DAY + timedelta(days=1) if paused else at
    assert first <= possible + LIMIT + timedelta(minutes=5)
    if not creates:  # nothing but a real run clears it
        assert all(status == "warn" for t, status, _ in levels if first <= t < DAY + timedelta(days=1))


def test_a_raise_that_does_not_bring_the_runs_back_is_reported() -> None:
    at = DAY + timedelta(hours=20)
    levels = _replay(lambda t: 44 if t < at else 60, 24, starts_fail=lambda t: t >= at)
    assert _bad(levels)[0][0] <= at + LIMIT + timedelta(minutes=5)


# ---------------------------------------------------------------------------------------------- days and clocks
@pytest.mark.parametrize("zone", ["Europe/Tirane", "America/New_York", "UTC"])
@pytest.mark.parametrize("day", ["2026-10-25", "2026-11-01", "2027-03-14", "2027-03-28", "2026-12-22"])
def test_the_day_is_the_utc_day_in_every_time_zone_and_on_clock_change_days(day: str, zone: str) -> None:  # fmt: skip
    """The host's zone or the clock change moves nothing; weekend days are asked without the closure."""
    start = datetime.fromisoformat(f"{day}T00:00:00+00:00")
    data = _used_up(runs_today=0, runs_yesterday=44, last_scheduled_run_age_s=9 * HOUR,
                    last_scheduled_request_age_s=9 * HOUR)  # fmt: skip
    for minutes, expected in [(1, True), (120, True), (121, False), (23 * 60 + 59, False)]:
        now = (start + timedelta(minutes=minutes)).astimezone(ZoneInfo(zone))
        check = Monitor(["docker"], run=lambda _a: Result(0, "", ""), now=lambda now=now: now)
        reason = check._no_run_expected(data["schedule"], data, 9 * HOUR, 2 * HOUR, "ADAPTIVE_HYBRID", False)
        assert (reason is not None) is expected, (minutes, reason)


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"), reason="needs MAQ_TEST_POSTGRES_URL")
def test_postgresql_counts_the_utc_day_like_the_api() -> None:
    import sqlalchemy as sa

    engine = sa.create_engine(os.environ["MAQ_TEST_POSTGRES_URL"])
    with engine.connect() as db:  # temporary tables hide the real ones; the transaction is rolled back
        db.execute(sa.text("CREATE TEMP TABLE market_snapshots (observed_at timestamptz, source text)"))
        db.execute(sa.text("CREATE TEMP TABLE dashboard_settings (key text, value json, updated_at timestamptz)"))
        db.execute(sa.text("CREATE TEMP TABLE analysis_requests (idempotency_key text, mode text, provenance json, "
                           "created_at timestamptz, started_at timestamptz, state text DEFAULT 'completed')"))  # fmt: skip
        insert = sa.text("INSERT INTO analysis_requests (idempotency_key, mode, provenance, created_at, started_at) VALUES (:k, 'research', "
                         "'{\"trigger\": {\"kind\": \"schedule\"}}', :at, :at)")  # fmt: skip
        for day in ("2026-10-25", "2026-11-01", "2027-03-14", "2027-03-28", "2026-12-22"):
            midnight = datetime.fromisoformat(f"{day}T00:00:00+00:00")
            db.execute(sa.text("DELETE FROM analysis_requests"))
            for key, seconds in [("sched-a", 0), ("sched-b", 86399), ("sched-c", -1), ("sched-d", -86400),
                                 ("sched-e", -86401), ("schedc-f", 5), ("manual-g", 5)]:  # fmt: skip
                db.execute(insert, {"k": key, "at": midnight + timedelta(seconds=seconds)})
            for zone in ("UTC", "Europe/Tirane", "America/New_York"):
                db.execute(sa.text(f"SET LOCAL timezone = '{zone}'"))
                for hour in (0, 1, 2, 12, 23):
                    now = midnight + timedelta(hours=hour, minutes=59, seconds=59)
                    query = re.sub(r"\bnow\(\)", f"'{now.isoformat()}'::timestamptz", monitor.OPS_QUERY)
                    value = db.connection.cursor().execute(query).fetchone()[0]
                    assert (value["runs_today"], value["runs_yesterday"]) == (2, 2), (day, zone, hour)
                    assert value["open_request_age_s"] is None
        db.execute(sa.text("UPDATE analysis_requests SET state = 'queued', started_at = NULL"
                           " WHERE idempotency_key = 'manual-g'"))  # fmt: skip
        value = db.connection.cursor().execute(monitor.OPS_QUERY).fetchone()[0]
        assert value["open_request_age_s"] is not None  # a run started by hand blocks the scheduler as well
        db.rollback()
    engine.dispose()
