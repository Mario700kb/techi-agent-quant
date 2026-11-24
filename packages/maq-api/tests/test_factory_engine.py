"""SF-2B: the intraday engine and the protocol on synthetic, deterministic data only."""

from __future__ import annotations

import random
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from maq_api.factory import engine, protocol
from maq_api.factory.spec import StrategySpec, load

REPO = Path(__file__).resolve().parents[3]
V02 = REPO / "config" / "strategies" / "SF-XAU-M5-MOM-001.v0.2.yaml"
MONDAY = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)
GOLD = engine.Contract(
    tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01
)
SPREAD = 0.2


def simple_spec(**risk: Any) -> StrategySpec:
    """BUY when a bar closes above its open; SL and TP 1 x ATR(2); time limit 3 bars."""
    exits = risk.pop(
        "exits", {"atr": "atr2", "stop_loss_atr": 1.0, "take_profit_atr": 1.0, "max_bars": 3}
    )
    side = risk.pop("side", "buy")
    cond = (
        {"op": "gt", "left": "close", "right": "open"}
        if side == "buy"
        else {"op": "lt", "left": "close", "right": "open"}
    )
    return StrategySpec.model_validate({
        "strategy_id": "SF-TEST", "version": "0.1", "status": "RESEARCH", "engine": "agent_quant_mt5",
        "instrument": "XAUUSD", "timeframe": "M5", "type": "test",
        "indicators": {"atr2": {"kind": "atr", "period": 2}},
        "entries": [{"side": side, "all": [cond]}], "exits": exits,
        "risk": {"risk_per_trade": 0.01, "max_positions": 1, "cooldown_bars": 0, **risk},
    })  # fmt: skip


def bars_from(ohlc: list[tuple[float, float, float, float]], start: datetime = MONDAY,
              spread: float = SPREAD) -> list[engine.Bar]:  # fmt: skip
    return [
        engine.Bar(start + timedelta(minutes=5 * i), o, h, lo, c, spread)
        for i, (o, h, lo, c) in enumerate(ohlc)
    ]


FLAT = (100.0, 100.5, 99.5, 100.0)  # TR 1.0, no signal (close == open)
UP = (100.0, 100.5, 99.5, 100.2)  # a BUY signal at its close


def warm(k: int = 3) -> list[tuple[float, float, float, float]]:
    return [FLAT] * k  # ATR(2) = 1.0 from bar 2


