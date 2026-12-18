"""AQ #33: the local scalping engine, its controls and its isolation from Intraday PAPER.

Synthetic bars and quotes, a simulated monitor, no provider and no broker."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import (
    AnalysisRun,
    ConfigAuditEvent,
    Fusion2Event,
    ScalpAccount,
    ScalpDay,
    ScalpEvent,
    ScalpExperiment,
    ScalpPosition,
    SignalPaperTrade,
)
from maq_api.permissions import Permission, permission_for
from maq_api.scalping import ledger, protocol, signals
from maq_api.scalping.config import ScalpingConfig, sha256
from maq_api.scalping.engine import Bars, Engine
from maq_api.services import signal_paper
from maq_api.services.freshness import Freshness
from tests.factories import research_signal

from .scalping_support import CONFIG, NOW, VALUE, activate, candidate
from .test_fusion2_integration import Monitor, reauth


def bar(at: datetime, close: float, width: float = 1.0) -> Any:
    return SimpleNamespace(time=at, open=close, high=close + width / 2, low=close - width / 2, close=close, tick_volume=1.0)


def series(closes: list[float], minutes: int, end: datetime = NOW, width: float = 1.0) -> tuple[Any, ...]:
    """Completed bars; the last one closes at ``end``."""
    return tuple(bar(end - timedelta(minutes=minutes * (len(closes) - n)), c, width) for n, c in enumerate(closes))


UP = [1000 + 0.5 * n for n in range(80)]
FLAT = [1000.0] * 80


# ---------------------------------------------------------------- signals
def names(m1: tuple[Any, ...], m5: tuple[Any, ...]) -> list[tuple[str, str]]:
    return [(c.strategy, c.side) for c in signals.evaluate(m1, m5, 0.2, VALUE, CONFIG)]


def test_signals_need_their_own_setup_and_the_trend() -> None:
    up, down, flat = series(UP, 5), series([2000 - c for c in UP], 5), series(FLAT, 5)
    jump, drop = series([*FLAT[:79], 1001.0], 1), series([*FLAT[:79], 999.0], 1)
    both = ["breakout", "pullback"]  # one bar may complete two setups; they are always on the trend's side
    assert names(jump, up) == [(n, "BUY") for n in both] and names(jump, down) == [] and names(jump, flat) == []
    assert names(drop, down) == [(n, "SELL") for n in both] and names(drop, up) == []
    assert names(series(FLAT, 1), up) == []
    fall = [1000.0] * 60 + [1000 - 0.2 * n for n in range(1, 20)] + [999.5]
    assert names(series(fall, 1), flat) == [("reversion", "BUY")]
    assert names(jump[-30:], up) == [] and names(jump, up[-30:]) == []  # too few bars


def test_a_signal_is_deterministic_and_pays_its_costs() -> None:
    args = (series([*FLAT[:79], 1001.0], 1), series(UP, 5), 0.2, VALUE, CONFIG)
    one, two = signals.evaluate(*args), signals.evaluate(*args)
    assert one == two and len(one[0].signal_id) == 64
    assert one[0].signal_id != signals.signal_id("breakout", "SELL", one[0].bar_time)
    cost = 0.1 + 0.07
    assert (one[0].target_distance - cost) / (one[0].stop_distance + cost) == pytest.approx(1.2)


# ---------------------------------------------------------------- the engine
class Rig:
    """The app's own engine, driven with explicit quotes, bars and clock."""

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.client, self.patch = client, monkeypatch
        self.ctx = client.app.state.context  # type: ignore[attr-defined]
        self.monitor = Monitor(self.ctx.monitor)
        monkeypatch.setattr(self.ctx, "monitor", self.monitor)
        self.engine: Engine = self.ctx.scalping
        self.now = NOW
        self.found: list[Any] = []
        monkeypatch.setattr(signals, "evaluate", lambda *_: self.found)

    def start(self, config: ScalpingConfig = CONFIG) -> None:
        with self.ctx.database.session() as db:
            activate(db, config, self.now)
        self.tick(1000)

    def tick(self, bid: float, seconds: float = 2, spread: float = 0.2) -> None:
        self.now += timedelta(seconds=seconds)
        self.monitor.quote(bid, bid + spread, self.now)
        self.engine.last_tick = None  # the clock jumps here are not an overload
        self.engine.tick(self.now)

    def signal(self, name: str, bid: float, seconds: float = 40, side: str = "BUY", target: float = 4.0) -> None:
        """One signal on a bar that closed just before this pass."""
        closed = self.now + timedelta(seconds=seconds - 1)
        self.found = [candidate(name, side, target=target)]
        self.engine.bars = Bars((bar(closed - timedelta(minutes=1), bid),), (bar(closed - timedelta(minutes=5), bid),), None)
        self.tick(bid, seconds)
        self.found = []

    def rows(self, model: Any) -> list[Any]:
        with self.ctx.database.session() as db:
            found = list(db.scalars(select(model)))
            db.expunge_all()
            return found

    def statuses(self) -> list[str]:
        return [p.status for p in sorted(self.rows(ScalpPosition), key=lambda p: p.reserved_at)]

    def codes(self) -> list[str | None]:
        return [e.code for e in self.rows(ScalpEvent) if e.kind == "decision"]

    def account(self) -> ScalpAccount:
        return self.rows(ScalpAccount)[0]

    def intraday(self, at: float = 1000.0) -> None:
        with self.ctx.database.session() as db:
            made = signal_paper.open_from_signal(
                db, self.ctx.recorder, self.monitor, run_id=None, request_id="r", instrument="XAUUSD",
                final_signal=research_signal(symbol="XAUUSD", action="BUY",
                                             risk={"stop_loss_pips": 1000, "take_profit_pips": 3000}),
                per_trade_risk=0.01, atr_value=5.0, now=self.now)  # fmt: skip
            assert not isinstance(made, str), made


