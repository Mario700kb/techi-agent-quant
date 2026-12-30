"""Experiment T2 on synthetic ticks: is a quarter minute read right, and does the verdict say what is true? Never market data.

Criteria, written before the first run. Every world has two windows; the verdict is the script's own.

* no effect, or one far below the cost, or only wilder prices after a burst: never GO, and NO-GO in at least 80 % of the worlds;
* an effect of twice the cost, in either direction: GO in at least 80 %, never NO-GO;
* an effect as large as the cost: at most 5 % GO and at most 5 % NO-GO, plus two standard errors;
* an effect that is gone after three seconds, one of the clock alone, a lasting trend, a source that is wide on one side for a while: never GO.

The suite runs one short world a case (160 days, 400 events are enough). ``MAQ_T2_WORLDS=20`` with ``-s`` runs whole worlds under the plan's
own limits and gives the figures of the document; run its cases side by side (``-k``).
"""

from __future__ import annotations

import itertools
import json
import math
import os
import random
import statistics
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.research import multi_asset
from research_engine import engine, factors
from tests.test_tick_order_study import MONTHS, PRICE, store_of, ticks_of
from tools.research import burst_study as t2
from tools.research import tick_order_study as t1

FULL = "MAQ_T2_WORLDS" in os.environ
WORLDS = int(os.environ.get("MAQ_T2_WORLDS", "1"))
DAYS = 270 if FULL else 160  # fewer give less than the 20 blocks an interval needs
SECOND = timedelta(seconds=1)


# --------------------------------------------------------------------------- ticks -> quarter minutes
def by_hand(ticks: list[tuple[datetime, float, float]], at: datetime) -> t2.Step:
    """The definition of the plan, word for word."""
    s = t2.Step(at)
    middle = [(b + a) / 2 for _, b, a in ticks]
    inside = [k for k, t in enumerate(ticks) if at - t2.STEP <= t[0] < at]
    earlier = [k for k, t in enumerate(ticks) if at - 2 * t2.STEP <= t[0] < at - t2.STEP]
    s.ticks = len(inside)
    if inside:
        s.known = middle[inside[-1]]
        if earlier:
            s.move = (middle[inside[-1]] / middle[earlier[-1]] - 1) * 1e4
    for delay, name in ((1, "after"), (3, "after3")):
        k = next((k for k, t in enumerate(ticks) if t[0] >= at + delay * SECOND), None)
        if k is not None and ticks[k][0] <= at + (delay + 10) * SECOND:
            setattr(s, name, middle[k])
            if delay == 1:
                s.half = (ticks[k][2] - ticks[k][1]) / 2
    return s


def test_each_quarter_minute_is_what_the_plan_says() -> None:
    met: Counter[str] = Counter()
    for seed in range(6):
        ticks = ticks_of(seed, datetime(2019, 1, 7, 9, 0, 20, tzinfo=UTC), 1500)
        found = list(t2.steps(ticks, prices=True))
        assert len(found) >= 90 and [s.time for s in found] == [found[0].time + k * t2.STEP for k in range(len(found))]
        for s in found:
            want = by_hand(ticks, s.time)
            assert (s.ticks, s.known, s.after, s.after3) == (want.ticks, want.known, want.after, want.after3)
            assert s.move == pytest.approx(want.move) and s.half == pytest.approx(want.half, nan_ok=True)
            met.update(k for k in ("move", "after", "after3") if getattr(s, k) is None)
    assert set(met) == {"move", "after", "after3"}  # the pauses were met


