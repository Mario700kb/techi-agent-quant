"""Scheduled real AI analysis (ADR-0018 Amendment 3): off by default, reauth, same gates."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import AnalysisRequest, ConfigAuditEvent
from tests.auth_support import PASSWORD, fresh_code
from tests.factories import research_signal

URL = "/api/v1/config/analysis-schedule"


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


@pytest.fixture
def paid(make_client: Any, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from maq_brokers.mt5 import Mt5Broker
    from maq_core.clock import ManualClock
    from tests.fakes.mt5_server import SimulatedTerminal

    now = datetime.now(UTC).replace(microsecond=0)
    sim = SimulatedTerminal(now=now)
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    sim.set_rates(
        "EURUSD", [1.08 + i * 0.0001 for i in range(120)], start=int(now.timestamp()) - 7200
    )
    client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(now)),
                         paid_analysis_enabled=True, instruments=("EURUSD",))  # fmt: skip
    client.post("/api/v1/gateway/diagnostics")
    service = client.app.state.context.analysis  # type: ignore[attr-defined]

    class Agent:
        def __init__(self, name: str) -> None:
            self.name, self.model, self.last_usage = name, f"fake-{name}", None

        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            return research_signal(model=self.name, action="HOLD", context={"regime": "ranging"})

    service._factory = lambda mode, ids: [Agent(i) for i in ids]
    monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(("gpt", "deepseek")))
    return client


def tick(client: TestClient, now: datetime | None = None) -> str:
    scheduler = client.app.state.context.scheduler  # type: ignore[attr-defined]
    return client.portal.call(scheduler.tick, now)  # type: ignore[union-attr]


def wait_idle(client: TestClient) -> None:
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            if service.active(db) is None:
                return
        time.sleep(0.05)
    raise AssertionError("the scheduled run did not finish")


def quote_check_at_the_real_time(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the quote check on the wall clock while a test moves the schedule's clock forward.

    The simulated quote is stamped "now"; asked about now + 16 min it looks 16 min old, which
    on a weekend is classified as a closed market. These tests then failed every Saturday and
    Sunday ('market_closed' != 'started'). The schedule's own due times still use the moved clock.
    """
    monitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    real = monitor.verdict
    monkeypatch.setattr(monitor, "verdict", lambda instrument, now=None: real(instrument))


def enable(client: TestClient, **extra: Any) -> Any:
    body = {"enabled": True, "interval_minutes": 15, "instruments": ["EURUSD"], "timeframe": "M15",
            "agents": ["gpt", "deepseek"], "max_runs_per_day": 40, **extra, **reauth(client)}  # fmt: skip
    return client.put(URL, json=body)


def test_off_by_default_and_turning_on_needs_reauth(paid: TestClient) -> None:
    view = paid.get(URL).json()
    assert view["config"]["enabled"] is False and tick(paid) == "off"
    bare = paid.put(URL, json={"enabled": True, "instruments": ["EURUSD"], "agents": ["gpt"]})
    assert bare.status_code == 403  # reauth_required
    bad = enable(paid, interval_minutes=5)
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_interval"
    on = enable(paid)
    assert on.status_code == 200 and on.json()["config"]["enabled"] is True
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        actions = [e.action for e in db.scalars(select(ConfigAuditEvent))]
    assert "config.analysis_schedule_enabled" in actions


