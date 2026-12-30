"""``tools/research/feasibility_map.py`` on made-up bars: what it shows is right, nothing with a direction leaves it, and it starts once."""

from __future__ import annotations

import json
import math
import random
import statistics
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from research_engine import engine
from tools.research import feasibility_map as fm

COSTS = fm.Costs({"raw normal": lambda a, b: 0.47, "raw stressed": lambda a, b: 0.87, "standard normal": lambda a, b: 0.38, "standard stressed": lambda a, b: 0.76})
NAMES = list(COSTS.of)
ONE = {"one_test": 1, "lab": 24, "programme": 4811}


def rows(n_days: int = 300, a_day: int = 10, *, sd: float = 10.0, common: float = 0.0, drift: float = 0.0, seed: int = 1, cost: float = 3.0) -> list[fm.Row]:
    """``common``: the share of the variance a whole day has in common."""
    rng = random.Random(seed)
    out = []
    for d in range(n_days):
        day = date(2019, 1, 1) + timedelta(days=d)
        whole = rng.gauss(0, sd * math.sqrt(common))
        for _ in range(a_day):
            move = drift + whole + rng.gauss(0, sd * math.sqrt(1 - common))
            out.append(fm.Row(day, "london", abs(move), abs(move) * 1.5, (cost, cost * 2, cost, cost * 2)))
    return out


def test_sizes_costs_and_break_even_of_a_known_market() -> None:
    got = fm.cell(rows(), 1.2, NAMES, ONE)
    size = 10 * math.sqrt(2 / math.pi)
    assert got["move"]["mean"] == pytest.approx(size, rel=0.03) and got["move"]["ci95"][0] < size < got["move"]["ci95"][1]
    assert got["move"]["p50"] == pytest.approx(6.745, rel=0.05) and got["range"]["mean"] == pytest.approx(1.5 * got["move"]["mean"], rel=0.001)
    cost = got["cost"]["raw normal"]
    assert cost["bp"] == 3.0 and cost["share_of_move"] == pytest.approx(3 / size, rel=0.03)
    assert cost["break_even"] == pytest.approx(0.5 + 1.5 / size, rel=0.01) and cost["class"] == "HIGH"
    assert got["cost"]["raw stressed"]["share_of_move"] == pytest.approx(2 * cost["share_of_move"], abs=0.001)


def test_a_rule_as_right_as_the_break_even_earns_nothing() -> None:
    mine = rows(2000, 10, seed=3)
    even = fm.cell(mine, 8, NAMES, ONE)["cost"]["raw normal"]["break_even"]
    rng = random.Random(5)
    net = [r.size * (1 if rng.random() < even else -1) - r.cost[0] for r in mine]
    assert abs(statistics.fmean(net)) < 3 * statistics.pstdev(net) / math.sqrt(len(net))


def test_no_direction_enters_the_map() -> None:
    """Each bar turned around by its own coin: a drift, a trend and a reversal give the very same map."""
    rng = random.Random(8)
    trend = [engine.Bar(b.time, b.open, b.high, b.low, b.open + abs(b.close - b.open), 0.0) for b in market_bars(60, 3000)]
    mixed = [b if rng.random() < 0.5 else engine.Bar(b.time, b.open, b.high, b.low, 2 * b.open - b.close, 0.0) for b in trend]
    one, two = (fm.cells(fm.rows_of(bars, 60, COSTS), 60, 0.5, NAMES, ONE) for bars in (trend, mixed))
    assert one == two and "too_few" not in one["all"]


def test_volatility_that_lasts_leaves_few_independent_sizes() -> None:
    rng, wild, level = random.Random(4), [], 0.0
    for d in range(400):
        level = 0.97 * level + rng.gauss(0, 0.15)
        day = date(2019, 1, 1) + timedelta(days=d)
        wild += [fm.Row(day, "london", abs(rng.gauss(0, 10 * math.exp(level))), 1.0, (3.0,) * 4) for _ in range(10)]
    calm = fm.cell(rows(400, 10, seed=6), 1.1, NAMES, ONE)
    got = fm.cell(wild, 1.1, NAMES, ONE)
    assert got["effective_sample"]["of_the_size"] < 200 < 1500 < calm["effective_sample"]["of_the_size"]
    assert got["effective_sample"]["every_bar"] == 4000
    assert {y: (v["days"], v["mean"] is None) for y, v in got["move"]["by_year"].items()} == {"2019": (365, False), "2020": (35, True)}


