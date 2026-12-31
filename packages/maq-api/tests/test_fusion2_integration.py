"""AI Fusion 2.0 in the running app: parallel providers, shadow isolation, plans, permissions, defaults.

Mocked providers and a simulated terminal only: no paid call, no broker, no protected data."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import (
    AgentOutput,
    AiTradePlan,
    AnalysisRun,
    ConfigAuditEvent,
    Fusion2Event,
    FusionDecision,
    ShadowExperiment,
    ShadowPosition,
    Signal,
    SignalPaperTrade,
)
from maq_api.fusion2 import flags, plans, shadow
from maq_api.permissions import Permission, permission_for
from maq_api.services import signal_paper
from maq_api.services.freshness import Freshness
from maq_api.services.market_status import TradeStatus
from tests.auth_support import PASSWORD, fresh_code
from tests.factories import research_signal

from .test_phase25_analysis import Factory, FakeAgent, build, db, run_research  # noqa: F401

ALL = frozenset(flags.BY_NAME)
NAMES = ["gpt", "claude", "gemini", "deepseek"]
SPEC = {"symbol": "XAUUSD", "digits": 2, "point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "contract_size": 100.0,
        "currency_base": "XAU", "currency_profit": "USD", "volume_min": 0.01, "volume_max": 100.0,
        "volume_step": 0.01}  # fmt: skip


def switch(client: TestClient, *names: str) -> None:
    with db(client).session() as session:
        flags.update(session, None, client.app.state.context.settings.fusion2_capabilities,  # type: ignore[attr-defined]
                     dict.fromkeys(names, True))  # fmt: skip


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


# ================================================================ parallel providers
class Together(FakeAgent):
    """Answers only while every other agent is also in flight: proves the calls overlap."""

    barrier: threading.Barrier

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        self.barrier.wait(timeout=5)
        return super().generate_signal(snapshot)


def decision(client: TestClient) -> tuple[Any, ...]:
    with db(client).session() as session:
        run = session.scalars(select(AnalysisRun).order_by(AnalysisRun.created_at.desc())).first()
        assert run is not None
        fusion = session.scalars(
            select(FusionDecision).where(FusionDecision.run_id == run.id)
        ).one()
        facts = run.provenance or {}
        outputs = sorted((o.agent_id, o.status, o.action, o.confidence) for o in run.outputs)
        calls = [(c["agent"], c["attempts"], c["status"]) for c in facts["calls"]]
        return (fusion.action, fusion.directional_score, fusion.agreement_ratio, outputs, calls,
                facts["plan_source"]["agent"], facts["timing"]["providers_mode"])  # fmt: skip


def agents(**special: FakeAgent) -> Factory:
    # equal confidence: the representative is decided by the call order, which must not change
    made = {
        n: special.get(n) or FakeAgent(n, "BUY" if n != "gemini" else "HOLD", 0.7) for n in NAMES
    }
    return Factory(**made)


def test_parallel_calls_overlap_and_give_the_sequential_decision(
    build: Callable[..., TestClient],  # noqa: F811
) -> None:
    sequential = build(agents())
    run_research(sequential, NAMES)
    one = decision(sequential)  # both apps use the same test database
    Together.barrier = threading.Barrier(4)
    factory = Factory(**{n: Together(n, "BUY" if n != "gemini" else "HOLD", 0.7) for n in NAMES})
    parallel = build(factory, fusion2_capabilities=ALL)
    switch(parallel, flags.PARALLEL_AI)
    assert run_research(parallel, NAMES)["state"] == "completed"
    two = decision(parallel)
    assert (one[-1], two[-1]) == ("sequential", "parallel")
    assert one[:-1] == two[:-1]
    assert [a.calls for a in factory.agents.values()] == [1, 1, 1, 1]


@pytest.mark.parametrize(("special", "state", "failed"), [
    ({"gpt": {"error": "HTTP 503"}}, "partial", {"gpt": "error"}),
    ({"claude": {"sleep": 30.0}}, "partial", {"claude": "timeout"}),
    ({"gpt": {"error": "x"}, "claude": {"error": "y"}, "deepseek": {"error": "z"}}, "partial", None),
    ({n: {"error": "down"} for n in NAMES}, "failed", None),
])  # fmt: skip
def test_parallel_failures_are_isolated_counted_once_and_never_retried(
    build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, special: dict[str, Any], state: str,  # noqa: F811
    failed: dict[str, str] | None,
) -> None:  # fmt: skip
    from maq_api.services import analysis

    monkeypatch.setattr(analysis, "TIMEOUT_GRACE_SECONDS", 0)
    factory = agents(**{n: FakeAgent(n, **kw) for n, kw in special.items()})
    client = build(factory, fusion2_capabilities=ALL, provider_timeouts={"claude": 1})
    switch(client, flags.PARALLEL_AI)
    started = time.monotonic()
    body = run_research(client, NAMES)
    assert body["state"] == state and time.monotonic() - started < 9
    assert factory.calls == 4 and all(a.calls == 1 for a in factory.agents.values())
    with db(client).session() as session:
        rows = {o.agent_id: o.status for o in session.scalars(select(AgentOutput))}
        assert (
            len(rows) == 4
        )  # every call is one recorded output: the daily account limit counts it once
        for agent, status in (failed or {}).items():
            assert rows[agent] == status
        if len(special) == 3:  # one BUY vote is below the quorum: no early or partial direction
            assert session.scalars(select(FusionDecision)).one().action == "HOLD"
        assert (
            session.scalar(select(func.count()).select_from(SignalPaperTrade)) == 0
            or len(special) < 3
        )


def test_the_ceiling_without_the_switch_stays_sequential(build: Callable[..., TestClient]) -> None:  # noqa: F811
    client = build(agents(), fusion2_capabilities=ALL)
    run_research(client, NAMES)
    assert decision(client)[-1] == "sequential"


# ================================================================ shadow ledger
class Monitor:
    """Quotes, specs and freshness of one XAUUSD feed (synthetic)."""

    def __init__(self, real: Any) -> None:
        self.settings = real.settings
        self.snapshot = SimpleNamespace(quotes={}, specs={"XAUUSD": dict(SPEC)},
                                        account=SimpleNamespace(currency="USD", leverage=500))  # fmt: skip
        self.fresh = True
        self.trade: Any = "with the quote"

    def account_freshness(self, *, now: Any = None) -> None:
        return None

    async def close(self) -> None:
        return None

    def quote(self, bid: float, ask: float, at: datetime) -> None:
        self.snapshot.quotes["XAUUSD"] = SimpleNamespace(bid=bid, ask=ask, broker_symbol="XAUUSD", quote_time=at,
                                                         observed_at=at)  # fmt: skip

    def verdict(self, instrument: str, *, now: Any = None) -> Any:
        return SimpleNamespace(state=Freshness.FRESH if self.fresh else Freshness.STALE, current=self.fresh,
                               reason="ok" if self.fresh else "too_old", detail="", age_seconds=0.5, threshold_seconds=120,
                               session=SimpleNamespace(state="open"))  # fmt: skip

    def trade_status(self, instrument: str) -> Any:
        """The terminal's own word that gold may be traded: read together with the latest quote, unless a test sets another."""
        quote = self.snapshot.quotes.get(instrument)
        return self.trade if self.trade != "with the quote" else TradeStatus(True, quote.observed_at) if quote is not None else None