def test_runs_when_due_then_waits_for_the_interval(paid: TestClient,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    quote_check_at_the_real_time(paid, monkeypatch)
    enable(paid)
    assert tick(paid) == "started"
    wait_idle(paid)
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        (request,) = db.scalars(select(AnalysisRequest)).all()
        assert request.idempotency_key.startswith("sched-") and request.cost_acknowledged
        assert request.provenance["trigger"]["kind"] == "schedule"
        assert request.state in ("completed", "partial", "failed")
    assert tick(paid) == "waiting"  # the next cycle starts 15 min after this one
    assert tick(paid, datetime.now(UTC) + timedelta(minutes=16)) == "started"
    wait_idle(paid)
    assert paid.get(URL).json()["runs_today"] == 2


def test_the_daily_maximum_and_the_switches_stop_it(paid: TestClient) -> None:
    enable(paid, max_runs_per_day=1)
    assert tick(paid) == "started"
    wait_idle(paid)
    context = paid.app.state.context  # type: ignore[attr-defined]
    later = datetime.now(UTC) + timedelta(minutes=16)
    with context.database.session() as db:  # the day of the second tick, also around midnight UTC
        (run,) = db.scalars(select(AnalysisRequest)).all()
        run.created_at = later
    assert tick(paid, later) == "max_runs"
    with context.database.session() as db:
        context.analysis.set_paid_switch(db, False, None)
    assert tick(paid, datetime.now(UTC) + timedelta(minutes=40)) == "paid_off"
    off = paid.put(URL, json={"enabled": False})  # inside the 5-minute reauth window
    assert off.status_code == 200 and off.json()["config"]["enabled"] is False
    assert tick(paid) == "off"


def test_the_server_ceiling_is_respected(client: TestClient) -> None:
    refused = enable(client)
    assert refused.status_code == 409 and refused.json()["error"] == "server_disabled"


def test_a_closed_market_waits_for_the_reopening_without_a_call(paid: TestClient,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.services.freshness import Freshness, Session, Verdict

    enable(paid)
    reopen = datetime.now(UTC) + timedelta(minutes=37)
    monitor = paid.app.state.context.monitor  # type: ignore[attr-defined]
    monkeypatch.setattr(monitor, "verdict", lambda instrument, now=None: Verdict(
        Freshness.MARKET_CLOSED, "daily_break", "market closed (daily break)", 1400.0, 120,
        Session("closed", "daily_break", reopen)))  # fmt: skip
    assert tick(paid) == "market_closed"
    state = paid.get(URL).json()["state"]
    assert (
        "market closed for EURUSD" in state["last_result"] and "no AI call" in state["last_result"]
    )
    assert datetime.fromisoformat(state["next_run_at"]) == reopen
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert db.scalars(select(AnalysisRequest)).all() == []  # nothing was created
    assert tick(paid) == "waiting"


def test_a_new_interval_applies_to_the_planned_cycle(paid: TestClient,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    # Found live 2026-11-19: 61 -> 20 minutes left the next run 61 minutes after the last one.
    quote_check_at_the_real_time(paid, monkeypatch)
    enable(paid, interval_minutes=60)
    assert tick(paid) == "started"
    wait_idle(paid)
    state = paid.get(URL).json()["state"]
    started = datetime.fromisoformat(state["cycle_started_at"])
    assert datetime.fromisoformat(state["next_run_at"]) == started + timedelta(minutes=60)
    shorter = paid.put(URL, json={"interval_minutes": 20})  # inside the reauth window
    assert shorter.status_code == 200
    due = datetime.fromisoformat(paid.get(URL).json()["state"]["next_run_at"])
    assert due == started + timedelta(minutes=20)
    assert tick(paid, started + timedelta(minutes=21)) == "started"


def test_a_skip_or_refusal_stays_in_the_event_history(paid: TestClient,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.db.models import SystemEvent
    from maq_api.services.analysis import AnalysisError

    enable(paid)
    service = paid.app.state.context.analysis  # type: ignore[attr-defined]

    async def stale(*_: Any) -> Any:
        raise AnalysisError("stale", "the XAUUSD quote is 400 s old")

    monkeypatch.setattr(service, "market_context", stale)
    assert tick(paid) == "skipped"
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        events = [e.message for e in db.scalars(
            select(SystemEvent).where(SystemEvent.code == "analysis_schedule_skipped"))]  # fmt: skip
    assert any("skipped EURUSD" in m and "400 s old" in m for m in events)


def test_an_unexpected_error_is_visible(paid: TestClient) -> None:
    from maq_api.db.models import SystemEvent

    enable(paid)
    scheduler = paid.app.state.context.scheduler  # type: ignore[attr-defined]
    scheduler.record_failure(KeyError("x"))
    scheduler.record_failure(KeyError("x"))  # the same error is recorded once
    assert "error: KeyError" in paid.get(URL).json()["state"]["last_result"]
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert len(db.scalars(select(SystemEvent).where(
            SystemEvent.code == "analysis_schedule_skipped")).all()) == 1  # fmt: skip


# --------------------------------------------------------------------------- v03.4.8 (S-02)
# The schedule's calls are reserved: a manual run (or any run the schedule did not start) may only
# use what is left of an account's daily limit after the scheduled runs still planned today. No
# limit is raised; the scheduled runs themselves keep exactly the old rule.


def _put_setting(client: TestClient, key: str, value: dict[str, Any]) -> None:
    from maq_api.db.models import DashboardSetting

    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        row = db.get(DashboardSetting, key)
        if row is None:
            db.add(DashboardSetting(key=key, value=value))
        else:
            row.value = value


def _sched_requests(client: TestClient, count: int, at: datetime, prefix: str = "sched-") -> None:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        for i in range(count):
            db.add(AnalysisRequest(instrument="EURUSD", timeframe="M15", mode="research",
                                   agents={"ids": ["gpt"]}, state="completed", paid_calls=1,
                                   idempotency_key=f"{prefix}{i:024d}", created_at=at))  # fmt: skip


SCHEDULE = {"enabled": True, "interval_minutes": 30, "instruments": ["EURUSD"],
            "timeframe": "M15", "agents": ["claude", "gpt", "deepseek", "gemini"],
            "max_runs_per_day": 40}  # fmt: skip


def test_planned_runs_are_bounded_by_the_daily_maximum_and_the_cycles_left(
    client: TestClient,
) -> None:
    """The live case of 2026-11-25 15:44 UTC: 28 scheduled runs done, next cycle 15:52, every
    30 min -> 17 cycles before midnight, but only 12 of the daily maximum of 40 are left."""
    from maq_api.services import analysis_schedule as sched

    now = datetime(2026, 11, 25, 15, 44, tzinfo=UTC)
    _put_setting(client, "analysis_schedule", SCHEDULE)
    _put_setting(client, "analysis_schedule_state",
                 {"queue": [], "next_run_at": "2026-11-25T15:52:57+00:00"})  # fmt: skip
    _sched_requests(client, 28, now - timedelta(hours=1))
    _sched_requests(client, 5, now - timedelta(days=1), prefix="sched-y")  # yesterday: not counted
    _sched_requests(client, 3, now - timedelta(minutes=5), prefix="ui-")  # manual: not counted
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert sched.runs_today(db, now) == 28
        assert sched.planned_runs(db, now) == 12
        assert sched.reserved_calls(db, now) == dict.fromkeys(SCHEDULE["agents"], 12)
        late = datetime(2026, 11, 25, 22, 10, tzinfo=UTC)  # 22:10: cycles 22:10 ... 23:40 -> 4
        assert sched.planned_runs(db, late) == 4
        assert sched.planned_runs(db, datetime(2026, 11, 25, 23, 59, tzinfo=UTC)) == 1
    _put_setting(client, "analysis_schedule_state",
                 {"queue": [], "next_run_at": "2026-11-26T00:05:00+00:00"})  # fmt: skip
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert sched.planned_runs(db, datetime(2026, 11, 25, 23, 50, tzinfo=UTC)) == 0
    _put_setting(client, "analysis_schedule", {**SCHEDULE, "enabled": False})
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert sched.reserved_calls(db, now) == {}  # schedule off: nothing is reserved


def test_both_profiles_add_up_per_agent(client: TestClient) -> None:
    from maq_api.services import analysis_schedule as sched

    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
    _put_setting(client, "analysis_schedule", {**SCHEDULE, "max_runs_per_day": 10})
    _put_setting(client, "analysis_schedule_crypto",
                 {**SCHEDULE, "instruments": ["BTCUSDT", "ETHUSDT"], "agents": ["gpt", "claude"],
                  "interval_minutes": 240, "max_runs_per_day": 50})  # fmt: skip
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        # crypto: cycles 12:00, 16:00, 20:00 x 2 instruments = 6 (< 50)
        assert sched.planned_runs(db, now, sched.CRYPTO_PROFILE) == 6
        assert sched.reserved_calls(db, now) == {"claude": 16, "gpt": 16, "deepseek": 10,
                                                 "gemini": 10}  # fmt: skip


class _Account:
    def __init__(self, name: str, limit: int) -> None:
        self.id, self.daily_call_limit = f"acct-{name}", limit
        self.name, self.timeout_seconds = f"{name} test", 30


def _limits(paid: TestClient, monkeypatch: pytest.MonkeyPatch, used: dict[str, int],
            limit: int) -> None:  # fmt: skip
    from maq_api.services import ai_accounts

    service = paid.app.state.context.analysis  # type: ignore[attr-defined]
    accounts = {name: _Account(name, limit) for name in ("gpt", "deepseek")}
    monkeypatch.setattr(service, "enabled_accounts", lambda session: accounts)
    monkeypatch.setattr(ai_accounts, "calls_today",
                        lambda session, account_id, now=None: used[account_id])  # fmt: skip


def _manual(paid: TestClient) -> Any:
    from maq_api.services.analysis import AnalysisError

    service = paid.app.state.context.analysis  # type: ignore[attr-defined]
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        try:
            request, _code = service.create(db, instrument="EURUSD", timeframe="M15",
                                            mode="research", agents=["gpt", "deepseek"])  # fmt: skip
        except AnalysisError as error:
            db.rollback()
            return error
        return request.state


def test_a_manual_run_cannot_take_the_calls_the_schedule_still_needs(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    quote_check_at_the_real_time(paid, monkeypatch)
    used = {"acct-gpt": 3, "acct-deepseek": 3}
    _limits(paid, monkeypatch, used, limit=5)
    assert _manual(paid) == "awaiting_confirmation"  # no schedule: the plain limit, as before
    enable(paid, max_runs_per_day=1)  # one scheduled run still planned today: 1 call reserved
    assert _manual(paid) == "awaiting_confirmation"  # 3 used + 1 reserved < 5
    used.update({"acct-gpt": 4})
    refused = _manual(paid)
    assert refused.code == "usage_limit"
    assert "gpt: the 1 call(s) left of the daily limit (4/5 used today, UTC) are reserved for " \
           "the 1 scheduled run(s) still planned today" in str(refused)  # fmt: skip
    assert "deepseek" not in str(refused)
    # the schedule itself still runs on the last call (its own rule is unchanged) ...
    assert tick(paid) == "started"
    wait_idle(paid)
    # ... and once its daily maximum is used, nothing is reserved any more
    assert _manual(paid) == "awaiting_confirmation"
    used.update({"acct-gpt": 5})
    assert "daily limit reached (5/5" in str(_manual(paid))


def test_the_reserve_is_also_checked_at_confirmation(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services import analysis_schedule
    from maq_api.services.analysis import AnalysisError

    # noon: late in the UTC day only one cycle would be left to reserve
    noon = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(analysis_schedule, "_now", lambda: noon)
    used = {"acct-gpt": 0, "acct-deepseek": 0}
    _limits(paid, monkeypatch, used, limit=3)
    service = paid.app.state.context.analysis  # type: ignore[attr-defined]
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        request, code = service.create(db, instrument="EURUSD", timeframe="M15", mode="research",
                                       agents=["gpt"])  # fmt: skip
        request_id = request.id
    enable(paid, max_runs_per_day=2)  # turned on while the request waits: 2 calls reserved
    used.update({"acct-gpt": 1})
    session = paid.app.state.context.database.session  # type: ignore[attr-defined]
    with session() as db, pytest.raises(AnalysisError) as raised:
        service.confirm(db, request_id, code=code or "", acknowledge_costs=True)
    assert raised.value.code == "usage_limit" and "reserved for the 2 scheduled" in str(
        raised.value
    )


def test_the_scheduled_run_is_refused_only_at_the_limit_itself(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scheduler draws on the reserve: at 4/5 it starts, at 5/5 it is refused as before. (Since 2026-12-21 a daily
    maximum above an account's limit is refused when it is saved, so the maximum here equals the limit.)"""
    quote_check_at_the_real_time(paid, monkeypatch)
    used = {"acct-gpt": 4, "acct-deepseek": 0}
    _limits(paid, monkeypatch, used, limit=5)
    enable(paid, max_runs_per_day=5)
    assert tick(paid) == "started"
    wait_idle(paid)
    used.update({"acct-gpt": 5})
    assert tick(paid, datetime.now(UTC) + timedelta(minutes=16)) == "refused"
    state = paid.get(URL).json()["state"]
    assert "gpt: daily limit reached (5/5" in state["last_result"]


def test_a_fixed_interval_never_starts_a_fourth_run_within_an_hour(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The hard limit of 2026-12-17: every 15 minutes would be four an hour; the fourth waits until there is room."""
    quote_check_at_the_real_time(paid, monkeypatch)
    enable(paid)
    start = datetime.now(UTC)
    for minutes in (0, 16, 32):
        assert tick(paid, start + timedelta(minutes=minutes)) == "started"
        wait_idle(paid)
    assert tick(paid, start + timedelta(minutes=48)) == "max_per_hour"
    assert tick(paid, start + timedelta(minutes=61, seconds=30)) == "started"  # it kept its place
    wait_idle(paid)
    assert paid.get(URL).json()["runs_today"] == 4