class TestExecution:
    def test_entry_at_the_next_open_at_the_ask_and_stop_first_inside_one_bar(self) -> None:
        bars = bars_from(
            [*warm(), UP, (100.0, 101.5, 98.5, 100.0)]
        )  # entry bar hits both SL and TP
        r = engine.run(simple_spec(), bars, GOLD, engine.Costs())
        t = r.trades[0]
        assert (
            t.signal_index == 3
            and t.entry_index == 4
            and t.entry_price == pytest.approx(100.0 + SPREAD)
        )
        assert t.stop == pytest.approx(99.2) and t.target == pytest.approx(101.2)
        assert t.reason == "stop" and t.exit_price == pytest.approx(99.2)  # SL first

    def test_a_gap_through_the_stop_fills_at_the_open_and_a_target_gap_at_the_target(self) -> None:
        r = engine.run(simple_spec(), bars_from([*warm(), UP, (100.0, 100.4, 99.9, 100.1), (98.0, 98.5, 97.5, 98.0)]),
                       GOLD, engine.Costs())  # fmt: skip
        assert r.trades[0].reason == "stop_gap" and r.trades[0].exit_price == pytest.approx(98.0)
        r = engine.run(simple_spec(), bars_from([*warm(), UP, (100.0, 100.4, 99.9, 100.1), (103.0, 103.5, 102.5, 103.0)]),
                       GOLD, engine.Costs())  # fmt: skip
        assert r.trades[0].reason == "target" and r.trades[0].exit_price == pytest.approx(101.2)

    def test_the_time_exit_is_at_the_open_of_entry_plus_max_bars(self) -> None:
        quiet = (100.0, 100.3, 99.95, 100.0)
        r = engine.run(simple_spec(), bars_from([*warm(), UP, quiet, quiet, quiet, (100.1, 100.2, 100.0, 100.1)]),
                       GOLD, engine.Costs(slippage=0.05))  # fmt: skip
        t = r.trades[0]
        assert t.entry_index == 4 and t.exit_index == 7 and t.reason == "time"
        assert t.exit_price == pytest.approx(100.1 - 0.05)  # the bid open of bar 7 minus slippage
        assert t.entry_price == pytest.approx(100.0 + SPREAD + 0.05)

    def test_a_sell_triggers_on_the_ask(self) -> None:
        down = (100.0, 100.5, 99.5, 99.8)
        # ATR(2) = 1.0: stop 101.0; the bid high 100.85 stays below it, the ask high 101.05 reaches it
        r = engine.run(simple_spec(side="sell"), bars_from([*warm(), down, (100.0, 100.85, 99.9, 100.0)]),
                       GOLD, engine.Costs())  # fmt: skip
        t = r.trades[0]
        assert t.entry_price == pytest.approx(100.0) and t.stop == pytest.approx(101.0)
        assert t.reason == "stop" and t.exit_price == pytest.approx(101.0)

    def test_size_risks_the_fraction_including_the_commission_and_is_floored(self) -> None:
        r = engine.run(simple_spec(), bars_from([*warm(), UP, FLAT, FLAT, FLAT, FLAT]), GOLD,
                       engine.Costs(commission_per_lot=7.0), balance=10_000)  # fmt: skip
        t = r.trades[0]
        # 1 % of 10 000 = 100; per lot: 1.0 price (1 x ATR) x 100 money/price + 7 = 107 -> 0.934 -> 0.93
        assert t.volume == pytest.approx(0.93)
        assert t.commission == pytest.approx(7.0 * 0.93)
        tiny = engine.run(
            simple_spec(), bars_from([*warm(), UP, FLAT]), GOLD, engine.Costs(), balance=5
        )
        assert tiny.trades == [] and tiny.skipped["below_min_volume"] == 1

    def test_cooldown_and_trades_per_day_block_new_entries(self) -> None:
        many = [*warm(), *([UP, FLAT] * 6)]
        free = engine.run(
            simple_spec(exits={"atr": "atr2", "stop_loss_atr": 5, "max_bars": 1}),
            bars_from(many),
            GOLD,
            engine.Costs(),
        )
        cooled = engine.run(simple_spec(cooldown_bars=3, exits={"atr": "atr2", "stop_loss_atr": 5, "max_bars": 1}),
                            bars_from(many), GOLD, engine.Costs())  # fmt: skip
        capped = engine.run(simple_spec(max_trades_per_day=2, exits={"atr": "atr2", "stop_loss_atr": 5, "max_bars": 1}),
                            bars_from(many), GOLD, engine.Costs())  # fmt: skip
        assert len(cooled.trades) < len(free.trades) and cooled.skipped.get("cooldown", 0) > 0
        assert len(capped.trades) == 2 and capped.skipped["max_trades_per_day"] > 0

    def test_the_daily_loss_blocks_new_entries_until_the_next_utc_day(self) -> None:
        loser = [UP, (100.0, 100.1, 90.0, 95.0)]  # every trade is stopped out
        day1 = bars_from([*warm(), *(loser * 4)])
        day2 = bars_from([*warm(), *loser], start=MONDAY + timedelta(days=1))
        r = engine.run(simple_spec(max_daily_loss=0.015), [*day1, *day2], GOLD, engine.Costs())
        first_day = [t for t in r.trades if t.entry_time.startswith("2026-11-02")]
        assert (
            len(first_day) == 2 and r.skipped["daily_loss"] >= 1
        )  # -1 % twice: the third is blocked
        assert any(
            t.entry_time.startswith("2026-11-03") for t in r.trades
        )  # a new UTC day trades again

    def test_swap_is_charged_only_across_the_rollover_instant(self) -> None:
        start = datetime(2026, 11, 2, 21, 50, tzinfo=UTC)
        bars = bars_from([*warm(), UP, FLAT, FLAT, FLAT, FLAT], start=start)
        costs = engine.Costs(
            swap_long_points=-50, rollover_utc=time(22, 20)
        )  # entry 22:10, time exit 22:25
        t = engine.run(simple_spec(), bars, GOLD, costs).trades[0]
        assert t.swap == pytest.approx(-50 * 0.01 * 100 * t.volume)
        none = engine.run(simple_spec(), bars, GOLD, engine.Costs(swap_long_points=-50)).trades[0]
        assert none.swap == 0.0  # no verified rollover time: never invented
        assert (
            engine.run(simple_spec(), bars, GOLD, engine.Costs()).settings["swap_modelled"] is False
        )


