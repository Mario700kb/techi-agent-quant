"""Does the code that judges an edge study judge right? Synthetic worlds with a known truth, never market data.

Defects L1 to L4 of ``docs/phase-3/SF_EDGE_DISCOVERY_1.md`` (recommendation edd8bf82, AQ #38). Criteria, written before the first run:

* no effect: at most 5 % of the worlds are "found" at p <= 0.05, plus two standard errors of the number of worlds;
* a planted effect that a perfect test would find in at least 95 % of the worlds is found in at least 80 %;
* what has no control is never compared with zero: it gives no answer (p = 1, INCONCLUSIVE), not a verdict.

The criteria are judged on ``MAQ_JUDGE_WORLDS=400`` with ``-s``: the figures of the document. The suite runs 60 worlds a case, where a right test passes the
first limit by chance once in twenty cases: there the limit is four standard errors, which only a gross defect breaks (L1 to L3, not a small L4).
"""

from __future__ import annotations

import math
import os
import random
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from maq_api.factory.spec import StrategySpec
from maq_api.research import cross_market, multi_asset
from research_engine import engine, factors, market, market_run, multi_asset_study

from .test_multi_asset import RULE, SMALL, of, record, session_bars  # noqa: F401  (record: every test has its own empty one)

WORLDS = int(os.environ.get("MAQ_JUDGE_WORLDS", "60"))
PROTOCOL = {**factors.PROTOCOL_DEFAULTS, "bootstrap": {**factors.PROTOCOL_DEFAULTS["bootstrap"], "draws": 200}}
FREE = {name: factors.CostModel(lambda bar: 0.0, 0.0, 0.0) for name in ("base", "combined_stress")}
BP = 1e-4
SD = 8 * BP  # one hour
HOUR = 10


def heavy(r: random.Random) -> float:
    return r.gauss(0, 1) / math.sqrt(max(0.3, r.gammavariate(2.5, 0.4)))


