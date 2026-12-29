"""The scalping edge study on SYNTHETIC prices only: it finds a planted edge, finds none in random prices, is not fooled by the market's
direction or by one move counted many times, reads no later bar, and touches real prices only once and only with the approved plan."""

from __future__ import annotations

import hashlib
import json
import random
import statistics
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.research import jobs
from maq_api.scalping import signals
from research_engine import backtest, engine, factors, runner, scalp_replay, scalp_replay_p6
from research_engine import scalp_edge_study as study
from research_engine.cross_asset_study import StudyRefused

from .ws_c_synthetic import mt5_bytes, schedule_times, thirdparty_bytes

START = datetime(2024, 1, 8, tzinfo=UTC)
FIVE = timedelta(minutes=5)
NAMES = tuple(n for part in study.PLAN["parts"].values() for n in part["groups"])


def m5(days: int, seed: int, *, planted: float = 0.0, monthly: float = 0.0) -> list[engine.Bar]:
    """A random walk, 07:00-20:00 London bars and a warm-up. ``planted``: after a shock bar (about two a day) the next three bars take back this
    many ATR each. ``monthly``: a drift per bar that turns its sign every month."""
    g, price, back, out = random.Random(seed), 2000.0, 0.0, []
    for d in range(days):
        day = START + timedelta(days=d)
        if day.weekday() > 4:
            continue
        for k in range(16 * 12):
            t = day + timedelta(hours=5) + k * FIVE
            shock = planted and g.random() < 0.012
            move = g.gauss(0, 1.0) + monthly * (1 if t.month % 2 else -1) - (back if back else 0.0)
            if shock:
                move = 7.0 * g.choice((-1, 1))
            o, price = price, price + move
            back = 0.0 if not planted else planted * 1.8 * (1 if move > 0 else -1) if shock else back * (k % 12 != 0)
            out.append(engine.Bar(t, round(o, 2), round(max(o, price) + 0.4, 2), round(min(o, price) - 0.4, 2), round(price, 2), 0.2))
    return out


def window(bars: list[engine.Bar], skip: int = 5) -> jobs.Window:
    return jobs.Window(start=bars[0].time + timedelta(days=skip), end=bars[-1].time + FIVE)


def measured(bars: list[engine.Bar]) -> list[dict[str, Any]]:
    return study.measure(study.mechanisms(bars, [], window(bars), market=False))


def pick(rows: list[dict[str, Any]], name: str, minutes: int) -> dict[str, Any]:
    return next(r for r in rows if r["factor"] == name and r["minutes"] == minutes)


def test_a_planted_edge_is_promising_and_confirmed_and_nothing_else_is() -> None:
    found = study.decide({w: measured(m5(230, seed, planted=0.9)) for w, seed in (("a", 1), ("b", 2))})
    classes = {k: v["class"] for k, v in found["factors"].items()}
    assert classes.pop("S03_shock_reversion") == "PROMISING_EXPLORATORY" and found["rows_tested"] == 24
    assert found["factors"]["S03_shock_reversion"]["confirmed_minutes"] == [5]
    assert "PROMISING_EXPLORATORY" not in classes.values()


def test_random_prices_give_nothing() -> None:
    windows = {w: measured(m5(230, seed)) for w, seed in (("a", 5), ("b", 6))}
    found = study.decide(windows)
    assert all(v["registered_class"] in ("REJECTED", "INCONCLUSIVE") for v in found["factors"].values())
    for r in (r for rows in windows.values() for r in rows if r["n_events"]):
        assert r["net_doubled"] < r["net_combined_stress"] < r["net_base"] < r["gross"]
        assert r["gross"] == pytest.approx(r["market_part"] + r["edge"], abs=1e-5)
        assert r["n_eff"] <= r["n_days"] <= r["n_events"]


def test_a_market_that_only_trends_is_seen_by_the_direction_check() -> None:
    """Without the check a trend that lasts a month looks like the edge of every rule that follows it."""
    row = pick(measured(m5(330, 3, monthly=0.12)), "S01_momentum", 15)
    assert row["edge_ci_low"] > 0 and row["edge"] > 2 * abs(row["direction"]["edge"])
    assert row["direction"]["ci_low"] < 0 and row["confirm"]["direction"] is False


