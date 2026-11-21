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
    monkeypatch.setattr(service, "selectable_agents", lambda: dict.fromkeys(("gpt", "deepseek")))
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
    assert tick(paid, datetime.now(UTC) + timedelta(minutes=16)) == "max_runs"
    context = paid.app.state.context  # type: ignore[attr-defined]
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
