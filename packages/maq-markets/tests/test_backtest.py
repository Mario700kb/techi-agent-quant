"""Crypto plan phase 1: the D1 backtest engine has no look-ahead, charges costs and sizes as declared."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from maq_markets.backtest import (
    RULES,
    Bar,
    Costs,
    Sizing,
    buy_and_hold,
    dca_monthly,
    deflated_sharpe,
    equal_exposure,
    metrics,
    run_rule,
)
from maq_markets.backtest.engine import atr
from maq_markets.backtest.rules import Rule, donchian_rule, sma_rule, tsmom_rule

D0 = date(2020, 1, 1)
FREE = Costs(fee_rate=0.0, slippage=0.0)


def bars_from(closes: list[float], spread: float = 0.01) -> list[Bar]:
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append(
            Bar(D0 + timedelta(days=i), o, max(o, c) * (1 + spread), min(o, c) * (1 - spread), c)
        )
        prev = c
    return out


def always(name: str, value: bool | None) -> Rule:
    return Rule(name, "test", 0, lambda bars, t, long_now: value)


def test_a_decision_at_the_close_fills_at_the_next_open() -> None:
    bars = bars_from([100, 110, 121, 133.1])
    result = run_rule(bars, always("on", True), costs=FREE)
    (trade,) = result.trades
    assert trade.entry_day == bars[1].day and trade.entry_price == bars[1].open  # never day 0
    assert result.exposure[0] == 0.0 and result.equity[0] == 10_000.0
    assert result.equity[-1] == pytest.approx(10_000 * 133.1 / 100)


def test_fees_and_slippage_are_charged_on_both_sides() -> None:
    bars = bars_from([100.0] * 6)
    flip = Rule(
        "flip", "test", 0, lambda bars, t, long_now: t in (0, 1)
    )  # long day 1-2, exit day 3
    result = run_rule(bars, flip, costs=Costs(fee_rate=0.001, slippage=0.0003))
    (trade,) = result.trades
    assert trade.entry_price == pytest.approx(100 * 1.0003) and trade.exit_price == pytest.approx(
        100 * 0.9997
    )
    # round trip on a flat price: about 0.2 % fees + 0.06 % slippage
    assert result.equity[-1] / 10_000 - 1 == pytest.approx(-0.0026, abs=0.0002)
    assert trade.reason == "signal" and trade.pnl < 0


def test_risk_sizing_caps_at_half_the_equity_and_one_percent_at_the_stop() -> None:
    closes = [100.0 + (i % 2) for i in range(40)]  # ATR about 2-3
    bars = bars_from(closes, spread=0.0)
    result = run_rule(bars, always("on", True), sizing=Sizing(mode="risk"), costs=FREE, start=25)
    trade = result.trades[0]
    value = trade.units * trade.entry_price
    assert value <= 5_000 + 1e-6  # 50 % cap (a 1 % risk at a 2-ATR stop would want more)
    assert result.params["sizing"] == "risk"


def test_the_stop_fills_at_the_stop_or_at_a_lower_open_and_waits_for_a_reset() -> None:
    closes = [100.0 + (i % 2) for i in range(27)] + [60.0, 61.0, 62.0, 63.0]  # ATR about 1
    bars = bars_from(closes, spread=0.0)
    calls: list[int] = []

    def desired(bars: list[Bar], t: int, long_now: bool) -> bool:
        calls.append(t)
        return True  # always "long": after a stop the engine must not re-enter at once

    result = run_rule(
        bars, Rule("on", "test", 0, desired), sizing=Sizing(mode="risk"), costs=FREE, start=21
    )
    stops = [t for t in result.trades if t.reason == "stop"]
    assert len(stops) == 1
    # the crash opened at the previous close and fell to 60 intraday: filled at the stop
    # (entry minus 2 ATR, about 99), not at the day's low
    assert stops[0].exit_price == pytest.approx(99.0, abs=0.6) and stops[0].exit_price > 60.0
    assert len([t for t in result.trades if t.reason != "open"]) == 1  # no re-entry without a reset


def test_rules_use_only_closed_history() -> None:
    bars = bars_from([float(100 + i) for i in range(60)])
    for rule in RULES:
        early = rule.desired(bars, rule.lookback - 2, False)
        assert early is None, rule.name
    # changing the future never changes today's decision
    future = bars[:30] + bars_from([1.0] * 30)
    for rule in (sma_rule(20), donchian_rule(10), tsmom_rule(10)):
        assert rule.desired(bars, 29, False) == rule.desired(future, 29, False)


def test_atr_uses_the_true_range() -> None:
    bars = [Bar(D0, 10, 11, 9, 10), Bar(D0 + timedelta(days=1), 10, 15, 10, 14)]
    assert atr(bars, 1, 1) == pytest.approx(5.0)
    assert atr(bars, 0, 1) is None


def test_benchmarks() -> None:
    bars = bars_from([100, 120, 90, 150, 150, 150] * 10)
    hold = buy_and_hold(bars, costs=FREE)
    assert hold.equity[-1] == pytest.approx(10_000 * 150 / 100)
    half = equal_exposure(bars, 0.5, costs=FREE)
    assert 0.3 < sum(half.exposure) / len(half.exposure) < 0.7
    dca = dca_monthly(bars, costs=FREE)
    assert dca.exposure[-1] > 0.99 and dca.fees == 0.0


def test_metrics_and_the_deflated_sharpe() -> None:
    bars = bars_from([100 * 1.001**i for i in range(400)])
    result = buy_and_hold(bars, costs=FREE)
    m = metrics(result)
    assert m.cagr == pytest.approx(1.001**365 - 1, rel=0.02) and m.max_drawdown == 0.0
    assert m.exposure > 0.99
    # a strong best-of-12 with many observations deflates to a high probability, a weak one low
    trials = [0.0, 0.01, -0.01, 0.005] * 2 + [0.0, 0.01, -0.01, 0.12]
    assert deflated_sharpe(0.12, trials, 1500, 0.0, 3.0) > 0.95
    # a "best" that is only as good as luck predicts for 12 tries stays near a coin flip
    assert deflated_sharpe(0.03, [0.0, 0.02, -0.01, 0.03] * 3, 100, 0.0, 3.0) < 0.6


def test_the_ensemble_replay_matches_the_sequential_rule() -> None:
    import math

    from maq_markets.backtest.ensemble import EnsembleRule, replay

    closes = [100 * (1 + 0.3 * math.sin(i / 25)) * (1.001**i) for i in range(420)]
    bars = bars_from(closes)
    rule = EnsembleRule()
    seq = [rule.desired(bars, t, False) for t in range(len(bars))]
    assert replay(bars, 150).known == 10 and not replay(bars, 150).wants_long  # no full vote yet
    for t in (210, 300, 419):
        votes = replay(bars, t)
        assert votes.wants_long == bool(seq[t]) and votes.known == 12, t
    assert seq[100] is None  # the 200-day rules have not voted yet
    result = run_rule(bars, EnsembleRule(), costs=FREE, start=201)
    assert result.trades  # it trades the cycles