@pytest.fixture
def rig(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)


def test_everything_is_off_by_default(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    for allowed in (False, True):
        rig = Rig(make_client(scalping_paper=allowed, background_tasks=False), monkeypatch)
        rig.signal("early", 1000)
        assert not rig.engine.running and rig.rows(ScalpAccount) == [] and rig.rows(ScalpEvent) == []
        body = rig.client.get("/api/v1/scalping").json()
        assert body["status"] == "off" and body["server_allowed"] is allowed and body["eligible"] is False
        assert body["account"]["balance"] is None  # unknown is not zero


def test_an_intent_fills_only_at_a_later_quote_and_closes_at_its_target(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    assert rig.statuses() == ["reserved"]
    rig.engine.tick(rig.now + timedelta(seconds=1))  # the same quote again
    assert rig.statuses() == ["reserved"]
    rig.tick(1000)
    assert rig.statuses() == ["open"]
    for _ in range(6):
        rig.tick(1000)
    rig.tick(1010)
    row = rig.rows(ScalpPosition)[0]
    assert (row.status, row.close_reason, row.evidence) == ("closed", "take_profit", "reliable")
    assert rig.account().balance == pytest.approx(10_000 + row.net)


def test_five_positions_run_at_once_and_the_sixth_signal_is_refused(rig: Rig) -> None:
    rig.start()
    price = 1000.0
    for n in range(5):
        rig.signal(f"s{n}", price, target=20)
        for _ in range(3):
            rig.tick(price)
        price += 1.2
    assert rig.statuses() == ["open"] * 5
    assert sum(p.risk_money for p in rig.rows(ScalpPosition)) <= 125
    rig.signal("s5", price)
    assert rig.codes()[-1] == "max_positions" and rig.statuses().count("open") == 5


def test_the_same_signal_or_price_never_opens_twice(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.engine.evaluated = None
    rig.signal("one", 1000)
    rig.signal("two", 1000)
    rig.signal("down", 998.9)
    assert rig.codes() == [None, "duplicate_signal", "same_price_entry", "averaging_down"]


def test_opposite_signals_of_one_bar_cancel_each_other(rig: Rig) -> None:
    rig.start()
    rig.found = [candidate("a", "BUY"), candidate("b", "SELL")]
    rig.engine.bars = Bars((bar(rig.now - timedelta(seconds=59), 1000),), (bar(rig.now - timedelta(minutes=5), 1000),), None)
    rig.tick(1000)
    assert rig.codes() == ["conflicting_signals"] * 2 and rig.statuses() == []


def test_a_stale_quote_opens_and_closes_nothing(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.monitor.fresh = False
    rig.tick(900)
    assert rig.statuses() == ["open"] and "quote_unavailable" in rig.engine.blockers
    rig.signal("two", 1002)
    assert len(rig.rows(ScalpPosition)) == 1
    rig.monitor.fresh = True
    rig.tick(1010)  # beyond the target, but nobody saw the way there
    row = rig.rows(ScalpPosition)[0]
    assert (row.close_reason, row.evidence) == ("stop_loss", "inconclusive") and row.net == pytest.approx(-row.risk_money)


def test_an_old_quote_blocks_entries_but_still_protects(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.now += timedelta(seconds=4)
    rig.monitor.quote(1000, 1000.2, rig.now - timedelta(seconds=6))
    rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
    rig.engine.tick(rig.now)
    assert "quote_too_old" in rig.engine.blockers and rig.statuses() == ["open"]


def test_a_restart_drops_the_waiting_intent_and_keeps_protecting(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.signal("two", 1001.5)
    assert rig.statuses() == ["open", "reserved"]
    rig.ctx.scalping = rig.engine = Engine(rig.ctx)  # a new process
    rig.tick(1001.5, seconds=30)
    assert rig.statuses() == ["open", "cancelled"]
    rig.tick(990)
    first = min(rig.rows(ScalpPosition), key=lambda p: p.reserved_at)
    assert (first.close_reason, first.evidence) == ("stop_loss", "inconclusive")


def test_the_daily_breaker_closes_everything_and_holds_until_the_next_day(rig: Rig) -> None:
    rig.start()
    for n, price in enumerate((1000.0, 1001.5, 1003.0)):
        rig.signal(f"s{n}", price)
        for _ in range(3):
            rig.tick(price)
    rig.patch.setattr(ledger, "observe", lambda *_: None)  # as if no stop had been reached yet
    rig.tick(960)
    assert rig.statuses() == ["closed"] * 3
    assert {p.close_reason for p in rig.rows(ScalpPosition)} == {"daily_breaker"}
    day = rig.rows(ScalpDay)[0]
    assert day.breaker_at is not None and day.baseline_equity == 10_000
    rig.signal("later", 960)
    assert "daily_loss_breaker" in rig.engine.blockers and len(rig.rows(ScalpPosition)) == 3
    rig.now = NOW + timedelta(days=1)
    rig.signal("tomorrow", 960)
    assert rig.statuses()[-1] == "reserved" and len(rig.rows(ScalpDay)) == 2


def test_a_contradicting_ledger_halts_the_engine(rig: Rig) -> None:
    rig.start()
    with rig.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None
        row.balance, row.peak_balance = 12_000, 12_000
    rig.signal("one", 1000)
    assert rig.account().status == "halted" and rig.rows(ScalpPosition) == []
    rig.signal("two", 1002)
    assert rig.rows(ScalpPosition) == []


def test_an_error_is_contained_and_repeated_errors_block_entries(rig: Rig) -> None:
    rig.start()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "verify", lambda *_: 1 / 0)
        for _ in range(3):
            rig.tick(1000)
    rig.signal("one", 1000)
    assert rig.rows(ScalpPosition) == []  # the first good pass after three errors opens nothing
    rig.signal("two", 1000)
    assert rig.statuses() == ["reserved"]


def test_outside_the_session_at_a_wide_spread_and_under_overload_nothing_opens(rig: Rig) -> None:
    rig.start()
    rig.engine.overload_until = rig.now + timedelta(minutes=5)
    rig.signal("busy", 1000)
    assert rig.engine.blockers == ("overload",)
    rig.engine.overload_until = None
    rig.found = [candidate("wide")]
    rig.engine.bars = Bars((bar(rig.now - timedelta(seconds=58), 1000),), (bar(rig.now - timedelta(minutes=5), 1000),), None)
    rig.tick(1000, spread=0.5)
    assert rig.codes() == ["spread_too_wide"]
    rig.now = NOW.replace(hour=21)
    rig.signal("late", 1000)
    assert "outside_session" in rig.engine.blockers and rig.rows(ScalpPosition) == []


# ---------------------------------------------------------------- isolation
def test_stops_touch_only_their_own_engine(rig: Rig) -> None:
    rig.start()
    rig.intraday()
    rig.signal("one", 1000)
    rig.tick(1000)
    answer = rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"})
    assert answer.status_code == 200 and rig.account().flatten_requested
    rig.tick(1000)
    assert [p.close_reason for p in rig.rows(ScalpPosition)] == ["emergency_stop"]
    assert (rig.account().status, rig.account().flatten_requested) == ("stopped", False)
    assert [t.status for t in rig.rows(SignalPaperTrade)] == ["open"]
    rig.signal("two", 1002)
    assert len(rig.rows(ScalpPosition)) == 1  # a stop is final for this activation


def test_a_normal_stop_lets_open_positions_run_to_their_exit(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    assert rig.client.post("/api/v1/scalping/stop", json={"reason": "operator test"}).status_code == 200
    rig.tick(1000)
    assert rig.statuses() == ["open"]
    rig.tick(990)
    assert rig.rows(ScalpPosition)[0].close_reason == "stop_loss"
    assert rig.client.post("/api/v1/scalping/stop", json={"reason": "again"}).status_code == 409


@pytest.mark.parametrize("flatten", [False, True])
def test_the_global_kill_switch_wins(rig: Rig, flatten: bool) -> None:
    from maq_api.services import engine_guard

    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.signal("two", 1001.5)
    rig.patch.setattr(engine_guard, "halted", lambda _: SimpleNamespace(flatten=flatten))
    rig.tick(1001.5)
    assert rig.statuses() == (["closed", "cancelled"] if flatten else ["open", "cancelled"])


def test_intraday_paper_is_identical_with_and_without_scalping(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both ledgers run on the same quotes, in two separate runs: the Intraday result is the same."""
    seen = []
    for run, scalping in enumerate((False, True)):
        rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
        rig.now = NOW + timedelta(days=run)
        if scalping:
            rig.start()
        else:
            rig.tick(1000)
        rig.intraday()
        for bid in (1000, 1001, 999, 1005, 1012, 1031, 1040):
            if scalping:
                rig.signal(f"s{bid}", bid)
            else:
                rig.tick(bid, 40)
            with rig.ctx.database.session() as db:
                signal_paper.evaluate(db, rig.ctx.recorder, rig.monitor, now=rig.now)
        trade = max(rig.rows(SignalPaperTrade), key=lambda t: t.opened_at)
        with rig.ctx.database.session() as db:
            state = signal_paper.risk_state(db, now=rig.now)
        seen.append((trade.volume, trade.entry_price, trade.stop_loss, trade.exit_price, trade.close_reason, trade.profit,
                     state["open_positions"], state["trades_today"], state["pnl_today"]))  # fmt: skip
        if scalping:
            assert rig.rows(ScalpPosition)
    assert seen[0] == seen[1] and seen[0][4] == "take_profit"


def test_the_package_holds_no_broker_provider_or_foreign_ledger() -> None:
    import maq_api.scalping as package

    text = "\n".join(p.read_text() for p in Path(package.__file__).parent.glob("*.py"))
    for forbidden in ("maq_brokers", "maq_engine", "api_agents", "._broker", "order_send", "OrderRequest", "httpx",
                      "SignalPaperTrade", "ShadowPosition", "AiTradePlan", "analysis_schedule", "set_paid_switch"):  # fmt: skip
        assert forbidden not in text, forbidden


def test_five_positions_cause_no_ai_call_and_touch_no_s0_record(rig: Rig) -> None:
    rig.start()
    for n, price in enumerate((1000.0, 1001.5, 1003.0, 1004.5, 1006.0)):
        rig.signal(f"s{n}", price)
        rig.tick(price)
    assert len(rig.rows(ScalpPosition)) == 5
    assert rig.rows(AnalysisRun) == [] and rig.rows(Fusion2Event) == []


# ---------------------------------------------------------------- bars
def test_bars_are_read_only_while_running_and_once_per_closed_bar(rig: Rig) -> None:
    from maq_api.services.scalping_bars import BarReader

    calls: list[str] = []

    class Broker:
        async def bars(self, symbol: str, timeframe: Any, count: int) -> list[Any]:
            calls.append(timeframe.value)
            minutes = {"M1": 1, "M5": 5}[timeframe.value]
            floor = rig.now.replace(second=0, microsecond=0)
            floor -= timedelta(minutes=floor.minute % minutes)
            return [bar(floor - timedelta(minutes=minutes * n), 1000) for n in range(3, -1, -1)]

    rig.monitor._broker = Broker()  # type: ignore[attr-defined]
    rig.monitor.snapshot.account.kind = SimpleNamespace(value="demo")
    rig.monitor.snapshot.quotes["XAUUSD"] = SimpleNamespace(bid=1, ask=1, broker_symbol="XAUUSD", quote_time=NOW, observed_at=NOW)
    reader = BarReader(rig.ctx)
    assert not asyncio.run(reader.tick(rig.now)) and calls == []
    rig.engine.running = True
    for _ in range(60):  # one minute, one pass a second
        rig.now += timedelta(seconds=1)
        asyncio.run(reader.tick(rig.now))
    assert calls == ["M1", "M5", "M1"]
    assert rig.engine.bars is not None and rig.engine.bars.m1[-1].time == NOW  # the forming bar is never used
    rig.monitor.snapshot.account.kind = SimpleNamespace(value="real")
    rig.now += timedelta(minutes=5)
    assert not asyncio.run(reader.tick(rig.now))


# ---------------------------------------------------------------- activation
HOUR = {"polls": 1800, "unavailable": 0, "gaps_over_10s": 0, "poll_interval_s": {"n": 1800, "p95": 2.1},
        "distinct_quote_interval_s": {"n": 1500, "p95": 3.0}, "quote_age_s": {"n": 1800, "p95": 2.0},
        "spread_bps_by_session": {"europe": {"n": 900, "p95": 1.0}}}  # fmt: skip


def test_the_coverage_gate_fails_on_anything_missing() -> None:
    assert protocol.judge_coverage([HOUR] * 20)["ok"]
    assert not protocol.judge_coverage([])["ok"] and not protocol.judge_coverage([HOUR] * 19)["ok"]
    for change in ({"quote_age_s": {"p95": 9}}, {"quote_age_s": {}}, {"gaps_over_10s": 200}, {"unavailable": 900},
                   {"spread_bps_by_session": {"europe": {"p95": 9}}}, {"spread_bps_by_session": {}}):  # fmt: skip
        assert not protocol.judge_coverage([{**HOUR, **change}] * 20)["ok"], change


def eligible(rig: Rig) -> None:
    at = datetime.now(UTC) - timedelta(hours=1)
    with rig.ctx.database.session() as db:
        for n in range(20):
            db.add(Fusion2Event(entity_kind="measurement", entity_id=f"s0:{n}", seq=1, event="s0_hour", at=at, details=HOUR))


def approval(rig: Rig, **change: Any) -> dict[str, Any]:
    return {**reauth(rig.client), "protocol_sha256": protocol.PROTOCOL_SHA256, "config_sha256": sha256(CONFIG),
            "data_use_reference": "synthetic approval", "data_use_confirmed": True, "virtual_only_confirmed": True, **change}  # fmt: skip


def test_activation_needs_every_gate_the_exact_hashes_and_a_fresh_password(rig: Rig) -> None:
    url = "/api/v1/scalping/activate"
    rig.monitor.quote(1000, 1000.2, datetime.now(UTC))
    assert rig.client.post(url, json=approval(rig)).json()["error"] == "gates_open"
    assert rig.rows(ScalpAccount) == []  # a refused activation leaves nothing behind
    eligible(rig)
    assert rig.client.post(url, json=approval(rig, protocol_sha256="0" * 64)).json()["error"] == "protocol_changed"
    assert rig.client.post(url, json=approval(rig, config_sha256="0" * 64)).json()["error"] == "config_changed"
    body = approval(rig)
    del body["password"]
    assert rig.client.post(url, json=body).status_code == 422
    assert rig.client.post(url, json=approval(rig, password="wrong password")).status_code in (401, 403)
    assert rig.client.post(url, json=approval(rig, data_use_confirmed=False)).status_code == 422
    assert rig.rows(ScalpAccount) == []
    assert rig.client.post(url, json=approval(rig)).status_code == 201
    assert rig.client.post(url, json=approval(rig)).json()["error"] == "already_running"
    made = rig.rows(ScalpExperiment)[0]
    assert made.protocol_sha256 == protocol.PROTOCOL_SHA256 and all(g["ok"] for g in made.eligibility["gates"])
    assert "scalping.activated" in [e.action for e in rig.rows(ConfigAuditEvent)]
    refused = rig.client.put("/api/v1/scalping/config", json={**reauth(rig.client), "values": {}, "base_version": 0})
    assert refused.json()["error"] == "engine_running"


def test_the_configuration_is_versioned_bounded_and_needs_reauthentication(rig: Rig) -> None:
    url = "/api/v1/scalping/config"
    body = {"values": {"max_positions": 3}, "base_version": 0}
    assert rig.client.put(url, json={**body, **reauth(rig.client), "values": {"risk_per_position": 0.01}}).status_code == 422
    saved = rig.client.put(url, json={**body, **reauth(rig.client)})
    assert saved.status_code == 200 and saved.json()["sha256"] == sha256(ScalpingConfig(max_positions=3))
    shown = rig.client.get("/api/v1/scalping").json()["config"]
    assert shown["values"]["max_positions"] == 3 and shown["bounds"]["max_positions"]["max"] == 5


def test_a_release_with_another_protocol_stops_the_entries(rig: Rig) -> None:
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now, protocol_sha256="0" * 64)
    rig.signal("one", 1000)
    assert rig.account().status == "stopped" and "another protocol" in (rig.account().status_reason or "")
    assert rig.rows(ScalpPosition) == []


def test_routes_are_classified_and_closed_to_strangers(make_client: Callable[..., TestClient]) -> None:
    client = make_client(authenticated=False)
    assert client.get("/api/v1/scalping").status_code == 401
    for path, permission in (("activate", Permission.START_EXPERIMENT), ("stop", Permission.EMERGENCY_STOP),
                             ("emergency-stop", Permission.EMERGENCY_STOP)):  # fmt: skip
        assert client.post(f"/api/v1/scalping/{path}", json={"reason": "test"}).status_code in (401, 403)
        assert permission_for("POST", f"/api/v1/scalping/{path}") == permission


def test_the_panel_shows_the_running_account(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    with rig.ctx.database.session() as db:
        from maq_api.scalping.view import view

        body = view(db, rig.ctx, rig.now)
        assert db.scalar(select(func.count()).select_from(ScalpPosition)) == 1
    assert body["status"] == "running" and body["risk"]["positions"] == 1 and body["risk"]["max_positions"] == 5
    assert body["today"]["opened"] == 1 and body["active"][0]["net"] < 0
    assert body["account"]["equity"] == pytest.approx(10_000 + body["active"][0]["net"], abs=0.02)
    assert body["risk"]["day_limit"] == 300 and body["quote"]["freshness"] == Freshness.FRESH.value
