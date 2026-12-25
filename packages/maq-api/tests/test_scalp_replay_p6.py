"""The protocol 6 replay on M1 bars against the real tick engine on the ticks those bars are made of. Synthetic prices only: these tests
prove that the two agree and where bars cannot, never an edge."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import ScalpEvent, ScalpPosition
from maq_api.research import jobs
from maq_api.scalping import protocol, schedule, signals
from maq_api.scalping.config import ScalpingConfig
from maq_api.scalping.engine import Bars
from research_engine import backtest, engine, runner, scalp_replay_p6

from .scalping_support import NOW, activate, bind_terminal, candidate
from .scalping_support import market as quote
from .test_scalping_ticks import TickRig

EVALUATE = signals.evaluate  # the rig replaces it by offered signals; here the engine finds its own
MINUTE = timedelta(minutes=1)
#: the configuration of the running activation: the defaults with the operator's own daily limit
CONFIG = ScalpingConfig(daily_drawdown_limit=0.05)
SPREAD = 0.2
HISTORY = 640  # minutes before the ticks begin: 120 M5 bars and some
CONTRACT = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01, contract_size=100.0)
BUCKETS = ("london_new_york", "london", "new_york", "asia_london", "asia", "off_hours")


def costs(slippage: float = 0.1, spread: float = 1.0) -> engine.Costs:
    model = engine.SpreadModel.from_session_buckets(dict.fromkeys(BUCKETS, SPREAD * 100), point=0.01, multiplier=spread, scenario="base",
                                                    rule="gmt2_gmt3_us_dst", profile_sha256="0" * 64)  # fmt: skip
    return engine.Costs(slippage=slippage, commission_per_lot=7.0, spread_model=model)


def market(seed: int, minutes: int, name: str = "waves", still: int = 0) -> list[list[float]]:
    """One bid a second for every minute. ``still``: the first seconds of a minute keep its opening price."""
    g, price, out = random.Random(seed), 1000.0, []
    for m in range(HISTORY + minutes):
        drift = {"waves": 0.25 if m // 180 % 2 else -0.25, "steady": 0.2, "sideways": (1000.0 - price) * 0.03}[name]
        path = []
        for s in range(60):
            if s >= still:
                price += drift / 60 + g.gauss(0, 0.5 / 60**0.5)
            path.append(round(price, 2))
        out.append(path)
    return out


def bars_of(prices: list[list[float]]) -> list[engine.Bar]:
    begin = NOW - HISTORY * MINUTE
    return [engine.Bar(begin + k * MINUTE, p[0], max(p), min(p), p[-1], SPREAD) for k, p in enumerate(prices)]


def by_ticks(client: TestClient, patch: pytest.MonkeyPatch, prices: list[list[float]], lag: int = 1) -> tuple[list[Any], list[Any]]:
    """The app's own engine on every tick; a completed bar reaches it ``lag`` seconds after its close. (decisions, positions)"""
    patch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    patch.setitem(protocol.LIVE_V4, "settled_s", 0)
    rig = TickRig(client, patch, protocol.PROTOCOL_V6_SHA256)
    patch.setattr(signals, "evaluate", EVALUATE)
    bars = bars_of(prices)
    fives = backtest.aggregate_m1(bars, "M5")[0]
    rig.now = NOW - timedelta(seconds=1)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, rig.now, protocol_sha256=rig.version)
    rig.send(prices[HISTORY - 1][-1], 0.0, run=False)
    rig.engine.tick(rig.now)
    for k in range(HISTORY, len(prices)):
        for second, bid in enumerate(prices[k]):
            if second == lag:
                done = [b for b in fives if b.time + timedelta(minutes=5) <= bars[k].time][-120:]
                rig.engine.bars = Bars(tuple(bars[k - 120 : k]), tuple(done), "Synthetic-Demo")
            rig.send(bid, 1.0, spread=SPREAD, late=0.0)
    return [e for e in rig.rows(ScalpEvent) if e.kind == "decision"], sorted(rig.rows(ScalpPosition), key=lambda p: p.reserved_at)


def by_bars(prices: list[list[float]], **scenarios: engine.Costs) -> dict[str, Any]:
    bars = bars_of(prices)
    window = jobs.Window.model_construct(start=NOW - MINUTE, end=NOW + timedelta(hours=12))
    return scalp_replay_p6.replay(bars, window, costs(), CONTRACT, CONFIG, scenarios)


def minute(at: datetime) -> str:
    return at.replace(second=0, microsecond=0, tzinfo=None).isoformat()


