"""Paper trading from approved real AI signals (plan step 3). Nothing reaches a broker."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import SignalPaperTrade, SystemEvent
from maq_api.services import signal_paper
from maq_api.services.freshness import Freshness
from tests.factories import research_signal

NOW = datetime(2026, 11, 18, 15, tzinfo=UTC)
EURUSD = {"symbol": "EURUSD", "digits": 5, "point": 0.00001, "tick_size": 0.00001,
          "tick_value": 1.0, "contract_size": 100_000.0, "currency_base": "EUR",
          "currency_profit": "USD", "volume_min": 0.01, "volume_max": 100.0,
          "volume_step": 0.01}  # fmt: skip
# MetaQuotes-Demo under Wine, 2026-11-18: contract 100, tick 0.01, but tick value 0.1 (1.0 is right)
XAUUSD = {"symbol": "XAUUSD", "digits": 2, "point": 0.01, "tick_size": 0.01, "tick_value": 0.1,
          "contract_size": 100.0, "currency_base": "XAU", "currency_profit": "USD",
          "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01}  # fmt: skip


class FakeMonitor:
    """The parts of MarketMonitor the paper service reads: quotes, specs, freshness."""

    def __init__(self) -> None:
        self.snapshot = SimpleNamespace(
            quotes={},
            specs={"EURUSD": dict(EURUSD)},
            account=SimpleNamespace(currency="USD", leverage=500),
        )
        self.fresh = True
        self.account_problem: Any = None  # v03.4.8: what account_freshness answers

    def account_freshness(self, *, now: datetime | None = None) -> Any:
        return self.account_problem

    def quote(self, bid: float, ask: float, instrument: str = "EURUSD") -> None:
        self.snapshot.quotes[instrument] = SimpleNamespace(
            bid=bid, ask=ask, broker_symbol=instrument
        )

    def verdict(self, instrument: str) -> Any:
        return SimpleNamespace(state=Freshness.FRESH if self.fresh else Freshness.STALE)


@pytest.fixture
def env(client: TestClient) -> tuple[Any, Any, FakeMonitor]:
    context = client.app.state.context  # type: ignore[attr-defined]
    monitor = FakeMonitor()
    monitor.quote(1.10000, 1.10010)
    return context.database, context.recorder, monitor


ATR = {"EURUSD": 0.0010, "XAUUSD": 2.0, "USDJPY": 0.05}  # small enough for the test stops


def open_(env: tuple[Any, Any, FakeMonitor], signal: dict[str, Any], now: datetime = NOW,
          instrument: str = "EURUSD", **extra: Any) -> Any:  # fmt: skip
    database, recorder, monitor = env
    extra.setdefault("atr_value", ATR[instrument])
    with database.session() as session:
        result = signal_paper.open_from_signal(
            session, recorder, monitor, run_id=None, request_id="r1", instrument=instrument,
            final_signal=signal, per_trade_risk=extra.pop("per_trade_risk", 0.01), now=now,
            **extra)  # fmt: skip
        if isinstance(result, str):
            return result
        return result.id


def trades(env: tuple[Any, Any, FakeMonitor]) -> list[SignalPaperTrade]:
    with env[0].session() as session:
        rows = list(session.scalars(select(SignalPaperTrade).order_by(SignalPaperTrade.opened_at)))
        session.expunge_all()
        return rows


def tick(env: tuple[Any, Any, FakeMonitor], now: datetime) -> int:
    database, recorder, monitor = env
    with database.session() as session:
        return signal_paper.evaluate(session, recorder, monitor, now=now)


def test_a_buy_opens_at_the_ask_with_a_risk_sized_volume(env: Any) -> None:
    open_(env, research_signal())
    (trade,) = trades(env)
    assert trade.side == "BUY" and trade.entry_price == 1.10010 and trade.data_origin == "paper"
    assert trade.stop_loss == pytest.approx(1.09810) and trade.take_profit == pytest.approx(1.10410)
    # 1% of 10 000 = 100; 20 pips = 200 points = 200 per lot -> 0.50 lots
    assert trade.volume == pytest.approx(0.50) and trade.risk_money == pytest.approx(100.0)
    assert trade.expires_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=60)  # the signal's ttl


@pytest.mark.parametrize(("change", "reason"), [
    ({"risk": {"stop_loss_pips": 0}}, "the signal has no valid stop loss"),
    ({"action": "HOLD"}, "not a BUY/SELL signal"),
    ({"risk": {"risk_fraction_of_initial": 0.000001}}, "below the minimum lot"),
])  # fmt: skip
def test_no_position_without_a_stop_or_a_valid_size(env: Any, change: dict[str, Any],
                                                    reason: str) -> None:  # fmt: skip
    assert reason in open_(env, research_signal(**change))
    assert trades(env) == []


def test_no_position_without_a_fresh_quote(env: Any) -> None:
    env[2].fresh = False
    assert open_(env, research_signal()) == "no fresh live quote"


def test_one_position_per_instrument_and_an_opposite_signal_reverses(env: Any) -> None:
    open_(env, research_signal())
    assert "already open" in open_(env, research_signal(), NOW + timedelta(minutes=5))
    env[2].quote(1.10100, 1.10110)
    open_(env, research_signal(action="SELL"), NOW + timedelta(minutes=10))
    first, second = trades(env)
    assert first.status == "closed" and first.close_reason == "opposite_signal"
    assert first.exit_price == 1.10100  # a BUY closes at the bid
    assert first.profit == pytest.approx((1.10100 - 1.10010) / 0.00001 * 1.0 * 0.5)  # +45
    assert second.side == "SELL" and second.status == "open" and second.entry_price == 1.10100
    facts = (first.details or {})["exit_evidence"]  # every exit keeps the quote it was decided on
    assert (facts["bid"], facts["ask"]) == (1.10100, 1.10110) and facts["read_at"]
    assert facts["poll_now"] == (NOW + timedelta(minutes=10)).isoformat()


def test_take_profit_stop_loss_and_expiry_close_from_live_quotes(env: Any) -> None:
    open_(env, research_signal())
    env[2].quote(1.10300, 1.10310)
    assert tick(env, NOW + timedelta(minutes=1)) == 0  # between SL and TP
    env[2].fresh = False
    env[2].quote(1.20000, 1.20010)
    assert tick(env, NOW + timedelta(minutes=2)) == 0  # not decided on a stale quote
    env[2].fresh = True
    env[2].quote(1.10420, 1.10430)
    assert tick(env, NOW + timedelta(minutes=3)) == 1
    (won,) = trades(env)
    assert won.close_reason == "take_profit" and won.profit == pytest.approx(205.0)
    open_(env, research_signal(), NOW + timedelta(minutes=4))  # entry 1.10430, SL 1.10230
    env[2].quote(1.10200, 1.10210)
    assert tick(env, NOW + timedelta(minutes=5)) == 1
    assert trades(env)[-1].close_reason == "stop_loss"
    open_(env, research_signal(), NOW + timedelta(minutes=6))
    assert tick(env, NOW + timedelta(minutes=67)) == 1
    assert trades(env)[-1].close_reason == "expired"


def test_the_view_reports_paper_results(env: Any, client: TestClient) -> None:
    open_(env, research_signal())
    env[2].quote(1.10420, 1.10430)
    tick(env, NOW + timedelta(minutes=3))
    body = client.get("/api/v1/paper/signals").json()
    assert body["data_origin"] == "paper" and body["closed_trades"] == 1
    assert body["win_rate"] == 1.0 and body["realized_pnl"] == pytest.approx(205.0)
    assert body["balance"] == pytest.approx(10_205.0) and body["by_reason"]["take_profit"] == 1
    curve = body["equity_curve"]
    assert curve[0]["balance"] == 10_000.0 and curve[-1]["balance"] == pytest.approx(10_205.0)
    assert curve[-1]["equity"] == pytest.approx(10_205.0)  # nothing open: equity = balance
    mark = body["equity_marks"][0]
    assert mark["balance_after"] == pytest.approx(10_205.0)  # marker level
    # The step falls on the close time itself (the mark), not on the next 5-minute sample.
    at_close = [p for p in curve if p["ts"] == mark["ts"]]
    assert at_close and at_close[0]["balance"] == pytest.approx(10_205.0)
    before = curve[curve.index(at_close[0]) - 1]
    assert before["balance"] == 10_000.0
    with env[0].session() as session:
        codes = [e.code for e in session.scalars(select(SystemEvent))]
        assert "paper_trade_opened" in codes and "paper_trade_closed" in codes


def test_a_real_analysis_with_two_agreeing_agents_opens_a_paper_position(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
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
            seen.append(snapshot.get("stop_units"))
            snapshots.append(snapshot)
            # 10 pips = 2.5 x the simulated ATR (F17-B3 refuses a stop beyond 3 x ATR)
            return research_signal(
                model=self.name,
                context={"regime": "trending_up"},
                risk={"stop_loss_pips": 10, "take_profit_pips": 40},
            )

    seen: list[Any] = []
    snapshots: list[dict[str, Any]] = []
    service._factory = lambda mode, ids: [Agent(i) for i in ids]
    monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(("gpt", "deepseek")))
    created = client.post("/api/v1/analysis/requests", json={
        "instrument": "EURUSD", "timeframe": "M15", "mode": "research", "agents": ["gpt", "deepseek"]}).json()  # fmt: skip
    client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
    deadline, state = time.monotonic() + 10, {}
    while time.monotonic() < deadline:
        state = client.get(f"/api/v1/analysis/requests/{created['id']}").json()
        if state["state"] not in ("queued", "running"):
            break
        time.sleep(0.02)
    assert state["state"] == "completed", state
    assert seen and seen[0]["pip_size"] == pytest.approx(0.0001)  # the models get the unit
    assert "1 pip = 0.0001" in seen[0]["definition"]
    # F17-B2: 50 completed bars, the live quote and the levels reach the models
    snap = snapshots[0]
    assert len(snap["rates"]) == 50 and snap["quote"]["bid"] == pytest.approx(1.08500)
    assert snap["quote"]["spread_price"] == pytest.approx(0.00012)
    assert set(snap["levels"]) >= {"atr14", "swing_high_above", "swing_low_below", "window_low"}
    # F17-B1: the models see the PAPER account, never the DEMO balance/equity/margin
    assert snap["account"]["kind"] == "paper" and snap["account"]["balance"] == 10_000.0
    assert "equity" not in snap["account"] and "margin_free" not in snap["account"]
    assert snap["account"]["positions"] == []  # F18-C1: the open PAPER positions, by value
    assert "forming_bar" in snap and "recent_m5" in snap
    paper = state["provenance"]["paper_trade"]
    assert paper["opened"] is True, paper
    run = client.get(f"/api/v1/analysis-runs/{state['run_id']}").json()
    assert run["provenance"]["paper_trade"]["opened"] is True  # shown on the run page
    body = client.get("/api/v1/paper/signals").json()
    assert len(body["open"]) == 1 and body["open"][0]["side"] == "BUY"
    assert body["open"][0]["entry_price"] == pytest.approx(1.08512)


# --- the tick value is checked, never trusted alone (2026-11-18) --------------------------
GOLD_SIGNAL = {"action": "SELL", "risk": {"stop_loss_pips": 1300, "take_profit_pips": 2000,
                                          "risk_fraction_of_initial": 0.01}}  # fmt: skip


def test_gold_with_an_inconsistent_tick_value_uses_the_contract_value(env: Any) -> None:
    """The real case: 0.1 reported for a 100 oz contract sized "1 %" at ~9 % (0.69 lots).
    Operator decision 2026-11-18: use the larger value (the contract's 1.0) and record it."""
    env[2].snapshot.specs["XAUUSD"] = dict(XAUUSD)
    env[2].quote(3750.03, 3750.18, "XAUUSD")
    open_(env, research_signal(**GOLD_SIGNAL), instrument="XAUUSD")
    (trade,) = trades(env)
    assert trade.volume == pytest.approx(0.07)  # not 0.69
    assert trade.details["tick_value_used"] == pytest.approx(1.0)
    assert trade.details["tick_value_reported"] == pytest.approx(0.1)
    assert "inconsistent" in trade.details["tick_value_source"]
    assert trade.risk_money == pytest.approx(91.0) and trade.details["risk_pct"] <= 0.01


def test_a_reported_value_above_the_contract_is_kept_when_it_is_the_larger(env: Any) -> None:
    """The larger value is always used: here the reported one (a smaller volume, never larger)."""
    env[2].snapshot.specs["EURUSD"] = {**EURUSD, "tick_value": 2.0}
    open_(env, research_signal())
    (trade,) = trades(env)
    assert trade.details["tick_value_used"] == 2.0 and trade.volume == pytest.approx(0.25)


def test_gold_with_a_consistent_tick_value_risks_one_percent(env: Any) -> None:
    env[2].snapshot.specs["XAUUSD"] = {**XAUUSD, "tick_value": 1.0}
    env[2].quote(3750.03, 3750.18, "XAUUSD")
    open_(env, research_signal(**GOLD_SIGNAL), instrument="XAUUSD")
    (trade,) = trades(env)
    assert trade.volume == pytest.approx(0.07)  # not 0.69
    assert trade.stop_loss == pytest.approx(3763.03)
    assert trade.risk_money == pytest.approx(91.0)  # 13 USD x 100 oz x 0.07
    assert trade.details["risk_pct"] <= 0.01 and trade.details["tick_value_contract"] == 1.0


def test_a_usd_base_pair_is_checked_through_the_price(env: Any) -> None:
    env[2].snapshot.specs["USDJPY"] = {
        "symbol": "USDJPY", "digits": 3, "point": 0.001, "tick_size": 0.001, "tick_value": 0.6278,
        "contract_size": 100_000.0, "currency_base": "USD", "currency_profit": "JPY",
        "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01}  # fmt: skip
    env[2].quote(159.250, 159.253, "USDJPY")
    open_(env, research_signal(), instrument="USDJPY")
    (trade,) = trades(env)
    assert trade.details["tick_value_contract"] == pytest.approx(0.6279, abs=1e-4)
    assert trade.risk_money <= 100.0 * 1.05


def test_a_slightly_low_tick_value_is_sized_on_the_contract_value(env: Any) -> None:
    """Point C: within the 10 % tolerance the larger value is still used; risk <= 1 % exactly."""
    env[2].snapshot.specs["EURUSD"] = {**EURUSD, "tick_value": 0.93}
    open_(env, research_signal(risk={"stop_loss_pips": 19}))
    (trade,) = trades(env)
    assert trade.details["tick_value_used"] == pytest.approx(1.0)
    assert trade.details["tick_value_source"].startswith("contract")
    assert trade.risk_money <= 100.0  # by the contract measure as well (no +5 %)


def test_positions_sized_before_the_check_are_closed_and_left_out(
    env: Any, client: TestClient
) -> None:
    database = env[0]
    with database.session() as session:
        session.add(SignalPaperTrade(instrument="EURUSD", side="SELL", volume=0.69, entry_price=1.1,
                                     stop_loss=1.11, take_profit=1.09, opened_at=NOW,
                                     expires_at=NOW + timedelta(hours=1), status="open",
                                     profit=None, details={"stop_loss_pips": 100},
                                     data_origin="paper"))  # fmt: skip
    assert tick(env, NOW + timedelta(minutes=1)) == 1
    (old,) = trades(env)
    assert old.status == "closed" and old.close_reason == "sizing_error" and old.profit == 0.0
    body = client.get("/api/v1/paper/signals").json()
    assert body["closed_trades"] == 0 and body["win_rate"] is None and body["balance"] == 10_000.0
    assert [t["close_reason"] for t in body["excluded"]] == ["sizing_error"]


def test_the_totals_count_every_close_not_only_the_listed_window(
    env: Any, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review M-3: balance, win rate and reasons were computed over the latest 500 trades only."""
    monkeypatch.setattr(signal_paper, "VIEW_WINDOW", 2)
    database = env[0]
    with database.session() as session:
        for k, (profit, reason) in enumerate([(50.0, "take_profit"), (-20.0, "stop_loss"),
                                              (30.0, "take_profit"), (-10.0, "expired"),
                                              (0.0, "sizing_error")]):  # fmt: skip
            at = NOW - timedelta(hours=10 - k)
            session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
                                         stop_loss=1.09, take_profit=1.12, opened_at=at,
                                         expires_at=at + timedelta(hours=1), status="closed",
                                         closed_at=at + timedelta(minutes=30), exit_price=1.1,
                                         close_reason=reason, profit=profit,
                                         details={"tick_size": 0.00001}, data_origin="paper"))  # fmt: skip
        session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
                                     stop_loss=1.09, take_profit=1.12, opened_at=NOW - timedelta(hours=20),
                                     expires_at=NOW + timedelta(hours=1), status="open", profit=None,
                                     details={"tick_size": 0.00001}, data_origin="paper"))  # fmt: skip
    body = client.get("/api/v1/paper/signals").json()
    assert (
        body["closed_trades"] == 4 and body["realized_pnl"] == 50.0 and body["balance"] == 10_050.0
    )
    assert body["win_rate"] == 0.5
    assert body["by_reason"]["take_profit"] == 2 and body["by_reason"]["stop_loss"] == 1
    assert body["by_reason"]["expired"] == 1
    assert len(body["open"]) == 1  # older than the window, still listed
    assert len(body["recent_closed"]) == 1 and len(body["excluded"]) == 1  # the window (2 rows)
    marks = body["equity_marks"]
    assert marks and marks[-1]["balance_after"] == 10_050.0  # the curve ends on the full balance


def test_a_close_without_a_known_result_is_no_lost_trade(env: Any, client: TestClient) -> None:
    """Stored as 0.0 with ``profit_unknown``: the close counts, the win rate does not and its result is not shown as 0."""
    with env[0].session() as session:
        for k, (profit, facts) in enumerate([(50.0, {}), (0.0, {"profit_unknown": "no tick value"})]):
            at = NOW - timedelta(hours=10 - k)
            session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1, stop_loss=1.09,
                                         take_profit=1.12, opened_at=at, expires_at=at + timedelta(hours=1), status="closed",
                                         closed_at=at + timedelta(minutes=30), exit_price=1.1, close_reason="expired",
                                         profit=profit, details=facts, data_origin="paper"))  # fmt: skip
    body = client.get("/api/v1/paper/signals").json()
    assert (body["closed_trades"], body["win_rate"], body["realized_pnl"]) == (2, 1.0, 50.0)
    assert [t["profit"] for t in body["recent_closed"]] == [None, 50.0]


def test_the_curve_window_is_chosen_by_close_time_and_never_books_a_close_early(
    env: Any, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review F-2 (v03.4.6): with the window chosen by OPEN time, a trade opened before the window but
    closed inside it was booked at the curve start (the curve showed -100 before it happened and the
    +30 mark read 9930). The window is now the latest closes; the closes outside it are the base and
    the curve starts after the latest of them."""
    monkeypatch.setattr(signal_paper, "VIEW_WINDOW", 2)
    day = NOW - timedelta(days=1)
    rows = [(0, 20, -100.0, "expired"), (1, 2, 30.0, "take_profit"), (3, 4, 40.0, "take_profit")]
    with env[0].session() as session:
        for opened, closed, profit, reason in rows:
            session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
                                         stop_loss=1.09, take_profit=1.12, opened_at=day + timedelta(hours=opened),
                                         expires_at=day + timedelta(hours=24), status="closed",
                                         closed_at=day + timedelta(hours=closed), exit_price=1.1,
                                         close_reason=reason, profit=profit,
                                         details={"tick_size": 0.00001}, data_origin="paper"))  # fmt: skip
    body = client.get("/api/v1/paper/signals").json()
    assert body["balance"] == 9_970.0 and body["closed_trades"] == 3
    marks = body["equity_marks"]
    assert [m["balance_after"] for m in marks] == [10_070.0, 9_970.0]  # +40 then -100, in time
    first = body["equity_curve"][0]
    start = datetime.fromisoformat(next(v for k, v in first.items() if k == "ts"))
    assert start >= day + timedelta(hours=2)  # never before the +30 that is in its base
    assert all(p["balance"] >= 10_030.0 for p in body["equity_curve"]
               if datetime.fromisoformat(next(v for k, v in p.items() if k == "ts"))
               < day + timedelta(hours=20))  # fmt: skip


# --- stop units, minimum stop distance and recorded facts (2026-11-18) ----------------------
def test_atr_and_stop_units() -> None:
    from maq_api.services import stops

    rates = [{"high": 10 + i + 2.0, "low": 10 + i, "close": 10 + i + 1.0} for i in range(20)]
    assert stops.atr(rates) == pytest.approx(2.0)
    assert stops.atr(rates[:10]) is None  # not enough bars
    units = stops.stop_units(2, 0.01, 3738.84, 3738.99, rates)
    assert units["pip_size"] == 0.01 and "1 pip = 0.01" in units["definition"]
    assert units["spread_pips"] == pytest.approx(15.0) and units["atr14_pips"] == pytest.approx(
        200.0
    )
    assert units["minimum_stop_loss_pips"] == 100  # max(5 x 0.15, 0.5 x 2.0) = 1.00 = 100 pips


def test_the_real_tight_gold_stop_is_refused(env: Any) -> None:
    """2026-11-18: SL 120 pips = 1.20 on M15 gold was stopped in two minutes."""
    env[2].snapshot.specs["XAUUSD"] = dict(XAUUSD)
    env[2].quote(3738.84, 3738.99, "XAUUSD")
    signal = research_signal(action="SELL", risk={"stop_loss_pips": 120, "take_profit_pips": 240})
    database, recorder, monitor = env
    with database.session() as session:
        reason = signal_paper.open_from_signal(
            session, recorder, monitor, run_id=None, request_id="r1", instrument="XAUUSD",
            final_signal=signal, per_trade_risk=0.01, atr_value=4.0, now=NOW)  # fmt: skip
    assert isinstance(reason, str) and reason.startswith("stop too tight: 1.2 from the entry")
    assert "minimum 2" in reason and trades(env) == []


def test_entry_facts_and_exit_slippage_are_recorded(env: Any) -> None:
    env[2].snapshot.specs["XAUUSD"] = dict(XAUUSD)
    env[2].quote(3738.84, 3738.99, "XAUUSD")
    database, recorder, monitor = env
    signal = research_signal(action="SELL", risk={"stop_loss_pips": 300, "take_profit_pips": 600})
    with database.session() as session:
        signal_paper.open_from_signal(session, recorder, monitor, run_id=None, request_id="r1",
                                      instrument="XAUUSD", final_signal=signal,
                                      per_trade_risk=0.01, atr_value=4.0, now=NOW)  # fmt: skip
    (trade,) = trades(env)
    facts = trade.details
    assert facts["spread_at_entry"] == pytest.approx(0.15) and facts["atr_at_entry"] == 4.0
    assert facts["proposed_sl_distance"] == pytest.approx(3.0)
    assert facts["minimum_sl_distance"] == pytest.approx(2.0)
    assert facts["risk_at_sl"] == pytest.approx(trade.risk_money)
    assert trade.stop_loss == pytest.approx(3741.84)
    env[2].quote(3742.09, 3742.24, "XAUUSD")  # a SELL closes at the ask: 0.40 beyond the stop
    assert tick(env, NOW + timedelta(minutes=2)) == 1
    (closed,) = trades(env)
    assert closed.close_reason == "stop_loss"
    assert closed.details["exit_slippage"] == pytest.approx(0.40)


# --- points A, B, C (operator review 2026-11-18) ---------------------------------------------
def test_point_a_no_atr_or_stale_bars_means_no_position(env: Any) -> None:
    assert open_(env, research_signal(), atr_value=None) == "no ATR(14): not enough completed bars"
    stale = open_(env, research_signal(), timeframe="M15", last_bar_time=NOW - timedelta(hours=2))
    assert stale.startswith("bars are not current at opening")
    assert trades(env) == []
    fresh = open_(
        env, research_signal(), timeframe="M15", last_bar_time=NOW - timedelta(minutes=20)
    )
    assert not isinstance(fresh, str) or len(fresh) == 32  # opened (an id)
    assert len(trades(env)) == 1


def test_point_b_the_stop_comes_from_the_entry_price_of_the_opening_moment(env: Any) -> None:
    env[2].quote(1.10500, 1.10530)  # moved since the analysis; spread now 3 pips
    open_(env, research_signal(action="SELL"))
    (trade,) = trades(env)
    assert trade.entry_price == 1.10500  # SELL at the current bid
    assert trade.stop_loss == pytest.approx(1.10700)  # 20 pips from that entry
    assert trade.details["spread_at_entry"] == pytest.approx(0.0003)


def test_point_b_the_broker_stop_level_is_respected(env: Any) -> None:
    env[2].snapshot.specs["EURUSD"] = {**EURUSD, "stops_level": 300}  # 300 points = 30 pips
    reason = open_(env, research_signal())  # 20 pips
    assert reason.startswith("stop too tight") and "broker stop level" in reason


def test_point_c_one_percent_is_absolute(env: Any) -> None:
    open_(env, research_signal(risk={"risk_fraction_of_initial": 0.02}), per_trade_risk=0.02)
    (trade,) = trades(env)
    assert trade.details["risk_fraction"] == 0.01  # capped in code, whatever the config says
    assert trade.risk_money <= 100.0 and trade.details["risk_pct"] <= 0.01


def test_the_equity_curve_follows_the_recorded_quotes(env: Any) -> None:
    """Equity every 5 min from the recorded DEMO quotes, not a straight line between closes."""
    from maq_api.db.models import MarketSnapshot

    open_(env, research_signal())  # BUY 0.50 EURUSD at 1.10010, marked at the bid
    database = env[0]
    with database.session() as session:
        for minutes, bid in ((0, 1.10000), (5, 1.10100), (10, 1.09950)):
            at = NOW + timedelta(minutes=minutes)
            session.add(MarketSnapshot(instrument="EURUSD", bid=bid, ask=bid + 0.0001, quote_time=at,
                                       observed_at=at, source="mt5-gateway", data_origin="demo"))  # fmt: skip
    with database.session() as session:
        trades_now = list(session.scalars(select(SignalPaperTrade)))
        curve, marks = signal_paper.equity_curve(
            session, trades_now, now=NOW + timedelta(minutes=12)
        )
    equities = [round(p["equity"] - 10_000, 2) for p in curve]
    # 0.50 lot, 1 USD per point per lot: (bid - 1.10010) / 0.00001 * 0.5
    assert equities[:3] == [-5.0, 45.0, -30.0]
    assert all(p["balance"] == 10_000.0 for p in curve) and marks == []


def test_f17_b3_a_stop_inside_the_swing_is_widened_and_the_size_shrinks(env: Any) -> None:
    """SELL at the bid 1.10000 with a 20-pip stop; the swing high at 1.10300 needs 30 pips."""
    bars = [
        {"time": str(i), "high": h, "low": low}
        for i, (h, low) in enumerate(
            [
                (1.1010, 1.0990),
                (1.1020, 1.0995),
                (1.1030, 1.1000),
                (1.1015, 1.0990),
                (1.1005, 1.0985),
            ]
        )
    ]
    cfg = {"enabled": True, "lookback_bars": 20, "buffer_atr": 0.1, "buffer_spread": 2.0,
           "max_stop_atr": 4.0}  # fmt: skip
    signal = research_signal(action="SELL", risk={"stop_loss_pips": 20, "take_profit_pips": 60})
    open_(env, signal, structure_bars=bars, structure_cfg=cfg)
    (trade,) = trades(env)
    # buffer = max(0.1 x ATR 0.0010, 2 x spread 0.0001) = 0.0002 -> 0.0032 from the bid
    assert trade.stop_loss == pytest.approx(1.10320)
    assert trade.volume == pytest.approx(0.31)  # 100 / 320 per lot, floored (was 0.50 at 20 pips)
    assert trade.risk_money <= 100.0
    assert trade.details["structure_stop"]["adjusted"] is True
    assert trade.details["proposed_sl_distance"] == pytest.approx(0.0020)
    assert trade.details["used_sl_distance"] == pytest.approx(0.0032)


def test_f17_b3_a_buy_stop_inside_the_swing_low_is_widened(env: Any) -> None:
    """BUY at the ask 1.10010 with a 20-pip stop; the intact swing low 1.09700 needs 33 pips."""
    bars = [
        {"time": str(i), "high": h, "low": low}
        for i, (h, low) in enumerate(
            [
                (1.1000, 1.0985),
                (1.0995, 1.0980),
                (1.0990, 1.0970),
                (1.1000, 1.0978),
                (1.1005, 1.0990),
            ]
        )
    ]
    cfg = {"enabled": True, "lookback_bars": 20, "buffer_atr": 0.1, "buffer_spread": 2.0,
           "max_stop_atr": 4.0}  # fmt: skip
    open_(env, research_signal(risk={"stop_loss_pips": 20, "take_profit_pips": 60}),
          structure_bars=bars, structure_cfg=cfg)  # fmt: skip
    (trade,) = trades(env)
    assert trade.side == "BUY" and trade.entry_price == pytest.approx(1.10010)
    # 1.10010 - 1.09700 + max(0.0001, 0.0002) = 0.0033 -> stop 1.09680
    assert trade.stop_loss == pytest.approx(1.09680)
    assert trade.volume == pytest.approx(0.30)  # 100 / 330 per lot, floored to 0.01
    assert trade.risk_money == pytest.approx(99.0) and trade.risk_money <= 100.0


# --- release gate 2026-11-20: valid SL/TP and reward/risk >= 1 on every position -----------
def rr_signal(action: str, sl: Any, tp: Any) -> dict[str, Any]:
    signal = research_signal(action=action)
    signal["risk"] = {
        "stop_loss_pips": sl,
        "take_profit_pips": tp,
        "risk_fraction_of_initial": 0.01,
    }
    return signal


@pytest.mark.parametrize("action", ["BUY", "SELL"])
def test_reward_risk_at_one_opens_and_is_recorded(env: Any, action: str) -> None:
    open_(env, rr_signal(action, 20, 20))
    (trade,) = trades(env)
    assert trade.side == action and trade.details["reward_risk"] == pytest.approx(1.0)
    entry = 1.10010 if action == "BUY" else 1.10000  # the real entry: ask for BUY, bid for SELL
    assert trade.entry_price == pytest.approx(entry)


@pytest.mark.parametrize("action", ["BUY", "SELL"])
def test_reward_risk_below_one_is_refused(env: Any, action: str) -> None:
    reason = open_(env, rr_signal(action, 20, 19))
    assert reason.startswith("reward/risk 0.95 below the minimum 1") and trades(env) == []


@pytest.mark.parametrize("tp", [None, 0, "", "missing"])
def test_a_missing_take_profit_is_refused(env: Any, tp: Any) -> None:
    signal = rr_signal("SELL", 20, tp)
    if tp == "missing":
        del signal["risk"]["take_profit_pips"]
    assert open_(env, signal) == "the signal has no valid take profit"
    assert trades(env) == []


@pytest.mark.parametrize("tp", [-40, "abc", float("nan"), float("inf"), True, [40]])
def test_an_invalid_take_profit_is_refused(env: Any, tp: Any) -> None:
    assert open_(env, rr_signal("BUY", 20, tp)) == "the signal has no valid take profit"


@pytest.mark.parametrize("sl", [None, -20, "x", float("nan"), float("inf"), False])
def test_an_invalid_stop_loss_is_refused(env: Any, sl: Any) -> None:
    assert open_(env, rr_signal("BUY", sl, 40)) == "the signal has no valid stop loss"


def test_a_take_profit_beyond_zero_price_is_refused(env: Any) -> None:
    # SELL at 1.10000 with a take profit 12 000 pips (1.2) away would sit below zero
    reason = open_(env, rr_signal("SELL", 20, 12_000))
    assert reason.startswith("the take profit") and "not a valid price" in reason


def test_the_modelled_commission_counts_in_reward_risk(env: Any) -> None:
    """EURUSD: 1 pip = 10 per lot. TP 21 / SL 20 = 1.05, but with 20 per lot round trip
    (210 - 20) / (200 + 20) = 0.86."""
    assert open_(env, rr_signal("BUY", 20, 21), entry_cfg={"commission_per_lot": 20.0}).startswith(
        "reward/risk 0.86 below the minimum 1"
    )
    open_(env, rr_signal("BUY", 20, 21))
    (trade,) = trades(env)
    assert trade.details["reward_risk"] == pytest.approx(1.05)


def test_reward_risk_uses_the_final_widened_stop(env: Any) -> None:
    """TP 30 pips is 1.5 x the proposed 20-pip stop but below the widened 32-pip stop."""
    bars = [
        {"time": str(i), "high": h, "low": low}
        for i, (h, low) in enumerate(
            [
                (1.1010, 1.0990),
                (1.1020, 1.0995),
                (1.1030, 1.1000),
                (1.1015, 1.0990),
                (1.1005, 1.0985),
            ]
        )
    ]
    cfg = {"enabled": True, "lookback_bars": 20, "buffer_atr": 0.1, "buffer_spread": 2.0,
           "max_stop_atr": 4.0}  # fmt: skip
    reason = open_(env, rr_signal("SELL", 20, 30), structure_bars=bars, structure_cfg=cfg)
    assert reason.startswith("reward/risk 0.94 below the minimum 1") and trades(env) == []


def test_the_minimum_can_be_raised_but_never_below_one(env: Any) -> None:
    from pydantic import ValidationError

    from maq_core.config.models import PaperEntryChecks

    with pytest.raises(ValidationError):
        PaperEntryChecks(min_reward_risk=0.8)
    assert open_(env, rr_signal("BUY", 20, 30), entry_cfg={"min_reward_risk": 2.0}).startswith(
        "reward/risk 1.50 below the minimum 2"
    )
    # a value below 1 that reaches the code anyway is lifted to 1
    assert open_(env, rr_signal("BUY", 20, 19), entry_cfg={"min_reward_risk": 0.5}).startswith(
        "reward/risk 0.95"
    )


def test_the_shipped_config_requires_take_profit_and_one_to_one() -> None:
    from pathlib import Path

    from maq_core.config.loader import load_config

    risk = load_config(Path(__file__).resolve().parents[3] / "config").risk
    assert risk.paper_entry.require_take_profit is True
    assert risk.paper_entry.min_reward_risk == 1.0
    assert risk.structure_stop.enabled is True and risk.structure_stop.max_stop_atr == 3.0


# ---------------------------------------------------------------- F18-C1
def test_the_agents_see_which_paper_positions_are_open(env: Any) -> None:
    """F17 audit matrix #3: the snapshot carried only a count; GPT HOLDs cited "position unknown"."""
    database = env[0]
    with database.session() as session:
        assert signal_paper.open_positions_view(session) == []
    open_(env, research_signal())
    with database.session() as session:
        (position,) = signal_paper.open_positions_view(session)
    (trade,) = trades(env)
    assert position == {
        "symbol": "EURUSD", "side": "BUY", "entry_price": trade.entry_price,
        "stop_loss": trade.stop_loss, "take_profit": trade.take_profit, "volume": trade.volume,
        "opened_at": NOW.isoformat(), "expires_at": (NOW + timedelta(minutes=60)).isoformat(),
    }  # fmt: skip
    env[2].quote(1.10420, 1.10430)
    assert tick(env, NOW + timedelta(minutes=3)) == 1  # take profit
    with database.session() as session:
        assert signal_paper.open_positions_view(session) == []


def test_a_position_closed_by_another_session_is_not_closed_again(env: Any) -> None:
    """F18-B6 commit race: paper_tick and an opposite-signal decision run in different sessions.
    The later close must not overwrite the earlier one (compare-and-set on status = 'open')."""
    database, recorder, _monitor = env
    open_(env, research_signal())
    with database.session() as stale:  # the decision read the position while it was open ...
        late = stale.scalars(select(SignalPaperTrade)).one()
        with database.session() as other:  # ... and paper_tick closed it at the stop first
            first = other.scalars(select(SignalPaperTrade)).one()
            assert signal_paper._close(other, recorder, first, 1.10200, "stop_loss",
                                       dict(EURUSD), NOW + timedelta(minutes=1))  # fmt: skip
        assert not signal_paper._close(stale, recorder, late, 1.10300, "opposite_signal",
                                       dict(EURUSD), NOW + timedelta(minutes=1))  # fmt: skip
        assert late.close_reason == "stop_loss"  # the session now holds the committed close
    (trade,) = trades(env)
    assert trade.close_reason == "stop_loss" and trade.exit_price == 1.10200
    with database.session() as session:
        closes = session.scalars(
            select(SystemEvent).where(SystemEvent.code == "paper_trade_closed")
        ).all()
        assert len(closes) == 1


def test_an_opposite_signal_after_a_concurrent_close_still_opens(env: Any) -> None:
    open_(env, research_signal())
    database, recorder, _monitor = env
    with database.session() as other:  # paper_tick closes it between the decision's reads
        row = other.scalars(select(SignalPaperTrade)).one()
        signal_paper._close(other, recorder, row, 1.10200, "stop_loss", dict(EURUSD),
                            NOW + timedelta(minutes=1))  # fmt: skip
    env[2].quote(1.10100, 1.10110)
    open_(env, research_signal(action="SELL"), NOW + timedelta(minutes=2))
    first, second = trades(env)
    assert first.close_reason == "stop_loss" and second.side == "SELL" and second.status == "open"


def test_an_exit_records_the_quote_it_was_decided_on(env: Any) -> None:
    open_(env, research_signal())
    quote_time = NOW + timedelta(minutes=2, seconds=50)
    env[2].quote(1.10420, 1.10430)
    q = env[2].snapshot.quotes["EURUSD"]
    q.quote_time, q.observed_at = quote_time, quote_time + timedelta(seconds=0.1)
    assert tick(env, NOW + timedelta(minutes=3)) == 1
    (trade,) = trades(env)
    evidence = trade.details["exit_evidence"]
    assert evidence["poll_now"] == (NOW + timedelta(minutes=3)).isoformat()
    assert evidence["quote_time"] == quote_time.isoformat()
    assert evidence["quote_observed_at"] == (quote_time + timedelta(seconds=0.1)).isoformat()
    assert evidence["bid"] == 1.10420 and evidence["ask"] == 1.10430
    assert datetime.fromisoformat(evidence["read_at"]) <= datetime.now(UTC)


def test_a_closed_trade_without_a_reason_counts_in_the_balance_like_in_the_view(
    env: Any, client: TestClient
) -> None:
    """F-6: SQL NOT IN is NULL for a NULL close_reason; balance() and the view must agree."""
    database = env[0]
    with database.session() as session:
        session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
                                     stop_loss=1.09, take_profit=1.12, opened_at=NOW - timedelta(hours=2),
                                     expires_at=NOW + timedelta(hours=1), status="closed",
                                     closed_at=NOW - timedelta(hours=1), exit_price=1.1,
                                     close_reason=None, profit=42.0,
                                     details={"tick_size": 0.00001}, data_origin="paper"))  # fmt: skip
    with database.session() as session:
        assert signal_paper.balance(session) == 10_042.0
    body = client.get("/api/v1/paper/signals").json()
    assert body["balance"] == 10_042.0 and body["closed_trades"] == 1