class TestPointInTime:
    def _walk(self, n: int, seed: int = 5) -> list[engine.Bar]:
        rng = random.Random(seed)
        out, price = [], 3600.0
        for i in range(n):
            o = price
            c = round(o + rng.uniform(-3, 3.2), 2)
            h, lo = (
                round(max(o, c) + rng.uniform(0, 1.5), 2),
                round(min(o, c) - rng.uniform(0, 1.5), 2),
            )
            out.append(
                engine.Bar(
                    MONDAY + timedelta(minutes=5 * i), o, h, lo, c, round(rng.uniform(0.15, 0.4), 2)
                )
            )
            price = c
        return out

    def test_trades_never_depend_on_later_bars(self) -> None:
        bars = self._walk(800)
        spec = simple_spec()
        full = engine.run(spec, bars, GOLD, engine.Costs(slippage=0.1))
        for cut in (200, 450, 700):
            part = engine.run(spec, bars[:cut], GOLD, engine.Costs(slippage=0.1))
            done = [t for t in part.trades if t.exit_index is not None and t.exit_index < cut - 1]
            assert (
                done
                == [t for t in full.trades if t.exit_index is not None and t.exit_index < cut - 1][
                    : len(done)
                ]
            )
            assert part.equity[: cut - 4] == full.equity[: cut - 4]

    def test_the_same_input_gives_the_same_result_byte_for_byte(self) -> None:
        bars = self._walk(600, seed=9)
        a = engine.run(simple_spec(), bars, GOLD, engine.Costs(slippage=0.1, commission_per_lot=7))
        b = engine.run(
            simple_spec(), list(bars), GOLD, engine.Costs(slippage=0.1, commission_per_lot=7)
        )
        assert a.digest() == b.digest() and a.label == "modeled_spread"

    def test_the_decided_version_runs_with_its_filters_and_counts_every_skip(self) -> None:
        spec = load(yaml.safe_load(V02.read_text(encoding="utf-8")))
        bars = self._walk(3000, seed=2)  # Mon 08:00 .. Wed: no Friday yet
        friday = [engine.Bar(datetime(2026, 11, 6, 8, 0, tzinfo=UTC) + timedelta(minutes=5 * i), b.open, b.high, b.low,
                             b.close, b.spread) for i, b in enumerate(self._walk(400, seed=4))]  # fmt: skip
        r = engine.run(
            spec,
            [*bars, *friday],
            GOLD,
            engine.Costs(slippage=0.1, commission_per_lot=7, spread_mode="hour_p95"),
        )
        assert r.label == "modeled_spread" and r.settings["label"] == "modeled_spread"
        assert sum(r.skipped.values()) + len(r.trades) > 0
        assert all(t.entry_index > 499 for t in r.trades)  # EMA50 warm-up of 10 x n bars
        assert (
            r.skipped.get("weekend_close_unknown", 0) >= 0
        )  # no earlier Friday close: no Friday entry
        assert not any(t.entry_time.startswith("2026-11-06") for t in r.trades)


