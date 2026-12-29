"""Experiment T1 on synthetic ticks: does the script read the minute right, and does its verdict say what is true? Never market data.

Criteria, written before the first run. Every world has two windows; the verdict is the script's own.

* no effect, or one far below the cost: never GO, and NO-GO in at least 80 % of the worlds;
* an effect of twice the cost, in either direction: GO in at least 80 %, never NO-GO;
* an effect as large as the cost: at most 5 % GO and at most 5 % NO-GO, plus two standard errors;
* an effect of the candle alone, of the clock alone or of a lasting trend: never GO.

The suite runs a few worlds a case; ``MAQ_T1_WORLDS=100`` with ``-s`` gives the figures of the document.
"""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import math
import os
import random
import zipfile
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import market_research
from research_engine import factors
from tools.research import tick_order_study as t1

WORLDS = int(os.environ.get("MAQ_T1_WORLDS", "3"))
SECOND = timedelta(seconds=1)
PRICE = 1300.0


# --------------------------------------------------------------------------- ticks -> minutes
def ticks_of(seed: int, start: datetime, seconds: int) -> list[tuple[datetime, float, float]]:
    r, out, now, bid = random.Random(seed), [], start, PRICE
    while now < start + seconds * SECOND:
        now += timedelta(milliseconds=r.choice((0, 40, 300, 900, 2500, 2500, 70_000 if r.random() < 0.02 else 10)))
        bid += r.choice((-0.02, 0.0, 0.0, 0.02))
        out.append((now, bid, bid + r.choice((0.2, 0.3, 0.5))))
    return out


def by_hand(ticks: list[tuple[datetime, float, float]], at: datetime) -> t1.Minute:
    """The definition of the plan, word for word."""
    m = t1.Minute(at)
    minute = timedelta(minutes=1)
    inside = [k for k, t in enumerate(ticks) if at - minute <= t[0] < at]
    earlier = [k for k, t in enumerate(ticks) if at - 2 * minute <= t[0] < at - minute]
    for k in inside:
        if k:
            m.up += ticks[k][1] > ticks[k - 1][1]
            m.down += ticks[k][1] < ticks[k - 1][1]
    if inside:
        m.known = (ticks[inside[-1]][1] + ticks[inside[-1]][2]) / 2
        if earlier:
            m.own = (ticks[inside[-1]][1] / ticks[earlier[-1]][1] - 1) * 1e4
    then = next((t for t in ticks if t[0] >= at + SECOND), None)
    if then and then[0] <= at + 11 * SECOND:
        m.later = (then[1] + then[2]) / 2
    return m


def test_each_minute_is_what_the_plan_says() -> None:
    start = datetime(2019, 1, 7, 9, 0, 30, tzinfo=UTC)
    for seed in range(6):
        ticks = ticks_of(seed, start, 1500)
        found = list(t1.minutes(ticks, prices=True))
        assert len(found) >= 24 and [m.time for m in found] == [found[0].time + timedelta(minutes=k) for k in range(len(found))]
        for m in found:
            want = by_hand(ticks, m.time)
            assert (m.up, m.down, m.later) == (want.up, want.down, want.later) and m.own == pytest.approx(want.own) and m.known == want.known
    assert any(m.later is None for m in found) or any(m.own is None for m in found)  # the pauses were met


def test_a_decision_knows_nothing_of_what_follows() -> None:
    start = datetime(2019, 1, 7, 9, 0, tzinfo=UTC)
    ticks = ticks_of(3, start, 1200)
    at = start + timedelta(minutes=10)
    other = [t if t[0] < at else (t[0], t[1] + 50, t[2] + 90) for t in ticks]

    def known(xs: list[Any]) -> list[Any]:
        return [(m.time, m.up, m.down, m.own, m.known) for m in t1.minutes(xs, prices=True) if m.time <= at]

    assert known(ticks) == known(other)
    blind = list(t1.minutes(ticks, prices=False))
    assert [m.later is None for m in blind] == [m.later is None for m in t1.minutes(ticks, prices=True)] and all(m.later is None or math.isnan(m.later) for m in blind)


