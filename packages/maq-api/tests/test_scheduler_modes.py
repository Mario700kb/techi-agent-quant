"""Scheduler modes in the running app (v03.5.0): default unchanged, dry run, contexts, routes."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    AiMarketContext,
    AnalysisRequest,
    ConfigAuditEvent,
    DashboardSetting,
    EaAssignment,
    EaPortfolio,
    FactoryStrategyVersion,
    SchedulerScanEvent,
    SystemEvent,
)
from maq_api.scheduling import context as ctxmod
from maq_api.scheduling import settings as modes
from tests.auth_support import PASSWORD, fresh_code
from tests.factories import research_signal

SCHEDULE = "/api/v1/config/analysis-schedule"
MODE = "/api/v1/scheduler/settings"
VIEW = "/api/v1/scheduler"
STEP = {"M5": 5, "M15": 15, "H1": 60}
SPEC_FIELDS = ctxmod.BODY_KEYS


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
            return research_signal(model=self.name, action="HOLD", context={"regime": "ranging"},
                                   reason_codes=["mid_range_no_edge"])  # fmt: skip

    service._factory = lambda mode, ids: [Agent(i) for i in ids]
    monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(("gpt", "deepseek")))
    monitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    real = monitor.verdict
    monkeypatch.setattr(monitor, "verdict", lambda instrument, now=None: real(instrument))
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


def enable(client: TestClient, **extra: Any) -> Any:
    body = {"enabled": True, "interval_minutes": 15, "instruments": ["EURUSD"], "timeframe": "M15",
            "agents": ["gpt", "deepseek"], "max_runs_per_day": 40, **extra, **reauth(client)}  # fmt: skip
    response = client.put(SCHEDULE, json=body)
    assert response.status_code == 200, response.text
    return response


def set_mode(client: TestClient, **changes: Any) -> Any:
    return client.put(MODE, json={**changes, **reauth(client)})


def fake_bars(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, holder: dict[str, datetime]
) -> None:
    """The scanner's bar reads: 300 closed bars per timeframe ending before ``holder['now']``."""
    monitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    original = monitor._broker.bars

    async def bars(symbol: str, timeframe: Any, count: int) -> list[Any]:
        tf = timeframe.value
        if tf not in STEP:
            return await original(symbol, timeframe, count)
        step = timedelta(minutes=STEP[tf])
        now = holder["now"]
        last = datetime.fromtimestamp((now.timestamp() // step.total_seconds()) * step.total_seconds(),
                                      UTC) - step  # fmt: skip
        out = []
        for i in range(count):
            t = last - (count - 1 - i) * step
            close = 1.08 + 0.001 * ((i % 40) - 20) / 20
            out.append(SimpleNamespace(time=t, open=close, high=close + 0.0004, low=close - 0.0004,
                                       close=close, tick_volume=100.0, spread=12))  # fmt: skip
        return out

    monkeypatch.setattr(monitor._broker, "bars", bars)
    monitor.snapshot.specs.setdefault("EURUSD", {"point": 0.00001, "digits": 5})


def requests(client: TestClient) -> list[AnalysisRequest]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        rows = list(db.scalars(select(AnalysisRequest).order_by(AnalysisRequest.created_at)))
        db.expunge_all()
    return rows


# --------------------------------------------------------------------------- default unchanged
def _fixed_sequence(client: TestClient) -> dict[str, Any]:
    enable(client)
    now = datetime.now(UTC)
    results = [tick(client, now)]
    wait_idle(client)
    results += [tick(client, now + timedelta(minutes=1)), tick(client, now + timedelta(minutes=16))]
    wait_idle(client)
    rows = requests(client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        state = dict(db.get(DashboardSetting, "analysis_schedule_state").value)  # type: ignore[union-attr]
        scans = db.scalars(select(SchedulerScanEvent)).all()
        contexts = db.scalars(select(AiMarketContext)).all()
    return {
        "results": results,
        "requests": [
            (
                r.instrument,
                r.timeframe,
                r.mode,
                r.agents,
                r.idempotency_key[:6],
                sorted(r.provenance),
                sorted(r.provenance["trigger"]),
                r.provenance["trigger"]["kind"],
                r.provenance["trigger"]["interval_minutes"],
            )
            for r in rows
        ],
        "state_keys": sorted(state),
        "next_run_offset": datetime.fromisoformat(state["next_run_at"])
        - (now + timedelta(minutes=16)),
        "scans": len(scans),
        "contexts": len(contexts),
    }


# Pinned from v03.4.11 behaviour (no mode row): the tick results, the request and provenance shapes.
GOLDEN = {
    "results": ["started", "waiting", "started"],
    "requests": [("EURUSD", "M15", "research", {"ids": ["gpt", "deepseek"]}, "sched-",
                  ["agents", "calls", "cost_estimate_usd", "market_data", "paper_trade", "retries",
                   "simulated", "trigger"],
                  ["enabled_at", "enabled_by", "interval_minutes", "kind", "profile"], "schedule", 15)] * 2,
    "state_keys": ["cycle_started_at", "last_checked_at", "last_request_id", "last_result", "last_run_at",
                   "next_run_at", "queue"],
    "next_run_offset": timedelta(minutes=15),
    "scans": 0, "contexts": 0,
}  # fmt: skip


@pytest.mark.parametrize("explicit", [False, True], ids=["no-mode-row", "explicit-FIXED_INTERVAL"])
def test_the_default_mode_makes_byte_identical_scheduling_decisions(
    paid: TestClient, explicit: bool
) -> None:
    """No mode row (production today) and an explicit FIXED_INTERVAL row decide exactly alike, and
    exactly as v03.4.11: same tick results, same requests and provenance keys, no scan, no context."""
    if explicit:
        assert set_mode(paid, mode="FIXED_INTERVAL", context_enabled=False).status_code == 200
    assert _fixed_sequence(paid) == GOLDEN


def test_the_reserve_is_unchanged_in_the_default_mode(paid: TestClient) -> None:
    from maq_api.services import analysis_schedule

    enable(paid)
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        before = analysis_schedule.planned_runs(db)
        db.add(DashboardSetting(key="analysis_scheduler_mode", value={"mode": "FIXED_INTERVAL"}))
        db.flush()
        assert analysis_schedule.planned_runs(db) == before > 0
        row = db.get(DashboardSetting, "analysis_scheduler_mode")
        row.value = {"mode": "NOT_A_MODE"}  # type: ignore[union-attr]
        db.flush()
        assert analysis_schedule.planned_runs(db) == before  # an unknown mode is FIXED_INTERVAL


# --------------------------------------------------------------------------- settings route
def test_mode_settings_need_reauth_are_validated_and_audited(paid: TestClient) -> None:
    view = paid.get(VIEW).json()
    assert view["settings"]["mode"] == "FIXED_INTERVAL" and view["stored"] is False
    assert view["profiles"][0]["active"] is False and view["settings"]["dry_run"] is True
    assert set(view["quota"]["scope"]) == {"daily_call_limit", "max_runs_per_day", "reserve",
                                           "max_cycles_per_hour"}  # fmt: skip
    assert paid.put(MODE, json={"mode": "EVENT_DRIVEN"}).status_code == 403  # reauth_required
    bad = set_mode(paid, cooldown_minutes=5)
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_cooldown"
    applied = paid.put(MODE, json={"apply_profile": "xau-m5-entry-m15-h1-context"})  # in the window
    assert applied.status_code == 200
    body = applied.json()
    assert body["settings"]["mode"] == "ADAPTIVE_HYBRID" and body["settings"]["dry_run"] is True
    assert body["profiles"][0]["active"] is True and body["applied_profile"]
    assert body["schedule"]["enabled"] is False  # the mode never turns the schedule on
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        actions = [e.action for e in db.scalars(select(ConfigAuditEvent))]
    assert "config.analysis_scheduler_mode" in actions
    assert (
        paid.put(MODE, json={"mode": "FIXED_INTERVAL"}).json()["settings"]["mode"]
        == "FIXED_INTERVAL"
    )


# --------------------------------------------------------------------------- event modes
def test_adaptive_dry_run_scans_and_decides_without_any_ai_call(paid: TestClient,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.services import analysis_schedule

    enable(paid)
    assert set_mode(paid, mode="ADAPTIVE_HYBRID").status_code == 200  # dry run by default
    # Drive ticks manually with the effective production worker configuration.
    ctx = paid.app.state.context  # type: ignore[attr-defined]
    monkeypatch.setattr(ctx, "settings", replace(ctx.settings, background_tasks=True))
    now = datetime.now(UTC)
    holder = {"now": now}
    fake_bars(paid, monkeypatch, holder)
    assert tick(paid, now).startswith("mode:")  # first scan: state only
    holder["now"] = later = now + timedelta(minutes=15)
    assert tick(paid, later) == "mode:dry_run"  # the periodic run would start (closed M15 bar)
    assert requests(paid) == []  # nothing was created, nothing was called
    view = paid.get(VIEW).json()
    assert view["state"]["last_decision"]["code"] == "dry_run"
    assert view["state"]["last_decision"]["trigger"]["kind"] == "periodic"
    kinds = {e["kind"] for e in view["events"]}
    assert "candle_closed" in kinds
    assert any(e["decision"] == "dry_run" for e in view["events"])
    assert view["quota"]["starts_last_hour"] == 1 and view["quota"]["cooldown_until"] is not None
    assert {a["code"] for a in view["next_actions"]} >= {"dry_run_only", "periodic_due"}
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert analysis_schedule.planned_runs(db) == 0  # dry run: no reserve for manual runs
        assert analysis_schedule.reserved_calls(db) == {}
    # the next closed bar 10 min later: the virtual start still counts (cooldown)
    holder["now"] = later + timedelta(minutes=15)
    assert tick(paid, later + timedelta(minutes=15)) in ("mode:no_trigger", "mode:cooldown")


def test_a_live_adaptive_start_uses_the_scheduled_path_and_builds_a_hold_context(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services import analysis_schedule

    enable(paid, max_runs_per_day=3)
    assert set_mode(paid, mode="ADAPTIVE_HYBRID", dry_run=False, context_enabled=True,
                    max_cycles_per_hour=3).status_code == 200  # fmt: skip
    now = datetime.now(UTC)
    holder = {"now": now}
    fake_bars(paid, monkeypatch, holder)
    tick(paid, now)
    holder["now"] = later = now + timedelta(minutes=15)
    assert tick(paid, later) == "mode:started"
    wait_idle(paid)
    (request,) = requests(paid)
    assert request.idempotency_key.startswith("sched-") and request.cost_acknowledged
    trigger = request.provenance["trigger"]
    assert trigger["kind"] == "schedule" and trigger["scheduler_mode"]["kind"] == "periodic"
    assert trigger["scheduler_mode"]["mode"] == "ADAPTIVE_HYBRID"
    assert request.provenance["context_features"]["basis"].startswith("analysis_snapshot_")
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        # on the UTC day the request was written (the real clock): ``later`` may already be the next one
        planned = analysis_schedule.planned_runs(db, request.created_at)
        assert 0 < planned <= 2  # max_runs_per_day 3, 1 used: bounded by what is left
    tick(paid, later + timedelta(seconds=20))  # the context pass runs after every tick
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        (row,) = db.scalars(select(AiMarketContext)).all()
        assert row.request_id == request.id and row.state == "HOLD"
        assert set(row.body) == SPEC_FIELDS and ctxmod.validate(row.body) == []
        assert row.body["allowed_directions"] == [] and row.delivery is None  # no HYBRID assignment
        assert "fusion_unanimous_hold" in row.details["hold_reasons"]  # type: ignore[index]
        assert row.details["risk_status"] == "risk_not_evaluated"  # type: ignore[index]
    view = paid.get(VIEW).json()
    (latest,) = view["contexts"]["latest"]
    assert latest["state"] == "HOLD" and latest["executable"] is False


def test_a_hybrid_assignment_sends_the_context_through_the_bridge_interface(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, Any]] = []

    class Bridge:
        configured = True

        async def send_context(self, body: Any) -> ctxmod.ContextDelivery:
            sent.append(dict(body))
            return ctxmod.ContextDelivery(True, "written", seq=5, digest="d" * 64)

    context = paid.app.state.context  # type: ignore[attr-defined]
    context.context_sender = Bridge()
    with context.database.session() as db:
        db.add(FactoryStrategyVersion(id="a" * 64, strategy_id="SF-TEST", version_label="0.1",
                                      status="RESEARCH", engine="agent_quant_mt5", instrument="EURUSD",
                                      timeframe="M15", spec={}))  # fmt: skip
        db.flush()
        # v03.5.0 integration: the HYBRID assignment is an EA bridge assignment
        db.add(EaPortfolio(id="hyb-1", name="Hybrid test", kind="experimental_paper",
                           initial_capital=10000.0, currency="USD"))  # fmt: skip
        db.flush()
        db.add(EaAssignment(portfolio_id="hyb-1", strategy_version_id="a" * 64,
                            mode="experimental_paper", trading_mode="HYBRID", status="active",
                            symbol="EURUSD", risk_policy={}, sessions={}, costs={},
                            qualification="not_qualification", reason="test"))  # fmt: skip
    enable(paid)
    assert (
        set_mode(paid, mode="EVENT_DRIVEN", dry_run=False, context_enabled=True).status_code == 200
    )
    now = datetime.now(UTC)
    # a scheduled run started by the fixed path with context features (FIXED_INTERVAL + context on)
    assert set_mode(paid, mode="FIXED_INTERVAL").status_code == 200
    assert tick(paid, now) == "started"
    wait_idle(paid)
    tick(paid, now + timedelta(seconds=20))
    assert len(sent) == 1 and set(sent[0]) == SPEC_FIELDS
    with context.database.session() as db:
        (row,) = db.scalars(select(AiMarketContext)).all()
        assert row.delivery["sent"] is True and row.delivery["seq"] == 5  # type: ignore[index]
        row.delivery = {**row.delivery, "note": "ok"}  # only delivery may change
        db.flush()
        row.state = "ACTIONABLE"
        with pytest.raises(RuntimeError, match="never change"):
            db.flush()
        db.rollback()


def test_hold_analytics_counts_the_real_runs(paid: TestClient) -> None:
    enable(paid)
    assert tick(paid) == "started"
    wait_idle(paid)
    data = paid.get("/api/v1/scheduler/hold-analytics", params={"days": 7}).json()
    assert data["fused"]["total"] == 1 and data["fused"]["hold"] == 1
    assert data["fused"]["by_reason"] == {"fusion_unanimous_hold": 1}
    assert data["risk"] == {"risk_not_evaluated": 1, "risk_passed": 0, "risk_rejected": 0}
    assert {a["agent"] for a in data["agents"]} == {"gpt", "deepseek"}
    assert data["hold_themes"]["themes"] == {"no_edge": 2}
    assert paid.get("/api/v1/scheduler/hold-analytics", params={"days": 99}).status_code == 422


def test_a_run_without_a_decision_is_not_a_hold(client: TestClient) -> None:
    """Every agent failed: nothing was decided, so it is no vote to stay out and not in the share of HOLD."""
    from maq_api.db.models import AnalysisRun, FusionDecision

    now = datetime.now(UTC)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        for i, action in enumerate(("BUY", "HOLD", None)):
            db.add(AnalysisRun(id=f"r{i}", source_key=f"r{i}", source="operator", data_origin="live", instrument="XAUUSD", timeframe="M15",
                               started_at=now, status="completed", simulated=False, mode="research"))  # fmt: skip
            db.flush()
            if action:
                db.add(FusionDecision(run_id=f"r{i}", instrument="XAUUSD", action=action, details={"counts": {action: 4}}))
    fused = client.get("/api/v1/scheduler/hold-analytics").json()["fused"]
    assert (fused["total"], fused["decided"], fused["hold"], fused["hold_pct"]) == (3, 2, 1, 50.0)
    assert fused["by_reason"]["no_decision"] == 1


def test_a_mode_switch_does_not_forget_the_starts_of_the_last_hour(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v03.25.0: three an hour is a hard limit; switching the mode clears its state, not what was already started."""
    enable(paid)
    now = datetime.now(UTC)
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        for i in range(3):
            db.add(AnalysisRequest(instrument="EURUSD", timeframe="M15", mode="research", agents={"ids": ["gpt"]},
                                   state="completed", idempotency_key=f"sched-earlier{i}",
                                   created_at=now - timedelta(minutes=20 + i)))  # fmt: skip
    assert set_mode(paid, mode="ADAPTIVE_HYBRID", dry_run=False, max_cycles_per_hour=3).status_code == 200
    holder = {"now": now}
    fake_bars(paid, monkeypatch, holder)
    tick(paid, now)
    holder["now"] = later = now + timedelta(minutes=15)
    assert tick(paid, later) == "mode:max_cycles_per_hour"
    assert len(requests(paid)) == 3


def test_one_provider_at_its_limit_never_stops_the_scheduler(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """AQ #35: both start paths go on with the three others; with two providers missing the run is still refused."""
    from maq_api.db.models import AnalysisRequest
    from maq_api.scheduling import gate
    from maq_api.scheduling import settings as scheduler_settings

    names = ["gpt", "claude", "gemini", "deepseek"]
    blocked = {"gpt"}
    service = paid.app.state.context.analysis  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(names))
    monkeypatch.setattr(service, "usage_limits", lambda _db, ids, **_k: {a: "daily limit reached" for a in ids if a in blocked})
    enable(paid, agents=names)
    assert tick(paid) == "started"
    wait_idle(paid)
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        request = db.scalars(select(AnalysisRequest)).one()
        assert request.agents["ids"] == names[1:] and request.paid_calls == 3
        assert request.provenance["agents_left_out"] == {"gpt": "daily limit reached"}

    seen: list[str | None] = []
    decide = gate.decide
    monkeypatch.setattr(gate, "decide", lambda found: (seen.append(found.account_block), decide(found))[1])
    now = datetime.now(UTC)
    fake_bars(paid, monkeypatch, {"now": now})
    assert set_mode(paid, mode=scheduler_settings.Mode.ADAPTIVE_HYBRID.value).status_code == 200
    tick(paid, now)
    blocked.add("claude")
    tick(paid, now + timedelta(minutes=1))
    assert seen[0] is None and seen[1] is not None and "gpt" in seen[1] and "claude" in seen[1]


def _skipped(client: TestClient) -> list[str]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        return list(db.scalars(select(SystemEvent.message).where(SystemEvent.code == "analysis_schedule_skipped")
                               .order_by(SystemEvent.id)))  # fmt: skip


def _late_periodic(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> datetime:
    """A live hybrid schedule whose periodic run is two hours late and that sees no new bar (A04-01)."""
    enable(client)
    assert set_mode(client, mode="ADAPTIVE_HYBRID", dry_run=False).status_code == 200
    now = datetime.now(UTC)
    fake_bars(client, monkeypatch, {"now": now})
    tick(client, now)
    wait_idle(client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        state = modes.state(db)
        state.update(last_periodic_at=(now - timedelta(hours=3)).isoformat(), starts=[])
        modes._put(db, modes.STATE_KEY, state)
    return now


def test_a_closed_market_is_one_event_without_a_gateway_read_and_starts_after_the_reopening(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services.freshness import Freshness, Session, Verdict

    now = _late_periodic(paid, monkeypatch)
    before, created = len(_skipped(paid)), len(requests(paid))
    context = paid.app.state.context  # type: ignore[attr-defined]
    reopen = now + timedelta(hours=1)
    with monkeypatch.context() as patch:
        patch.setattr(context.monitor, "verdict", lambda instrument, now=None: Verdict(
            Freshness.MARKET_CLOSED, "weekend", "market closed (weekend)", 1400.0, 120,
            Session("closed", "weekend", reopen)))  # fmt: skip

        async def never(*_args: Any) -> None:
            raise AssertionError("no gateway read while the market is closed")

        patch.setattr(context.analysis, "market_context", never)
        for n in range(1, 10):
            assert tick(paid, now + timedelta(seconds=20 * n)) == "mode:market_closed"
    assert len(_skipped(paid)) == before + 1 and "market closed for EURUSD" in _skipped(paid)[-1]
    assert len(requests(paid)) == created
    assert tick(paid, now + timedelta(minutes=4)) == "mode:started"  # the trigger stayed due
    wait_idle(paid)


def test_the_same_refusal_with_another_age_is_one_event_and_a_new_cause_is_recorded(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services.analysis import AnalysisError

    now = _late_periodic(paid, monkeypatch)
    before = len(_skipped(paid))
    texts = iter([f"the quote is stale ({n} s old)" for n in range(100, 105)] + ["the gateway is unreachable"])

    async def refuse(*_args: Any) -> None:
        raise AnalysisError("stale_data", next(texts))

    with monkeypatch.context() as patch:
        patch.setattr(paid.app.state.context.analysis, "market_context", refuse)  # type: ignore[attr-defined]
        for n in range(1, 7):
            assert tick(paid, now + timedelta(seconds=20 * n)) == "mode:skipped"
    assert [m.split(": ", 1)[1] for m in _skipped(paid)[before:]] == [
        "skipped EURUSD: the quote is stale (100 s old)", "skipped EURUSD: the gateway is unreachable"]  # fmt: skip
    assert "gateway is unreachable" in paid.get(SCHEDULE).json()["state"]["last_result"]


def test_each_lost_event_is_recorded_and_a_periodic_run_has_one_name() -> None:
    from maq_api.scheduling.runtime import ModeRunner

    event = {"key": "breakout|M15|up|", "kind": "breakout", "timeframe": "M15", "created_at": "2026-12-21T10:00:00+00:00"}
    assert ModeRunner._tried(event) == ModeRunner._tried({**event, "retry": True, "attempts": 1})
    assert ModeRunner._tried(event) != ModeRunner._tried({**event, "created_at": "2026-12-22T10:00:00+00:00"})
    periodic = {"kind": "periodic", "timeframe": "M15"}
    assert ModeRunner._tried({**periodic, "key": "periodic|M15|late", "created_at": "a"}) == ModeRunner._tried(
        {**periodic, "key": "periodic|M15|2026-12-22T10:00:00+00:00", "created_at": "b"})  # fmt: skip


def test_a_new_closure_is_recorded_again_and_a_stale_quote_of_a_closed_session_counts_as_closed(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services.freshness import Freshness, Session, Verdict

    now = _late_periodic(paid, monkeypatch)
    before = len(_skipped(paid))
    context = paid.app.state.context  # type: ignore[attr-defined]
    for n, state in enumerate((Freshness.MARKET_CLOSED, Freshness.STALE)):
        reopen = now + timedelta(days=7 * n, hours=1)
        monkeypatch.setattr(context.monitor, "verdict", lambda instrument, now=None, s=state, r=reopen: Verdict(
            s, "weekend", "market closed (weekend)", 1400.0, 120, Session("closed", "weekend", r)))  # fmt: skip
        for i in range(3):
            assert tick(paid, now + timedelta(seconds=20 * (3 * n + i + 1))) == "mode:market_closed"
    assert len(_skipped(paid)) == before + 2


@pytest.mark.parametrize("episode", ["start", "enable", "mode"])
def test_a_new_episode_records_the_same_refusal_again(
    paid: TestClient, monkeypatch: pytest.MonkeyPatch, episode: str
) -> None:
    from maq_api.services.analysis import AnalysisError

    now = _late_periodic(paid, monkeypatch)
    before, minute = len(_skipped(paid)), iter(range(1, 60))

    async def refuse(*_args: Any) -> None:
        raise AnalysisError("stale_data", "the gateway is unreachable")

    def refused() -> int:
        with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            state = modes.state(db)  # the periodic run is late again
            state.update(last_periodic_at=(now - timedelta(hours=3)).isoformat(), starts=[], triggers={})
            modes._put(db, modes.STATE_KEY, state)
        with monkeypatch.context() as patch:
            patch.setattr(paid.app.state.context.analysis, "market_context", refuse)  # type: ignore[attr-defined]
            for _ in range(2):
                assert tick(paid, now + timedelta(minutes=next(minute))) == "mode:skipped"
        return len(_skipped(paid)) - before

    assert refused() == 1
    if episode == "start":
        assert tick(paid, now + timedelta(minutes=next(minute))) == "mode:started"
        wait_idle(paid)
    elif episode == "enable":
        enable(paid, enabled=False)
        enable(paid)
    else:
        assert set_mode(paid, mode="EVENT_DRIVEN").status_code == 200
        assert set_mode(paid, mode="ADAPTIVE_HYBRID").status_code == 200
    assert refused() == 2


def test_the_scanner_reads_no_bar_while_the_market_is_closed(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """SCH-1: a whole closure without one gateway read; the first tick after the opening reads again."""
    from maq_api.services.freshness import Freshness, Session, Verdict

    now = _late_periodic(paid, monkeypatch)
    context = paid.app.state.context  # type: ignore[attr-defined]
    inner, reads = context.monitor._broker.bars, []

    async def bars(symbol: str, timeframe: Any, count: int) -> list[Any]:
        reads.append(timeframe.value)
        return await inner(symbol, timeframe, count)

    monkeypatch.setattr(context.monitor._broker, "bars", bars)
    with monkeypatch.context() as patch:
        patch.setattr(context.monitor, "verdict", lambda instrument, now=None: Verdict(
            Freshness.MARKET_CLOSED, "weekend", "market closed (weekend)", 1400.0, 120,
            Session("closed", "weekend", None)))  # fmt: skip
        for hours in (1, 5, 24, 40):
            assert tick(paid, now + timedelta(hours=hours)) == "mode:market_closed"
    assert reads == []
    tick(paid, now + timedelta(hours=41))
    wait_idle(paid)
    assert set(reads) >= {"M15", "H1"}


def test_a_refused_start_is_neither_shown_nor_counted_as_a_start(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """SCH-2 and SCH-3: the trigger's event names the result; the comparison counts the run that started, once."""
    from maq_api.db.models import SchedulerScanEvent
    from maq_api.scheduling import gate, state_aware

    now = _late_periodic(paid, monkeypatch)
    context = paid.app.state.context  # type: ignore[attr-defined]
    runner = context.scheduler.modes
    with context.database.session() as db:
        db.add(SchedulerScanEvent(dedup_key="k1", symbol="EURUSD", timeframe="M15", kind="breakout", direction="up", at=now, mode="x"))
        modes.put_state(db, state_measure={"since": "x", "gate_starts": 45, "would_skip": {"a": 2}, "would_ask": {}, "seen": ["s"]})
    trigger = {"key": "breakout|M15|up|", "kind": "breakout", "timeframe": "M15", "events": ["k1"], "symbol": "EURUSD",
               "created_at": now.isoformat(), "attempts": 0}  # fmt: skip
    monkeypatch.setattr(gate, "decide", lambda _inp: gate.Decision("start", "start", dict(trigger)))

    def refine(_db: Any, instrument: Any, decision: Any, _starts: Any, state: dict[str, Any], _cfg: Any, at: datetime) -> Any:
        trading = state_aware.TradingState(symbol=instrument)
        state["state_measure"] = state_aware.measure(state.get("state_measure"), decision, decision, None, trading, at)
        return trading, decision

    monkeypatch.setattr(runner, "_refine", refine)

    def seen() -> tuple[str | None, str, dict[str, Any]]:
        with context.database.session() as db:
            row = db.scalars(select(SchedulerScanEvent).where(SchedulerScanEvent.dedup_key == "k1")).one()
            state = modes.state(db)
            return row.decision, state["last_decision"]["code"], state["state_measure"]

    with monkeypatch.context() as patch:
        patch.setattr(context.scheduler, "market_closed", lambda *_a: True)
        for n in range(1, 4):
            assert tick(paid, now + timedelta(seconds=20 * n)) == "mode:market_closed"
        decision, last, measure = seen()
        assert (decision, last) == ("start:market_closed", "start:market_closed")
        assert not measure.get("gate_starts") and measure["seen"] == ["s"]
        assert measure["earlier"]["gate_starts"] == 45 and measure["earlier"]["since"] == "x"  # kept, never mixed
    assert tick(paid, now + timedelta(minutes=2)) == "mode:started"
    wait_idle(paid)
    _, last, measure = seen()
    assert last == "start:started" and measure["gate_starts"] == 1 and measure["earlier"]["gate_starts"] == 45


def test_a_live_price_in_a_closed_session_still_starts(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_api.services.freshness import Freshness, Session, Verdict

    now = _late_periodic(paid, monkeypatch)
    context = paid.app.state.context  # type: ignore[attr-defined]
    monkeypatch.setattr(context.monitor, "verdict", lambda instrument, now=None: Verdict(
        Freshness.FRESH, "ok", "fresh", 1.0, 120, Session("closed", "daily_break", None)))  # fmt: skip
    assert context.analysis.verdict("EURUSD").current
    assert tick(paid, now + timedelta(minutes=1)) == "mode:started"
    wait_idle(paid)


# --------------------------------------------------------------------------- the host's health check (AQ #14)
def _state_rows(client: TestClient) -> dict[str, datetime | None]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        rows = {k: db.get(DashboardSetting, k) for k in ("analysis_schedule_state", modes.STATE_KEY)}
        return {k: row.updated_at if row else None for k, row in rows.items()}


def test_a_used_up_maximum_leaves_a_sign_of_life(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """deploy/techi_ops/monitor.py reads the age of these rows to tell a pause from a scheduler that stopped."""
    enable(paid, max_runs_per_day=1)
    set_mode(paid, mode="ADAPTIVE_HYBRID", dry_run=False)
    start = datetime.now(UTC)  # the analysis compares the bars with the real clock
    holder = {"now": start}
    fake_bars(paid, monkeypatch, holder)
    for minute in (0, 15):
        holder["now"] = start + timedelta(minutes=minute)
        tick(paid, holder["now"])
        wait_idle(paid)
    assert len(requests(paid)) == 1
    for seconds in (20, 1800, 3600, 7200):
        before = _state_rows(paid)[modes.STATE_KEY]
        time.sleep(0.01)
        holder["now"] = start + timedelta(minutes=15, seconds=seconds)
        tick(paid, holder["now"])
        assert _state_rows(paid)[modes.STATE_KEY] != before, seconds
    assert len(requests(paid)) == 1


def test_fixed_interval_leaves_a_sign_of_life_once_an_interval_and_names_an_error(paid: TestClient) -> None:  # fmt: skip
    enable(paid, max_runs_per_day=1)
    start = datetime.now(UTC)
    tick(paid, start)
    wait_idle(paid)
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        (run,) = db.scalars(select(AnalysisRequest)).all()
        run.created_at = start + timedelta(minutes=16)  # the day of the second tick, also around midnight UTC
    before = _state_rows(paid)["analysis_schedule_state"]
    time.sleep(0.01)
    assert tick(paid, start + timedelta(minutes=16)) == "max_runs"
    assert _state_rows(paid)["analysis_schedule_state"] != before
    paid.app.state.context.scheduler.record_failure(RuntimeError("x"))  # type: ignore[attr-defined]
    with paid.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        state = db.get(DashboardSetting, "analysis_schedule_state").value  # type: ignore[union-attr]
    assert state["last_result"].startswith("error:")
