"""Crypto plan phase 2: the D1 trend ensemble on the rule and veto PAPER ledgers."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import AnalysisRequest, SignalPaperTrade
from maq_api.services.crypto_strategy import RULE_LEDGER, VETO_LEDGER
from maq_api.services.engine_guard import engine_switch
from maq_markets.binance.models import Candle
from maq_markets.binance.testing import FakeBinance
from maq_risk.models import KillSwitchMode
from tests.factories import research_signal

GATE = {"binance_enabled": True, "binance_reachability_passed": "2026-11-22"}
END_PRICE = {"BTCUSDT": 60_000.0, "ETHUSDT": 2_350.0}  # near the fake exchange's quotes


def daily(
    trend: float, days: int = 500, end_price: float = 60_000.0, shift: int = 0
) -> list[Candle]:
    """Closed D1 candles ending yesterday (``shift`` more days later), a steady trend."""
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=days) + timedelta(days=shift)
    base = end_price / (1 + trend) ** (days - 1)
    out = []
    for i in range(days):
        o = base * (1 + trend) ** (i - 1) if i else base
        c = base * (1 + trend) ** i
        t = start + timedelta(days=i)
        out.append(Candle("X", "D1", t, t + timedelta(days=1) - timedelta(milliseconds=1),
                          Decimal(str(round(o, 2))), Decimal(str(round(max(o, c) * 1.01, 2))),
                          Decimal(str(round(min(o, c) * 0.99, 2))), Decimal(str(round(c, 2))),
                          Decimal("100"), None, None, True))  # fmt: skip
    return out


class Agents:
    def __init__(self) -> None:
        self.actions: dict[str, str] = {}
        self.snapshots: list[dict[str, Any]] = []

    def factory(self, mode: str, ids: list[str]) -> list[Any]:
        outer = self

        class Agent:
            def __init__(self, name: str) -> None:
                self.name, self.model, self.last_usage = name, f"fake-{name}", None

            def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
                outer.snapshots.append(snapshot)
                action = outer.actions.get(self.name, "BUY")
                return research_signal(model=self.name, action=action, context={"regime": "trending_up"},
                                       risk={"stop_loss_pips": 100000, "take_profit_pips": 200000})  # fmt: skip

        return [Agent(i) for i in ids]


@pytest.fixture
def env(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, Agents, dict[str, Any]]:
    fake = FakeBinance(lambda: int(time.time() * 1000))
    client = make_client(paid_analysis_enabled=True, binance_transport=fake.transport(), **GATE)
    context = client.app.state.context  # type: ignore[attr-defined]
    client.portal.call(context.binance.poll_once)  # type: ignore[union-attr]
    agents = Agents()
    service = context.analysis
    service._factory = agents.factory
    monkeypatch.setattr(service, "selectable_agents",
                        lambda *_a, **_k: dict.fromkeys(("gpt", "claude", "gemini", "deepseek")))  # fmt: skip
    market: dict[str, Any] = {"D1": (0.003, 0)}  # a steady uptrend: every rule long
    feed = context.binance
    original = feed.live_bars

    async def live_bars(symbol: str, timeframe: str, count: int) -> Any:
        if timeframe == "D1":
            trend, shift = market["D1"]
            return daily(trend, shift=shift, end_price=END_PRICE[symbol])[-count:], None
        return await original(symbol, timeframe, count)

    monkeypatch.setattr(feed, "live_bars", live_bars)
    return client, agents, market


def tick(client: TestClient) -> dict[str, str]:
    context = client.app.state.context  # type: ignore[attr-defined]
    client.portal.call(context.binance.poll_once)  # type: ignore[union-attr]  # quotes stay fresh
    return client.portal.call(context.strategy.tick)  # type: ignore[union-attr]


def settle(client: TestClient, rounds: int = 30) -> None:
    """Tick until no veto is pending (one analysis at a time: the coins take turns)."""
    context = client.app.state.context  # type: ignore[attr-defined]
    for _ in range(rounds):
        tick(client)
        with context.database.session() as db:
            busy = context.analysis.active(db) is not None
            state = context.strategy._load(db)
        pending = [s for s in state.values()
                   if str((s.get("ledgers") or {}).get(VETO_LEDGER, "")).startswith("waiting")]  # fmt: skip
        if not busy and not pending:
            return
        time.sleep(0.05)
    raise AssertionError("the vetoes did not settle")


def trades(client: TestClient, ledger: str | None = None) -> list[SignalPaperTrade]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        query = select(SignalPaperTrade).order_by(SignalPaperTrade.opened_at)
        if ledger:
            query = query.where(SignalPaperTrade.engine == ledger)
        rows = list(db.scalars(query))
        db.expunge_all()
        return rows


def test_an_uptrend_opens_the_rule_ledger_and_an_allowed_veto(env: Any) -> None:
    client, agents, _ = env
    settle(client)
    rule = {t.instrument: t for t in trades(client, RULE_LEDGER)}
    veto = {t.instrument: t for t in trades(client, VETO_LEDGER)}
    assert set(rule) == {"BTCUSDT", "ETHUSDT"} and set(veto) == {"BTCUSDT", "ETHUSDT"}
    btc = rule["BTCUSDT"]
    details = btc.details or {}
    assert details["strategy"] == "trend_ensemble_v1" and details["share"] >= 0.5  # 9/12 here
    assert btc.take_profit is None and btc.stop_loss < btc.entry_price
    assert btc.risk_money <= 100.0 + 1e-6 and btc.volume * btc.entry_price <= 5_000.0 + 1e-6
    assert (veto["BTCUSDT"].details or {})["veto"]["outcome"] == "allowed"
    # the veto question reached the agents, and the veto runs never open the AI-first ledger
    assert any("decision_context" in s for s in agents.snapshots)
    assert trades(client, "binance_spot") == []
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        keys = [r.idempotency_key for r in db.scalars(select(AnalysisRequest))]
    assert keys and all(k.startswith("veto-") for k in keys)


def test_two_votes_against_halve_and_three_block(env: Any) -> None:
    client, agents, _ = env
    agents.actions = {"gpt": "HOLD", "claude": "SELL"}  # two against: halved
    settle(client)
    veto = {t.instrument: t for t in trades(client, VETO_LEDGER)}
    rule = {t.instrument: t for t in trades(client, RULE_LEDGER)}
    assert (veto["BTCUSDT"].details or {})["fraction"] == 0.5
    assert veto["BTCUSDT"].volume <= rule["BTCUSDT"].volume / 2 + 1e-5


def test_three_votes_against_block_the_veto_ledger_only(env: Any) -> None:
    client, agents, _ = env
    agents.actions = {"gpt": "HOLD", "claude": "HOLD", "gemini": "SELL"}
    settle(client)
    assert trades(client, VETO_LEDGER) == []
    assert len(trades(client, RULE_LEDGER)) == 2  # the rule ledger is never vetoed
    state = client.get("/api/v1/crypto/strategy").json()
    assert state["symbols"]["BTCUSDT"]["ledgers"][VETO_LEDGER].startswith("blocked")


def test_a_new_flat_day_closes_both_ledgers_on_the_rule(env: Any) -> None:
    client, _, market = env
    settle(client)
    market["D1"] = (-0.004, 1)  # the next day: a steady downtrend, every rule flat
    tick(client)
    closed = [t for t in trades(client) if t.engine in (RULE_LEDGER, VETO_LEDGER)]
    assert closed and all(t.status == "closed" and t.close_reason == "signal" for t in closed)
    assert all((t.details or {}).get("fees") for t in closed)  # fees charged on the way out


def test_the_crypto_kill_switch_holds_entries_until_released(env: Any) -> None:
    client, _, _ = env
    engine_switch("binance_spot").engage(KillSwitchMode.HALT_NEW, "test", by="test")
    try:
        tick(client)
        assert trades(client, RULE_LEDGER) == []
        state = client.get("/api/v1/crypto/strategy").json()
        assert "kill switch" in state["symbols"]["BTCUSDT"]["ledgers"][RULE_LEDGER]
    finally:
        engine_switch("binance_spot").release()
    tick(client)
    assert len(trades(client, RULE_LEDGER)) == 2  # same candle: entered once released


def test_after_a_stop_the_rule_must_reset_before_a_new_entry(env: Any) -> None:
    client, _, market = env
    settle(client)
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        for trade in db.scalars(
            select(SignalPaperTrade).where(SignalPaperTrade.engine == RULE_LEDGER)
        ):
            trade.status, trade.close_reason = "closed", "stop_loss"
            trade.closed_at, trade.exit_price, trade.profit = (
                datetime.now(UTC),
                trade.stop_loss,
                -100.0,
            )
    market["D1"] = (0.003, 1)  # next day, still an uptrend
    tick(client)
    state = client.get("/api/v1/crypto/strategy").json()
    assert state["symbols"]["BTCUSDT"]["ledgers"][RULE_LEDGER].startswith(
        "skipped: waiting for the rule to reset"
    )
    assert [t.status for t in trades(client, RULE_LEDGER)] == ["closed", "closed"]


def test_the_strategy_view_reports_three_ledgers(env: Any) -> None:
    client, _, _ = env
    settle(client)
    view = client.get("/api/v1/crypto/strategy").json()
    assert set(view["ledgers"]) == {"binance_spot", "binance_rule", "binance_veto"}
    assert view["ledgers"][RULE_LEDGER]["open_positions"] == 2
    assert view["symbols"]["ETHUSDT"]["share"] >= 0.5 and view["enabled"] is True
    rows = client.get("/api/v1/paper/signals", params={"engine": RULE_LEDGER}).json()
    assert rows["engine"] == RULE_LEDGER and len(rows["open"]) == 2