def world(seed: int, *, days: int = 300, step: int = 60, share: float = 1.0, minute: int = 0, every_day: float = 0.0, on_events: float = 0.0,
          wild: float = 1.0) -> tuple[list[engine.Bar], list[int], list[int]]:  # fmt: skip
    """Bars with heavy tails and a volatility that drifts from day to day; ``every_day`` and ``on_events`` are the planted moves of the bar
    at 10:``minute`` London. Returns the bars, the index of that bar on every day, and on the event days."""
    r = random.Random(seed)
    bars: list[engine.Bar] = []
    at: list[int] = []
    events: list[int] = []
    price, level, k = 2000.0, 0.0, 0
    day = datetime(2010, 1, 4, tzinfo=UTC)
    zone = factors.LONDON
    while k < days:
        if day.weekday() < 5:
            level = 0.95 * level + r.gauss(0, 0.12)
            sd, event, k = SD * math.exp(level) * math.sqrt(step / 60), r.random() < share, k + 1
            shift = int((day.replace(hour=12).astimezone(zone).utcoffset() or timedelta(0)).total_seconds() // 60)
            for m in range(0, 21 * 60, step):
                hit = m + shift == HOUR * 60 + minute
                move = heavy(r) * sd * (wild if hit and event else 1.0) + (every_day + (on_events if event else 0.0) if hit else 0.0)
                if hit and len(bars) > 60:
                    at.append(len(bars))
                    if event:
                        events.append(len(bars))
                close = price * math.exp(move)
                bars.append(engine.Bar(day + timedelta(minutes=m), price, max(price, close) * (1 + 0.3 * sd), min(price, close) * (1 - 0.3 * sd), close, 0.0))
                price = close
        day += timedelta(days=1)
    return bars, at, events


def judged(bars: list[engine.Bar], events: list[factors.Event], h: int = 1) -> dict[str, Any]:
    return factors.evaluate(factors.view(bars), "F02_synthetic", events, h, 0, len(bars), FREE, PROTOCOL)


def share_found(name: str, make: Any, h: int = 1) -> float:
    rows = [judged(*make(seed), h) for seed in range(WORLDS)]
    found = sum(r["p"] <= 0.05 for r in rows) / WORLDS
    print(f"\n{name}: p <= 0.05 in {found:.1%} of {WORLDS} worlds, p <= 0.01 in {sum(r['p'] <= 0.01 for r in rows) / WORLDS:.1%}; control {rows[0]['control']}")
    return found


ALLOWED = 0.05 + (2 if WORLDS >= 400 else 4) * math.sqrt(0.05 * 0.95 / WORLDS)


def bought(**kinds: Any) -> Any:
    """Buy the bar at the hour, on the event days."""

    def make(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
        bars, _, events = world(seed, **kinds)
        return bars, [(i - 1, 1) for i in events]

    return make


NOTHING: dict[str, dict[str, Any]] = {
    "L2 the hour of every day": {},
    "L2 90 % of the days": {"days": 400, "share": 0.9},
    "L2 80 % of the days": {"share": 0.8},
    "L3 M15, the quarter moves every day": {"days": 170, "step": 15, "share": 0.7, "minute": 30, "every_day": 2 * BP},
    "L3 M15, a quarter of every day": {"days": 150, "step": 15, "minute": 30},
    "L4 10 % of the days": {"days": 1150, "share": 0.1},
    "L4 20 % of the days": {"days": 600, "share": 0.2},
    "L4 50 % of the days": {"share": 0.5},
    "L4 wild event days": {"days": 600, "share": 0.2, "wild": 2.5},
    "L4 the hour moves every day": {"days": 600, "share": 0.2, "every_day": 3 * BP},
}


@pytest.mark.parametrize("name", NOTHING)
def test_nothing_is_found_where_nothing_is(name: str) -> None:
    assert share_found(name, bought(**NOTHING[name])) <= ALLOWED


#: sd 8 bp, heavy tails (about 11 bp): the size gives a perfect test at least 95 %
PLANTED: dict[str, dict[str, Any]] = {
    "L2 a true hour of every day": {"every_day": 3 * BP},
    "L3 a true quarter of every day": {"days": 150, "step": 15, "minute": 30, "every_day": 2.5 * BP},
    "L4 a true event on 20 % of the days": {"days": 600, "share": 0.2, "on_events": 5 * BP},
    "L4 a true event on 50 % of the days": {"share": 0.5, "on_events": 5 * BP},
}


@pytest.mark.parametrize("name", PLANTED)
def test_a_planted_effect_is_found(name: str) -> None:
    assert share_found(name, bought(**PLANTED[name])) >= 0.8


def after_a_weak_morning(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
    """Every day but the few after a strong morning: the price chose the days, so the hours before the event are no control for it."""
    bars, at, _ = world(seed, days=350, share=0.0)
    risen = sorted((math.log(bars[i].open / bars[i - 10].open), i) for i in at)
    return bars, [(i - 1, 1) for i in sorted(i for _, i in risen[: int(0.92 * len(risen))])]


def nearly_every_day(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
    """The hour moves on every day and the event, there on 95 % of them, adds nothing: that is no answer about the event."""
    bars, _, events = world(seed, days=400, share=0.95, every_day=3 * BP)
    return bars, [(i - 1, 1) for i in events]


def falls_shake_the_market(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
    """A sell at 16:00 of every day from the first bar with an ATR. Falls are larger than rises, so they raise the ATR: a control in units
    of the ATR at the event would shrink the falls of its own morning."""
    bars, _, _ = world(seed, days=350, share=0.0)
    r = random.Random(seed + 991)
    out, price, events = [], bars[0].open, []
    for i, b in enumerate(bars):
        close = price * math.exp(SD * (1 - r.expovariate(1.0)))
        out.append(engine.Bar(b.time, price, max(price, close) * 1.0002, min(price, close) * 0.9998, close, 0.0))
        price = close
        if i > 13 and factors.view([b]).london[0].hour == 16:
            events.append((i - 1, -1))
    return out, events


def lasting(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
    """A drift that lasts for weeks and, apart from it, a side that lasts for weeks: they agree by chance, for weeks."""
    bars, at, _ = world(seed, days=700, share=0.0)
    r = random.Random(seed + 77)
    drift = side = 0.0
    out, price, events, starts = [], bars[0].open, [], set(at)
    today = None
    for i, b in enumerate(bars):
        if b.time.date() != today:
            today, drift, side = b.time.date(), 0.95 * drift + r.gauss(0, 0.31), 0.95 * side + r.gauss(0, 0.31)
        close = price * b.close / b.open * math.exp(0.3 * SD * drift)
        out.append(engine.Bar(b.time, price, max(price, close) * 1.0002, min(price, close) * 0.9998, close, 0.0))
        price = close
        if i in starts and r.random() < 0.25:
            events.append((i - 1, 1 if side > 0 else -1))
    return out, events


@pytest.mark.parametrize(("make", "h"), [(after_a_weak_morning, 4), (after_a_weak_morning, 8), (nearly_every_day, 1), (lasting, 4),
                                         (falls_shake_the_market, 4)])  # fmt: skip
def test_what_an_independent_review_broke_first(make: Any, h: int) -> None:
    assert share_found(f"review: {make.__name__}, {h} bars", make, h) <= ALLOWED


def test_an_event_without_a_control_still_pays_its_costs() -> None:
    """Ten hours with a small effect and a control, and one hour of every day that loses and has none: the net counts all of them."""
    bars, at, _ = world(5, days=400)
    r = random.Random(5)
    shift, events = dict[int, float](), []
    for i in at:
        for k in range(-3, 6):
            if r.random() < 0.5:
                shift[i + k] = 2 * BP
                events.append((i + k - 1, 1))
        side = r.choice((1, -1))
        shift[i + 7] = -15 * BP * side
        events.append((i + 6, side))
    out, price = [], bars[0].open
    for i, b in enumerate(bars):
        close = price * b.close / b.open * math.exp(shift.get(i, 0.0))
        out.append(engine.Bar(b.time, price, max(price, close) * 1.0002, min(price, close) * 0.9998, close, 0.0))
        price = close
    row = judged(out, sorted(events))
    all_of_them = factors.outcomes(factors.view(out), sorted(events), 1, 0, len(out), FREE)
    assert row["control"]["none"] == sum(1 for i, _ in {(r["i"], 0) for r in all_of_them} if i + 1 in {k + 7 for k in at})
    assert row["n_events"] == len(all_of_them) and row["edge"] > 0 > row["net_combined_stress"]


def overlapping(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
    """Four signals in a row on one side, each held eight hours: one move counted four times, on a day without an edge."""
    bars, _, events = world(seed, days=360, share=0.35)
    r = random.Random(seed)
    return bars, [(i - 1 + k, side) for i in events for side in (r.choice((1, -1)),) for k in range(4)]


def following(seed: int) -> tuple[list[engine.Bar], list[factors.Event]]:
    """The side of every signal is the move of the bar before it: it depends on the price, as a real rule does."""
    bars, at, _ = world(seed, share=0.0)
    return bars, [(i + k, 1 if bars[i + k].close > bars[i + k].open else -1) for i in at for k in (0, 3) if i % 3]


@pytest.mark.parametrize(("make", "h"), [(overlapping, 8), (following, 4)])
def test_overlapping_signals_are_not_many_proofs(make: Any, h: int) -> None:
    assert share_found(f"overlap: {make.__name__}", make, h) <= ALLOWED


def test_a_repeated_signal_adds_no_evidence() -> None:
    """Independence: the same trade written five times is one observation, in the error and in the effective sample."""
    r = random.Random(4)
    days = [date(2010, 1, 4) + timedelta(days=k) for k in range(200)]
    xs = [r.gauss(0.1, 1.0) for _ in days]
    five, their_days = [x for x in xs for _ in range(5)], [d for d in days for _ in range(5)]
    assert factors.cluster_p(five, their_days) == pytest.approx(factors.cluster_p(xs, days))
    assert factors.n_eff(five, their_days)["n_eff"] == pytest.approx(factors.n_eff(xs, days)["n_eff"])


def test_an_event_without_a_control_gives_no_answer() -> None:
    """Every day, but the side depends on the price: neither the same hour of other days nor the rest of the day is a control."""
    bars, at, _ = world(1)
    either = [(i - 1, 1 if bars[i - 1].close > bars[i - 1].open else -1) for i in at]
    row = judged(bars, either)
    assert row["control"] == {"clock": 0, "rest_of_day": 0, "none": len(at)} and row["p"] == 1.0 and not row["controlled"]
    assert factors.classify({"d": [row]}, PROTOCOL)["factors"]["F02_synthetic"]["class"] == "INCONCLUSIVE"
    # most have a control, a third has none: the row still gives no answer
    r = random.Random(1)
    late = [(i + 2, r.choice((1, -1))) for i in at if r.random() < 0.6 for _ in (0,)]
    mixed = judged(bars, sorted([*either, *late]))
    assert mixed["control"]["none"] == len(at) and mixed["control"]["clock"] > 100 and mixed["p"] == 1.0 and not mixed["controlled"]


def test_few_event_days_stay_insufficient_whatever_the_control_holds() -> None:
    """Twenty blocks of five sessions WITH an event: the control's sessions never fill them."""
    row = judged(*bought(share=0.2, on_events=50 * BP)(1))
    assert row["n_days"] < 96 and row["control"]["clock"] == row["n_events"] and row["p"] == 1.0 and row["edge_ci_low"] is None


def test_the_control_moves_the_error_and_never_the_mean() -> None:
    bars, _, events = world(3, share=0.4)
    v, chosen = factors.view(bars), [(i - 1, 1) for i in events]
    rows = factors.outcomes(v, chosen, 1, 0, len(bars), FREE)
    found = factors.compare(v, rows, 1, 0, len(bars), {i for i, _ in chosen})
    assert found.basis == {"clock": len(rows), "rest_of_day": 0, "none": 0} and abs(sum(found.control_error.values())) < 1e-9
    free = [i for i, t in enumerate(v.london) if t.hour == HOUR - 1 and v.atr[i] and i + 1 not in events and i < len(bars) - 2]
    usual = sum((bars[i + 2].open - bars[i + 1].open) / v.atr[i] for i in free) / len(free)  # type: ignore[operator]
    assert found.edges == pytest.approx([r["gross"] - usual for r in rows])
    days = [r["day"] for r in found.rows]
    assert factors.cluster_p(found.edges, days, found.control_error) != factors.cluster_p(found.edges, days)


def test_many_looks_at_nothing_are_corrected() -> None:
    """The whole frozen catalog on two spans without an edge: 72 looks, and Benjamini-Hochberg at 10 % over all of them."""
    worlds = max(6, WORLDS // 10)
    any_found = promising = 0
    for seed in range(worlds):
        spans = {}
        for name, k in (("a", 0), ("b", 1)):
            bars, _, _ = world(10_000 + 2 * seed + k, days=170)
            spans[name] = factors.study(bars, window_start=bars[1100].time, window_end=bars[-1].time, cost=FREE, protocol=PROTOCOL)["rows"]
        out = factors.classify(spans, PROTOCOL)
        assert out["rows_tested"] == 72
        any_found += any(f["bh_discoveries"] for f in out["factors"].values())
        promising += any(f["class"] == "PROMISING_EXPLORATORY" for f in out["factors"].values())
    print(f"\nmany looks: {any_found} of {worlds} worlds with a discovery, {promising} promising")
    assert promising == 0 and any_found / worlds <= 0.10 + 2 * math.sqrt(0.09 / worlds)


# ------------------------------------------------------------------------------------------------ L1: a rule that is an hour
NEW_YORK = ZoneInfo("America/New_York")


def moved(bars: list[engine.Bar], every_day: float, r: random.Random | None = None, wild: float = 1.0) -> list[engine.Bar]:
    """The same bars with ``every_day`` more in the bar at 10:00 New York (and, with ``r``, other moves of the same size)."""
    out, price = [], bars[0].open
    for b in bars:
        x = math.log(b.close / b.open) if r is None else heavy(r) * SD
        x = x * wild + every_day if b.time.astimezone(NEW_YORK).hour == HOUR else x
        close = price * math.exp(x)
        out.append(engine.Bar(b.time, price, max(price, close) * 1.0002, min(price, close) * 0.9998, close, 0.0))
        price = close
    return out


def hourly_buys(bars: list[engine.Bar], zone: ZoneInfo = NEW_YORK, late: int = -1, hold: int = 1, hour: int = HOUR) -> list[market_run.Row]:
    """Buys of the bar at 10:00 of ``zone`` (the trade number ``late`` one bar later), one lot, a stop nothing reaches: the result without the market's own move as in ``rows_of``."""
    drift = (bars[-1].close - bars[0].open) / len(bars)
    rows = []
    for at, first in enumerate(bars[: -1 - hold]):
        t = first.time.astimezone(zone)
        if t.hour == hour and at > 20 and bars[at + hold].time - first.time == timedelta(hours=hold):
            i = at + (len(rows) == late)
            b, x = bars[i], bars[i + hold]
            trade = engine.Trade("buy", i - 1, i, b.time.isoformat(), b.open, 1.0, b.open - 30, None, i + hold, x.time.isoformat(), x.open, "time")
            trade.gross = trade.net = x.open - b.open
            rows.append(market_run.Row(trade, 30.0, trade.net / 30, (trade.net - hold * drift) / 30, t.date()))
    return rows


def beaten(bars: list[engine.Bar], m: market.Market, other_hours: bool) -> tuple[float, float]:
    """The two questions ``cross_market`` asks of the doubles: the share of seeded sets, and the lead with a day as one draw."""
    rows, free = hourly_buys(bars), engine.Costs()
    made = market_run.doubles(rows, bars, 0, m, free, other_hours)
    lead = [rows[k].net_r - (sum(gross) / len(gross) - cost) for k, (gross, cost) in made.items()]
    assert len(made) >= 0.8 * len(rows)
    one = market_run.control(rows, bars, 0, m, free, 100, made=made, other_hours=other_hours)
    return one["p"], cross_market._clustered(lead, [rows[k].day.isoformat() for k in made])["p"]


@pytest.mark.parametrize(("name", "every_day", "low", "high", "wild", "days"), [
    ("L1 no effect", 0.0, 0.0, ALLOWED, 1.0, 350), ("L1 a true hour", 3 * BP, 0.8, 1.0, 1.0, 350),
    ("L1 no effect, an hour 2.5 times as wild", 0.0, 0.0, ALLOWED, 2.5, 350), ("L1 no effect, three years", 0.0, 0.0, ALLOWED, 1.0, 1095)])  # fmt: skip
def test_an_hour_is_compared_with_the_other_hours(name: str, every_day: float, low: float, high: float, wild: float, days: int) -> None:
    m = of("US500")
    grid = session_bars(m, date(2016, 1, 4), days, 60)
    found = [beaten(moved(grid, every_day, random.Random(seed), wild), m, True) for seed in range(WORLDS)]
    shares = [sum(p[k] <= 0.05 for p in found) / WORLDS for k in (0, 1)]
    print(f"\n{name}: seeded sets {shares[0]:.1%}, lead {shares[1]:.1%} of {WORLDS} worlds")
    assert all(low <= x <= high for x in shares)
    if every_day:  # the defect: against its own hour the same effect is never seen
        same = [beaten(moved(grid, every_day, random.Random(seed)), m, False) for seed in range(20)]
        assert sum(p[1] <= 0.05 for p in same) <= 3


def test_a_rule_that_leaves_days_out_is_not_an_hour() -> None:
    m = of("US500")
    bars = moved(session_bars(m, date(2019, 1, 7), 200, 60), 0.0, random.Random(1))
    rows = hourly_buys(bars)
    assert len(market_run.doubles(rows, bars, 0, m, engine.Costs(), True)) == len(rows)
    some = [x for k, x in enumerate(rows) if k % 3]
    assert market_run.doubles(some, bars, 0, m, engine.Costs(), True) == {} and market_run.control(some, bars, 0, m, engine.Costs(), 10, other_hours=True)["p"] is None


def test_an_hour_is_known_on_the_clock_of_its_rule_and_survives_one_late_entry() -> None:
    m = of("US500")
    bars = moved(session_bars(m, date(2019, 1, 7), 365, 60), 0.0, random.Random(1))
    for zone, late in ((ZoneInfo("Europe/London"), -1), (ZoneInfo("UTC"), -1), (NEW_YORK, 100)):
        rows = hourly_buys(bars, zone, late)
        assert len(rows) > 200 and len(market_run.doubles(rows, bars, 0, m, engine.Costs(), True)) >= len(rows) - 5
    # one trade on every day, but the price picks the hour: that is no time of day
    r, at = random.Random(2), [k.trade.entry_index for k in hourly_buys(bars)]
    clock = [lambda i: (bars[i].time.weekday(), bars[i].time.hour)]
    assert market_run.is_an_hour(at, bars, [lambda i: (0, bars[i].time.astimezone(NEW_YORK).hour)])
    assert not market_run.is_an_hour([i + r.randrange(4) for i in at], bars, clock)


def test_long_windows_share_their_hours() -> None:
    """Eight hours held: the doubles of a weekday overlap, and without their common error 12 % of the worlds had an effect that is none."""
    m, free = of("US500"), engine.Costs()
    grid = session_bars(m, date(2016, 1, 4), 350, 60)
    found = [market_run.control(hourly_buys(b, hold=8, hour=3), b, 0, m, free, 100, other_hours=True)["p"] <= 0.05
             for seed in range(WORLDS) for b in (moved(grid, 0.0, random.Random(seed)),)]  # fmt: skip
    print(f"\nL1 no effect, 8 hours held: {sum(found) / WORLDS:.1%} of {WORLDS} worlds")
    assert sum(found) / WORLDS <= ALLOWED


def spread_costs(m: market.Market, usual: float, at_ten: float | None = None, slippage: float = 0.0) -> engine.Costs:
    """A flat spread, and another one at 17:00 of the server, which is 10:00 New York."""
    hours = {**dict.fromkeys(range(24), (usual, usual)), 17: (at_ten or usual, at_ten or usual)}
    shut, opens = m.daily_break()
    model = engine.SpreadModel(rule=RULE, scenario="base", kind="bucket_p50", value=None, hours=hours, pre_break=(0, 0, 0.0), post_open=(0, 0, 0.0),
                               close_minute=shut, open_minute=opens, profile_sha256="b" * 64)  # fmt: skip
    return engine.Costs(spread_model=model, slippage=slippage, margin_leverage=m.instrument.margin_leverage)


def test_a_spread_that_changes_with_the_hour_is_no_lead() -> None:
    """The middle never moves; the spread is wide at 10:00 New York. From bid to bid a buy seems to gain what its own spread took."""
    m = of("US500")
    grid = session_bars(m, date(2019, 1, 7), 60, 60)
    costs = spread_costs(m, 0.4, 4.0)
    bars = [engine.Bar(b.time, x, x + 5, x - 5, x, 0.0) for b in grid for x in (2900 - engine.bar_spread(b, costs) / 2,)]
    rows = hourly_buys(bars)
    for r in rows:
        t = r.trade
        t.net = bars[t.exit_index or 0].open - bars[t.entry_index].open - engine.fill_spread(bars, t.entry_index, costs)
    for other in (True, False):
        made = market_run.doubles(rows, bars, 0, m, costs, other)
        assert len(made) > 30 and max(abs(rows[k].trade.net / 30 - (sum(g) / len(g) - c)) for k, (g, c) in made.items()) < 1e-9
    bid = [bars[r.trade.exit_index or 0].open - bars[r.trade.entry_index].open for r in rows]
    assert min(bid) == pytest.approx(1.8)  # what a measurement from bid to bid would have called an effect


def fixed_hour(symbol: str) -> StrategySpec:
    return multi_asset_study._spec(
        symbol, "H1", "FIXED-HOUR", indicators={"atr14": {"kind": "atr", "period": 14}},
        entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": 0.0}]}],
        exits={"atr": "atr14", "stop_loss_atr": 20.0, "at_time": {"clock": "new_york", "time": "11:00"}},
        filters={"time_window": [{"clock": "new_york", "start": "10:00", "end": "11:00"}]})  # fmt: skip


def whole_path(every_day: float, kind: str = "currency_hours", other_hours: bool = True) -> dict[str, Any]:
    windows = {"win1": ("2019-02-18T00:00:00+00:00", "2019-07-01T00:00:00+00:00"), "win2": ("2019-07-01T00:00:00+00:00", "2019-11-20T00:00:00+00:00")}
    results, units, inputs = [], [], {}
    for seed, symbol in enumerate(("US500", "XTIUSD")):
        m, spec = of(symbol), fixed_hour(symbol)
        bars = moved(session_bars(m, date(2019, 2, 18), 280, 60, seed + 3), every_day)
        units.append({"mechanism": "hour", "instrument": symbol, "timeframe": "H1", "strategy_version": spec.version_id(), "windows": list(windows)})
        inputs[symbol] = dict.fromkeys(windows, SMALL)
        for a, z in windows.values():
            for scenario, k in (("base", 1), ("stress", 2)):
                costs = spread_costs(m, m.instrument.spread.value * k, slippage=m.instrument.slippage.value * k)
                body = market_run.simulate(spec, market_run.Read(bars, 60, "c" * 64, {}), m, costs, (datetime.fromisoformat(a), datetime.fromisoformat(z)),
                                           "home_market_full_days", other_hours=other_hours)  # fmt: skip
                results.append({"instrument": symbol, "strategy_version": spec.version_id(), "window": [a, z], "scenario": scenario, "timeframe": "H1", **body})
    plan = multi_asset.template("hour-test", [{"id": "hour", "kind": kind, "why": "test"}], units, windows, ["base", "stress"], {"go": "x", "no_go": "y"},
                                market_run.engine_sha256(), inputs, days="home_market_full_days")  # fmt: skip
    r = random.Random(2)
    returns = {s: {date(2019, 1, 1) + timedelta(days=k): r.gauss(0, 0.01) for k in range(200)} for s in ("US500", "XTIUSD")}
    with tempfile.TemporaryDirectory() as folder:
        sha, marks = multi_asset.plan_sha256(plan), Path(folder)
        multi_asset.open_run(plan, authorization=sha, marks=marks, engine_sha256=market_run.engine_sha256())
        for x in results:
            x["plan_sha256"] = sha
            x["sha256"] = multi_asset.result_sha256(x)
            multi_asset.record_result(x, marks)
        return cross_market.study(plan, results, returns, marks)


def test_the_whole_path_shows_a_true_hour_and_no_other() -> None:
    true, none = whole_path(12 * BP), whole_path(0.0)
    assert true["mechanisms"][0]["class"] in ("works_in_several", "works_together") and all(c["above_random"] for c in true["cells"])
    assert none["mechanisms"][0]["class"] == "not_shown"
    # the wrong control is refused in both directions, never read
    for kind, other in (("currency_hours", False), ("trend", True)):
        with pytest.raises(cross_market.StudyIncomplete, match="other hours"):
            whole_path(0.0, kind, other)
    assert whole_path(12 * BP, "trend", False)["mechanisms"][0]["class"] == "not_shown"  # as an ordinary rule it is only its hour
