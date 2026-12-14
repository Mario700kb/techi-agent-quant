"""MCI: synthetic acceptance of the optional tick replay adapter and the R013-EV readiness module (no market data)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from research_engine import event_breakout as ev
from research_engine import runner
from research_engine.tick_replay import ExecConfig, StopOrder, Tick, replay

T0 = datetime(2013, 5, 3, 12, 0, tzinfo=UTC)


def ticks(prices: list[tuple[float, float, float]], spread: float = 0.2) -> list[Tick]:
    """(seconds after T0, bid, spread or default)."""
    return [Tick(T0 + timedelta(seconds=s), b, b + (sp if sp else spread), i)
            for i, (s, b, sp) in enumerate(prices)]  # fmt: skip


def cfg(**kw: object) -> ExecConfig:
    return ExecConfig(latency=timedelta(0), cancel_latency=timedelta(0), **kw)  # type: ignore[arg-type]


def test_buy_stop_triggers_on_the_ask_fills_gap_through_and_exits_from_the_next_tick() -> None:
    o = StopOrder("b", "buy", 100.0, 99.0, 102.0, T0)
    got = replay(ticks([(1, 99.5, 0), (2, 100.5, 0), (3, 101.0, 0), (4, 102.1, 0)]), [o], cfg())
    t = got["trades"][0]
    assert t["entry"] == pytest.approx(100.7) and t["entry_time"].endswith("12:00:02+00:00")  # ask 100.7 > trigger
    assert t["reason"] == "take_profit" and t["exit"] == 102.0 and t["r"] == pytest.approx((102.0 - 100.7) / 1.7)


def test_the_entry_tick_never_stops_out_its_own_position() -> None:
    o = StopOrder("b", "buy", 100.0, 99.95, None, T0)
    got = replay(ticks([(1, 99.85, 0)], spread=0.2), [o], cfg())  # ask 100.05 triggers; bid 99.85 is below the stop
    assert got["trades"][0]["reason"] == "end_of_data"
    got = replay(ticks([(1, 99.85, 0), (2, 99.85, 0)], spread=0.2), [o], cfg())
    assert got["trades"][0]["reason"] == "stop_loss" and got["trades"][0]["exit_time"].endswith("12:00:02+00:00")


def test_sell_stop_and_stop_loss_gap_through_on_the_ask() -> None:
    o = StopOrder("s", "sell", 100.0, 101.0, None, T0)
    got = replay(ticks([(1, 100.2, 0), (2, 99.9, 0), (3, 101.5, 0)]), [o], cfg())
    t = got["trades"][0]
    assert t["entry"] == 99.9 and t["reason"] == "stop_loss" and t["exit"] == pytest.approx(101.7)  # gap-through


def test_latency_delays_activation_and_expiry_cancels() -> None:
    o = StopOrder("b", "buy", 100.0, 99.0, None, T0, expires_at=T0 + timedelta(seconds=10))
    got = replay(ticks([(1, 100.5, 0), (3, 100.5, 0), (12, 100.5, 0)]), [o],
                 ExecConfig(latency=timedelta(seconds=2)))  # fmt: skip
    assert got["trades"][0]["entry_time"].endswith("12:00:03+00:00")
    expired = replay(ticks([(1, 99.0, 0), (11, 100.5, 0)]), [o], cfg())
    assert expired["trades"] == [] and expired["events"][-1]["reason"] == "expired"


def test_oco_cancellation_latency_allows_a_race_and_both_fills_count() -> None:
    up = StopOrder("up", "buy", 100.0, 99.0, None, T0, group="g")
    down = StopOrder("dn", "sell", 99.0, 100.0, None, T0, group="g")
    seq = ticks([(1, 100.1, 0), (1.2, 98.8, 0), (5, 98.0, 0)])
    slow = replay(seq, [up, down], ExecConfig(latency=timedelta(0), cancel_latency=timedelta(seconds=1)))
    assert [t["order"] for t in slow["trades"]] == ["up", "dn"] and slow["counters"]["oco_races"] == 1
    fast = replay(seq, [up, down], ExecConfig(latency=timedelta(0), cancel_latency=timedelta(milliseconds=100)))
    assert [t["order"] for t in fast["trades"]] == ["up"] and fast["counters"]["oco_races"] == 0


def test_a_tick_straddling_both_triggers_fills_both_and_is_flagged() -> None:
    up = StopOrder("up", "buy", 100.0, 99.0, None, T0, group="g")
    down = StopOrder("dn", "sell", 99.9, 101.0, None, T0, group="g")
    got = replay(ticks([(1, 99.8, 0.5)]), [up, down], cfg())  # bid 99.8 <= 99.9 and ask 100.3 >= 100.0
    assert len(got["trades"]) == 2 and got["counters"]["ambiguous_double_triggers"] == 1


def test_spread_stress_slippage_and_commission_only_worsen_outcomes() -> None:
    o = StopOrder("b", "buy", 100.0, 99.0, None, T0, exit_at=T0 + timedelta(seconds=3))
    seq = ticks([(1, 100.0, 0), (3, 100.5, 0)])
    base = replay(seq, [o], cfg())["trades"][0]["r"]
    stressed = replay(seq, [o], cfg(spread_multiplier=3.0, slippage_points=5, commission_per_side=0.035,
                                    spread_windows=((T0, T0 + timedelta(seconds=2), 20.0),)))["trades"][0]  # fmt: skip
    assert stressed["r"] < base and stressed["reason"] == "time_exit"


def test_gaps_are_recorded_out_of_order_refused_and_the_digest_is_deterministic() -> None:
    o = StopOrder("b", "buy", 100.0, 99.0, None, T0)
    seq = ticks([(1, 99.0, 0), (600, 100.5, 0)])
    a, b = replay(seq, [o], cfg()), replay(seq, [o], cfg())
    assert a["counters"]["gaps"] == 1 and a["digest"] == b["digest"]
    assert replay(seq, [o], cfg(slippage_points=1))["digest"] != a["digest"]
    with pytest.raises(ValueError, match="out of order"):
        replay(list(reversed(seq)), [o], cfg())


def test_fill_anchored_brackets_keep_their_distances_after_a_gap_through() -> None:
    o = StopOrder("b", "buy", 100.0, 0.0, None, T0, stop_distance=1.0, target_distance=2.0)
    t = replay(ticks([(1, 104.8, 0), (2, 107.0, 0)]), [o], cfg())["trades"][0]
    assert t["entry"] == 105.0 and t["stop_loss"] == 104.0 and t["exit"] == 107.0 and t["r"] == pytest.approx(2.0)


def test_tick_replay_is_optional_and_outside_the_engine_identity() -> None:
    assert "tick_replay.py" not in runner.ENGINE_FILES and "event_breakout.py" not in runner.ENGINE_FILES


# ------------------------------------------------------------------ R013-EV readiness (synthetic event)
EVENT = datetime(2013, 6, 7, 12, 30, tzinfo=UTC)


def event_ticks(jump: float, *, quiet_minutes: int = 120, gap_at: int | None = None) -> list[Tick]:
    """A quiet zig-zag before the event, then a jump of ``jump`` at the event, every 10 s."""
    out = []
    start = EVENT - timedelta(minutes=quiet_minutes)
    n = int((quiet_minutes + 40) * 6)
    for i in range(n):
        t = start + timedelta(seconds=10 * i)
        if gap_at is not None and gap_at <= i < gap_at + 40:
            continue
        if t >= EVENT:  # after the release: a clean move (no zig-zag), drifting further in the jump's direction
            bid = 1400 + jump + 0.02 * (t - EVENT).total_seconds() / 10 * (1 if jump >= 0 else -1)
        else:
            bid = 1400 + (0.3 if i % 2 else 0.0)
        out.append(Tick(t, bid, bid + 0.3, i))
    return out


def test_causal_atr_uses_complete_bars_before_placement_only() -> None:
    p = ev.EventParams()
    seq = event_ticks(5.0)
    place = EVENT - p.lead
    bars = ev.m5_bars(seq, place, 5)
    assert bars[-1][0] + timedelta(minutes=5) <= place
    assert ev.causal_atr(seq, place, p) == pytest.approx(0.3)  # the post-event jump never enters the ATR
    assert ev.causal_atr(event_ticks(5.0, quiet_minutes=30), place, p) is None


def test_an_upward_event_fills_the_buy_leg_and_cancels_the_sell_leg() -> None:
    p = ev.EventParams(entry_k=3.0)  # outside the pre-event zig-zag
    got = ev.run_event(EVENT, event_ticks(5.0), p, ExecConfig(), event_id="nfp-2013-05")
    assert got["status"] == "evaluated" and got["fills"] == 1 and got["trades"][0]["side"] == "buy"
    assert got["r"] > 0 and got["trades"][0]["reason"] == "take_profit"


def test_refusals_are_listed_and_one_trade_per_event_is_enforced() -> None:
    p = ev.EventParams()
    gap = ev.run_event(EVENT, event_ticks(5.0, gap_at=700), p, ExecConfig(), event_id="x")
    assert gap["status"] == "refused" and gap["reason"] == "data_gap"
    short = ev.run_event(EVENT, event_ticks(5.0, quiet_minutes=30), p, ExecConfig(), event_id="y")
    assert short["reason"] == "insufficient_bars_for_atr"
    out = ev.run_events([("a", EVENT)], lambda _: event_ticks(5.0), p, ExecConfig())
    assert out["evaluated"] == 1 and out["sample"] == [out["events"][0]["r"]]
    with pytest.raises(ValueError, match="one trade per event"):
        ev.run_events([("a", EVENT), ("a", EVENT)], lambda _: event_ticks(5.0), p, ExecConfig())


def test_pre_event_noise_can_trigger_both_legs_and_both_count() -> None:
    got = ev.run_event(EVENT, event_ticks(5.0), ev.EventParams(entry_k=0.5), ExecConfig(), event_id="n")
    assert got["status"] == "evaluated" and got["fills"] == 2  # never "the better leg"


def test_slippage_stress_and_spread_expansion_reduce_the_event_r() -> None:
    p = ev.EventParams(entry_k=3.0)
    base = ev.run_event(EVENT, event_ticks(5.0), p, ExecConfig(), event_id="e")["r"]
    stressed = ev.run_event(EVENT, event_ticks(5.0), p, ExecConfig(
        slippage_points=30, spread_windows=((EVENT - timedelta(minutes=1), EVENT + timedelta(minutes=2), 50.0),)),
        event_id="e")["r"]  # fmt: skip
    assert stressed < base