def test_the_checks_only_take_away() -> None:
    windows = {w: measured(m5(230, seed, planted=0.9)) for w, seed in (("a", 1), ("b", 2))}
    row = pick(windows["b"], "S03_shock_reversion", 5)  # one window is enough to fail
    for name in ("direction", "volatility", "hour", "overlap", "doubled"):
        row["confirm"] = {**dict.fromkeys(row["confirm"], True), name: False}
        view = study.decide(windows)["factors"]["S03_shock_reversion"]
        assert (view["registered_class"], view["class"], view["failed_checks"]) == ("PROMISING_EXPLORATORY", "WEAK", [name])
    # and a class that ``factors`` does not give cannot come from them
    for rows in windows.values():
        for r in rows:
            r["confirm"] = dict.fromkeys(r["confirm"], True)
    other = study.decide(windows)["factors"]["S01_momentum"]
    assert other["class"] == other["registered_class"] != "PROMISING_EXPLORATORY"


def test_the_row_condition_is_that_of_the_registered_classes() -> None:
    g = random.Random(4)
    for _ in range(300):
        spans = {s: [{"factor": "S01_x", "h": h, "minutes": 5 * h, "p": g.choice((0.0001, 0.9)), "edge": 0.1, "edge_ci_low": g.choice((None, 0.01, 0.02, 0.03)),
                      "net_combined_stress": g.choice((0.1, 0.2, -0.1)), "folds_positive": g.choice((2, 3, 4)), "n_eff": g.choice((99, 150, 200)),
                      "confirm": {}} for h in (1, 3)] for s in "ab"}  # fmt: skip
        view = study.decide(spans)["factors"]["S01_x"]
        assert (view["registered_class"] == "PROMISING_EXPLORATORY") == bool(view["confirmed_minutes"])


def test_repeated_signals_are_not_more_evidence() -> None:
    day = date(2024, 1, 1)
    once = [{"i": 100 * k, "day": day + timedelta(days=k), "x": random.Random(k).gauss(0.1, 1)} for k in range(150)]
    often = [{**r, "i": r["i"] + j} for r in once for j in range(20)]  # the same move, signalled on twenty bars in a row
    one, many = (study.infer(rows, [r["x"] for r in rows], 1) for rows in (once, often))
    assert many["n"] == 20 * one["n"] and many["p"] == pytest.approx(one["p"], abs=0.02)
    assert many["ci_low"] == pytest.approx(one["ci_low"], abs=1e-6)
    assert study.separate(often, 15) == [20 * k + j for k in range(150) for j in (0, 15)] and study.separate(often, 20) == list(range(0, 3000, 20))


def test_no_condition_reads_a_later_bar() -> None:
    bars = m5(40, 8, planted=0.9)
    h1 = [engine.Bar(bars[k].time, bars[k].open, max(b.high for b in bars[k : k + 12]), min(b.low for b in bars[k : k + 12]), bars[k + 11].close, 0.2)
          for k in range(0, len(bars) - 11, 12)]  # fmt: skip
    cut = 3600
    at = bars[cut].time
    later = [*bars[:cut], *(engine.Bar(b.time, b.open + 50, b.high + 90, b.low + 5, b.close + 40, 0.2) for b in bars[cut:])]
    later_h1 = [b if b.time + timedelta(hours=1) <= at else engine.Bar(b.time, b.open, b.high + 90, b.low, b.close + 70, 0.2) for b in h1]
    one, two = study.mechanisms(bars, h1, window(bars), market=False), study.mechanisms(later, later_h1, window(later), market=False)
    for name in study.PLAN["parts"]["mechanisms"]["groups"]:
        before = [e for e in one.events[name] if e[0] < cut]
        assert before == [e for e in two.events[name] if e[0] < cut]
        assert before, name
    assert one.ratio[:cut] == two.ratio[:cut]


def test_a_decision_needs_every_bar_around_it_and_the_london_hours() -> None:
    bars = m5(30, 9)
    hole = next(i for i, b in enumerate(bars) if i > 2500 and b.time.hour == 12)
    bars = bars[:hole] + bars[hole + 1 :]
    m = study.mechanisms(bars, [], window(bars), market=False)
    for h in (1, 3):
        usable = [i for i, a in enumerate(m.usable(h).atr) if a is not None]
        assert usable and {m.view.london[i].hour for i in usable} == set(range(7, 20))
        # the missing bar is neither between the decision and the exit nor among the 20 bars before
        assert not [i for i in usable if i - 20 < hole <= i + 1 + h] and hole + 20 in usable and hole - 2 - h in usable


