"""F17-B1: the PAPER account has its own risk guards; manual DEMO trades never enter them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import SignalPaperTrade
from maq_api.services import signal_paper
from maq_api.services.analysis import MarketContext
from maq_api.status import DataOrigin
from tests.factories import research_signal

NOW = datetime.now(UTC).replace(microsecond=0)
DAY = NOW.replace(hour=0, minute=0, second=0)
ACCOUNT = {"max_drawdown": 0.5, "max_open_risk": 0.03,
           "drawdown_throttle": {0.10: 0.75, 0.25: 0.5, 0.40: 0.25}}  # fmt: skip


def add(database: Any, *, profit: float | None, opened: datetime, side: str = "BUY",
        closed: datetime | None = None, status: str = "closed", risk: float = 90.0,
        reason: str | None = "stop_loss", instrument: str = "EURUSD") -> None:  # fmt: skip
    with database.session() as session:
        session.add(SignalPaperTrade(
            instrument=instrument, side=side, volume=0.1, entry_price=1.1, stop_loss=1.09,
            take_profit=1.12, risk_money=risk, opened_at=opened, status=status,
            expires_at=opened + timedelta(hours=4), profit=profit,
            closed_at=closed or (opened + timedelta(minutes=30) if status == "closed" else None),
            close_reason=reason if status == "closed" else None, data_origin="paper",
            details={"sizing_version": signal_paper.SIZING_VERSION}))  # fmt: skip


def state(database: Any) -> dict[str, Any]:
    with database.session() as session:
        return signal_paper.risk_state(session, now=NOW)


@pytest.fixture
def database(client: TestClient) -> Any:
    return client.app.state.context.database  # type: ignore[attr-defined]


def test_the_paper_state_comes_from_the_paper_ledger_only(database: Any) -> None:
    yesterday = DAY - timedelta(hours=5)
    add(database, profit=300.0, opened=yesterday)  # before today
    add(database, profit=-100.0, opened=DAY + timedelta(minutes=1))  # today
    add(database, profit=0.0, opened=DAY + timedelta(minutes=2), reason="sizing_error")
    add(database, profit=None, opened=DAY + timedelta(minutes=3), status="open", side="SELL")
    s = state(database)
    assert s["source"] == "paper ledger"
    assert s["start_balance"] == 10_300.0 and s["balance"] == 10_200.0
    assert s["pnl_today"] == -100.0 and s["pnl_today_fraction"] == pytest.approx(-100 / 10_300)
    assert s["trades_today"] == 2  # the sizing error is left out
    assert s["open_positions"] == 1 and s["open_risk"] == 90.0
    assert s["positions"] == [{"symbol": "EURUSD", "type": 1, "volume": 0.1}]
    assert s["peak_balance"] == 10_300.0 and s["drawdown"] == pytest.approx(100 / 10_300)


def test_the_drawdown_counts_from_the_peak_and_from_the_initial_balance(database: Any) -> None:
    add(database, profit=-1_200.0, opened=DAY - timedelta(days=2))
    assert state(database)["drawdown"] == pytest.approx(0.12)


def test_account_checks_drawdown_stop_open_risk_and_throttle() -> None:
    calm = {"drawdown": 0.0, "open_risk_fraction": 0.0}
    assert signal_paper.account_checks(calm, ACCOUNT, 0.01) == ([], 1.0)
    assert signal_paper.account_checks({**calm, "drawdown": 0.12}, ACCOUNT, 0.01) == ([], 0.75)
    assert signal_paper.account_checks({**calm, "drawdown": 0.30}, ACCOUNT, 0.01) == ([], 0.5)
    notes, _ = signal_paper.account_checks({**calm, "drawdown": 0.5}, ACCOUNT, 0.01)
    assert notes == ["max_drawdown_reached"]
    # a configured throttle of 0 leaves no risk: refused, never the default risk
    stopped = {**ACCOUNT, "drawdown_throttle": {0.10: 0.5, 0.25: 0.0}}
    assert signal_paper.account_checks({**calm, "drawdown": 0.12}, stopped, 0.01) == ([], 0.5)
    assert signal_paper.account_checks({**calm, "drawdown": 0.30}, stopped, 0.01) == (["drawdown_throttle_zero"], 0.0)
    # two open positions at ~1 % each: a third still fits at 3 %, a fourth does not
    assert signal_paper.account_checks({**calm, "open_risk_fraction": 0.02}, ACCOUNT, 0.01)[0] == []
    notes, _ = signal_paper.account_checks({**calm, "open_risk_fraction": 0.025}, ACCOUNT, 0.01)
    assert notes == ["max_open_risk_reached"]


def check(client: TestClient, demo_daily: dict[str, Any] | None = None,
          positions: list[dict[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    market = MarketContext({"timestamp": NOW.isoformat()}, "mt5-gateway", 0.1, DataOrigin.DEMO,
                           positions=positions, daily_stats=demo_daily or {})  # fmt: skip
    signals = [research_signal(model=m) for m in ("gpt", "deepseek")]
    return service._fuse_and_check("EURUSD", "M15", market, signals, [], [])


def test_manual_demo_trades_never_block_a_paper_decision(client: TestClient) -> None:
    """The 2026-11-19 case: phone trades on the DEMO account fed the paper guards."""
    busy = {"trades_today": 40, "pnl_today": -900.0, "pnl_today_fraction": -0.09}
    demo_positions = [{"symbol": "EURUSD", "type": 0, "volume": 1.0}] * 6
    payload = check(client, busy, demo_positions)
    assert payload["final_signal"]["action"] == "BUY", payload["risk_notes"]
    assert payload["risk_ledger"] == "paper" and payload["daily_stats"]["source"] == "paper ledger"
    assert payload["demo_daily_stats"] == busy  # kept for information only
    # unknown DEMO positions no longer hold a paper decision either
    assert check(client, {}, None)["final_signal"]["action"] == "BUY"


def test_paper_losses_today_stop_paper_trading(client: TestClient, database: Any) -> None:
    for minute in (1, 2, 3, 4):
        add(database, profit=-80.0, opened=DAY + timedelta(minutes=minute))  # -3.2 % today
    payload = check(client)
    assert payload["final_signal"]["action"] == "HOLD"
    assert "daily_loss_limit_reached" in payload["risk_notes"]


@pytest.mark.parametrize(("factor", "action"), [("0.5", "BUY"), ("0.0", "HOLD")])
def test_a_drawdown_throttle_of_zero_refuses_and_never_gives_the_full_risk(
    client: TestClient, database: Any, monkeypatch: pytest.MonkeyPatch, factor: str, action: str
) -> None:
    monkeypatch.setenv("MAQ_RISK__ACCOUNT_LEVEL__DRAWDOWN_THROTTLE", f"{{0.10: {factor}, 0.25: 0.0, 0.40: 0.0}}")
    add(database, profit=-1200.0, opened=DAY - timedelta(days=2))  # 12 % below the peak, not today
    payload = check(client)
    final = payload["final_signal"]
    assert final["action"] == action, payload["risk_notes"]
    if action == "HOLD":
        assert payload["risk_notes"] == ["drawdown_throttle_zero"]
    else:
        assert payload["risk_notes"] == ["drawdown_throttle:0.5"]
        assert 0 < final["risk"]["risk_fraction_of_initial"] <= 0.005


def test_no_daily_trade_count_limit_by_default(client: TestClient, database: Any) -> None:
    """Operator decision 2026-11-21: risk_config.yaml has max_daily_trades: null."""
    for minute in range(12):
        add(database, profit=1.0, opened=DAY + timedelta(minutes=minute))
    payload = check(client)
    assert "max_daily_trades_reached" not in payload["risk_notes"]
    assert payload["final_signal"]["action"] == "BUY", payload["risk_notes"]


def test_the_paper_daily_trade_limit_when_configured(
    client: TestClient, database: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAQ_RISK__DAILY_LEVEL__MAX_DAILY_TRADES", "10")
    for minute in range(10):
        add(database, profit=1.0, opened=DAY + timedelta(minutes=minute))
    payload = check(client)
    assert payload["final_signal"]["action"] == "HOLD"
    assert "max_daily_trades_reached" in payload["risk_notes"]


def test_paper_positions_count_for_exposure_and_open_risk(client: TestClient,
                                                          database: Any) -> None:  # fmt: skip
    for minute, instrument in ((1, "EURUSD"), (2, "EURUSD")):
        add(database, profit=None, opened=DAY + timedelta(minutes=minute), status="open",
            instrument=instrument)  # fmt: skip
    payload = check(client)
    assert payload["final_signal"]["action"] == "HOLD"
    assert "max_symbol_positions_reached" in payload["risk_notes"]
    with database.session() as session:
        for trade in session.query(SignalPaperTrade).all():
            trade.instrument = "GBPUSD"
            trade.risk_money = 130.0  # 2.6 % open: one more 1 % trade exceeds 3 %
    payload = check(client)
    assert payload["final_signal"]["action"] == "HOLD"
    # 2.6 % open: the worst-case day (-3.6 %) and the 3 % open-risk cap both refuse it
    assert payload["risk_notes"] == ["daily_loss_limit_would_be_exceeded", "max_open_risk_reached"]


def test_a_paper_drawdown_throttles_the_risk(client: TestClient, database: Any) -> None:
    add(database, profit=-1_100.0, opened=DAY - timedelta(days=1))  # 11 % below the start
    payload = check(client)
    assert payload["final_signal"]["action"] == "BUY"
    assert payload["final_signal"]["risk"]["risk_fraction_of_initial"] == pytest.approx(0.0075)
    assert "drawdown_throttle:0.75" in payload["risk_notes"]


def test_the_daily_limit_counts_the_worst_case_of_open_and_new_positions(
    client: TestClient, database: Any
) -> None:
    """-2.2 % realized + 0.9 % open at the stop + 1 % new = -4.1 %: refused before it happens."""
    add(database, profit=-220.0, opened=DAY + timedelta(minutes=1))
    add(database, profit=None, opened=DAY + timedelta(minutes=2), status="open",
        instrument="GBPUSD")  # fmt: skip
    payload = check(client)
    assert payload["final_signal"]["action"] == "HOLD"
    assert payload["risk_notes"] == ["daily_loss_limit_would_be_exceeded"]


def test_worst_case_daily_check_allows_a_trade_that_stays_within_the_limit() -> None:
    state = {"start_balance": 10_000.0, "balance": 9_820.0, "pnl_today": -180.0, "open_risk": 0.0,
             "drawdown": 0.018, "open_risk_fraction": 0.0}  # fmt: skip
    assert signal_paper.account_checks(state, ACCOUNT, 0.01, 0.03) == ([], 1.0)  # -2.78 %
    state["pnl_today"] = -210.0  # -2.1 % - 0.982 % = -3.08 %
    assert signal_paper.account_checks(state, ACCOUNT, 0.01, 0.03)[0] == [
        "daily_loss_limit_would_be_exceeded"
    ]


def test_the_paper_state_survives_a_restart(make_client: Any) -> None:
    """Nothing is held in memory: a new process reads the same ledger."""
    first = make_client()
    database = first.app.state.context.database
    add(database, profit=-150.0, opened=DAY + timedelta(minutes=1))
    add(database, profit=None, opened=DAY + timedelta(minutes=2), status="open")
    before = state(database)
    first.__exit__(None, None, None)
    second = make_client()
    after = state(second.app.state.context.database)
    assert after == before and after["pnl_today"] == -150.0 and after["open_positions"] == 1