@pytest.mark.parametrize(("entry", "a_day"), [("every_bar", 8), ("one_a_day", 1)])
def test_the_smallest_effect_is_seen_in_eighty_percent(entry: str, a_day: int) -> None:
    """A rule that chooses its side anew at each decision, with moves that a whole day has in common."""
    years = 1.5
    assert years == fm.SMALLEST["validation_years"]
    effect = fm.cell(rows(375, 8, common=0.5, seed=11), years, NAMES, ONE)["smallest_effect"]["one_test"][entry]["bp"]
    seen, rng = 0, random.Random(3)
    for world in range(300):
        mine = [effect + r.size * rng.choice((1, -1)) for r in rows(375, a_day, common=0.5, seed=1000 + world)]
        seen += abs(statistics.fmean(mine)) / (statistics.pstdev(mine) / math.sqrt(len(mine))) > 1.96
    assert 0.70 < seen / 300 < 0.89


def test_a_cost_above_the_move_is_called_impossible() -> None:
    got = fm.cell(rows(sd=2.0), 1.2, NAMES, ONE)
    assert got["cost"]["raw normal"]["break_even"] is None and got["cost"]["raw normal"]["class"] == "IMPOSSIBLE"
    assert got["smallest_effect"]["one_test"]["every_bar"]["right_to_pay_and_be_seen"] is None
    assert set(got["years_needed"]["one_test"]["every_bar"].values()) == {None}


def test_more_tests_need_a_larger_effect_and_more_history() -> None:
    got = fm.cell(rows(cost=0.5), 1.2, NAMES, ONE)
    size = [got["smallest_effect"][f]["one_a_day"]["bp"] for f in ONE]
    years = [got["years_needed"][f]["one_a_day"]["0.55"] for f in ONE]
    assert size == sorted(size) and years == sorted(years) and size[0] < size[-1] and years[0] < years[-1]
    assert fm.multiple(1) == pytest.approx(2.8016, abs=1e-3) and fm.multiple(4811) == pytest.approx(5.25, abs=0.05)
    assert got["years_needed"]["one_test"]["one_a_day"]["0.52"] is None  # it does not pay even this cost


def test_years_needed_agree_with_the_smallest_effect() -> None:
    got = fm.cell(rows(cost=0.2), 1.2, NAMES, ONE)
    net = (2 * 0.6 - 1) * got["move"]["mean"] - 0.2
    n = got["decisions_a_year"]["one_a_day"]
    assert got["years_needed"]["one_test"]["one_a_day"]["0.60"] == pytest.approx((fm.multiple(1) * got["root_mean_square"] / net) ** 2 / n, abs=0.06)


def test_too_few_bars_show_no_figure() -> None:
    assert fm.cell(rows(99, 10), 1, NAMES, ONE) == {"bars": 990, "days": 99, "too_few": True}
    assert set(fm.cells(rows(), 60, 1.2, NAMES, ONE)) == {"all", *fm.research_costs.BUCKETS}
    assert set(fm.cells(rows(), 1440, 1.2, NAMES, ONE)) == {"all"}