class Desk:
    """The baseline poll and the shadow tick, driven with explicit quotes through the app's own method."""

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.client = client
        self.ctx = client.app.state.context  # type: ignore[attr-defined]
        self.monitor = Monitor(self.ctx.monitor)
        monkeypatch.setattr(self.ctx, "monitor", self.monitor)
        self.clock = datetime.now(UTC).replace(microsecond=0)
        desk = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
                return desk.clock

        monkeypatch.setattr("maq_api.context.datetime", Clock)
        monkeypatch.setattr(signal_paper, "_now", lambda: desk.clock + timedelta(milliseconds=7))

    def poll(self, bid: float, spread: float = 0.2, seconds: float = 2) -> None:
        self.clock += timedelta(seconds=seconds)
        self.monitor.quote(bid, bid + spread, self.clock)
        self.ctx.paper_tick()
        self.ctx.shadow_tick()

    def open(self, side: str = "BUY", at: float = 1000.0) -> str:
        self.monitor.quote(at, at + 0.2, self.clock)
        with self.ctx.database.session() as session:
            result = signal_paper.open_from_signal(
                session, self.ctx.recorder, self.monitor, run_id=None, request_id="r", instrument="XAUUSD",
                final_signal=research_signal(symbol="XAUUSD", action=side,
                                             risk={"stop_loss_pips": 1000, "take_profit_pips": 3000}),
                per_trade_risk=0.01, atr_value=5.0, now=self.clock)  # fmt: skip
            assert not isinstance(result, str), result
            return result.id

    def start(self, key: str) -> None:
        with self.ctx.database.session() as session:
            shadow.start(session, key=key, sha256=shadow.protocol_sha256(key), observation_start=self.clock,
                         data_use_reference="synthetic test data", actor=None, now=self.clock,
                         active=flags.active(self.ctx.settings.fusion2_capabilities, session))  # fmt: skip

    def rows(self, model: Any) -> list[Any]:
        with self.ctx.database.session() as session:
            found = list(session.scalars(select(model)))
            session.expunge_all()
            return found