# --------------------------------------------------------------------------- worlds of minutes
def minutes_of(seed: int, *, effect: float = 0.0, candle: float = 0.0, clock: float = 0.0, trend: float = 0.0, days: int = 270) -> list[t1.Minute]:
    """Two London hours a day. The balance follows the noise of the minute's own move by half. ``effect``, ``candle``: what the next minute does
    after an event or after a large own move (below 12 bp, so that it never feeds itself), in units of the cost at that price; ``clock``: the bp of 10:30 on every day; ``trend``: a drift a
    minute that lasts for weeks. The balance never reads the price, so the events are known first and carry exactly the planted effect."""
    r = random.Random(seed)
    out: list[t1.Minute] = []
    moves: list[float] = []  # the noise of the minute after each decision
    drift, before, day, left = 0.0, 0.0, date(2019, 1, 7), days
    while left:
        day += timedelta(days=1)
        if day.weekday() > 4:
            continue
        left -= 1
        drift = 0.97 * drift + 0.24 * r.gauss(0, trend)
        wild = math.exp(r.gauss(0, 0.3))
        first = datetime.combine(day, time(10), tzinfo=factors.LONDON).astimezone(UTC)
        for k in range(126):
            pull = 0.5 * before + math.sqrt(0.75) * r.gauss(0, 1)
            up = round(20 * (1 + max(-1.0, min(1.0, 0.3 * pull))))
            out.append(t1.Minute(first + timedelta(minutes=k), up, 40 - up, 0.0, PRICE, PRICE))
            before = r.gauss(0, 1)
            moves.append(2.5 * wild * before + drift + (clock if k == 30 else 0.0))
    side = dict(t1.window(out).every) if effect else {}
    price, own = PRICE, 0.0
    for i, m in enumerate(out):
        m.own, m.known, m.later = own, price, price
        cost = 0.49 / price * 1e4
        own = moves[i] + side.get(i, 0) * effect * cost + (math.copysign(candle * cost, own) if 3.5 < abs(own) < 12 else 0.0)
        price *= 1 + own / 1e4
    return out


def judged(seed: int, **world: float) -> dict[str, Any]:
    cost = t1.cost_model()
    units = {name: {str(h): t1.measure(w, h, cost) for h in t1.PLAN["horizons_minutes"]}
             for k, name in enumerate(t1.PLAN["windows"]) for w in (t1.window(minutes_of(1000 * k + seed, **world)),)}  # fmt: skip
    return {"units": units, **t1.decide(units)}