def test_the_new_conditions() -> None:
    def view(closes: list[float], high: dict[int, float] | None = None, low: dict[int, float] | None = None) -> factors.View:
        rows, before = [], closes[0]
        for k, c in enumerate(closes):
            rows.append(engine.Bar(START + k * FIVE, before, (high or {}).get(k, max(before, c) + 0.5), (low or {}).get(k, min(before, c) - 0.5), c, 0.2))
            before = c
        return factors.view(rows)

    flat = [2000.0] * 40
    assert study.s01_momentum(view([*flat, 2001.0, 2002.0, 2003.0, 2004.5, *[2004.5] * 9, 2000.0, *[2000.0] * 5])) == [(41, 1), (53, -1)]
    assert study.s02_failed_breakout(view([*flat, 2000.0, 2000.0], high={40: 2003.0})) == [(40, -1)]
    assert study.s02_failed_breakout(view([*flat, 2000.0, 2000.0], low={40: 1997.0})) == [(40, 1)]
    assert study.s02_failed_breakout(view([*flat, 2000.0], high={40: 2003.0}, low={40: 1997.0})) == []  # both sides: none
    # exactly the 20 bars before: the newest and the oldest of them count, the one before does not
    assert study.s02_failed_breakout(view([*flat, 2000.0], high={39: 2003.0, 40: 2002.0})) == [(39, -1)]
    assert study.s02_failed_breakout(view([*flat, 2000.0], high={20: 2003.0, 40: 2002.0})) == [(20, -1)]
    assert study.s02_failed_breakout(view([*flat, 2000.0, 2000.0], high={20: 2003.0, 41: 2002.0})) == [(20, -1), (41, -1)]
    assert study.s02_failed_breakout(view([*flat, 2002.0], high={40: 2003.0})) == []  # it closed outside: a breakout, not a failed one


def test_every_name_measures_its_own_condition() -> None:
    m = study.mechanisms(m5(60, 8, planted=0.9), [], window(m5(60, 8, planted=0.9)), market=False)
    of = {"S01_momentum": study.s01_momentum, "S02_failed_breakout": study.s02_failed_breakout, "S03_shock_reversion": factors.f07_shock_reversion,
          "S04_compression_breakout": factors.f06_compression_breakout, "S06_control": factors.f12_trend_cross_control}  # fmt: skip
    for name, condition in of.items():
        assert m.events[name] == condition(m.view) != [], name
    assert len({tuple(m.events[name]) for name in of}) == len(of)


def test_the_regime_pullback_knows_completed_hours_only() -> None:
    bars = m5(60, 8, monthly=0.12)
    h1 = [engine.Bar(bars[k].time, bars[k].open, max(b.high for b in bars[k : k + 12]), min(b.low for b in bars[k : k + 12]), bars[k + 11].close, 0.2)
          for k in range(0, len(bars) - 11, 12)]  # fmt: skip
    closes = [b.close for b in bars]
    fast = factors.ema(closes, 20)

    def expected(hour: timedelta) -> list[factors.Event]:
        out: list[factors.Event] = []
        for i in range(200, len(bars)):
            known = [b for b in h1 if b.time + hour <= bars[i].time + FIVE][-scalp_replay.LIVE_BARS :]
            trend = signals.trend(known)
            now, before = fast[i], fast[i - 1]
            assert now is not None and before is not None
            if trend and trend[0] > 0 and closes[i - 1] <= before and closes[i] > now:
                out.append((i, 1))
            if trend and trend[0] < 0 and closes[i - 1] >= before and closes[i] < now:
                out.append((i, -1))
        return out

    found = study.s05_regime_pullback(factors.view(bars), h1)
    assert found == expected(timedelta(hours=1)) and {side for _, side in found} == {1, -1}
    assert found != expected(FIVE)  # an hour that is still forming would change the events


def test_the_larger_p_value_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    g = random.Random(2)
    rows = [{"i": k, "day": date(2024, 1, 1) + timedelta(days=k)} for k in range(120)]
    values = [g.gauss(0, 1) for _ in rows]
    monkeypatch.setattr(factors, "cluster_p", lambda *a: 0.99)
    assert study.infer(rows, values, 1)["p"] == 0.99
    monkeypatch.setattr(factors, "cluster_p", lambda *a: 0.0)
    assert 0.0 < study.infer(rows, values, 1)["p"] < 0.99


