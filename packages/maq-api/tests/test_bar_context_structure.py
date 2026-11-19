"""F17-B2 (fresher context for the models) and F17-B3 (stop beyond the nearest intact swing)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api.services import bar_context
from maq_api.services.signal_paper import structure_stop

# XAUUSD M15 on 2026-11-19 (MetaQuotes-Demo), the bars the 17:12 SELL was analysed on.
M15 = [  # time, open, high, low, close
    ("13:15", 3718.32, 3723.71, 3710.97, 3722.47), ("13:30", 3722.47, 3727.26, 3711.75, 3714.10),
    ("13:45", 3714.08, 3716.62, 3711.97, 3714.31), ("14:00", 3714.22, 3716.19, 3707.59, 3711.09),
    ("14:15", 3711.08, 3711.31, 3705.79, 3710.29), ("14:30", 3710.30, 3717.56, 3707.61, 3711.26),
    ("14:45", 3711.13, 3715.23, 3703.27, 3708.80), ("15:00", 3708.75, 3713.52, 3702.73, 3702.80),
    ("15:15", 3702.79, 3703.24, 3685.82, 3687.10), ("15:30", 3687.17, 3693.71, 3682.82, 3692.50),
    ("15:45", 3692.55, 3692.55, 3671.03, 3672.71), ("16:00", 3672.77, 3681.63, 3669.77, 3678.52),
    ("16:15", 3678.56, 3681.89, 3675.61, 3680.16), ("16:30", 3680.16, 3690.44, 3678.75, 3688.54),
    ("16:45", 3688.70, 3692.34, 3684.34, 3684.34),
]  # fmt: skip
RATES = [{"time": f"2026-11-19T{t}:00Z", "open": o, "high": h, "low": low, "close": c}
         for t, o, h, low, c in M15]  # fmt: skip
NOW = datetime(2026, 11, 19, 17, 12, 54, tzinfo=UTC)
# the forming 17:00 bar at 17:12 (M5 17:00 and 17:05 completed, the live bid 3674.33)
M1 = [SimpleNamespace(time=datetime(2026, 11, 19, 17, m, tzinfo=UTC), open=o, high=h, low=lo,
                      close=c, tick_volume=100.0)
      for m, o, h, lo, c in ((0, 3684.32, 3684.94, 3680.0, 3681.0), (5, 3674.33, 3675.85, 3667.56,
                                                                       3674.17),
                             (11, 3674.17, 3677.25, 3672.27, 3674.14))]  # fmt: skip
STRUCTURE = {"enabled": True, "lookback_bars": 20, "buffer_atr": 0.1, "buffer_spread": 2.0,
             "max_stop_atr": 3.0, "min_reward_risk": 1.0}  # fmt: skip


def forming() -> dict[str, Any]:
    bar = bar_context.forming_bar(datetime(2026, 11, 19, 16, 45, tzinfo=UTC), "M15", M1, 3674.33,
                                  NOW)  # fmt: skip
    assert bar is not None
    return bar


def test_the_forming_bar_shows_the_fall_the_models_missed() -> None:
    bar = forming()
    assert bar["time"] == "2026-11-19T17:00:00Z" and bar["complete"] is False
    assert bar["open"] == 3684.32 and bar["high"] == 3684.94 and bar["low"] == 3667.56
    assert bar["close"] == 3674.33 and bar["minutes_elapsed"] == pytest.approx(12.9)


def test_no_forming_bar_across_a_gap_or_above_h4() -> None:
    late = NOW + timedelta(minutes=30)  # the completed bars are behind: nothing to build on
    assert bar_context.forming_bar(datetime(2026, 11, 19, 16, 45, tzinfo=UTC), "M15", M1, 1.0,
                                   late) is None  # fmt: skip
    assert bar_context.forming_bar(datetime(2026, 11, 18, tzinfo=UTC), "D1", M1, 1.0, NOW) is None


def test_recent_m5_only_when_current() -> None:
    bars = [SimpleNamespace(time=NOW - timedelta(minutes=5 * k), open=1, high=2, low=0, close=1,
                            tick_volume=1) for k in range(8, 0, -1)]  # fmt: skip
    assert len(bar_context.recent_closed(bars, True)) == 6
    assert bar_context.recent_closed(bars, False) == []


def test_the_levels_give_the_swing_the_sell_stop_had_to_clear() -> None:
    levels = bar_context.levels(RATES, forming(), 3674.33, NOW)
    assert levels["swing_high_above"] == {"price": 3692.34, "time": "2026-11-19T16:45:00Z"}
    assert levels["window_low"] == 3667.56 and levels["recent_low"] == 3667.56
    assert levels["window_bars"] == 16 and levels["window_start"] == "2026-11-19T13:15:00Z"
    assert levels["atr14"] == pytest.approx(11.0457, abs=1e-4)  # = atr_at_entry recorded live


def test_a_broken_swing_is_not_a_level() -> None:
    bars = [*RATES, {"time": "2026-11-19T17:00:00Z", "high": 3695.0, "low": 3680.0}]
    assert all(s["price"] != 3692.34 for s in bar_context.swings(bars, "high"))


def test_the_1712_sell_stop_is_widened_beyond_the_swing() -> None:
    """Entry 3676.21, proposed stop 14.50 (3690.71) sat below the 3692.34 swing high."""
    bars = [*RATES, forming()]
    record = structure_stop("SELL", 3676.21, 14.5, 29.0, 0.15, 11.0457, bars, STRUCTURE)
    assert isinstance(record, dict) and record["adjusted"] is True
    assert record["level"]["price"] == 3692.34
    assert record["used_distance"] == pytest.approx(3692.34 - 3676.21 + 1.10457)  # 17.24
    assert 3676.21 + record["used_distance"] > 3692.26  # the high reached before the fall


def test_a_stop_already_beyond_the_swing_is_kept() -> None:
    record = structure_stop("SELL", 3676.21, 18.0, 27.0, 0.15, 11.0457, [*RATES, forming()],
                            STRUCTURE)  # DeepSeek's 18.00  # fmt: skip
    assert isinstance(record, dict) and record["adjusted"] is False
    assert record["used_distance"] == 18.0


def test_too_far_or_too_little_reward_means_no_position() -> None:
    bars = [*RATES, forming()]
    far = structure_stop("SELL", 3676.21, 14.5, 29.0, 0.15, 5.0, bars, STRUCTURE)
    assert isinstance(far, str) and far.startswith("structure stop too far")
    thin = structure_stop("SELL", 3676.21, 14.5, 15.0, 0.15, 11.0457, bars, STRUCTURE)
    assert isinstance(thin, str) and "too little reward" in thin


def test_a_buy_mirrors_on_the_swing_low_and_off_means_unchanged() -> None:
    bars = [{"time": str(i), "high": h, "low": low} for i, (h, low) in
            enumerate([(10, 8), (9.5, 7.5), (9, 6.0), (9.2, 7.0), (9.8, 7.6)])]  # fmt: skip
    record = structure_stop("BUY", 7.8, 1.0, 3.0, 0.01, 1.0, bars, STRUCTURE)
    assert isinstance(record, dict) and record["level"]["price"] == 6.0
    assert record["used_distance"] == pytest.approx(1.8 + 0.1)
    assert structure_stop("BUY", 7.8, 1.0, 3.0, 0.01, 1.0, bars, {"enabled": False}) is None
    assert structure_stop("BUY", 7.8, 1.0, 3.0, 0.01, 1.0, None, STRUCTURE) is None


def test_old_m1_history_means_no_forming_bar() -> None:
    """MT5 lazy history: M1 bars that stop minutes ago would hide the move; leave the bar out."""
    last = datetime(2026, 11, 19, 16, 45, tzinfo=UTC)
    stale = M1[:2]  # nothing after 17:05 although it is 17:12
    assert bar_context.forming_bar(last, "M15", stale, 3674.33, NOW) is None
    late_start = M1[1:]  # the first M1 bar is 17:05: the open is unknown
    assert bar_context.forming_bar(last, "M15", late_start, 3674.33, NOW) is None
    assert bar_context.forming_bar(last, "M15", [], 3674.33, NOW) is None
    just_opened = datetime(2026, 11, 19, 17, 0, 40, tzinfo=UTC)  # first minute: the bid only
    bar = bar_context.forming_bar(last, "M15", [], 3684.4, just_opened)
    assert bar is not None and bar["open"] == bar["close"] == 3684.4


def test_the_forming_bar_never_uses_data_after_now() -> None:
    future = SimpleNamespace(time=datetime(2026, 11, 19, 17, 13, tzinfo=UTC), open=1.0,
                             high=9999.0, low=0.5, close=1.0, tick_volume=1.0)  # fmt: skip
    bar = bar_context.forming_bar(datetime(2026, 11, 19, 16, 45, tzinfo=UTC), "M15",
                                  [*M1, future], 3674.33, NOW)  # fmt: skip
    # the gateway only serves completed bars; a bar opening after now must not count either
    assert bar is not None and bar["high"] == 3684.94


def test_any_stop_beyond_three_atr_is_refused() -> None:
    """The cap also applies to a proposed stop that needs no widening (35 > 3 x 11.05)."""
    refused = structure_stop("SELL", 3676.21, 35.0, 70.0, 0.15, 11.0457, [*RATES, forming()],
                             STRUCTURE)  # fmt: skip
    assert isinstance(refused, str) and refused.startswith("stop too far")
    assert structure_stop("SELL", 3676.21, 35.0, 70.0, 0.15, 11.0457, None, STRUCTURE) == refused
