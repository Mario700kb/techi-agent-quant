"""``techi-dev-excursions/1``: how far a trade went before it ended (recommendation ebb9e8c0, AQ #38). Synthetic bars and ticks only.

The bar figures are checked against the truth: a fine path is built first, the bars are made from it, and what the path really did must lie
inside the pair the bars give. The engine's results must not know that the diagnostic exists."""

from __future__ import annotations

import itertools
import json
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import yaml

from maq_api.factory.spec import load
from maq_api.research import firewall
from research_engine import engine, excursions, runner, tick_replay

from . import ws_b1_support as support
from .test_research_engine_engine import GOLD, simple_spec
from .test_research_engine_external import START as THIRD_PARTY
from .test_research_engine_external import costs_v2, job_for, run, spec_on, thirdparty_bytes
from .ws_c_synthetic import mt5_bytes, price_path, schedule_times

MONDAY = datetime(2024, 3, 4, 8, tzinfo=UTC)
M5 = timedelta(minutes=5)
FINE = 25
SPREAD = 0.2


def path_and_bars(seed: int, n: int = 600) -> tuple[list[list[float]], list[engine.Bar]]:
    r, price, path, bars = random.Random(seed), 2000.0, [], []
    for k in range(n):
        steps = [price]
        for _ in range(FINE - 1):
            steps.append(steps[-1] + r.gauss(0, 0.18))
        path.append(steps)
        bars.append(engine.Bar(MONDAY + k * M5, steps[0], max(steps), min(steps), steps[-1], SPREAD))
        price = steps[-1]
    return path, bars


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_what_the_price_really_did_lies_inside_the_pair(side: str) -> None:
    sign, checked, unknown = (1 if side == "buy" else -1), 0, 0
    for seed in range(6):
        path, bars = path_and_bars(seed)
        costs = engine.Costs(slippage=0.05, commission_per_lot=7.0)
        result = engine.run(simple_spec(side=side), bars, GOLD, costs)
        for t, row in zip(result.trades, excursions.rows(result.trades, bars, costs, GOLD, M5), strict=True):
            assert t.exit_index is not None and t.target is not None
            best = worst = 0.0
            at = (0.0, 0.0)
            ended = None
            for i in range(t.entry_index, t.exit_index + 1):
                for k, bid in enumerate(path[i]):
                    price = bid if sign > 0 else bid + SPREAD
                    x, minute = sign * (price - t.entry_price), 5 * (i - t.entry_index) + 5 * k / FINE
                    if i == t.exit_index and t.reason == "time" and k:
                        break
                    hit = "stop" if sign * (price - t.stop) <= 0 else "target" if sign * (price - t.target) >= 0 else None
                    if hit:  # the level was passed between two steps: the trade ended at the level
                        x, ended = sign * ((t.stop if hit == "stop" else t.target) - t.entry_price), (hit, i)
                    if x > best:
                        best, at = x, (minute, at[1])
                    if x < worst:
                        worst, at = x, (at[0], minute)
                    if ended:
                        break
                if ended:
                    break
            if (ended or ("time", t.exit_index)) != (t.reason if t.reason != "stop_gap" else "stop", t.exit_index):
                unknown += 1  # both levels in one bar: the engine says stop, the path took the target first
                continue
            risk = abs(t.entry_price - t.stop)
            for true, minute, pair, when in ((best, at[0], row["mfe_r"], row["mfe_minutes"]), (-worst, at[1], row["mae_r"], row["mae_minutes"])):
                assert pair[0] - 1e-6 <= true / risk <= pair[1] + 1e-6 and when[0] - 1e-6 <= minute <= when[1] + 1e-6
            checked += 1
    assert checked > 400 and unknown < 0.1 * checked


def trade(side: str, stop: float, target: float | None, last: int, price: float, reason: str) -> engine.Trade:
    entry = 100.2 if side == "buy" else 100.0
    t = engine.Trade(side, 0, 1, (MONDAY + M5).isoformat(), entry, 1.0, stop, target, last, (MONDAY + last * M5).isoformat(), price, reason)
    t.gross = (price - entry) * (1 if side == "buy" else -1) * GOLD.value_per_price
    t.commission, t.net = 7.0, t.gross - 7.0
    return t


BARS = [engine.Bar(MONDAY + k * M5, *x, SPREAD) for k, x in enumerate([
    (100.0, 100.5, 99.5, 100.0), (100.0, 101.2, 99.7, 101.0), (101.0, 101.6, 100.8, 101.0), (101.0, 102.4, 98.9, 99.5), (99.5, 100, 99, 99.8)])]  # fmt: skip