def test_the_cost_of_a_trade_follows_the_accounts() -> None:
    hours = {str(h): [0.2, 0.3] for h in range(1, 24)} | {"15": [0.4, 0.5]}
    double = {"spread_multiplier": 2, "slippage_multiplier": 2, "commission_add": 0}
    file: dict[str, Any] = {"spread": {"hours": hours}, "slippage": {"value": 0.1}, "commission": {"value": 0.0}, "scenarios": {"doubled": double}}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(fm.market_run, "load_costs", lambda raw, row: file)
        costs = fm.costs_of(b"").of
        for wrong in ({"commission": {"value": 7.0}}, {"scenarios": {}}, {"scenarios": {"doubled": {**double, "commission_add": 1}}}):
            patch.setattr(fm.market_run, "load_costs", lambda raw, row, wrong=wrong: {**file, **wrong})
            with pytest.raises(fm.Refused, match="commission"):
                fm.costs_of(b"")
    noon, later = datetime(2019, 6, 11, 11, tzinfo=UTC), datetime(2019, 6, 11, 12, tzinfo=UTC)  # server 14 and 15
    assert costs["standard normal"](noon, noon) == pytest.approx(0.4) and costs["standard normal"](noon, later) == pytest.approx(0.5)
    assert costs["standard stressed"](noon, noon) == pytest.approx(0.8)
    overlap = datetime(2019, 6, 11, 14, tzinfo=UTC)
    assert (costs["raw normal"](overlap, overlap), costs["raw stressed"](overlap, overlap)) == (pytest.approx(0.47), pytest.approx(0.87))


def test_bars_of_ticks_and_the_end_of_a_bar() -> None:
    t = datetime(2019, 6, 11, 10, 0, 1, tzinfo=UTC)
    ticks = [(t, 10.0, 10.2), (t + timedelta(seconds=30), 12.0, 12.2), (t + timedelta(seconds=50), 9.0, 9.2), (t + timedelta(minutes=3), 11.0, 11.2)]
    assert [(b.time.minute, b.open, b.high, b.low, b.close) for b in fm.bars_of_ticks(ticks, 1)] == [(0, 10, 12, 9, 9), (3, 11, 11, 11, 11)]
    assert [(b.time.minute, b.open, b.close) for b in fm.bars_of_ticks(ticks, 5)] == [(0, 10, 11)]
    day = datetime(2019, 6, 10, 22, tzinfo=UTC)  # 01:00 on the server
    assert fm.last_minute(day, 1440) == datetime(2019, 6, 11, 20, 59, tzinfo=UTC)
    assert fm.last_minute(day, 240) == datetime(2019, 6, 11, 0, 59, tzinfo=UTC)
    closed = engine.Bar(datetime(2019, 6, 11, 21, 30, tzinfo=UTC), 100, 101, 99, 100, 0)  # the broker's break
    whole = engine.Bar(day, 100, 102, 99, 101, 0)
    got = fm.rows_of([closed, whole], 1440, COSTS)
    assert len(got) == 1 and got[0].size == pytest.approx(100) and got[0].range == pytest.approx(300) and got[0].cost[0] == pytest.approx(47)


def market_bars(minutes: int, n: int, seed: int = 4) -> Iterator[engine.Bar]:
    rng = random.Random(seed)
    when, price = datetime(2019, 1, 14, tzinfo=UTC), 100.0
    while n:
        if when.weekday() < 5 and fm.tradable(when, when):
            close = price * math.exp(rng.gauss(0, 1e-3))
            yield engine.Bar(when, price, max(price, close) * 1.0002, min(price, close) * 0.9998, close, 0.0)
            price, n = close, n - 1
        when += timedelta(minutes=minutes)


@pytest.fixture
def loaded() -> fm.Loaded:
    hourly = list(market_bars(60, 4000))
    five = list(market_bars(5, 3000))
    return fm.Loaded({"file": "0" * 64}, {"M5": {"2019-2020": five}, "H1": {"2019-2020": hourly}}, five, COSTS)


