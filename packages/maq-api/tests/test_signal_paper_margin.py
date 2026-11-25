"""v03.4.8 PAPER sizing safety: grid rounding, minimum lot, margin, account freshness.

XAUUSD with a realistic specification (contract 100 oz, so 0.01 lot = 1 oz; tick 0.01 = 1.00 USD
per lot; volume_min 0.01, step 0.01) at an illustrative 4,000.00 ask (not a verified quote).
The simulated capital replaces the PAPER balance for one call only (``signal_paper.balance`` is
patched); the 10,000 research baseline itself is never changed.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import SignalPaperTrade
from maq_api.services import signal_paper
from maq_api.services.freshness import Freshness
from maq_api.services.market import MarketMonitor
from maq_api.status import ConnectionState
from maq_risk.sizing import RefusalCode, SizingRefused
from tests.factories import research_signal

NOW = datetime(2026, 11, 25, 15, tzinfo=UTC)
XAUUSD: dict[str, Any] = {
    "symbol": "XAUUSD", "digits": 2, "point": 0.01, "tick_size": 0.01, "tick_value": 1.0,
    "contract_size": 100.0, "currency_base": "XAU", "currency_profit": "USD",
    "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01, "margin_rate": 1.0,
}  # fmt: skip
EURUSD: dict[str, Any] = {
    "symbol": "EURUSD", "digits": 5, "point": 0.00001, "tick_size": 0.00001, "tick_value": 1.0,
    "contract_size": 100_000.0, "currency_base": "EUR", "currency_profit": "USD",
    "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01,
}  # fmt: skip
ASK = 4_000.00


class Monitor:
    """The MarketMonitor parts the PAPER entry reads, with a FRESH quote and account."""

    def __init__(self, *, leverage: Any = 500, spread: float = 0.20) -> None:
        self.snapshot = SimpleNamespace(
            quotes={}, specs={"XAUUSD": dict(XAUUSD), "EURUSD": dict(EURUSD)},
            account=SimpleNamespace(currency="USD", leverage=leverage),
        )  # fmt: skip
        self.account_problem: Any = None
        self.quote("XAUUSD", ASK - spread, ASK)
        self.quote("EURUSD", 1.10000, 1.10010)

    def quote(self, instrument: str, bid: float, ask: float) -> None:
        self.snapshot.quotes[instrument] = SimpleNamespace(
            bid=bid, ask=ask, broker_symbol=instrument
        )

    def verdict(self, instrument: str) -> Any:
        return SimpleNamespace(state=Freshness.FRESH)

    def account_freshness(self, *, now: datetime | None = None) -> Any:
        return self.account_problem


@pytest.fixture
def env(client: TestClient) -> tuple[Any, Any]:
    context = client.app.state.context  # type: ignore[attr-defined]
    return context.database, context.recorder


def gold(stop: float, *, tp_factor: float = 2.0) -> dict[str, Any]:
    """A BUY with a ``stop`` USD from the entry (1 pip = 0.01 on a 2-digit symbol)."""
    return research_signal(symbol="XAUUSD", risk={
        "stop_loss_pips": round(stop / 0.01, 6), "take_profit_pips": round(stop * tp_factor / 0.01, 6),
        "risk_fraction_of_initial": 0.01})  # fmt: skip


def open_(env: tuple[Any, Any], monitor: Any, signal: dict[str, Any], *,
          capital: float | None = None, instrument: str = "XAUUSD", atr: float = 3.15,
          monkeypatch: pytest.MonkeyPatch | None = None,
          max_margin_usage: float | None = 0.5) -> Any:  # fmt: skip
    database, recorder = env
    if capital is not None:
        assert monkeypatch is not None
        monkeypatch.setattr(signal_paper, "balance", lambda session, engine="mt5": capital)
    with database.session() as session:
        result = signal_paper.open_from_signal(
            session, recorder, monitor, run_id=None, request_id="r", instrument=instrument,
            final_signal=signal, per_trade_risk=0.01, atr_value=atr, now=NOW,
            max_margin_usage=max_margin_usage)  # fmt: skip
        if isinstance(result, str):
            return result
        session.expunge(result)
        return result


def rows(env: tuple[Any, Any]) -> list[SignalPaperTrade]:
    with env[0].session() as session:
        found = list(session.scalars(select(SignalPaperTrade).order_by(SignalPaperTrade.opened_at)))
        session.expunge_all()
        return found


#: FUTURE_ADAPTIVE_CAPITAL_ROADMAP.md section C.2: (capital, stop USD) -> lots or a rejection.
CAPITAL_TABLE = [
    (200.0, 2.00, 0.01),  # the boundary: exactly one minimum lot fits 1 %
    (200.0, 4.72, None),  # 0.0042 lot: rejected, never raised to 0.01 (2.36 % risk)
    (200.0, 6.30, None),
    (200.0, 9.30, None),
    (800.0, 4.72, 0.01),
    (800.0, 6.30, 0.01),
    (800.0, 9.30, None),
    (1_000.0, 4.72, 0.02),
    (1_000.0, 6.30, 0.01),
    (1_000.0, 9.30, 0.01),
    (2_000.0, 4.72, 0.04),
    (2_000.0, 6.30, 0.03),
    (2_000.0, 9.30, 0.02),
    (10_000.0, 4.72, 0.21),
    (10_000.0, 6.30, 0.15),
    (10_000.0, 9.30, 0.10),
]


@pytest.mark.parametrize(("capital", "stop", "expected"), CAPITAL_TABLE)
def test_capital_table(env: Any, monkeypatch: pytest.MonkeyPatch, capital: float, stop: float,
                       expected: float | None) -> None:  # fmt: skip
    result = open_(env, Monitor(), gold(stop), capital=capital, monkeypatch=monkeypatch)
    if expected is None:
        assert result == "the risk-sized volume is below the minimum lot"
        assert result.code == RefusalCode.VOLUME_BELOW_MINIMUM
        assert rows(env) == []
        return
    assert isinstance(result, SignalPaperTrade), result
    assert result.volume == expected
    assert result.risk_money <= capital * 0.01 + 1e-9  # never above the 1 % budget
    assert result.stop_loss == pytest.approx(ASK - stop)  # the strategy stop, unchanged
    details = result.details
    assert details["margin_model"] == signal_paper.PAPER_MARGIN_MODEL
    # 1:500 account, capped at the conservative 1:200: 0.01 lot of gold = 1 oz x 4,000 / 200
    assert details["margin_leverage_account"] == 500 and details["margin_leverage_used"] == 200
    assert details["margin_required"] == pytest.approx(expected * 100 * ASK / 200, abs=0.01)
    assert details["margin_rate"] == 1.0 and details["margin_rate_source"] == "spec"


def test_the_baseline_ledger_still_sizes_from_10000(env: Any) -> None:
    trade = open_(env, Monitor(), gold(4.72))
    assert trade.volume == 0.21 and trade.details["balance_at_open"] == 10_000.0


class TestMargin:
    def test_insufficient_free_margin_is_refused(self, env: Any,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        # $200, 0.10 stop: the 1 % size is 0.20 lot = 20 oz x 4,000 / 200 = 400 margin > 200
        monitor = Monitor(spread=0.02)
        result = open_(env, monitor, gold(0.10), capital=200.0, atr=0.2, monkeypatch=monkeypatch)
        assert result.code == RefusalCode.INSUFFICIENT_MARGIN
        assert result == ("insufficient_margin: the position needs 400.00 margin, the free "
                          "margin is 200.00")  # fmt: skip
        assert rows(env) == []

    def test_a_lower_account_leverage_is_used(self, env: Any,
                                              monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        monitor = Monitor(leverage=100, spread=0.02)
        result = open_(env, monitor, gold(0.10), capital=200.0, atr=0.2, monkeypatch=monkeypatch)
        assert "needs 800.00 margin" in result  # 20 oz x 4,000 / 100

    def test_the_margin_usage_limit(self, env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        # $2,000, 0.25 stop: 0.80 lot = 80 oz x 4,000 / 200 = 1,600: fits 2,000 free, not 50 %
        monitor = Monitor(spread=0.02)
        result = open_(env, monitor, gold(0.25), capital=2_000.0, atr=0.2,
                       monkeypatch=monkeypatch)  # fmt: skip
        assert result.code == RefusalCode.MARGIN_USAGE_LIMIT
        assert "above 50% of the equity (1000.00)" in result
        trade = open_(env, monitor, gold(0.25), capital=2_000.0, atr=0.2, monkeypatch=monkeypatch,
                      max_margin_usage=None)  # fmt: skip
        assert trade.volume == 0.8 and trade.details["margin_required"] == 1_600.0

    def test_existing_exposure_counts(self, env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monitor = Monitor()
        eur = open_(env, monitor, research_signal(), instrument="EURUSD", atr=0.0010)
        assert eur.volume == 0.5 and eur.details["margin_required"] == pytest.approx(275.03)
        # $400: gold 2.00 stop = 0.02 lot = 40 margin; free = 400 - 100 risk - 275.03 = 24.97
        result = open_(env, monitor, gold(2.00), capital=400.0, monkeypatch=monkeypatch)
        assert result.code == RefusalCode.INSUFFICIENT_MARGIN
        assert "free margin is 24.97" in result
        # $600: 0.03 lot = 60 fits the 224.97 free, but 335.03 in use > 50 % of 500
        result = open_(env, monitor, gold(2.00), capital=600.0, monkeypatch=monkeypatch)
        assert result.code == RefusalCode.MARGIN_USAGE_LIMIT

    def test_an_old_open_position_without_a_recorded_margin(self, env: Any,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        monitor = Monitor()
        eur = open_(env, monitor, research_signal(), instrument="EURUSD", atr=0.0010)
        with env[0].session() as session:
            row = session.get(SignalPaperTrade, eur.id)
            row.details = {k: v for k, v in row.details.items() if k != "margin_required"}
        result = open_(env, monitor, gold(2.00), capital=400.0, monkeypatch=monkeypatch)
        assert "free margin is 24.9" in result  # recomputed from the EURUSD spec
        del monitor.snapshot.specs["EURUSD"]
        result = open_(env, monitor, gold(2.00), capital=400.0, monkeypatch=monkeypatch)
        assert result.code == RefusalCode.ACCOUNT_DATA_UNAVAILABLE

    def test_an_opposite_position_on_the_instrument_does_not_block_the_reversal(
        self, env: Any
    ) -> None:
        monitor = Monitor()
        first = open_(env, monitor, gold(4.72))
        second = open_(env, monitor, {**gold(4.72), "action": "SELL"})
        assert isinstance(second, SignalPaperTrade), second
        assert second.details["margin_used_before"] == 0.0
        assert [r.status for r in rows(env)] == ["closed", "open"] and rows(env)[0].id == first.id

    def test_a_cross_symbol_has_no_margin_model(self, env: Any) -> None:
        monitor = Monitor()
        monitor.snapshot.specs["EURGBP"] = {**EURUSD, "symbol": "EURGBP", "currency_profit": "GBP"}
        monitor.quote("EURGBP", 0.85000, 0.85010)
        result = open_(env, monitor, research_signal(), instrument="EURGBP", atr=0.0010)
        assert result.code == RefusalCode.MARGIN_MODEL_UNSUPPORTED

    def test_a_missing_margin_rate_uses_1_and_says_so(self, env: Any) -> None:
        monitor = Monitor()
        monitor.snapshot.specs["XAUUSD"].pop("margin_rate")
        trade = open_(env, monitor, gold(4.72))
        assert trade.details["margin_rate_source"] == "default 1.0 (not reported by the broker)"


class TestAccountData:
    @pytest.mark.parametrize("code", [RefusalCode.ACCOUNT_DATA_STALE,
                                      RefusalCode.ACCOUNT_DATA_UNAVAILABLE])  # fmt: skip
    def test_a_stale_or_missing_account_is_refused(self, env: Any, code: RefusalCode) -> None:
        monitor = Monitor()
        monitor.account_problem = SizingRefused(code, "the broker account was read 600 s ago")
        result = open_(env, monitor, gold(4.72))
        assert result.code == code and rows(env) == []

    def test_a_monitor_that_cannot_date_the_account_is_refused(self, env: Any) -> None:
        monitor = Monitor()
        monitor.account_freshness = None  # type: ignore[assignment]
        assert open_(env, monitor, gold(4.72)).code == RefusalCode.ACCOUNT_DATA_UNAVAILABLE

    @pytest.mark.parametrize("leverage", [None, 0, -1, "500", True])
    def test_no_leverage_is_refused(self, env: Any, leverage: Any) -> None:
        result = open_(env, Monitor(leverage=leverage), gold(4.72))
        assert result.code == RefusalCode.ACCOUNT_DATA_UNAVAILABLE

    def test_no_account_currency_is_refused(self, env: Any) -> None:
        monitor = Monitor()
        monitor.snapshot.account.currency = ""
        assert open_(env, monitor, gold(4.72)).code == RefusalCode.ACCOUNT_DATA_UNAVAILABLE


class TestInvalidSpec:
    @pytest.mark.parametrize(
        ("change", "fragment"),
        [
            ({"volume_step": 0}, "volume_step"),
            ({"volume_step": -0.01}, "volume_step"),
            ({"volume_step": math.nan}, "volume_step"),
            ({"volume_step": None}, "volume_step is missing"),
            ({"volume_min": None}, "volume_min is missing"),
            ({"volume_max": None}, "volume_max is missing"),
            ({"volume_min": 0}, "volume_min"),
            ({"tick_value": 0}, "tick_value"),
            ({"tick_value": -1.0}, "tick_value"),
            ({"tick_value": None}, "tick_value is missing"),
            ({"tick_size": 0}, "tick_size"),
            ({"tick_size": None}, "tick_size is missing"),
            ({"contract_size": 0}, "contract_size"),
            ({"contract_size": None}, "contract_size is missing"),
            ({"margin_rate": 0}, "margin_rate"),
        ],
    )
    def test_an_invalid_spec_is_refused(self, env: Any, change: dict[str, Any],
                                        fragment: str) -> None:  # fmt: skip
        monitor = Monitor()
        monitor.snapshot.specs["XAUUSD"] = {**XAUUSD, **change}
        result = open_(env, monitor, gold(4.72))
        assert isinstance(result, str) and result.code == RefusalCode.INVALID_SYMBOL_SPEC, result
        assert fragment in result and rows(env) == []


class TestRounding:
    """The budget sits exactly on, just below and just above a step (loss 100 per 0.01 lot)."""

    @pytest.mark.parametrize(
        ("capital", "expected"),
        [
            (7_000.0, 0.07),  # 70 / 1,000 per lot = 0.07 exactly
            (6_999.99, 0.06),  # just below a step: down
            (7_000.01, 0.07),  # just above: never up to 0.08
            (7_000.0000001, 0.07),  # float artefact
        ],
    )
    def test_boundaries(self, env: Any, monkeypatch: pytest.MonkeyPatch, capital: float,
                        expected: float) -> None:  # fmt: skip
        trade = open_(env, Monitor(), gold(10.00), capital=capital, atr=4.0,
                      monkeypatch=monkeypatch)  # fmt: skip
        assert trade.volume == expected and trade.risk_money <= capital * 0.01


class TestMonitorAccountFreshness:
    def monitor(self, held: str | None = None, **snap: Any) -> Any:
        data: dict[str, Any] = {"account": SimpleNamespace(leverage=500), "account_at": NOW,
                                "state": ConnectionState.CONNECTED}  # fmt: skip
        data.update(snap)
        return SimpleNamespace(snapshot=SimpleNamespace(**data), held=lambda: held,
                               settings=SimpleNamespace(stale_after_seconds=120))  # fmt: skip

    def check(self, monitor: Any, now: datetime) -> Any:
        return MarketMonitor.account_freshness(monitor, now=now)

    def test_a_current_account_is_fresh(self) -> None:
        assert self.check(self.monitor(), NOW + timedelta(seconds=120)) is None

    @pytest.mark.parametrize(
        ("snap", "later", "code"),
        [
            ({}, 121, RefusalCode.ACCOUNT_DATA_STALE),
            ({}, -121, RefusalCode.ACCOUNT_DATA_STALE),  # from the future
            ({"account": None}, 0, RefusalCode.ACCOUNT_DATA_UNAVAILABLE),
            ({"account_at": None}, 0, RefusalCode.ACCOUNT_DATA_UNAVAILABLE),
            ({"state": ConnectionState.DISCONNECTED}, 0, RefusalCode.ACCOUNT_DATA_STALE),
            ({"state": ConnectionState.ERROR}, 0, RefusalCode.ACCOUNT_DATA_STALE),
        ],
    )
    def test_refusals(self, snap: dict[str, Any], later: int, code: RefusalCode) -> None:
        problem = self.check(self.monitor(**snap), NOW + timedelta(seconds=later))
        assert isinstance(problem, SizingRefused) and problem.code is code

    def test_an_account_transition_refuses_even_a_just_read_account(self) -> None:
        # v03.4.8 F-01 x sizing: a switch that began after the last poll makes the kept account
        # unusable at once; the snapshot still says CONNECTED until the next poll.
        problem = self.check(self.monitor(held="activating"), NOW)
        assert isinstance(problem, SizingRefused)
        assert problem.code is RefusalCode.ACCOUNT_DATA_STALE and "activating" in problem.detail


def test_a_refusal_is_the_english_reason_plus_a_code() -> None:
    refusal = signal_paper.Refusal("insufficient_margin: x", "insufficient_margin")
    assert refusal == "insufficient_margin: x" and type(str(refusal)) is str
    assert signal_paper.Refusal("plain").code is None