def test_a_decision_knows_nothing_of_what_follows() -> None:
    start = datetime(2019, 1, 7, 9, 0, tzinfo=UTC)
    ticks, at = ticks_of(3, start, 1200), start + timedelta(minutes=10)
    other = [t if t[0] < at else (t[0], t[1] + 50, t[2] + 90) for t in ticks]

    def known(xs: list[Any]) -> list[Any]:
        return [(s.time, s.ticks, s.move, s.known) for s in t2.steps(xs, prices=True) if s.time <= at]

    assert known(ticks) == known(other)
    blind, full = list(t2.steps(ticks, prices=False)), list(t2.steps(ticks, prices=True))
    assert [(s.after is None, s.after3 is None) for s in blind] == [(s.after is None, s.after3 is None) for s in full]
    assert all(x is None or math.isnan(x) for s in blind for x in (s.after, s.after3))


# --------------------------------------------------------------------------- worlds of quarter minutes
def steps_of(seed: int, *, effect: float = 0.0, brief: float = 0.0, wild: float = 1.0, clock: float = 0.0, trend: float = 0.0, wide: float = 0.0, days: int = DAYS) -> list[t2.Step]:
    """Six London hours a day. What a decision sees (move, ticks) is the noise alone, so the events are known first and carry exactly the planted
    effect. ``effect``: the move of the minute after an event, in units of the cost, with its side; ``brief``: the same, but only an order one
    second after the decision gets it; ``wild``: how much larger the noise of the next five minutes is; ``clock``: bp of 11:30 on every day;
    ``trend``: a drift a step that lasts for weeks; ``wide``: USD by which one side of the source's quote jumps away for 45 seconds, with many ticks,
    while the price itself does nothing."""
    r = random.Random(seed)
    out: list[t2.Step] = []
    noise: list[float] = []
    drift, day, left = 0.0, date(2019, 1, 7), days
    while left:
        day += timedelta(days=1)
        if day.weekday() > 4:
            continue
        left -= 1
        drift = 0.97 * drift + 0.24 * r.gauss(0, trend)
        level = 0.8 * math.exp(r.gauss(0, 0.3))
        first = datetime.combine(day, time(9), tzinfo=factors.LONDON).astimezone(UTC)
        for k in range(1460):
            z = r.gauss(0, 1) * math.exp(r.gauss(0, 0.5))
            noise.append(level * z + drift + (clock / 4 if 600 <= k < 604 else 0.0))
            out.append(t2.Step(first + k * t2.STEP, max(1, round(20 + 12 * abs(z) + r.gauss(0, 4))), level * z, PRICE, PRICE, PRICE, 0.15))
    planted = [0.0] * len(out)
    louder = [1.0] * len(out)
    sides = dict(t2.window(out).every) if effect or brief or wild != 1 else {}
    for i, side in sides.items():
        for k in range(i + 1, min(i + 21, len(out))):
            louder[k] = wild
            if k <= i + 4:
                planted[k] = side * (effect + brief) / 4  # the last event decides where two follow each other
    price = PRICE
    for i, s in enumerate(out):
        cost = 0.49 / PRICE * 1e4
        price *= 1 + (noise[i] * louder[i] + planted[i] * cost) / 1e4
        s.known = s.after = s.after3 = price
        if brief and i in sides:  # three seconds later the whole move has happened
            s.after3 = price * (1 + sides[i] * brief * cost / 1e4)
    if wide:
        left, extra = 0, 0.0
        for i, s in enumerate(out):
            if left:
                left -= 1
            elif r.random() < 0.004:
                left, extra, s.ticks = 3, r.choice((-1, 1)) * wide * r.uniform(0.7, 1.3), s.ticks + 60
            here, before = extra if left else 0.0, s.known or 0.0
            s.known = s.after = s.after3 = before + here / 2
            s.half = 0.15 + abs(here) / 2
            if i:
                s.move = (s.known / (out[i - 1].known or 1.0) - 1) * 1e4
    return out


def judged(seed: int, **world: float) -> dict[str, Any]:
    cost = t1.cost_model()
    units = {name: {str(h): t2.measure(w, h, cost) for h in t2.PLAN["horizons_minutes"]}
             for k, name in enumerate(t2.PLAN["windows"]) for w in (t2.window(steps_of(1000 * k + seed, **world)),)}  # fmt: skip
    return {"units": units, **t2.decide(units)}