@pytest.fixture(autouse=True)
def fewer_draws(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(t1.PLAN, "inference", {**t1.PLAN["inference"], "draws": 2000})


CASES: dict[str, tuple[dict[str, float], dict[str, tuple[float, float]]]] = {
    "nothing": ({}, {"GO": (0, 0), "NO-GO": (0.8, 1)}),
    "a quarter of the cost": ({"effect": 0.25}, {"GO": (0, 0), "NO-GO": (0.8, 1)}),
    "twice the cost": ({"effect": 2.0}, {"GO": (0.8, 1), "NO-GO": (0, 0)}),
    "twice the cost, against the ticks": ({"effect": -2.0}, {"GO": (0.8, 1), "NO-GO": (0, 0)}),
    "the candle alone": ({"candle": 12.0}, {"GO": (0, 0)}),
    "the clock alone": ({"clock": 40.0}, {"GO": (0, 0)}),
    "a lasting trend": ({"trend": 0.3}, {"GO": (0, 0)}),
}


@pytest.mark.parametrize("name", CASES)
def test_the_verdict_says_what_is_true(name: str) -> None:
    world, limits = CASES[name]
    found = [judged(seed, **world) for seed in range(WORLDS)]
    count = Counter(x["verdict"] for x in found)
    one = found[0]["units"]["2018-2019"]["1"]
    # the costs: 0.22 spread in London, 2 x 0.10 slippage, 0.07 commission
    print(f"\n{name}: {dict(count)} of {WORLDS} worlds; first one: {one['events']} events, {one['with_a_control']} compared, move {one['move']}, edge {one['edge']}, cost {one['cost']}")
    assert all(u["answers"] for x in found for w in x["units"].values() for u in w.values())
    for verdict, (low, high) in limits.items():
        assert low <= count[verdict] / WORLDS <= high
    if world.get("candle"):  # three classes let a part of the candle through, more than the cost here: the check of a hundred classes stops it
        assert one["continuation"]["after_cost"]["above"] and not one["continuation"]["checks"]["candle"]
    if world.get("effect", 0) and count["GO"]:
        assert all(g.startswith("continuation" if world["effect"] > 0 else "reversal") for x in found for g in x["go"])


def test_an_effect_as_large_as_the_cost_is_rarely_called_either_way() -> None:
    n = max(WORLDS, 4)
    count = Counter(judged(seed, effect=1.0)["verdict"] for seed in range(n))
    print(f"\nas large as the cost: {dict(count)} of {n} worlds")
    limit = 0.05 + 2 * math.sqrt(0.05 * 0.95 / n)
    assert count["GO"] / n <= limit and count["NO-GO"] / n <= limit


def test_windows_never_touch_and_thresholds_come_from_earlier_sessions() -> None:
    found = minutes_of(5, days=40)
    w = t1.window(found)
    for h in (1, 5):
        kept = [i for i, _ in w.events(h)]
        assert kept and all(b - a > h for a, b in itertools.pairwise(kept))
    sessions = sorted(set(w.view.session))
    assert {w.view.session[i] for i, _ in w.every} <= set(sessions[20:]) and all(a is None for a, d in zip(w.view.atr, w.view.session, strict=True) if d in sessions[:20])
    # the last day cannot change what an earlier day decided
    last = max(m.time.date() for m in found)
    changed = [t1.Minute(m.time, 40, 0, 99.0, m.known, m.later) if m.time.date() == last else m for m in found]
    assert [e for e in w.every if w.view.session[e[0]] < sessions[-1]] == [e for e in t1.window(changed).every if w.view.session[e[0]] < sessions[-1]]


def test_what_is_counted_without_a_price_is_what_the_run_compares() -> None:
    found = minutes_of(3, days=150)
    blind = [t1.Minute(m.time, m.up, m.down, m.own, m.known, math.nan) for m in found]
    for h in (1, 5):
        n, done = t1.counts(t1.window(blind), h), t1.measure(t1.window(found), h, t1.cost_model())
        assert n == {k: done[k] for k in n} and n["with_a_control"] > 0


def test_a_spread_belongs_to_the_minute_of_its_decision() -> None:
    w = t1.window(minutes_of(5, days=30))
    assert all(w.view.bars[i + 1].time.astimezone(factors.LONDON) == w.view.london[i] for i, _ in w.every)


def test_too_few_events_give_no_verdict() -> None:
    few = t1.measure(t1.window(minutes_of(1, days=60)), 5, t1.cost_model())
    assert not few["answers"] and "edge" not in few
    # half of the exits have no tick: the rest is no answer about all of them
    holes = [t1.Minute(m.time, m.up, m.down, m.own, m.known, None if k % 4 < 2 else m.later) for k, m in enumerate(minutes_of(1))]
    some = t1.measure(t1.window(holes), 1, t1.cost_model())
    assert some["with_a_price"] < 0.8 * some["events"] and not some["answers"]
    assert t1.decide({"a": {"1": few, "5": few}, "b": {"1": few, "5": few}})["verdict"] == "INCONCLUSIVE"


# --------------------------------------------------------------------------- files, the plan and the one run
MONTHS = {"a": ["2019-01", "2019-02"], "b": ["2020-01", "2020-02"]}


def store_of(folder: Path) -> Path:
    """HistData files: two London hours a day, a tick every two seconds; the source's clock is UTC-5 in winter."""
    for n, name in enumerate(m for w in MONTHS.values() for m in w):
        r, year, month = random.Random(n), int(name[:4]), int(name[5:])
        rows, price, day = [], PRICE, date(year, month, 1)
        while day.month == month:
            if day.weekday() < 5:
                for k in range(3900):
                    at = datetime.combine(day, time(3)) + timedelta(seconds=2 * k, milliseconds=r.randrange(900))
                    price += r.choice((-0.03, 0.03, 0.0))
                    rows.append(f"{at:%Y%m%d %H%M%S}{at.microsecond // 1000:03d},{price:.3f},{price + 0.3:.3f},0")
            day += timedelta(days=1)
        place = folder / "histdata" / "XAUUSD" / name
        (place / "original").mkdir(parents=True)
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"DAT_ASCII_XAUUSD_T_{year}{month:02d}.csv", "\n".join(rows) + "\n")
        (place / "original" / f"HISTDATA_COM_ASCII_XAUUSD_T{year}{month:02d}.zip").write_bytes(raw.getvalue())
        (place / "partition.json").write_text(json.dumps({"sha256": hashlib.sha256(raw.getvalue()).hexdigest()}))
    return folder


