"""Phase 3.5: crypto PAPER trading on Binance public prices (operator decisions 2026-11-22).

Separate USDT ledger, Binance Spot rules: long only, never more than the free cash, Binance's
minimum order value, 0.1 % taker fee per side. Nothing reaches an exchange or a broker.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import SignalPaperTrade
from maq_api.services import signal_paper
from maq_api.services.crypto_market import spot_spec
from maq_api.services.freshness import Freshness
from maq_markets.binance import SymbolRules
from maq_markets.binance.testing import FakeBinance
from tests.factories import research_signal

NOW = datetime(2026, 11, 22, 9, tzinfo=UTC)
BTC_RULES = SymbolRules(symbol="BTCUSDT", status="TRADING", base_asset="BTC", quote_asset="USDT",
                        tick_size=Decimal("0.01"), step_size=Decimal("0.00001"),
                        min_qty=Decimal("0.00001"), min_notional=Decimal("5"),
                        filters={"LOT_SIZE": {"maxQty": "9000"}})  # fmt: skip
SPOT = signal_paper.BINANCE_SPOT
ATR = 120.0  # USDT, about a BTC M15 range


class FakeCrypto:
    """What signal_paper reads from a market (the CryptoMarket interface)."""

    def __init__(self) -> None:
        spec = spot_spec(BTC_RULES)
        assert spec is not None
        self.snapshot = SimpleNamespace(quotes={}, specs={"BTCUSDT": spec},
                                        account=SimpleNamespace(currency="USDT"))  # fmt: skip
        self.fresh = True

    def quote(self, bid: float, ask: float) -> None:
        self.snapshot.quotes["BTCUSDT"] = SimpleNamespace(bid=bid, ask=ask, broker_symbol="BTCUSDT",
                                                          quote_time=NOW, observed_at=NOW)  # fmt: skip

    def verdict(self, instrument: str, now: datetime | None = None) -> Any:
        return SimpleNamespace(state=Freshness.FRESH if self.fresh else Freshness.STALE)


@pytest.fixture
def env(client: TestClient) -> tuple[Any, Any, FakeCrypto]:
    context = client.app.state.context  # type: ignore[attr-defined]
    market = FakeCrypto()
    market.quote(60_000.00, 60_000.01)
    return context.database, context.recorder, market


def btc_signal(action: str = "BUY", sl_price: float = 240.0, tp_price: float = 600.0,
               **risk: Any) -> dict[str, Any]:  # fmt: skip
    """Stops in BTCUSDT pips (1 pip = 0.01 USDT)."""
    risk = {"risk_fraction_of_initial": 0.01, **risk}
    return research_signal(action=action, risk={"stop_loss_pips": round(sl_price / 0.01),
                                                "take_profit_pips": round(tp_price / 0.01), **risk})  # fmt: skip


def open_(env: tuple[Any, Any, FakeCrypto], signal: dict[str, Any], now: datetime = NOW,
          per_trade_risk: float = 0.01) -> Any:  # fmt: skip
    database, recorder, market = env
    with database.session() as session:
        result = signal_paper.open_from_signal(
            session, recorder, market, run_id=None, request_id="r1", instrument="BTCUSDT",
            final_signal=signal, per_trade_risk=per_trade_risk, atr_value=ATR, now=now,
            engine=SPOT)  # fmt: skip
        return result if isinstance(result, str) else result.id


def rows(env: tuple[Any, Any, FakeCrypto]) -> list[SignalPaperTrade]:
    with env[0].session() as session:
        found = list(session.scalars(select(SignalPaperTrade).order_by(SignalPaperTrade.opened_at)))
        session.expunge_all()
        return found


def test_a_buy_risks_one_percent_of_the_usdt_ledger(env: Any) -> None:
    open_(env, btc_signal(sl_price=900.0, tp_price=2000.0))
    (trade,) = rows(env)
    assert trade.engine == SPOT and trade.side == "BUY" and trade.entry_price == 60_000.01
    # 1 % of 10 000 = 100 USDT for the 900 USDT move PLUS the taker fees on the entry and on the exit at the
    # stop (review M-1): per BTC 900 + 0.001 x (60 000.01 + 59 100.01) = 1 019.10 -> 0.09812 BTC (0.00001 step)
    assert trade.volume == pytest.approx(0.09812) and trade.risk_money <= 100.0
    stop = trade.stop_loss
    loss_incl_fees = trade.volume * (trade.entry_price - stop) + 0.001 * trade.volume * (
        trade.entry_price + stop
    )
    assert loss_incl_fees <= 100.0 + 1e-6 and trade.risk_money >= round(loss_incl_fees, 2) - 0.01
    details = trade.details or {}
    assert details["fee_rate"] == 0.001
    assert details["notional"] == pytest.approx(0.09812 * 60_000.01, abs=0.01)
    assert not details.get("capped_by_cash")  # 6 667 USDT: within the 10 000 of cash


def test_no_leverage_a_tight_stop_is_capped_by_the_free_cash(env: Any) -> None:
    # 1 % at a 100 USDT stop would be 1 BTC (60 000 USDT): far above the 10 000 USDT of cash
    result = open_(env, btc_signal(sl_price=100.0, tp_price=1000.0))
    assert not str(result).startswith(("the ", "stop", "no ", "reward")), result
    (trade,) = rows(env)
    details = trade.details or {}
    assert details["capped_by_cash"] is True
    assert trade.volume * trade.entry_price * 1.001 <= 10_000.0
    assert trade.risk_money < 100.0  # less than 1 % at the stop: cash is the limit


def test_a_sell_never_opens_a_short(env: Any) -> None:
    assert "no short selling" in open_(env, btc_signal("SELL"))
    assert rows(env) == []


def test_a_sell_closes_the_open_buy_net_of_fees(env: Any) -> None:
    open_(env, btc_signal())
    env[2].quote(60_300.00, 60_300.01)
    reason = open_(env, btc_signal("SELL"), NOW + timedelta(minutes=30))
    assert "closed the open BUY" in reason
    (trade,) = rows(env)
    assert trade.status == "closed" and trade.close_reason == "opposite_signal"
    assert (trade.details or {})["exit_evidence"]["bid"] == 60_300.00
    gross = (60_300.00 - 60_000.01) * trade.volume
    fees = 0.001 * (60_000.01 + 60_300.00) * trade.volume
    assert trade.profit == pytest.approx(gross - fees) and (trade.details or {})[
        "fees"
    ] == pytest.approx(fees)


def test_take_profit_and_stop_close_from_binance_quotes(env: Any) -> None:
    database, recorder, market = env
    open_(env, btc_signal())
    market.quote(60_610.00, 60_610.01)  # above the take profit (60 600.01)
    with database.session() as session:
        assert signal_paper.evaluate(session, recorder, market, now=NOW + timedelta(minutes=5),
                                     engine=SPOT) == 1  # fmt: skip
    (trade,) = rows(env)
    assert trade.close_reason == "take_profit" and trade.profit > 0


def test_the_minimum_order_value_is_respected(env: Any) -> None:
    reason = open_(env, btc_signal(risk_fraction_of_initial=0.0000004))
    assert "minimum" in reason and rows(env) == []


def test_the_reward_risk_check_counts_the_fees(env: Any) -> None:
    # 240 risk vs 240 reward is 1:1 before fees; the two 0.1 % fees push it below 1
    reason = open_(env, btc_signal(sl_price=240.0, tp_price=240.0))
    assert "reward/risk" in reason


def test_the_ledgers_are_separate(env: Any, client: TestClient) -> None:
    open_(env, btc_signal())
    database = env[0]
    with database.session() as session:
        crypto, mt5 = (
            signal_paper.risk_state(session, engine=SPOT),
            signal_paper.risk_state(session),
        )
    assert crypto["open_positions"] == 1 and crypto["open_notional"] > 20_000 * 0 + 1
    assert mt5["open_positions"] == 0 and mt5["balance"] == 10_000.0
    assert client.get("/api/v1/paper/signals").json()["open"] == []
    body = client.get("/api/v1/paper/signals", params={"engine": "binance_spot"}).json()
    assert body["engine"] == SPOT and body["currency"] == "USDT" and len(body["open"]) == 1
    (row,) = body["open"]  # marked at the entry: only the two fees, a small loss
    assert row["profit"] == pytest.approx(-0.001 * 2 * 60_000.01 * row["volume"], rel=1e-6)
    assert client.get("/api/v1/paper/signals", params={"engine": "kraken"}).status_code == 422


def test_evaluate_touches_only_its_own_ledger(env: Any) -> None:
    database, recorder, market = env
    open_(env, btc_signal())
    market.quote(50_000.00, 50_000.01)  # far below the crypto stop
    with database.session() as session:
        assert signal_paper.evaluate(session, recorder, market, now=NOW + timedelta(minutes=1)) == 0
    assert rows(env)[0].status == "open"  # the MT5 pass never closes a crypto position


def test_downgrade_to_0007_removes_only_crypto_paper_rows(env: Any) -> None:
    database = env[0]
    open_(env, btc_signal())
    with database.session() as session:
        session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
                                     stop_loss=1.09, take_profit=1.12, opened_at=NOW,
                                     expires_at=NOW + timedelta(hours=1), status="open",
                                     data_origin="paper"))  # fmt: skip
    database.downgrade("0007")
    with database.engine.connect() as connection:
        left = connection.exec_driver_sql("SELECT instrument FROM signal_paper_trades").all()
    assert left == [("EURUSD",)]
    database.upgrade()


def test_a_real_crypto_analysis_opens_a_position_on_the_crypto_ledger(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeBinance(lambda: int(time.time() * 1000))
    client = make_client(paid_analysis_enabled=True, binance_transport=fake.transport(),
                         binance_enabled=True, binance_reachability_passed="2026-11-22")  # fmt: skip
    context = client.app.state.context  # type: ignore[attr-defined]
    client.portal.call(context.binance.poll_once)  # type: ignore[union-attr]
    service = context.analysis
    assert "BTCUSDT" in client.get("/api/v1/analysis/config").json()["instruments"]
    snapshots: list[dict[str, Any]] = []

    class Agent:
        def __init__(self, name: str) -> None:
            self.name, self.model, self.last_usage = name, f"fake-{name}", None

        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            snapshots.append(snapshot)
            atr_pips = snapshot["stop_units"]["atr14_pips"]
            return research_signal(model=self.name, context={"regime": "trending_up"},
                                   risk={"stop_loss_pips": round(atr_pips * 1.5),
                                         "take_profit_pips": round(atr_pips * 4)})  # fmt: skip

    service._factory = lambda mode, ids: [Agent(i) for i in ids]
    monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(("gpt", "deepseek")))
    created = client.post("/api/v1/analysis/requests", json={
        "instrument": "BTCUSDT", "timeframe": "M15", "mode": "research",
        "agents": ["gpt", "deepseek"]}).json()  # fmt: skip
    client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
    deadline, state = time.monotonic() + 10, {}
    while time.monotonic() < deadline:
        state = client.get(f"/api/v1/analysis/requests/{created['id']}").json()
        if state["state"] not in ("queued", "running"):
            break
        time.sleep(0.02)
    assert state["state"] == "completed", state
    snap = snapshots[0]
    assert snap["market"]["venue"] == "Binance Spot" and snap["trading_rules"]["long_only"] is True
    assert snap["account"]["currency"] == "USDT" and snap["account"]["balance"] == 10_000.0
    # for some seconds after a quarter hour the newest candle is not settled yet (binance.models.SETTLE_MS): 49 closed ones
    assert len(snap["rates"]) in (49, 50) and snap["stop_units"]["pip_size"] == pytest.approx(0.01)
    assert state["provenance"]["market_data"]["source"] == "binance"
    paper = state["provenance"]["paper_trade"]
    assert paper["opened"] is True, paper
    crypto = client.get("/api/v1/paper/signals", params={"engine": "binance_spot"}).json()
    assert len(crypto["open"]) == 1 and crypto["open"][0]["instrument"] == "BTCUSDT"
    assert client.get("/api/v1/paper/signals").json()["open"] == []  # the MT5 ledger: nothing
    run = client.get(f"/api/v1/analysis-runs/{state['run_id']}").json()
    assert run["run"]["data_origin"] == "market"