@pytest.mark.parametrize(("case", "mfe", "mae", "order", "held"), [
    # stop inside bar 3: its high of 102.4 may have come first, but not above the target of 102.2
    (("buy", 99.2, 102.2, 3, 99.2, "stop"), [1.4, 2.0], [1.0, 1.0], "unknown", [10.0, 15.0]),
    (("buy", 99.2, None, 3, 99.2, "stop"), [1.4, 2.2], [1.0, 1.0], "unknown", [10.0, 15.0]),
    # target inside bar 3: its low of 98.9 may have come first
    (("buy", 98.2, 102.2, 3, 102.2, "target"), [1.0, 1.0], [0.25, 0.65], "unknown", [10.0, 15.0]),
    # an exit at the open saw nothing of bar 3 but 101.0
    (("buy", 99.2, 105.0, 3, 101.0, "time"), [1.4, 1.4], [0.5, 0.5], "mae_first", [10.0, 10.0]),
    # the end of the data closes at the bar's close: the whole bar was seen
    (("buy", 98.2, 105.0, 3, 99.5, "boundary"), [1.1, 1.1], [0.65, 0.65], "unknown", [15.0, 15.0]),
    # a sell is closed at the ask: 0.2 above the bid
    (("sell", 101.0, 98.0, 2, 101.2, "stop_gap"), [0.1, 0.1], [1.4, 1.4], "unknown", [5.0, 5.0]),
])  # fmt: skip
def test_each_kind_of_exit_by_hand(case: tuple[Any, ...], mfe: list[float], mae: list[float], order: str, held: list[float]) -> None:
    row = excursions.measure(trade(*case), BARS, engine.Costs(), GOLD, M5, 2.0)
    assert (row["mfe_r"], row["mae_r"], row["held_minutes"]) == (pytest.approx(mfe), pytest.approx(mae), held) and row["order"] == order
    risk = abs(trade(*case).entry_price - case[1])
    assert row["mfe_atr"] == pytest.approx([x * risk / 2 for x in mfe])


def test_the_costs_add_up_to_the_net() -> None:
    _, bars = path_and_bars(3)
    for side in ("buy", "sell"):
        costs = engine.Costs(slippage=0.05, commission_per_lot=7.0)
        result = engine.run(simple_spec(side=side), bars, GOLD, costs)
        for t, row in zip(result.trades, excursions.rows(result.trades, bars, costs, GOLD, M5), strict=True):
            first, last = bars[t.entry_index].open, (t.exit_price or 0.0)
            if t.reason != "time":
                continue
            moved = (bars[t.exit_index or 0].open - first) * (1 if side == "buy" else -1) * GOLD.value_per_price * t.volume
            assert moved - row["spread"] - row["slippage"] == pytest.approx(row["gross"], abs=1e-6) and last
            assert row["gross"] - row["commission"] + row["swap"] == pytest.approx(row["net"], abs=2e-6)


def test_the_summary_says_what_it_does_not_know() -> None:
    _, bars = path_and_bars(5)
    result = engine.run(simple_spec(), bars, GOLD, engine.Costs())
    found = excursions.rows(result.trades, bars, engine.Costs(), GOLD, M5)
    out = excursions.summary(found)
    assert out["gating"] is False and out["trades"] == len(found) == out["winners"]["n"] + out["losers"]["n"] and out["order"]["unknown"] > 0
    for key in ("losers_that_reached_1r", "losers_never_above_the_fill", "winners_that_went_half_r_against"):
        assert 0 <= out[key][0] <= out[key][1] <= 1
    assert excursions.summary([])["losers_that_reached_1r"] is None


# ---------------------------------------------------------------------------- nothing else changes
MADE = ("excursion_list", "development_diagnostics")


def both(monkeypatch: pytest.MonkeyPatch, **i: Any) -> dict[str, Any]:
    """The run with the diagnostic; everything but its own two places equals the run without it."""
    with_it = run(i)
    with monkeypatch.context() as m:
        m.setattr(runner.excursions, "rows", lambda *a, **k: [])
        without = run(i)
    assert len(with_it["excursion_list"]) == with_it["trades"] and without["excursion_list"] == []
    a, b = ({k: v for k, v in x["development_diagnostics"].items() if k != "excursions"} for x in (with_it, without))
    assert a == b and runner.canonical({k: v for k, v in with_it.items() if k not in MADE}) == runner.canonical({k: v for k, v in without.items() if k not in MADE})
    return with_it