def test_the_plan_shows_no_size_and_the_map_runs_once(loaded: fm.Loaded, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out, marks = tmp_path / "result.json", tmp_path / "marks"
    marks.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(fm, "cell", lambda *a: pytest.fail("the plan measured something"))
        plan = fm.build_plan(loaded, marks)
    assert (plan["trials"]["n_sel"], plan["trials"]["n_raw"]) == (0, 2) and plan["bars"] == {"M5": {"2019-2020": 3000}, "H1": {"2019-2020": 4000}}
    assert plan["family_units"] == {"one_test": 1, "lab": 1, "programme": 4811}
    june = fm.build_plan(replace(loaded, costs=fm.Costs({"day": lambda a, b: float(a.weekday())})), marks)["cost_usd_at_utc_hour"]["day"]
    assert set(june.values()) == {2.0}  # the table of the plan is a weekday in winter and in summer
    assert fm.market_research in fm.CODE  # what defines a session is bound by the sha256
    with pytest.raises(fm.Refused, match="not approved"):
        fm.run(loaded, out, "0" * 64, beside=tmp_path, marks=marks)
    assert not list(marks.iterdir()) and not out.exists()
    sha = fm.plan_sha256(plan)
    done = fm.run(loaded, out, sha, beside=tmp_path, marks=marks)
    assert json.loads(out.read_text())["plan_sha256"] == sha and done["feed_check"]["other_over_ours"] == {"move": 1.0, "range": 1.0}
    assert done["map"]["H1"]["2019-2020"]["all"]["move"]["mean"] == pytest.approx(10 * math.sqrt(2 / math.pi), rel=0.05)
    assert "H1" in fm.table(done)
    events = [json.loads(line)["event"] for line in next(marks.iterdir()).read_text().splitlines()]
    assert events == ["started", "finished"]
    elsewhere = tmp_path / "another_checkout"
    elsewhere.mkdir()
    for place in (marks, elsewhere):
        with pytest.raises(fm.Refused, match="already started"):
            fm.run(loaded, tmp_path / "again.json", sha, beside=tmp_path, marks=place)


def test_a_study_without_its_line_comes_first(loaded: fm.Loaded, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fm.multi_asset, "uncounted", lambda marks: ["another_study"])
    with pytest.raises(fm.Refused, match="another_study"):
        fm.run(loaded, tmp_path / "r.json", "0" * 64, beside=tmp_path, marks=tmp_path)


def test_a_broken_run_is_used_up(loaded: fm.Loaded, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = fm.plan_sha256(fm.build_plan(loaded, tmp_path))
    marks = tmp_path / "marks"
    marks.mkdir()

    def broken(*_: Any) -> Any:
        raise ValueError("4123.55")

    monkeypatch.setattr(fm, "measure", broken)
    with pytest.raises(ValueError):
        fm.run(loaded, tmp_path / "r.json", sha, beside=tmp_path, marks=marks)
    text = next(marks.iterdir()).read_text()
    assert "failed" in text and "4123" not in text
    with pytest.raises(fm.Refused, match="already started"):
        fm.run(loaded, tmp_path / "r.json", sha, beside=tmp_path, marks=marks)


def test_the_map_is_recorded_without_a_selection_unit(tmp_path: Path) -> None:
    line = {"format": fm.lab_looks.FORMAT, "at": "2026-12-30T00:00:00Z", "study": fm.FORMAT, "plan_sha256": "a" * 64, "commit": "x", "hypothesis": "whole_plan",
            "verdict": "DIAGNOSIS", "span": "development", "n_sel": 0, "n_raw": 12, "in_production_ledger": False}  # fmt: skip
    (tmp_path / fm.lab_looks.FILE).write_text(json.dumps(line) + "\n")
    assert fm._record(tmp_path)[0]["n_sel"] == 0  # and a recorded map does not start again
    with pytest.raises(fm.Refused, match="already started"):
        fm.run(fm.Loaded({}, {}, [], COSTS), tmp_path / "r.json", "0" * 64, beside=tmp_path, marks=tmp_path)


def test_only_released_periods_are_named() -> None:
    for name in (n for w in fm.PLAN["windows"]["M1"].values() for n in w):
        assert "2018-12" <= name <= "2021-11"
    for first, last, _ in fm.PLAN["windows"]["others"].values():
        assert fm.instrument_spans.assert_window(fm.market.utc(first), fm.market.utc(last), instrument="XAUUSD")