def test_a_plan_is_sealed_without_a_later_price_and_runs_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setitem(t1.PLAN, "windows", MONTHS)
    store, marks = store_of(tmp_path / "store"), tmp_path / "marks"
    marks.mkdir()
    inputs, windows = t1.load(store, False, workers=1)
    assert all(p is None or math.isnan(p) for w in windows.values() for p in w.prices)  # no price after a decision was looked at
    plan = t1.build_plan(inputs, windows)
    sha = t1.plan_sha256(plan)
    assert all(n["events"] > 50 for w in plan["events"].values() for n in w.values()) and plan["trials"] == {"n_sel": 4, "n_raw": 4}
    monkeypatch.setattr(t1, "load", lambda *_: pytest.fail("the default argument is used"))
    out = tmp_path / "result.json"
    with pytest.raises(t1.Refused, match=sha):
        t1.run(store, out, "0" * 64, marks=marks)
    with pytest.raises(t1.Refused, match="too few events"):  # a plan that cannot answer does not use the one run up
        t1.run(store, out, sha, marks=marks)
    assert not list(marks.iterdir()) and not list(store.glob("*.jsonl"))
    monkeypatch.setitem(t1.PLAN, "enough", {**t1.PLAN["enough"], "events_with_a_control": 20})
    monkeypatch.setattr(factors, "MIN_CONTROL_DAYS", 3)
    sha = t1.plan_sha256(t1.build_plan(inputs, windows))
    done = t1.run(store, out, sha, marks=marks)
    assert done["verdict"] == "INCONCLUSIVE" and json.loads(out.read_text())["plan_sha256"] == sha  # 21 test days are no sample
    notes = [json.loads(x) for x in next(marks.iterdir()).read_text().splitlines()]
    assert [n["event"] for n in notes] == ["started", "finished"] and str(PRICE)[:3] not in capsys.readouterr().out.replace(sha, "")
    with pytest.raises(t1.Refused, match="already started"):
        t1.run(store, tmp_path / "again.json", sha, marks=marks)
    (elsewhere := tmp_path / "another_checkout").mkdir()
    with pytest.raises(t1.Refused, match="already started"):
        t1.run(store, tmp_path / "again.json", sha, marks=elsewhere)


def test_the_plan_binds_the_costs_and_a_bad_file_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = {"a": t1.window(minutes_of(1, days=30))}
    before = t1.plan_sha256(t1.build_plan({}, w))
    monkeypatch.setattr(market_research, "session_bucket", lambda *_: "asia")
    assert t1.plan_sha256(t1.build_plan({}, w)) != before
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("DAT.csv", "20190102 030000000,1300.0\n")
    (tmp_path / "x.zip").write_bytes(raw.getvalue())
    with pytest.raises(t1.Refused, match="2019-01"):
        t1.month_minutes(tmp_path / "x.zip", "2019-01", False)


def test_a_file_that_is_not_the_recorded_one_or_not_development_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(t1.PLAN, "windows", {"a": ["2019-01"]})
    store = store_of(tmp_path)
    (store / "histdata/XAUUSD/2019-01/partition.json").write_text(json.dumps({"sha256": "0" * 64}))
    with pytest.raises(t1.Refused, match="recorded"):
        t1.load(store, False, workers=1)
    for name in ("2022-01", "2021-12", "2026-09"):
        with pytest.raises(t1.Refused, match="not development data"):
            t1._file(store, name)


def test_the_plan_is_the_approved_one() -> None:
    p = t1.PLAN
    months = [m for w in p["windows"].values() for m in w]
    assert len(months) == 36 and min(months) == "2018-12" and max(months) == "2021-11" and p["horizons_minutes"] == [1, 5]
    assert p["inference"]["each_side"] == pytest.approx(0.00625) and p["inference"]["ci"] == pytest.approx(0.9875)
    at = factors.engine.Bar(datetime(2019, 1, 7, 14, tzinfo=UTC), PRICE, PRICE, PRICE, PRICE, 0.0)
    cost = t1.cost_model()
    assert cost.spread_at(at) + 2 * cost.slippage + cost.commission_price == pytest.approx(0.47)