def test_the_checks_measure_what_they_say() -> None:
    """Every check again, by the plain definition, from the events and the prices."""
    bars = m5(70, 12, planted=0.9)
    m = study.mechanisms(bars, [], window(bars), market=False)
    h, name = 3, "S01_momentum"
    v, events = m.usable(h), sorted(m.events[name])
    row = study.checks(m, v, name, events, h, study.cost_models())
    taken = {i for i, _ in events}
    ratios = sorted(m.ratio[i] or 0.0 for i in range(m.lo, m.hi) if v.atr[i])
    low, high = ratios[len(ratios) // 3], ratios[2 * len(ratios) // 3]

    def third(i: int) -> int:
        x = m.ratio[i] or 0.0
        return 0 if x < low else 1 if x < high else 2

    move = {i: (bars[i + 1 + h].open - bars[i + 1].open) / a for i in range(m.lo, m.hi - 1 - h) if (a := v.atr[i])}
    control = [i for i in move if i not in taken]
    mine = [(i, side) for i, side in events if i in move]

    def edge(same: Any, own_session: bool) -> list[float]:
        out = []
        for i, side in mine:
            cell = [move[j] for j in control if v.london[j].hour == v.london[i].hour and same(i, j) and (own_session or v.session[j] != v.session[i])]
            out.append(side * (move[i] - statistics.fmean(cell)))
        return out

    hourly = edge(lambda i, j: v.london[i].minute == v.london[j].minute, True)  # one time of day, not a whole hour (L3)
    by_month = edge(lambda i, j: (v.london[i].year, v.london[i].month) == (v.london[j].year, v.london[j].month), False)
    by_third = edge(lambda i, j: third(i) == third(j), False)
    assert len(mine) > 100 and row["direction"]["n"] == row["volatility"]["n"] == len(mine)
    assert row["direction"]["edge"] == pytest.approx(statistics.fmean(by_month), abs=2e-6)
    assert row["direction"]["sell"] == pytest.approx(statistics.fmean(e for e, (_, side) in zip(by_month, mine, strict=True) if side < 0), abs=2e-6)
    assert row["volatility"]["edge"] == pytest.approx(statistics.fmean(by_third), abs=2e-6)
    of_hour: dict[int, list[float]] = {}
    for (i, _), e in zip(mine, hourly, strict=True):
        of_hour.setdefault(v.london[i].hour, []).append(e)
    best = max(of_hour, key=lambda x: sum(of_hour[x]))
    assert row["without_best_hour"] == pytest.approx(statistics.fmean(e for x, es in of_hour.items() if x != best for e in es), abs=2e-6)
    alone, free = [], 0
    for (i, _), e in zip(mine, hourly, strict=True):
        if i >= free:
            alone.append(e)
            free = i + h
    assert len(alone) < len(mine) and row["overlap"]["n"] == len(alone)
    assert row["overlap"]["edge"] == pytest.approx(statistics.fmean(alone), abs=2e-6)


def test_part_one_takes_the_signals_of_the_live_rule_whatever_the_book_did(monkeypatch: pytest.MonkeyPatch) -> None:
    times = schedule_times(datetime(2018, 1, 2, tzinfo=UTC), 7000, 1)
    g, price, bars = random.Random(3), 1300.0, []
    for t in times:
        o, price = price, price + g.gauss(0, 0.5)
        bars.append(engine.Bar(t, round(o, 2), round(max(o, price) + 0.2, 2), round(min(o, price) - 0.2, 2), round(price, 2), 0.2))
    w = jobs.Window(start=times[1500], end=times[-1] + timedelta(minutes=1))
    m, r = study.protocol_6(bars, w, market=False)
    assert sum(len(e) for e in m.events.values()) == len(r.decisions) > len(r.book.closed) > 5
    found = {(m.view.bars[i].time, study.PLAN["parts"]["protocol_6"]["groups"][name], side) for name, events in m.events.items() for i, side in events}
    assert found == {(d[0], d[1], 1 if d[2] == "BUY" else -1) for d in r.decisions}
    rows = study.measure(m)
    assert len(rows) == 6 and {r["minutes"] for r in rows} == {5, 15}
    out = study.summary(r)["groups"]["all"]
    assert out["net_doubled_r"] < out["net_stress_r"] < out["net_r"] < out["before_costs_r"]["edge"] and out["trades"] == len(r.book.closed)
    # the ATR of a decision, and its share of the 100-bar mean, are those of the last M5 bar completed at its close
    fives = backtest.aggregate_m1(m.view.bars, "M5")[0]
    slow = factors.atr_sma(fives, 14)
    seen = 0
    for i in range(m.lo, m.lo + 600):
        end = m.view.bars[i].time + timedelta(minutes=1)
        k = max(k for k, b in enumerate(fives) if b.time + FIVE <= end)
        if end - fives[k].time > scalp_replay.M5_STALE:
            assert m.view.atr[i] is None and m.ratio[i] is None
            continue
        last = [a for a in slow[k - 99 : k + 1] if a is not None]
        assert m.view.atr[i] == slow[k] and m.ratio[i] == pytest.approx(last[-1] / statistics.fmean(last)) and len(last) == 100
        seen += 1
    assert seen > 500
    monkeypatch.setattr(signals, "evaluate", lambda *a, **k: [])
    assert not any(study.protocol_6(bars, w, market=False)[0].events.values())


def test_the_plan_is_within_its_budget_and_its_data() -> None:
    parts, budget = study.PLAN["parts"], study.PLAN["budget"]
    rows = sum(len(p["groups"]) * len(p["windows"]) * len(study.PLAN["horizons_minutes"]) for p in parts.values())
    replays = len(parts["protocol_6"]["windows"])
    assert (rows + replays, rows + 2 * replays) == (budget["selection_units"], budget["executions"]) == (38, 40)
    for _, first, last in (w for p in parts.values() for w in p["windows"].values()):
        assert not (first < "2024-01-01" and last > "2021-12-31") and last <= "2025-09-25"
    assert [round(m.spread_at(engine.Bar(datetime(2024, 1, 10, 14, tzinfo=UTC), 1, 1, 1, 1, 9.0)) + 2 * m.slippage + m.commission_price, 4)
            for m in study.cost_models().values()] == [0.47, 0.87, 0.94]  # fmt: skip
    assert int(NAMES[0][1:3]) == 1 and len({n[:3] for n in NAMES}) == 9


def test_real_prices_need_the_approved_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(study.ENV, raising=False)
    monkeypatch.setattr(study, "MARKS", tmp_path)
    bars = m5(20, 1)
    for call in (lambda: study.mechanisms(bars, [], window(bars)), lambda: study.protocol_6(bars, window(bars)),
                 lambda: study.run(tmp_path, tmp_path / "r.json")):  # fmt: skip
        with pytest.raises(StudyRefused, match="not_authorized"):
            call()
    monkeypatch.setenv(study.ENV, "0" * 64)
    with pytest.raises(StudyRefused, match="not_authorized"):
        study.run(tmp_path, tmp_path / "r.json")
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(StudyRefused, match="dataset_missing"):
        study.run(tmp_path, tmp_path / "r.json")
    assert not list(tmp_path.iterdir())  # nothing was measured, so the one run is not used up


def _store(folder: Path, monkeypatch: pytest.MonkeyPatch, begin: datetime | None = None) -> None:
    """Synthetic files in the place of the registered ones, with short windows."""
    parts = json.loads(json.dumps(study.PLAN["parts"]))
    for k, (part, name) in enumerate((p, n) for p, spec in parts.items() for n in spec["windows"]):
        first = datetime.fromisoformat(parts[part]["windows"][name][1]).replace(tzinfo=UTC)
        first = begin or first
        minutes = parts[part]["bar_minutes"]
        times = schedule_times(first, 6000 if minutes == 1 else 3000, minutes)
        if minutes == 1:
            raw = thirdparty_bytes(times, seed=k)
        else:
            raw = mt5_bytes(times, seed=k).decode().replace("# tick_value=1\n", "# tick_value=1\n# volume_min=0.01\n# volume_step=0.01\n").encode()
        sha = hashlib.sha256(raw).hexdigest()
        (folder / sha).write_bytes(raw)
        parts[part]["windows"][name] = [sha, (times[0] + timedelta(days=1)).date().isoformat(), times[-1].date().isoformat()]
    monkeypatch.setitem(study.PLAN, "parts", parts)


def test_the_control_voids_the_study_by_the_registered_class() -> None:
    def decisions(registered: str, final: str) -> dict[str, Any]:
        return {"mechanisms": {"factors": {"S06_control": {"registered_class": registered, "class": final}}}}

    assert study.is_void(decisions("PROMISING_EXPLORATORY", "WEAK")) and not study.is_void(decisions("WEAK", "WEAK"))


def test_the_run_happens_once_and_counts_its_trials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(runner, "check_third_party_clock", lambda meta: {"format": meta["format"], "clock_verified": True})
    store, marks = tmp_path / "store", tmp_path / "ledger"
    store.mkdir()
    marks.mkdir()
    monkeypatch.setattr(study, "MARKS", marks)
    before = study.plan_sha256()
    _store(store, monkeypatch)
    ready = study.readiness(store)
    assert set(ready) == {"protocol_6 2018-2019", "protocol_6 2020-2021", "mechanisms 2024-2025", "mechanisms 2019-2020"}
    assert all(0 < r["usable"]["15"] <= r["usable"]["5"] <= r["bars_in_hours"] for r in ready.values())
    assert study.plan_sha256() != before
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(StudyRefused, match="no_place_for_the_result"):
        study.run(store, tmp_path / "missing" / "result.json")
    real = study.decide

    def control_passes(rows: Any) -> dict[str, Any]:
        found = real(rows)
        if "S06_control" in found["factors"]:
            found["factors"]["S06_control"]["registered_class"] = "PROMISING_EXPLORATORY"
        return found

    monkeypatch.setattr(study, "decide", control_passes)
    out = tmp_path / "result.json"
    body = study.run(store, out)
    assert body["trials"] == {"selection_units": 38, "executions": 40} and body["void"] is True
    assert all(r["ended_early"] is False for r in body["replay_protocol_6"].values())
    saved = json.loads(out.read_text())
    sealed = saved.pop("sha256")
    assert sealed == body["sha256"] == hashlib.sha256(runner.canonical(saved)).hexdigest()
    notes = [json.loads(x) for x in next(marks.iterdir()).read_text().splitlines()]
    assert [n["event"] for n in notes] == ["started", *["measured"] * 4, "finished"] and notes[-1]["result_sha256"] == sealed
    out.unlink()
    copy = tmp_path / "copy"
    store.rename(copy)
    for folder, target in ((copy, out), (copy, tmp_path / "another.json")):  # neither another name nor another place is a second run
        with pytest.raises(StudyRefused, match="already_run"):
            study.run(folder, target)


def test_a_run_that_breaks_is_used_up_and_says_how_far_it_came(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(study, "MARKS", tmp_path)
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    monkeypatch.setattr(study, "_load", lambda *a: (None, [], None))

    def broken(*a: Any) -> dict[str, Any]:
        raise ValueError("price 2000.10")

    monkeypatch.setattr(study, "_measure_all", broken)
    with pytest.raises(ValueError, match="price"):
        study.run(tmp_path, tmp_path / "r.json")
    (mark,) = tmp_path.iterdir()
    assert [json.loads(x)["event"] for x in mark.read_text().splitlines()] == ["started", "failed"] and "2000" not in mark.read_text()
    with pytest.raises(StudyRefused, match="already_run"):
        study.run(tmp_path, tmp_path / "other.json")


def test_what_the_run_derives_is_checked_before_it_starts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(runner, "check_third_party_clock", lambda meta: {"format": meta["format"], "clock_verified": True})
    _store(tmp_path, monkeypatch)

    def refused(*a: Any) -> Any:
        raise runner.RunError("timeframe_mismatch", "H1")

    monkeypatch.setattr(runner, "aggregate_export", refused)
    with pytest.raises(runner.RunError, match="timeframe_mismatch"):
        study.readiness(tmp_path)


@pytest.mark.parametrize("begin", [datetime(2022, 3, 1, tzinfo=UTC), datetime(2025, 10, 1, tzinfo=UTC), datetime(2026, 8, 12, tzinfo=UTC)])
def test_reserved_and_protected_years_are_refused(begin: datetime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(runner, "check_third_party_clock", lambda meta: {"format": meta["format"], "clock_verified": True})
    _store(tmp_path, monkeypatch, begin)
    with pytest.raises((runner.RunError, StudyRefused, ValueError), match=r"refused|holdout"):
        study.readiness(tmp_path)


def test_the_plan_names_the_code_that_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    one = study.plan_sha256()
    assert one == study.plan_sha256()
    monkeypatch.setattr(factors, "catalog_sha256", lambda: "0" * 64)
    two = study.plan_sha256()
    monkeypatch.setattr(scalp_replay_p6, "identity", lambda config: "0" * 64)
    assert len({one, two, study.plan_sha256()}) == 3