class TestProtocol:
    def test_the_split_is_chronological_60_30_10(self) -> None:
        s = protocol.split(1000)
        assert (s.is_end, s.oos_end, s.n) == (600, 900, 1000)

    def test_the_hold_out_never_reaches_an_evaluation(self) -> None:
        walk = TestPointInTime()._walk(1500, seed=8)
        s = protocol.split(len(walk))
        a = protocol.evaluate(
            simple_spec(), walk[: s.oos_end], GOLD, engine.Costs(slippage=0.1), seeds=20
        )
        changed = [*walk[: s.oos_end], *[engine.Bar(b.time, b.open * 2, b.high * 2, b.low * 2, b.close * 2, b.spread)
                                         for b in walk[s.oos_end:]]]  # fmt: skip
        b = protocol.evaluate(
            simple_spec(), changed[: s.oos_end], GOLD, engine.Costs(slippage=0.1), seeds=20
        )
        assert a["digest"] == b["digest"] and a["split"]["oos_end"] == s.oos_end
        assert protocol.holdout_allowed(False, 0)[0] is False
        assert protocol.holdout_allowed(True, 1) == (
            False,
            "the hold-out of this version was already used",
        )
        assert protocol.holdout_allowed(True, 0)[0] is True

    def test_more_trials_deflate_the_same_sharpe(self) -> None:
        one = protocol.deflated(0.15, [0.15], 250, 0.0, 3.0)
        many = protocol.deflated(
            0.15, [0.15, 0.02, -0.05, 0.08, 0.11, -0.01, 0.04, 0.09], 250, 0.0, 3.0
        )
        assert many < one
        with pytest.raises(ValueError, match="includes the current trial"):
            protocol.deflated(0.1, [], 100, 0.0, 3.0)

    def test_a_trial_deflates_each_run_with_the_whole_trial_count(self) -> None:
        """E-1 (2026-11-24): the DSR of a run counts every run of the trial, not only those
        before it; G4 and the verdict follow the recomputed DSR."""
        ev = {"out_of_sample": {"daily_sharpe": 0.15, "days": 250, "skew": 0.0, "kurtosis": 3.0},
              "dsr": 0.99, "trial_count": 1, "verdict": "PASS",
              "gates": {"G1_expectancy": True, "G2_benchmark": True, "G3_drawdown": True,
                        "G4_dsr": True, "G5_trades": True}}  # fmt: skip
        alone = protocol.with_trial_dsr(ev, [0.15])
        assert alone["trial_count"] == 1 and alone["dsr"] == round(
            protocol.deflated(0.15, [0.15], 250, 0.0, 3.0), 6
        )
        crowd = [0.15, 0.30, 0.28, 0.25, -0.05, 0.22, 0.31, 0.27]
        many = protocol.with_trial_dsr(ev, crowd)
        assert many["trial_count"] == 8 and many["dsr"] < alone["dsr"]
        assert many["dsr"] == round(protocol.deflated(0.15, crowd, 250, 0.0, 3.0), 6)
        assert many["gates"]["G4_dsr"] is False and many["verdict"] == "FAIL"
        assert ev["dsr"] == 0.99 and ev["verdict"] == "PASS"  # the input is not changed
        few = protocol.with_trial_dsr({**ev, "gates": {**ev["gates"], "G5_trades": False}}, crowd)
        assert few["verdict"] == "INCONCLUSIVE"  # G5 still decides first
        with pytest.raises(ValueError, match="include the run itself"):
            protocol.with_trial_dsr(ev, [0.30, 0.28])

    def test_noise_does_not_pass_and_the_benchmark_is_reproducible(self) -> None:
        walk = TestPointInTime()._walk(2000, seed=12)
        s = protocol.split(len(walk))
        res = protocol.evaluate(simple_spec(), walk[: s.oos_end], GOLD, engine.Costs(slippage=0.1, commission_per_lot=7),
                                seeds=50)  # fmt: skip
        again = protocol.evaluate(simple_spec(), walk[: s.oos_end], GOLD, engine.Costs(slippage=0.1, commission_per_lot=7),
                                  seeds=50)  # fmt: skip
        assert res["benchmark"] == again["benchmark"] and res["verdict"] == again["verdict"]
        assert res["verdict"] in ("FAIL", "INCONCLUSIVE")  # a coin-flip rule on a random walk
        assert set(res["gates"]) == {
            "G1_expectancy",
            "G2_benchmark",
            "G3_drawdown",
            "G4_dsr",
            "G5_trades",
        }
        assert res["label"] == "modeled_spread" and res["trial_count"] == 1
