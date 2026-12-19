"""v03.22.0 (U3.2): the cost semantics of the frozen tick replay on SYNTHETIC ticks (never span-E data).

Pins what the R013-EV evidence review relies on: each cost is charged once (entry at ask + slippage, exit at bid -
slippage, commission on both sides), R is measured against the fill-anchored 1-ATR stop, a zero-cost round trip is
exactly -1 R / +2 R, and an event spread at least as wide as the stop distance stops the position out on the next
tick with a loss beyond -1 R (the mechanism behind the mean below -1 R of the stressed scenario)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from research_engine.tick_replay import ExecConfig, StopOrder, Tick, replay

T0 = datetime(2013, 6, 7, 12, 28, tzinfo=UTC)
ATR = 1.0


def ticks(path: list[tuple[float, float]]) -> list[Tick]:
    return [Tick(T0 + timedelta(seconds=10 * i), bid, ask, i) for i, (bid, ask) in enumerate(path)]


def buy_stop(trigger: float = 1400.5) -> StopOrder:
    return StopOrder("b", "buy", trigger, 0.0, None, placed_at=T0, stop_distance=ATR, target_distance=2 * ATR)


def r_of(path: list[tuple[float, float]], cfg: ExecConfig) -> tuple[float, str]:
    trade = replay(ticks(path), [buy_stop()], cfg)["trades"][0]
    return float(trade["r"]), str(trade["reason"])


def test_a_zero_cost_round_trip_is_exactly_minus_one_or_plus_two_r() -> None:
    cfg = ExecConfig(point=0.01)
    up = [(1400.0, 1400.0), (1400.6, 1400.6), (1401.5, 1401.5), (1402.6, 1402.6)]
    down = [(1400.0, 1400.0), (1400.6, 1400.6), (1399.9, 1399.9), (1399.6, 1399.6)]
    assert r_of(up, cfg) == (pytest.approx(2.0), "take_profit")
    assert r_of(down, cfg) == (pytest.approx(-1.0), "stop_loss")


def test_each_cost_is_charged_once() -> None:
    # spread 0.30, slippage 0.05 per fill, commission 0.035 per side: entry 1400.65 + 0.05; stop = entry - 1 ATR;
    # the bid falls to exactly the stop: exit = stop - slippage
    cfg = ExecConfig(point=0.01, slippage_points=5, commission_per_side=0.035)
    path = [(1400.0, 1400.3), (1400.35, 1400.65), (1399.70, 1400.0)]
    r, reason = r_of(path, cfg)
    entry = 1400.65 + 0.05
    exit_ = entry - ATR - 0.05
    assert reason == "stop_loss"
    assert r == pytest.approx(((exit_ - entry) - 2 * 0.035) / ATR)  # -1 - (slip + 2 commission) / ATR
    assert r == pytest.approx(-1.12)


def test_an_event_spread_wider_than_the_stop_stops_out_on_the_next_tick_beyond_minus_one_r() -> None:
    # the stressed event window adds 1.00 to a 0.50 rebuilt spread (R013-EV stress): with a 1.0 ATR stop the bid of
    # the very next tick is already below the stop although the mid did not move
    window = ((T0, T0 + timedelta(minutes=3), 100.0),)
    cfg = ExecConfig(point=0.01, slippage_points=30, commission_per_side=0.042, spread_windows=window)
    mid = 1400.75
    path = [(mid - 0.25, mid + 0.25)] * 4  # constant mid, constant 0.50 source spread
    trade = replay(ticks([(1400.0, 1400.5), *path]), [StopOrder("b", "buy", 1401.0, 0.0, None, placed_at=T0,
                                                                stop_distance=ATR, target_distance=2 * ATR)], cfg)["trades"][0]  # fmt: skip
    assert trade["reason"] == "stop_loss" and trade["r"] < -1.0
    # loss = full stressed spread (1.50) + two slippages (0.60) + two commissions (0.084), in ATR units
    assert trade["r"] == pytest.approx(-(1.50 + 0.60 + 0.084) / ATR, abs=1e-9)