@pytest.mark.parametrize("name", support.PINNED_FILES)
def test_every_existing_strategy_gives_the_same_result_with_and_without_it(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine's own pins (``test_ws_b1_engine_v3.BASELINE``) hold the digests; here the runner's whole document."""
    spec = load(yaml.safe_load((support.ROOT / name).read_text()))
    data = broker_file()
    window = {"start": "2024-04-01T00:00:00+00:00", "end": "2024-04-20T00:00:00+00:00" if spec.timeframe == "M5" else "2024-05-10T00:00:00+00:00"}
    assert both(monkeypatch, **job_for(data, costs_v2(), window, spec))["trades"] > 0


_FILE: list[bytes] = []


def broker_file() -> bytes:
    if not _FILE:
        times = schedule_times(datetime(2024, 1, 29, tzinfo=UTC), 20000)
        path, level = [], 0.0  # calm and lively days in turn: a compression has something to break
        for k in range(0, len(times), 600):
            part = price_path(min(600, len(times) - k), noise=1.6 if k // 600 % 2 else 5.0, seed=11 + k)
            path += [tuple(round(x + level, 2) for x in bar) for bar in part]
            level = path[-1][3] - 2000.0
        _FILE.append(mt5_bytes(times, path=path).replace(b"# tick_value=1\n", b"# tick_value=1\n# volume_min=0.01\n# volume_step=0.01\n"))
    return _FILE[0]


def test_a_partial_bucket_is_read_by_its_source_bars(monkeypatch: pytest.MonkeyPatch) -> None:
    data = thirdparty_bytes(THIRD_PARTY, 9000, minutes=1, skip=set(range(700, 9000, 97)))
    spec = spec_on("M15")
    i = job_for(data, costs_v2(), {"start": "2019-02-06T00:00:00+00:00", "end": "2019-02-09T00:00:00+00:00"}, spec)
    i["job"]["gap_policy"] = "source_minutes/1"
    out = both(monkeypatch, **i)
    assert out["data_gaps"]["partial_bars_in_window"] > 5 and out["trades"] > 10
    assert all(a <= b for row in out["excursion_list"] for key in ("mfe_r", "mae_r", "mfe_minutes", "mae_minutes", "held_minutes") for a, b in [row[key]])


def test_no_gate_no_lesson_and_no_generator_reads_it() -> None:
    out = run(job_for(thirdparty_bytes(THIRD_PARTY), costs_v2()))
    assert not {"mfe", "mae"} & set(out["trade_list"][0])  # the columns the learning engine reads stay empty
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"development_diagnostics": {"excursions": out["development_diagnostics"]["excursions"]}}, "generator")
    text = json.dumps(out["development_diagnostics"]["excursions"])
    assert "unknown" in text and "possible" in text


# ---------------------------------------------------------------------------- where the order is known
def test_ordered_ticks_give_one_figure_and_milliseconds() -> None:
    def ticks(*xs: tuple[int, float]) -> list[tick_replay.Tick]:
        return [tick_replay.Tick(MONDAY + timedelta(milliseconds=ms), bid, bid + SPREAD, k) for k, (ms, bid) in enumerate(xs)]

    cfg = tick_replay.ExecConfig(latency=timedelta(0), commission_per_side=0.05)
    order = tick_replay.StopOrder("a", "buy", 100.0, 99.0, 102.0, MONDAY, volume=1.0)
    quotes = ticks((0, 99.5), (1000, 99.8), (1250, 100.9), (1900, 99.4), (2500, 101.7), (3100, 102.6), (4000, 90.0))
    [row] = excursions.of_replay(tick_replay.replay(quotes, [order], cfg), quotes, cfg)
    assert (row["mfe_r"], row["mae_r"]) == (2.0, 0.6) and (row["mfe_ms"], row["mae_ms"], row["held_ms"]) == (2100, 900, 2100)
    assert row["net_r"] == pytest.approx(1.9)
    # ticks of the entry's and of the exit's own millisecond: only those between the fill and the exit belong to the trade
    quotes = ticks((1000, 95.0), (1000, 99.8), (1500, 100.4), (1900, 98.9), (1900, 103.0))
    [row] = excursions.of_replay(tick_replay.replay(quotes, [order], cfg), quotes, cfg)
    assert row["exit_reason"] == "stop_loss" and (row["mfe_r"], row["mae_r"]) == (0.4, 1.1)


def test_a_price_in_a_missing_minute_was_not_seen_and_the_trade_says_so() -> None:
    _, bars = path_and_bars(4)
    kept = [b for k, b in enumerate(bars) if k % 11 != 7]
    result = engine.run(simple_spec(), kept, GOLD, engine.Costs())
    found = excursions.rows(result.trades, kept, engine.Costs(), GOLD, M5)
    for t, row in zip(result.trades, found, strict=True):
        held = kept[t.entry_index : (t.exit_index or 0) + 1]
        assert row["unseen_minutes"] == sum((b.time - a.time - M5).total_seconds() / 60 for a, b in itertools.pairwise(held))
    assert 0 < excursions.summary(found)["with_unseen_minutes"] < len(found)
    whole = engine.run(simple_spec(), bars, GOLD, engine.Costs())
    assert excursions.summary(excursions.rows(whole.trades, bars, engine.Costs(), GOLD, M5))["with_unseen_minutes"] == 0


def test_a_trade_that_was_never_in_profit_has_no_order() -> None:
    row = excursions.measure(trade("buy", 99.9, 105.0, 2, 99.7, "stop_gap"), [BARS[0], engine.Bar(MONDAY + M5, 100.0, 100.1, 99.95, 100.0, SPREAD),
                             engine.Bar(MONDAY + 2 * M5, 99.7, 99.8, 99.6, 99.7, SPREAD)], engine.Costs(), GOLD, M5, None)  # fmt: skip
    assert row["mfe_r"] == [0.0, 0.0] and row["order"] == "never_favourable"