@pytest.fixture(autouse=True)
def fewer_draws(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(t1.PLAN, "inference", {**t1.PLAN["inference"], "draws": 2000})
    if not FULL:
        monkeypatch.setitem(t1.PLAN, "enough", {**t1.PLAN["enough"], "events_with_a_control": 400})


CASES: dict[str, tuple[dict[str, float], dict[str, tuple[float, float]]]] = {
    "nothing": ({}, {"GO": (0, 0), "NO-GO": (0.8, 1)}),
    "a quarter of the cost": ({"effect": 0.25}, {"GO": (0, 0), "NO-GO": (0.8, 1)}),
    "only wilder prices after a burst": ({"wild": 2.5}, {"GO": (0, 0), "NO-GO": (0.8, 1)}),
    "twice the cost, it goes on": ({"effect": 2.0}, {"GO": (0.8, 1), "NO-GO": (0, 0)}),
    "twice the cost, it turns back": ({"effect": -2.0}, {"GO": (0.8, 1), "NO-GO": (0, 0)}),
    "gone after three seconds": ({"brief": 2.0}, {"GO": (0, 0)}),
    "the clock alone": ({"clock": 40.0}, {"GO": (0, 0)}),
    "a lasting trend": ({"trend": 0.1}, {"GO": (0, 0)}),
    "one side of the source's quote is wide": ({"wide": 2.0}, {"GO": (0, 0)}),
}


@pytest.mark.parametrize("name", CASES)
def test_the_verdict_says_what_is_true(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    world, limits = CASES[name]
    if world.get("wide"):  # its bursts come in pairs, so a whole world holds fewer than the plan asks for: judged all the same, or the case would prove nothing
        monkeypatch.setitem(t1.PLAN, "enough", {**t1.PLAN["enough"], "events_with_a_control": 400})
    found = [judged(seed, **world) for seed in range(WORLDS)]
    count = Counter(x["verdict"] for x in found)
    one = found[0]["units"]["2018-2019"]["1"]
    print(f"\n{name}: {dict(count)} of {WORLDS} worlds; first one: {one['events']} events, {one['with_a_control']} compared, move {one['move']}, edge {one['edge']}, "
          f"cost {one['cost']}, size {one['size']}")  # fmt: skip
    assert all(u["answers"] for x in found for w in x["units"].values() for u in w.values())
    for verdict, (low, high) in limits.items():
        assert low <= count[verdict] / WORLDS <= high
    if world.get("brief"):
        assert one["continuation"]["after_cost"]["above"] and not one["continuation"]["checks"]["later"]
    if world.get("wide"):  # without the third check every world would be a GO; the trade at the source's own quotes loses
        for x in found:
            back = [u["reversal"] for w in x["units"].values() for u in w.values()]
            assert all(b["after_cost"]["above"] and b["checks"] == {"later": True, "raw": True, "that_feed": False} for b in back)
    if world.get("wild"):  # larger moves lower the break-even and are still no advantage
        assert one["size"]["after_a_burst"] > 1.5 * one["size"]["at_other_times"]
    if world.get("effect", 0) and count["GO"]:
        assert all(g.startswith("continuation" if world["effect"] > 0 else "reversal") for x in found for g in x["go"])


def test_an_effect_as_large_as_the_cost_is_rarely_called_either_way() -> None:
    n = WORLDS
    count = Counter(judged(seed, effect=1.0)["verdict"] for seed in range(n))
    print(f"\nas large as the cost: {dict(count)} of {n} worlds")
    limit = 0.05 + 2 * math.sqrt(0.05 * 0.95 / n)
    assert count["GO"] / n <= limit and count["NO-GO"] / n <= limit


def test_windows_never_touch_and_thresholds_come_from_earlier_sessions() -> None:
    found = steps_of(5, days=40)
    w = t2.window(found)
    for h in (1, 5):
        kept = [i for i, _ in w.events(h)]
        assert kept and all(b - a > 4 * h for a, b in itertools.pairwise(kept))
    sessions = sorted(set(w.view.session))
    assert {w.view.session[i] for i, _ in w.every} <= set(sessions[20:]) and all(a is None for a, d in zip(w.view.atr, w.view.session, strict=True) if d in sessions[:20])
    last = max(s.time.date() for s in found)  # the last day cannot change what an earlier day decided
    changed = [t2.Step(s.time, 999, 99.0, s.known, s.after, s.after3) if s.time.date() == last else s for s in found]
    assert [e for e in w.every if w.view.session[e[0]] < sessions[-1]] == [e for e in t2.window(changed).every if w.view.session[e[0]] < sessions[-1]]


def test_what_is_counted_without_a_price_is_what_the_run_compares() -> None:
    found = steps_of(3, days=100)
    blind = [t2.Step(s.time, s.ticks, s.move, s.known, math.nan, math.nan) for s in found]
    for h in (1, 5):
        w = t2.window(found)
        rows, matched = t2.compared(w, w.usable(h), h, t1.cost_model())
        assert t2.counts(t2.window(blind), h) == {"events": len(w.events(h)), "with_a_price": len(rows), "with_a_control": len(matched.rows)} and matched.rows


def test_an_independent_reading_of_the_plan_gives_the_same_events_and_figures() -> None:
    """By clock times instead of positions, over all hours of the plan and around them, with holes, missing prices and London's change of the clock."""
    r = random.Random(7)
    grid: list[t2.Step] = []
    day, price = date(2019, 2, 11), PRICE
    for _ in range(86):
        day += timedelta(days=1)
        if day.weekday() > 4:
            continue
        t = datetime.combine(day, time(6), tzinfo=factors.LONDON).astimezone(UTC)
        end = time(17, 59) if day.weekday() == 4 else time(20, 40)  # a short day: its last decisions have no exit
        while t.astimezone(factors.LONDON).time() < end:
            hour = t.astimezone(factors.LONDON).hour
            z = r.gauss(0, 1) * math.exp(r.gauss(0, 0.5)) * (1 if 7 <= hour < 20 else 3)  # louder outside: such a decision would be an event
            price *= 1 + z / 1e4
            if r.random() > 0.002:
                s = t2.Step(t, max(0, round(20 + 6 * abs(z) + r.gauss(0, 6))), None if r.random() < 0.01 else z, price)
                near = price * (1 + r.gauss(0, 0.3) / 1e4)
                if r.random() > 0.05:
                    s.after, s.half = near, 0.1 + r.random() / 5
                if r.random() > 0.05:
                    s.after3 = near * (1 + r.gauss(0, 0.3) / 1e4)
                grid.append(s)
            t += t2.STEP
    at, cost = {s.time: s for s in grid}, t1.cost_model()

    def clock(t: datetime) -> tuple[date, int, int]:
        x = t.astimezone(factors.LONDON)
        return x.date(), x.hour, x.minute

    by: dict[date, list[t2.Step]] = defaultdict(list)
    for s in grid:
        if s.move is not None and 7 <= clock(s.time)[1] < 20:
            by[clock(s.time)[0]].append(s)
    ready, events = [], {}
    for k, d in enumerate(days := sorted(by)):
        if k < 20:
            continue
        past = [s for q in days[k - 20 : k] for s in by[q]]
        large, busy = (sorted(xs)[min(len(xs) - 1, int(q * len(xs)))] for xs, q in (([abs(s.move or 0) for s in past], 0.995), ([s.ticks for s in past], 0.9)))
        for s in by[d]:
            ready.append(s)
            if abs(s.move or 0) >= large and s.ticks >= busy:
                events[s.time] = 1 if (s.move or 0) > 0 else -1
    noisy = {clock(t) for t in events}
    w = t2.window(grid)
    for h, late in itertools.product((1, 5), (False, True)):
        ahead = timedelta(minutes=h)

        def move(t: datetime, late: bool = late, ahead: timedelta = ahead) -> float | None:
            a, b = ((None if (x := at.get(q)) is None else x.after3 if late else x.after) for q in (t, t + ahead))
            return None if a is None or b is None else (b - a) / ((at[t].known or 0) * 1e-4)

        kept: list[datetime] = []
        for t in sorted(events):
            if not kept or t > kept[-1] + ahead:
                kept.append(t)
        free: dict[tuple[int, int], list[tuple[date, float]]] = defaultdict(list)
        for s in ready:
            if clock(s.time) not in noisy and (m := move(s.time)) is not None:
                free[clock(s.time)[1:]].append((clock(s.time)[0], m))
        want, paid, raw = {}, [], {1: [], -1: []}
        for t in kept:
            if (m := move(t)) is None:
                continue
            side, known = events[t], (at[t].known or 0) * 1e-4
            paid.append(m * side - (at[t].half + at[t + ahead].half) / known)
            usd = cost.spread_at(engine.Bar(t if side > 0 else t + ahead, 1, 1, 1, 1, 0.0)) + 2 * cost.slippage + cost.commission_price
            for way, of in raw.items():
                of.append(way * side * m - usd / known)
            if len({d for d, _ in free[clock(t)[1:]]}) >= 30:
                want[t] = (side * m, side * (m - statistics.fmean(x for _, x in free[clock(t)[1:]])), usd / known)
        v = w.usable(h, late)
        assert all(a is None or v.bars[i + 1 + t2.positions(h)].time - v.bars[i + 1].time == ahead for i, a in enumerate(v.atr))
        rows, found = t2.compared(w, v, h, cost)
        got = {w.view.bars[x["i"] + 1].time: (x["gross"], x["edge"], x["cost_base"]) for x in found.rows}
        assert len(want) >= 60 and set(got) == set(want) and len(rows) == len(paid)
        assert all(got[t] == pytest.approx(want[t]) for t in want)
        if not late:
            assert t2.counts(w, h) == {"events": len(kept), "with_a_price": len(paid), "with_a_control": len(want)}
            with pytest.MonkeyPatch.context() as patch:
                patch.setitem(t1.PLAN, "enough", {**t1.PLAN["enough"], "events_with_a_control": 1, "share_with_a_control": 0})
                said = t2.measure(w, h, cost)
            assert said["continuation"]["that_feed"] == pytest.approx(statistics.fmean(paid), abs=1e-4)
            for name, way in t2.SIDES.items():
                mean = statistics.fmean(raw[way])
                assert said[name]["raw_after_cost"] == pytest.approx(mean, abs=1e-4) and said[name]["checks"]["raw"] == (mean > 0)


def test_a_go_needs_both_windows_and_every_check_and_a_no_go_every_bound() -> None:
    def unit(above: str = "", below: bool = True, **checks: bool) -> dict[str, Any]:
        return {"answers": True, **{side: {"after_cost": {"above": side == above, "below": below and side != above},
                                           "checks": {"later": True, "raw": True, "that_feed": True, **checks}} for side in t2.SIDES}}  # fmt: skip

    def said(first: dict[str, Any], second: dict[str, Any]) -> tuple[str, list[str]]:
        out = t2.decide({"a": {"1": first, "5": unit()}, "b": {"1": second, "5": unit()}})
        return out["verdict"], out["go"]

    yes = unit("continuation")
    assert said(yes, yes) == ("GO", ["continuation 1 min"]) and said(unit(), unit()) == ("NO-GO", [])
    assert said(yes, unit()) == said(yes, unit("reversal")) == ("INCONCLUSIVE", [])  # one window, or the other way in the second
    for check in ("later", "raw", "that_feed"):
        assert said(yes, unit("continuation", **{check: False}))[0] == "INCONCLUSIVE"
    assert said(unit(), {**unit(), "answers": False})[0] == said(yes, {**yes, "answers": False})[0] == "INCONCLUSIVE"
    one_sided = unit()
    one_sided["reversal"]["after_cost"]["below"] = False
    assert said(unit(), one_sided)[0] == "INCONCLUSIVE"


def test_too_few_events_give_no_verdict() -> None:
    few = t2.measure(t2.window(steps_of(1, days=60)), 5, t1.cost_model())
    assert not few["answers"] and "edge" not in few
    assert t2.decide({"a": {"1": few, "5": few}, "b": {"1": few, "5": few}})["verdict"] == "INCONCLUSIVE"


# --------------------------------------------------------------------------- the plan and the one run
def test_a_plan_is_sealed_without_a_later_price_and_runs_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setitem(t2.PLAN, "windows", MONTHS)
    monkeypatch.setattr(multi_asset, "uncounted", lambda _: [])
    store, marks = store_of(tmp_path / "store"), tmp_path / "marks"
    marks.mkdir()
    inputs, windows = t2.load(store, False, workers=1)
    assert all(math.isnan(b.open) for w in windows.values() for v in (w.view, w.late) for b in v.bars)  # no price after a decision was looked at
    plan = t2.build_plan(inputs, windows)
    sha = t2.plan_sha256(plan)
    assert plan["trials"] == {"n_sel": 4, "n_raw": 4} and len(plan["cost_usd_at_utc_hour"]) == 48
    out = tmp_path / "result.json"
    with pytest.raises(t2.Refused, match=sha):
        t2.run(store, out, "0" * 64, marks=marks)
    with pytest.raises(t2.Refused, match="too few events"):  # a plan that cannot answer does not use the one run up
        t2.run(store, out, sha, marks=marks)
    assert not list(marks.iterdir()) and not list(store.glob("*.jsonl"))
    monkeypatch.setitem(t1.PLAN, "enough", {**t1.PLAN["enough"], "events_with_a_control": 0, "share_with_a_price": 0, "share_with_a_control": 0})
    monkeypatch.setattr(factors, "MIN_CONTROL_DAYS", 3)
    monkeypatch.setitem(t2.RULE, "largest", 0.9)
    monkeypatch.setitem(t2.RULE, "busiest", 0.5)
    sha = t2.plan_sha256(t2.build_plan(*t2.load(store, False, workers=1)))
    assert sha != t2.plan_sha256(plan)
    monkeypatch.setattr(multi_asset, "uncounted", lambda _: ["other.started.jsonl"])
    with pytest.raises(t2.Refused, match="no line in the ledger"):
        t2.run(store, out, sha, marks=marks)
    monkeypatch.setattr(multi_asset, "uncounted", lambda _: [])
    done = t2.run(store, out, sha, marks=marks)
    assert json.loads(out.read_text())["plan_sha256"] == sha and done["verdict"] in t2.PLAN["verdict"]
    notes = [json.loads(x) for x in next(marks.iterdir()).read_text().splitlines()]
    assert [n["event"] for n in notes] == ["started", "finished"] and f"{PRICE:.0f}." not in capsys.readouterr().out
    (elsewhere := tmp_path / "another_checkout").mkdir()
    for place in (marks, elsewhere):
        with pytest.raises(t2.Refused, match="already started"):
            t2.run(store, tmp_path / "again.json", sha, marks=place)


def test_the_plan_reads_development_ticks_only() -> None:
    months = [m for w in t2.PLAN["windows"].values() for m in w]
    assert len(months) == 36 and min(months) == "2018-12" and max(months) == "2021-11" and t2.PLAN["horizons_minutes"] == [1, 5]
    assert [t2.positions(h) for h in (1, 5)] == [4, 20]