@pytest.fixture
def desk(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Desk:
    client = make_client(fusion2_capabilities=ALL, background_tasks=False)
    # the earlier technical protocol keeps its engine tests; the product starts SQ-XAU-ENTRY-01 instead
    monkeypatch.delitem(shadow.NOT_STARTABLE, shadow.PLAN_EXPERIMENT)
    switch(
        client,
        flags.SHADOW_PAPER,
        flags.POSITION_MANAGEMENT,
        flags.VERSIONED_ENTRY,
        flags.LOCAL_PLANS,
    )
    return Desk(client, monkeypatch)


def test_a0_reproduces_the_baseline_and_p4_differs_only_by_its_breakeven_move(desk: Desk) -> None:
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.open()
    baseline = desk.rows(SignalPaperTrade)[0]
    for bid in (1000.0, 1006.0, 1011.0, 1004.0):  # +1 R net is reached at 1011, then back
        desk.poll(bid)
    arms = {r.arm: r for r in desk.rows(ShadowPosition)}
    assert arms["A0"].stop == baseline.stop_loss and arms["A0"].state_version == 1
    assert arms["P4"].stop == pytest.approx(baseline.entry_price) and arms["P4"].state_version == 2
    assert {r.status for r in arms.values()} == {"open"}
    desk.poll(999.5)
    desk.poll(988.0)
    arms = {r.arm: r for r in desk.rows(ShadowPosition)}
    closed = desk.rows(SignalPaperTrade)[0]
    assert closed.close_reason == arms["A0"].close_reason == "stop_loss"
    assert (
        arms["A0"].exit_price == closed.exit_price == 988.0
        and arms["A0"].closed_at == closed.closed_at
    )
    assert (
        arms["A0"].net == pytest.approx(closed.profit) and arms["A0"].details["reproduced"] is True
    )
    assert arms["P4"].exit_price == 999.5 and arms["P4"].close_reason == "stop_loss"
    assert arms["A0"].initial_risk == arms["P4"].initial_risk == closed.risk_money
    assert closed.stop_loss == baseline.stop_loss  # the baseline stop never moved


def test_the_baseline_is_identical_with_and_without_the_shadow(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    results = []
    for ceiling in (frozenset(), ALL):
        with monkeypatch.context() as patch:
            client = make_client(fusion2_capabilities=ceiling, background_tasks=False)
            run = Desk(client, patch)
            if ceiling:
                switch(client, flags.SHADOW_PAPER, flags.POSITION_MANAGEMENT)
                run.start(shadow.EXIT_EXPERIMENT)
            origin = run.clock
            run.open()
            for bid in (1005.0, 1012.0, 1001.0, 1031.0):
                run.poll(bid)
            trade = run.rows(SignalPaperTrade)[0]
            with run.ctx.database.session() as session:
                state = signal_paper.risk_state(session, now=run.clock)
            results.append((trade.entry_price, trade.volume, trade.stop_loss, trade.take_profit, trade.exit_price,
                            trade.close_reason, trade.profit, trade.closed_at - origin, state))  # fmt: skip
            assert bool(run.rows(ShadowPosition)) is bool(ceiling)
            with run.ctx.database.session() as session:  # both apps use the same test database
                session.delete(session.scalars(select(SignalPaperTrade)).one())
    assert results[0] == results[1]


def test_a_shadow_failure_never_reaches_the_baseline(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.open()
    monkeypatch.setattr(shadow, "observe_position", lambda *a, **k: 1 / 0)
    desk.poll(988.0)
    assert desk.rows(SignalPaperTrade)[0].close_reason == "stop_loss"


def test_a_reversal_expiry_flatten_and_a_lost_close_are_handled(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.start(shadow.EXIT_EXPERIMENT)
    first = desk.open()
    desk.poll(1001.0)
    desk.open("SELL", at=1001.0)  # the baseline reverses: both arms get the same event
    desk.poll(1001.0)
    mirrored = [r for r in desk.rows(ShadowPosition) if r.pair_id == first]
    assert {(r.close_reason, r.exit_price) for r in mirrored} == {("opposite_signal", 1001.0)}
    desk.poll(1001.0, seconds=3700)  # the SELL's 60-minute time limit
    second = [r for r in desk.rows(ShadowPosition) if r.pair_id != first]
    assert {r.close_reason for r in second} == {"expired"}
    assert max(r.max_gap_seconds for r in second) == 3700  # the coverage gap is recorded
    judged = next(r for r in second if r.arm == "A0").details
    assert (
        judged["reproduced"] is True and judged["evaluable"] is False
    )  # P4 may have missed its move
    third = desk.open()
    desk.poll(1000.5)
    with desk.ctx.database.session() as session:  # the baseline closed while the shadow was down
        signal_paper.evaluate(
            session, desk.ctx.recorder, desk.monitor, now=desk.clock + timedelta(hours=2)
        )
    desk.clock += timedelta(hours=2)
    desk.poll(1000.5)
    lost = [r for r in desk.rows(ShadowPosition) if r.pair_id == third]
    assert {r.close_reason for r in lost} == {"unobserved"} and len(lost) == 2
    assert next(r for r in lost if r.arm == "A0").details["evaluable"] is False
    assert next(r for r in lost if r.arm == "A0").details["reproduced"] is False
    fourth = desk.open()
    halt = SimpleNamespace(flatten=True)
    monkeypatch.setattr(
        "maq_api.services.engine_guard.halted", lambda engine: halt if engine == "mt5" else None
    )
    desk.poll(1000.4)
    desk.poll(
        1000.4
    )  # the baseline stamps a flatten milliseconds after the poll: judged at the next one
    halted = [r for r in desk.rows(ShadowPosition) if r.pair_id == fourth]
    assert {r.close_reason for r in halted} == {"kill_switch"}
    assert next(r for r in halted if r.arm == "A0").details["reproduced"] is True


def test_a_position_from_before_the_start_is_excluded_and_stale_quotes_close_nothing(
    desk: Desk,
) -> None:
    desk.open()
    desk.clock += timedelta(seconds=5)
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.poll(1001.0)
    desk.poll(1002.0)
    assert desk.rows(ShadowPosition) == []
    excluded = [e for e in desk.rows(Fusion2Event) if e.event == "excluded"]
    assert len(excluded) == 1 and excluded[0].details["reason"] == "opened_before_observation_start"
    desk.monitor.fresh = False
    desk.poll(900.0)
    assert desk.rows(SignalPaperTrade)[0].status == "open"


def test_closing_is_idempotent_and_versioned(desk: Desk) -> None:
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.open()
    desk.poll(1001.0)
    database = desk.ctx.database
    with database.session() as one:
        row = one.scalars(select(ShadowPosition).where(ShadowPosition.arm == "A0")).one()
        with database.session() as two:  # another session (a stop loss) closes it first
            other = two.get(ShadowPosition, row.id)
            assert other is not None and shadow.close_position(
                two, other, 990.0, "stop_loss", desk.clock
            )
        assert not shadow.close_position(one, row, 1001.0, "ai_close", desk.clock)
        assert row.close_reason == "stop_loss" and row.exit_price == 990.0


# ================================================================ local plans
def record_run(desk: Desk, entry: dict[str, Any], action: str = "BUY", risk: str = "approved",
               completed: datetime | None = None) -> str:  # fmt: skip
    at = completed or desk.clock
    rates = [{"time": (at - timedelta(minutes=15 * (50 - i))).isoformat(), "open": 1000.0, "high": 1002.5,
              "low": 997.5, "close": 1000.0} for i in range(50)]  # fmt: skip
    with desk.ctx.database.session() as session:
        run = AnalysisRun(source_key=f"t:{time.monotonic_ns()}", source="operator", data_origin="demo",
                          instrument="XAUUSD", timeframe="M15", started_at=at, completed_at=at, status="completed",
                          simulated=False, provenance={"calls": [{"agent": "gpt"}, {"agent": "claude"}],
                                                       "decision_snapshot": {"body": {"rates": rates}}})  # fmt: skip
        for name, score in (("claude", 0.6), ("gpt", 0.7)):
            answer = research_signal(model=name, symbol="XAUUSD", action=action, entry=entry, confidence=score,
                                     risk={"stop_loss_pips": 1000, "take_profit_pips": 3000})  # fmt: skip
            run.outputs.append(AgentOutput(agent_id=name, status="ok", action=action, confidence=score,
                                           payload=answer))  # fmt: skip
        run.fusion = FusionDecision(instrument="XAUUSD", action=action)
        run.signal = Signal(instrument="XAUUSD", research_action=action, data_origin="demo", risk_outcome=risk,
                            final_action=action if risk == "approved" else "HOLD")  # fmt: skip
        session.add(run)
        session.flush()
        return run.id


def only_plan(desk: Desk) -> AiTradePlan:
    (row,) = desk.rows(AiTradePlan)
    return row


def test_a_limit_plan_waits_fills_at_the_limit_once_and_survives_a_restart(desk: Desk) -> None:
    desk.start(shadow.PLAN_EXPERIMENT)
    run_id = record_run(desk, {"type": "limit", "price": 995.0})
    desk.poll(1000.0)
    armed = only_plan(desk)
    assert armed.state == "ARMED" and armed.run_id == run_id and armed.entry_type == "LIMIT"
    desk.poll(996.0)
    assert desk.rows(ShadowPosition) == []  # never a market entry
    # a restart: a new runner and no memory; the persisted plan goes on and the gap is recorded
    desk.poll(994.0, seconds=45)
    filled = only_plan(desk)
    (position,) = desk.rows(ShadowPosition)
    assert filled.state == "EXECUTED" and filled.max_gap_seconds == 45
    assert position.entry_price == 995.0 and position.arm == "E2" and position.initial_risk <= 100.0
    for _ in range(3):
        desk.poll(994.0)
    assert len(desk.rows(ShadowPosition)) == 1 and only_plan(desk).state == "EXECUTED"
    assert desk.rows(SignalPaperTrade) == []  # the baseline ledger never saw it
    events = [e.event for e in desk.rows(Fusion2Event) if e.entity_id == filled.id]
    assert events == ["created", "validated", "armed", "triggered", "executed"]


@pytest.mark.parametrize(("entry", "extra", "reason"), [
    ({"type": "limit", "price": None}, {}, "limit_without_price"),
    ({"type": "market", "price": None}, {"action": "HOLD"}, "decision_is_hold"),
    ({"type": "market", "price": None}, {"risk": "rejected"}, "risk_not_approved"),
])  # fmt: skip
def test_an_unusable_decision_is_refused_with_a_reason(
    desk: Desk, entry: Any, extra: Any, reason: str
) -> None:
    desk.start(shadow.PLAN_EXPERIMENT)
    record_run(desk, entry, **extra)
    desk.poll(1000.0)
    desk.poll(1000.0)
    assert desk.rows(AiTradePlan) == []
    refused = [e.details["reason"] for e in desk.rows(Fusion2Event) if e.event == "not_planned"]
    assert refused == [reason]


def test_plans_expire_are_replaced_rejected_and_cancelled(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.start(shadow.PLAN_EXPERIMENT)
    record_run(desk, {"type": "limit", "price": 1005.0})
    desk.poll(1000.0)
    assert (only_plan(desk).state, only_plan(desk).reason) == (
        "REJECTED",
        "limit_already_marketable",
    )
    record_run(desk, {"type": "limit", "price": 990.0})
    desk.poll(1000.0)
    record_run(desk, {"type": "limit", "price": 991.0})
    desk.poll(1000.0)
    states = {r.body["entry_price"]: (r.state, r.reason) for r in desk.rows(AiTradePlan)}
    assert states[990.0] == ("CANCELLED", "replaced") and states[991.0][0] == "ARMED"
    desk.poll(980.0, seconds=3700)  # the price passed the limit during the gap: not a fill
    states = {r.body["entry_price"]: (r.state, r.reason) for r in desk.rows(AiTradePlan)}
    assert states[991.0] == ("EXPIRED", "plan_expired_incomplete_coverage")
    assert desk.rows(ShadowPosition) == []
    record_run(desk, {"type": "market", "price": None})
    desk.poll(1000.0)
    desk.monitor.snapshot.specs["XAUUSD"]["volume_min"] = (
        50.0  # the risk check at the trigger refuses
    )
    desk.poll(1000.0)
    rejected = next(r for r in desk.rows(AiTradePlan) if r.entry_type == "MARKET")
    assert rejected.state == "REJECTED" and "minimum lot" in rejected.reason
    record_run(desk, {"type": "limit", "price": 989.0})
    desk.poll(1000.0)
    halt = SimpleNamespace(flatten=False)
    monkeypatch.setattr(
        "maq_api.services.engine_guard.halted", lambda engine: halt if engine == "mt5" else None
    )
    desk.poll(1000.0)
    last = next(r for r in desk.rows(AiTradePlan) if r.body["entry_price"] == 989.0)
    assert (last.state, last.reason) == ("CANCELLED", "kill_switch")


def test_two_sessions_cannot_both_move_a_plan(desk: Desk) -> None:
    desk.start(shadow.PLAN_EXPERIMENT)
    record_run(desk, {"type": "limit", "price": 990.0})
    desk.poll(1000.0)
    database = desk.ctx.database
    with database.session() as one:
        mine = one.scalars(select(AiTradePlan)).one()
        with database.session() as two:
            theirs = two.get(AiTradePlan, mine.id)
            assert theirs is not None and plans.transition(
                two, theirs, "CANCELLED", desk.clock, "x"
            )
        assert not plans.transition(one, mine, "TRIGGERED", desk.clock)
        assert mine.state == "CANCELLED"
        with pytest.raises(ValueError):
            plans.transition(one, mine, "EXECUTED", desk.clock)
    with pytest.raises(RuntimeError, match="never change"), database.session() as session:
        row = session.scalars(select(AiTradePlan)).one()
        row.body = {**row.body, "max_risk_fraction": 0.5}


# ================================================================ defaults, permissions, read model
def test_everything_new_is_off_by_default_and_survives_a_restart(
    make_client: Callable[..., TestClient],
) -> None:
    for _ in range(2):  # the second start is a restart on the same database
        client = make_client(background_tasks=False)
        view = client.get("/api/v1/fusion2/overview").json()
        assert not any(
            c["active"] or c["server_allowed"] or c["switched_on"] for c in view["capabilities"]
        )
        assert {e["status"] for e in view["shadow"]} == {"not_started"}
        assert (
            view["operating"]["active"] == "INTRADAY"
            and view["operating"]["scalping"]["s1"] == "off_no_go"
        )
        assert view["position"] is None and view["plans"]["items"] == [] and view["latest"] is None
        client.app.state.context.paper_tick()  # type: ignore[attr-defined]
        client.app.state.context.scalping_s0_tick()  # type: ignore[attr-defined]
        with db(client).session() as session:
            for model in (ShadowExperiment, AiTradePlan, ShadowPosition, Fusion2Event):
                assert session.scalar(select(func.count()).select_from(model)) == 0


def start_body(client: TestClient, key: str) -> dict[str, Any]:
    return {"protocol_sha256": shadow.protocol_sha256(key), "data_use_reference": "synthetic test approval",
            "observation_start": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(), **reauth(client)}  # fmt: skip


def test_switches_need_the_ceiling_reauth_and_their_own_permission(
    make_client: Callable[..., TestClient],
) -> None:
    put, key = "/api/v1/fusion2/flags", shadow.EXIT_EXPERIMENT
    start = f"/api/v1/fusion2/experiments/{key}/start"
    closed = make_client(background_tasks=False)
    assert closed.put(put, json={"flags": {"shadow_paper": True}}).status_code == 403  # no reauth
    refused = closed.put(put, json={"flags": {"shadow_paper": True}, **reauth(closed)})
    assert refused.status_code == 409 and refused.json()["error"] == "server_ceiling"
    assert closed.post(start, json=start_body(closed, key)).json()["error"] == "capability_off"
    anonymous = make_client(authenticated=False, background_tasks=False)
    assert anonymous.get("/api/v1/fusion2/overview").status_code == 401
    assert anonymous.post(
        "/api/v1/fusion2/emergency-stop", json={"reason": "test"}
    ).status_code in (401, 403)
    base = "/api/v1/fusion2"
    assert permission_for("GET", f"{base}/overview") is Permission.READ
    assert permission_for("PUT", f"{base}/flags") is Permission.ACTIVATE_POLICY
    assert (
        permission_for("POST", f"{base}/experiments/{{key}}/start") is Permission.START_EXPERIMENT
    )
    assert permission_for("POST", f"{base}/emergency-stop") is Permission.EMERGENCY_STOP


def test_start_and_emergency_stop(make_client: Callable[..., TestClient]) -> None:
    key = shadow.EXIT_EXPERIMENT
    client = make_client(fusion2_capabilities=ALL, background_tasks=False)
    put = "/api/v1/fusion2/flags"
    assert client.put(put, json={"flags": {"position_management": True}, **reauth(client)}).json()["error"] == (
        "missing_prerequisite")  # fmt: skip
    assert (
        client.put(put, json={"flags": {"position_intelligence": True}}).json()["error"]
        == "needs_activation"
    )
    assert client.put(put, json={"flags": {"parallel_ai": False}}).status_code == 200
    assert (
        client.put(
            put, json={"flags": {"shadow_paper": True, "position_management": True}}
        ).status_code
        == 200
    )
    start = f"/api/v1/fusion2/experiments/{key}/start"
    wrong = {**start_body(client, key), "protocol_sha256": "0" * 64}
    assert client.post(start, json=wrong).json()["error"] == "protocol_changed"
    body = start_body(client, key)
    assert client.post(start, json=body).status_code == 201
    stop = client.post(
        "/api/v1/fusion2/emergency-stop", json={"reason": "operator test"}
    )  # no reauth needed
    assert stop.json()["stopped"] == [key] and not any(
        c["switched_on"] for c in stop.json()["capabilities"]
    )
    with db(client).session() as session:
        assert session.get(ShadowExperiment, key).status == "stopped"  # type: ignore[union-attr]
        actions = set(session.scalars(select(ConfigAuditEvent.action)))
        assert {
            "fusion2.experiment_started",
            "fusion2.experiment_stopped",
            "fusion2.emergency_stop",
        } <= actions


def test_the_overview_explains_the_decision_and_the_open_position(desk: Desk) -> None:
    record_run(desk, {"type": "limit", "price": 995.0})
    record_run(
        desk,
        {"type": "market", "price": None},
        action="HOLD",
        completed=desk.clock + timedelta(seconds=1),
    )
    desk.clock += timedelta(seconds=2)
    trade = desk.open()
    record_run(
        desk,
        {"type": "market", "price": None},
        action="HOLD",
        completed=desk.clock + timedelta(seconds=1),
    )
    with desk.ctx.database.session() as session:
        from maq_api.fusion2.overview import view

        seen = view(desk.ctx, session, now=desk.clock + timedelta(minutes=10))
    assert (
        seen["latest"]["outcome"]["stage"] == "fusion"
        and seen["latest"]["timing"]["recorded"] is False
    )
    steps = seen["funnel"]["all"]
    assert (steps["analysis_cycles"], steps["fusion_decisions"], steps["regime_and_quorum_approved"],
            steps["risk_approved"]) == (3, 3, 1, 1)  # fmt: skip
    held = seen["position"]
    assert held["position_id"] == trade and held["remaining_minutes"] == 50.0
    assert held["observed_mfe_r"] is None and "observed_mfe_r" in held["unavailable"]
    assert (
        held["timeline"][0]["entry_decision"] == "HOLD"
        and held["timeline"][0]["is_management_advice"] is False
    )
    assert held["protections"]["breakeven"] == "not in the baseline"


def test_agent_operations_separate_agreement_from_prediction(desk: Desk) -> None:
    record_run(desk, {"type": "market", "price": None})
    body = desk.client.get("/api/v1/fusion2/agents").json()
    assert body["runs"] == 1 and {a["agent"] for a in body["agents"]} == {"claude", "gpt"}
    assert body["predictive"]["available"] is False and body["financial"]["available"] is False
    assert body["agents"][0]["contribution"]["supported_decisions"] == 1
    assert body["management"]["distribution"] is None


def test_fusion2_holds_no_broker_provider_or_baseline_write() -> None:
    from pathlib import Path

    import maq_api.fusion2 as package

    text = "\n".join(p.read_text() for p in Path(package.__file__).parent.glob("*.py"))
    for forbidden in ("maq_brokers", "maq_engine", "api_agents", "._broker", "add(SignalPaperTrade", "order_send",
                      "update(SignalPaperTrade", "learning.", "default_weights"):  # fmt: skip
        assert forbidden not in text, forbidden


def test_s0_records_one_aggregate_per_hour_and_stops_with_its_switch(desk: Desk) -> None:
    tick = desk.ctx.scalping_s0_tick
    desk.monitor.quote(1000.0, 1000.2, desk.clock)
    tick()
    assert desk.ctx._s0 is None  # allowed by the server, not switched on: nothing is sampled
    switch(desk.client, flags.SCALPING_S0)
    desk.clock = desk.clock.replace(minute=58, second=0)
    for _ in range(5):
        desk.clock += timedelta(seconds=40)
        desk.monitor.quote(1000.0, 1000.2, desk.clock)
        tick()
    (hour,) = [e for e in desk.rows(Fusion2Event) if e.entity_kind == "measurement"]
    assert (
        hour.event == "s0_hour"
        and hour.details["polls"] == 2
        and "not a tick stream" in hour.details["coverage"]
    )
    with desk.ctx.database.session() as session:
        flags.emergency_stop(session, None, "test")
    tick()
    assert desk.ctx._s0 is None


def test_the_scheduler_is_refined_only_when_switched_on(desk: Desk) -> None:
    from maq_api.scheduling.gate import Decision

    desk.open()
    start = Decision("start", "start", {"kind": "context_expired", "key": "context_expired|M15"})
    starts = [desk.clock - timedelta(minutes=20)]

    def refine(instrument: str = "XAUUSD") -> str:
        with desk.ctx.database.session() as session:
            settings = {"periodic_context_minutes": 60}
            refined = desk.ctx.scheduler.modes._refine(
                session, instrument, start, starts, {}, settings, desk.clock
            )
            return refined[1].code

    assert refine() == "start"
    switch(desk.client, flags.STATE_SCHEDULER)
    assert refine() == "state_position_new"
    assert refine("EURUSD") == "start"  # a position in another instrument never counts


def test_a_blocked_shadow_never_delays_the_baseline_and_queued_closes_are_not_lost(
    desk: Desk,
) -> None:
    """The poll only hands over; the shadow catches up later, in order, with the same result."""
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.open()
    for bid in (1001.0, 1011.0, 1004.0, 988.0, 988.0):  # the shadow task is stuck meanwhile
        desk.clock += timedelta(seconds=2)
        desk.monitor.quote(bid, bid + 0.2, desk.clock)
        desk.ctx.paper_tick()
    assert desk.rows(SignalPaperTrade)[0].close_reason == "stop_loss"
    assert desk.rows(ShadowPosition) == []
    desk.ctx.shadow_tick()
    arms = {r.arm: r for r in desk.rows(ShadowPosition)}
    assert arms["A0"].close_reason == "stop_loss" and arms["A0"].details["evaluable"] is True
    assert arms["P4"].breakeven_done and arms["P4"].close_reason == "stop_loss"
    for _ in range(200):
        desk.ctx.paper_tick()
    assert len(desk.ctx._shadow_polls) == 150  # bounded


def test_switching_a_prerequisite_off_clears_its_dependents(desk: Desk) -> None:
    ceiling = desk.ctx.settings.fusion2_capabilities
    with desk.ctx.database.session() as session:
        flags.update(session, None, ceiling, {flags.SHADOW_PAPER: False})
        assert flags.switched_on(session) == frozenset()
        again = flags.update(session, None, ceiling, {flags.SHADOW_PAPER: True})
        assert again == {flags.SHADOW_PAPER}


def test_the_usage_of_an_abandoned_call_is_not_read_later(
    build: Callable[..., TestClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timed-out thread that ends during a later call must not change the record."""
    from maq_api.services import analysis

    class Late(FakeAgent):
        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            time.sleep(1.3)
            self.last_usage = {"prompt_tokens": 1000, "completion_tokens": 10}
            return super().generate_signal(snapshot)

    monkeypatch.setattr(analysis, "TIMEOUT_GRACE_SECONDS", 0)
    factory = Factory(gpt=Late("gpt"), claude=FakeAgent("claude", sleep=1.0))
    client = build(factory, provider_timeouts={"gpt": 1, "claude": 10})
    run_research(client, ["gpt", "claude"])
    with db(client).session() as session:
        rows = {o.agent_id: o for o in session.scalars(select(AgentOutput))}
        assert rows["gpt"].status == "timeout" and rows["gpt"].tokens_in is None