@pytest.mark.parametrize("seed", [4, 9])
def test_signals_entries_and_levels_are_those_of_the_real_engine(seed: int, make_client: Callable[..., TestClient],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """Prices stand still for the first four seconds of a minute, so both engines decide and fill at the same price."""
    prices = market(seed, 50, still=4)
    events, positions = by_ticks(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, prices)
    out = by_bars(prices)
    # the last bar closes with the last tick: no later second in which the engine could judge it
    assert abs(out["skipped"]["signals_p6"] - len(events)) <= 2 and len(events) >= 5
    taken = {(minute(p.reserved_at), p.strategy, p.side): p for p in positions}
    mine = {(minute(datetime.fromisoformat(t["fill"])), t["strategy"], t["side"]): t for t in out["trades"]}
    shared = taken.keys() & mine.keys()
    assert len(shared) >= 2 and len(shared) >= 0.75 * max(len(taken), len(mine))
    for key in shared:
        p, t = taken[key], mine[key]
        assert (p.entry_price, p.stop_loss, p.take_profit) == pytest.approx((t["entry"], t["stop"], t["target"]), abs=1e-5)


def test_the_replay_is_reproducible_and_reads_no_later_bar() -> None:
    prices = market(21, 300)
    one = by_bars(prices, stress=costs(0.2, 2.0))
    assert one == by_bars(prices, stress=costs(0.2, 2.0)) and len(one["trades"]) >= 5
    assert all(t["net"]["stress"] < t["net"]["base"] < t["before_costs"] for t in one["trades"])  # the same trades, dearer
    cut = HISTORY + 200
    other = by_bars([*prices[:cut], *([round(x + 7, 2) for x in path] for path in prices[cut:])], stress=costs(0.2, 2.0))
    limit = (NOW + timedelta(minutes=199)).isoformat()

    def before(out: dict[str, Any]) -> list[Any]:
        return [t for t in out["trades"] if t["exit"] < limit]

    assert before(one) == before(other) and before(one) and one["digest"] != other["digest"]


def test_the_result_before_costs_has_one_denominator() -> None:
    """F-1: the published +0.056 R added cost / stop to net / planned loss. The planned loss holds the exit slippage and the commission too."""
    trades = by_bars(market(21, 300))["trades"]
    assert {t["side"] for t in trades} == {"BUY", "SELL"}
    for t in trades:
        cost = SPREAD + 2 * 0.1 + 0.07  # one spread, two fills, 7 USD a lot
        planned = t["stop_distance"] + 0.1 + 0.07
        assert t["risk_money"] == pytest.approx(planned * 100 * t["volume"], abs=1e-3)
        right = t["before_costs"] / t["risk_money"]
        assert right == pytest.approx(t["net"]["base"] / t["risk_money"] + cost / planned, abs=1e-4)
        mixed = t["net"]["base"] / t["risk_money"] + cost / t["stop_distance"]
        assert mixed - right == pytest.approx(cost * (1 / t["stop_distance"] - 1 / planned), abs=1e-4) and mixed > right


def test_a_study_account_keeps_the_decisions_and_never_ends_early() -> None:
    prices = market(21, 300)
    window = jobs.Window.model_construct(start=NOW - MINUTE, end=NOW + timedelta(hours=12))
    small, large = (scalp_replay_p6.replay(bars_of(prices), window, costs(), CONTRACT, CONFIG, None, b) for b in (10_000.0, 1_000_000.0))
    assert small["decisions"] == large["decisions"] and small["digest"] != large["digest"]
    assert max(t["volume"] for t in large["trades"]) > 50 * max(t["volume"] for t in small["trades"])


def test_the_configuration_and_the_costs_are_part_of_the_result() -> None:
    assert scalp_replay_p6.identity(CONFIG) != scalp_replay_p6.identity(ScalpingConfig())
    window = jobs.Window.model_construct(start=NOW, end=NOW + timedelta(hours=1))
    with pytest.raises(runner.RunError) as error:
        scalp_replay_p6.replay(bars_of(market(1, 10)), window, costs(0.05), CONTRACT, CONFIG)
    assert error.value.code == "cost_model_mismatch"


def test_every_decision_is_the_live_rule_on_completed_bars_only() -> None:
    bars = bars_of(market(8, 400))
    window = jobs.Window.model_construct(start=NOW, end=NOW + timedelta(hours=5))
    used = [b for b in bars if b.time + MINUTE <= window.end]
    fives, start = backtest.aggregate_m1(used, "M5")[0], HISTORY
    replay = scalp_replay_p6.ReplayP6(used, fives, backtest.aggregate_m1(used, "H1")[0], start, window, costs(), CONTRACT, CONFIG)
    replay.run()
    expected, older = [], 0
    for k in range(start, len(used)):
        now = used[k].time + MINUTE
        if now + timedelta(minutes=16) > window.end:
            continue
        done = [b for b in fives if b.time + timedelta(minutes=5) <= now][-120:]
        found = EVALUATE(used[k - 119 : k + 1], done, SPREAD, 100.0, CONFIG, v2=True)
        older += found != EVALUATE(used[k - 119 : k + 1], done[:-1], SPREAD, 100.0, CONFIG, v2=True)
        if len({c.side for c in found}) == 1:
            expected += [(c.bar_time, c.strategy, c.side, c.stop_distance, c.target_distance, None) for c in found]
    assert len(expected) >= 20 and replay.decisions == expected
    assert older  # with these prices a bar that comes late would be seen


@pytest.mark.parametrize(("move", "code"), [(0.0, None), (-1.0, "refused:level_lost"), (0.8, "refused:entry_chased")])
def test_the_price_of_the_entry_is_checked(move: float, code: str | None) -> None:
    """The next bar opens where the signal's bar closed, back behind the level, or far beyond it."""
    replay = scalp_replay_p6.ReplayP6(bars_of(market(1, 5)), [], [], 0, jobs.Window.model_construct(start=NOW, end=NOW + timedelta(days=1)),
                                      costs(), CONTRACT, CONFIG)  # fmt: skip
    signal = candidate("x", stop=1.5, target=2.2, level=999.5, close=1000.0)
    replay.book.baselines[schedule.day_key(NOW)] = 10_000.0
    taken = replay.enter(signal, 0, NOW, quote(1000.0 + move, NOW, SPREAD), {}, limit=False)
    assert taken is (code is None) and list(replay.book.skipped) == ([code] if code else [])


def test_a_decision_uses_the_session_fresh_bars_and_the_given_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    config, asked = ScalpingConfig(daily_drawdown_limit=0.05, max_holding_seconds=600), []

    def found(*args: Any, v2: bool = False) -> list[Any]:
        asked.append((args[4], v2))
        return [candidate("breakout", stop=1.5, target=2.2, level=999.5, close=1000.0)]

    monkeypatch.setattr(signals, "evaluate", found)
    bars = bars_of(market(1, 60))
    fives = backtest.aggregate_m1(bars, "M5")[0]

    def decide(now: datetime, m5: list[engine.Bar]) -> scalp_replay_p6.ReplayP6:
        window = jobs.Window.model_construct(start=NOW, end=NOW + timedelta(days=2))
        replay = scalp_replay_p6.ReplayP6(bars, m5, [], HISTORY, window, costs(), CONTRACT, config)
        replay.decide(len(bars) - 1, now)
        return replay

    now = bars[-1].time + MINUTE
    assert len(decide(now, fives).decisions) == 1 and asked == [(config, True)]
    stale = decide(now, fives[:-3])
    assert not stale.decisions and stale.book.skipped == {"m5_stale": 1}
    closing = next(now + k * MINUTE for k in range(1440) if schedule.no_entry(now + k * MINUTE, 600) is not None)
    late = [engine.Bar(closing - timedelta(minutes=5), 1000, 1001, 999, 1000, SPREAD)]
    assert not decide(closing, [*fives, *late]).decisions and len(asked) == 1  # nobody was asked outside the session


def test_a_sell_pays_the_spread_of_its_exit() -> None:
    """Entry and exit in two session buckets with different spreads: before costs only the bid's own move is left."""
    model = engine.SpreadModel.from_session_buckets({b: 20.0 + 15 * k for k, b in enumerate(BUCKETS)}, point=0.01, multiplier=1.0, scenario="base",
                                                    rule="gmt2_gmt3_us_dst", profile_sha256="0" * 64)  # fmt: skip
    dear = engine.Costs(slippage=0.1, commission_per_lot=7.0, spread_model=model)
    bars = [engine.Bar(NOW + k * MINUTE, 1000 + k * 0.001, 1000.01 + k * 0.001, 999.99 + k * 0.001, 1000 + k * 0.001, SPREAD) for k in range(1440)]
    exits = next(k for k in range(1, 1440) if model.at(bars[k].time)[0] != model.at(bars[k - 1].time)[0])
    window = jobs.Window.model_construct(start=NOW, end=NOW + timedelta(days=2))
    for side in ("BUY", "SELL"):
        r = scalp_replay_p6.ReplayP6(bars, [], [], 0, window, dear, CONTRACT, CONFIG)
        at = exits - 1
        r.book.baselines[schedule.day_key(bars[at].time)] = 10_000.0
        spread = r.spread(bars[at].time)
        signal = candidate("breakout", side, stop=5.0, target=7.5, level=bars[at].open - (0.5 if side == "BUY" else -0.5), close=bars[at].open)
        assert r.enter(signal, at, bars[at].time, quote(bars[at].open, bars[at].time, spread), {}, limit=False), r.book.skipped
        (p,) = r.book.open
        assert r.spread(bars[exits].time) != spread
        r.close(p, exits, bars[exits].time, r.exit_side(side, bars[exits].open, r.spread(bars[exits].time)), "time_limit", observed=True)
        moved = (bars[exits].open - bars[at].open) * (1 if side == "BUY" else -1) * 100 * p.volume
        assert scalp_replay_p6.before_costs(r, r.book.closed[0]) == pytest.approx(moved, abs=1e-6)
