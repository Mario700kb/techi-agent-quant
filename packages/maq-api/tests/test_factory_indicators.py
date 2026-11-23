"""SF-2: the canonical indicators of v0.2 (hand-computed vectors, edge cases, no look-ahead)."""

from __future__ import annotations

import math
import random

import pytest

from maq_api.factory import indicators as ind

CLOSES = [10.0, 11.0, 12.0, 11.0, 13.0, 14.0, 13.0, 15.0]


def test_ema_is_seeded_with_the_sma_of_the_first_n_values() -> None:
    out = ind.ema(CLOSES, 3)
    assert out[:2] == [None, None]
    assert out[2] == pytest.approx(11.0)  # (10 + 11 + 12) / 3
    assert out[3] == pytest.approx(0.5 * 11 + 0.5 * 11.0)  # alpha = 2 / 4
    assert out[4] == pytest.approx(0.5 * 13 + 0.5 * out[3])  # type: ignore[operator]


def test_rsi_uses_wilder_smoothing_and_its_edge_cases() -> None:
    out = ind.rsi(CLOSES, 3)
    assert out[:3] == [None, None, None]
    gain, loss = (1 + 1 + 0) / 3, (0 + 0 + 1) / 3  # changes +1, +1, -1
    assert out[3] == pytest.approx(100 - 100 / (1 + gain / loss))
    gain, loss = (gain * 2 + 2) / 3, (loss * 2 + 0) / 3  # change +2
    assert out[4] == pytest.approx(100 - 100 / (1 + gain / loss))
    assert ind.rsi([1.0, 2.0, 3.0, 4.0], 3)[3] == 100.0  # no loss at all
    assert ind.rsi([5.0, 5.0, 5.0, 5.0], 3)[3] == 50.0  # no change at all


def test_atr_is_the_simple_mean_of_the_true_range() -> None:
    high = [10.0, 12.0, 11.0, 15.0, 14.0]
    low = [9.0, 10.0, 9.5, 12.0, 13.0]
    close = [9.5, 11.0, 10.0, 14.0, 13.5]
    tr = ind.true_range(high, low, close)
    assert tr == [None, 2.5, 1.5, 5.0, 1.0]  # max(H-L, |H-Cp|, |L-Cp|); bar 0 has no previous close
    assert ind.atr(high, low, close, 3) == [
        None,
        None,
        None,
        pytest.approx(3.0),
        pytest.approx(2.5),
    ]


def test_sma_series_needs_every_value_of_its_window() -> None:
    assert ind.sma_series([None, 1.0, 2.0, 3.0, None, 5.0], 2) == [None, None, 1.5, 2.5, None, None]


def test_highest_and_lowest_can_exclude_the_signal_bar() -> None:
    high = [1.0, 3.0, 2.0, 5.0, 4.0]
    assert ind.highest(high, 2) == [None, 3.0, 3.0, 5.0, 5.0]
    assert ind.highest(high, 2, exclude_current=True) == [None, None, 3.0, 3.0, 5.0]
    assert ind.lowest(high, 3, exclude_current=True) == [None, None, None, 1.0, 2.0]


def test_warm_up_starts() -> None:
    assert ind.ready_from("ema", 50) == 499 and ind.ready_from("rsi", 14) == 140
    assert ind.ready_from("atr", 14) == 14 and ind.ready_from("highest", 10) == 9


def test_no_value_ever_depends_on_a_later_bar() -> None:
    """Point in time: appending bars never changes an earlier value (C-17 / CONDITIONAL GO)."""
    rng = random.Random(7)
    close = [2000.0]
    for _ in range(600):
        close.append(close[-1] + rng.uniform(-3, 3))
    high = [c + rng.uniform(0, 2) for c in close]
    low = [c - rng.uniform(0, 2) for c in close]
    full = {
        "ema": ind.ema(close, 20), "rsi": ind.rsi(close, 14), "atr": ind.atr(high, low, close, 14),
        "hh": ind.highest(high, 10, exclude_current=True), "ll": ind.lowest(low, 10, exclude_current=True),
    }  # fmt: skip
    full["atr_avg"] = ind.sma_series(full["atr"], 50)
    for cut in (30, 150, 400):
        part = {
            "ema": ind.ema(close[:cut], 20), "rsi": ind.rsi(close[:cut], 14),
            "atr": ind.atr(high[:cut], low[:cut], close[:cut], 14),
            "hh": ind.highest(high[:cut], 10, exclude_current=True),
            "ll": ind.lowest(low[:cut], 10, exclude_current=True),
        }  # fmt: skip
        part["atr_avg"] = ind.sma_series(part["atr"], 50)
        for name, values in part.items():
            assert values == full[name][:cut], name


def test_a_long_warm_up_makes_the_seed_irrelevant() -> None:
    """Why 10 x n: two EMAs seeded differently agree to far below 0.01 after the warm-up."""
    rng = random.Random(3)
    close = [2000.0 + rng.uniform(-20, 20) for _ in range(800)]
    a = ind.ema(close, 50)
    b = ind.ema([close[0] + 50.0] * 50 + close[50:], 50)  # a different start
    t = ind.ready_from("ema", 50)
    assert all(math.isclose(a[i], b[i], abs_tol=1e-6) for i in range(t, 800))  # type: ignore[arg-type]
