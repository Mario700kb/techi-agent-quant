"""The LAB study of the two dollar / silver hypotheses (``techi-cross-asset-study/1``). SYNTHETIC prices only."""

from __future__ import annotations

import itertools
import json
import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import candidates, spec
from maq_api.features import confirmation as cf
from maq_api.features import crossasset as ca
from maq_api.features import featurefile
from maq_api.features import multiseries as ms
from research_engine import cross_asset_study as study
from research_engine import engine, holidays

HOUR = timedelta(hours=1)
LEGS = (*ca.PROXY_SYMBOLS, ca.SILVER)


def hours(days: int, start: datetime = datetime(2024, 1, 7, 23, tzinfo=UTC)) -> list[datetime]:
    """The gold hours of ``days`` calendar days (US winter: break 22:00-23:00 UTC, weekend Fri 22:00 - Sun 23:00)."""
    out = []
    for k in range(days * 24):
        t = start + k * HOUR
        closed = t.hour == 22 or t.weekday() == 5 or (t.weekday() == 4 and t.hour >= 22) or (
            t.weekday() == 6 and t.hour < 23)  # fmt: skip
        if not closed:
            out.append(t)
    return out


class World:
    """Gold driven by the dollar and silver plus its own noise; ``push`` adds a move of gold alone."""

    def __init__(self, days: int = 90, seed: int = 5) -> None:
        rng = random.Random(seed)
        self.times = hours(days)
        self.u = [rng.gauss(0, 0.0005) for _ in self.times]
        self.s = [rng.gauss(0, 0.002) for _ in self.times]
        self.own = [rng.gauss(0, 0.0004) for _ in self.times]

    def at(self, day: date, hour: int) -> int:
        return self.times.index(datetime(day.year, day.month, day.day, hour, tzinfo=UTC))

    def bars(self) -> list[engine.Bar]:
        level, out = math.log(2000.0), []
        for t, u, s, e in zip(self.times, self.u, self.s, self.own, strict=True):
            before, level = math.exp(level), level - 0.8 * u + 0.4 * s + e
            after = math.exp(level)
            out.append(
                engine.Bar(
                    t, before, max(before, after) + 0.5, min(before, after) - 0.5, after, 0.2
                )
            )
        return out

    def series(self) -> dict[str, ms.Series]:
        out = {}
        for sym in LEGS:
            level, rows = 0.0, []
            for t, u, s in zip(self.times, self.u, self.s, strict=True):
                # every leg moves so that the proxy changes by exactly ``u``
                level += s if sym == ca.SILVER else u * ca.ORIENTATION[sym]
                p = math.exp(level)
                rows.append((t, p, p, p, p))
            out[sym] = ms.Series(
                symbol=sym, timeframe_minutes=60, rows=tuple(rows), source={"server": "SIM"}
            )
        return out

    def period(self, series: dict[str, ms.Series] | None = None) -> study.Period:
        return study.prepare("synthetic", self.bars(), series or self.series(), 60)


def columns(
    w: World, series: dict[str, ms.Series] | None = None, **kw: Any
) -> dict[str, list[float | None]]:
    bars = w.bars()
    return cf.compute(
        [b.time + HOUR for b in bars], [b.close for b in bars], series or w.series(), **kw
    )


def weekdays(w: World, first: int = 40) -> list[date]:
    return sorted({t.date() for t in w.times if t.weekday() < 5})[first:-1]


# ---------------------------------------------------------------------------- the inputs
def test_the_unexplained_move_equals_an_independent_calculation() -> None:
    w = World()
    got = columns(w)
    i = w.at(weekdays(w)[3], 13)  # the bar that closes at 14:00
    gold = [math.log(b.close) for b in w.bars()]
    g1 = [None, *(b - a for a, b in itertools.pairwise(gold))]
    # solve the normal equations by descent on the residual sum instead of the closed form
    b_u = b_s = 0.0
    window = range(i - 499, i + 1)
    for _ in range(400):
        for which in (0, 1):
            x = w.u if which == 0 else w.s
            rest = [float(g1[k] or 0) - (0.0 if which == 0 else b_u * w.u[k]) - (b_s * w.s[k] if which == 0 else 0.0)
                    for k in window]  # fmt: skip
            value = sum(r * x[k] for r, k in zip(rest, window, strict=True)) / sum(
                x[k] ** 2 for k in window
            )
            b_u, b_s = (value, b_s) if which == 0 else (b_u, value)
    sd = math.sqrt(
        sum((float(g1[k] or 0) - b_u * w.u[k] - b_s * w.s[k]) ** 2 for k in window) / 500
    )
    move = gold[i] - gold[i - 6]
    explained = b_u * sum(w.u[i - 5 : i + 1]) + b_s * sum(w.s[i - 5 : i + 1])
    assert got["xau_unexplained_z6"][i] == pytest.approx(
        (move - explained) / (math.sqrt(6) * sd), rel=1e-6
    )
    assert got["xau_explained_share6"][i] == pytest.approx(explained / move, rel=1e-6)
    assert got["xau_move_z6"][i] == pytest.approx(move / (math.sqrt(6) * sd), rel=1e-6)
    assert b_u == pytest.approx(-0.8, abs=0.1) and b_s == pytest.approx(0.4, abs=0.03)


def test_the_dollar_share_equals_an_independent_calculation_and_needs_a_negative_link() -> None:
    w = World()
    i = w.at(weekdays(w)[3], 7)
    gold = [math.log(b.close) for b in w.bars()]
    window = range(i - 499, i + 1)
    beta = sum((gold[k] - gold[k - 1]) * w.u[k] for k in window) / sum(w.u[k] ** 2 for k in window)
    expected = (gold[i] - gold[i - 24]) / (beta * sum(w.u[i - 23 : i + 1]))
    assert columns(w)["xau_usd_done_24"][i] == pytest.approx(expected, rel=1e-6)
    turned = {s: v if s == ca.SILVER else ms.Series(s, 60, tuple((r[0], *(1 / x for x in r[1:])) for r in v.rows), v.source)
              for s, v in w.series().items()}  # fmt: skip
    assert columns(w, turned)["xau_usd_done_24"][i] is None  # gold rising with the dollar: no rule


def test_values_exist_at_the_two_decision_hours_only_and_after_a_full_window() -> None:
    w = World()
    got = columns(w)
    for name, hour in (("xau_unexplained_z6", 14), ("xau_usd_done_24", 8)):
        found = [i for i, v in enumerate(got[name]) if v is not None]
        assert found and min(found) >= 500
        assert {(w.times[i] + HOUR).hour for i in found} == {hour}


def test_a_later_bar_never_changes_an_earlier_value() -> None:
    w = World()
    before, cut = columns(w), w.at(weekdays(w)[5], 13)
    old = columns(w, lagged=True)
    for k in range(cut + 1, len(w.times)):
        w.u[k], w.s[k], w.own[k] = 0.01, -0.02, 0.03
    after = columns(w)
    for name in cf.FEATURES:
        assert after[name][: cut + 1] == before[name][: cut + 1]
        assert columns(w, lagged=True)[name][: cut + 1] == old[name][: cut + 1]
    assert before["xau_unexplained_z6"][cut] is not None


@pytest.mark.parametrize("symbol", LEGS)
@pytest.mark.parametrize(
    "hour", [13, 7]
)  # the last bar and the bar at the start of the six-hour move
def test_a_missing_dollar_or_silver_bar_means_no_trade_that_day(symbol: str, hour: int) -> None:
    w = World()
    day = weekdays(w)[4]
    i, series = w.at(day, 13), w.series()
    gone = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    s = series[symbol]
    series[symbol] = ms.Series(symbol, 60, tuple(r for r in s.rows if r[0] != gone), s.source)
    got = columns(w, series)
    assert got["xau_unexplained_z6"][i] is None and got["xau_explained_share6"][i] is None
    assert got["xau_unexplained_z6"][w.at(weekdays(w)[5], 13)] is not None


def test_a_closed_day_and_a_missing_gold_hour_give_nothing() -> None:
    w = World()
    day = weekdays(w)[4]
    assert columns(w, closed_days={day})["xau_unexplained_z6"][w.at(day, 13)] is None
    k = w.at(day, 10)
    for x in (w.times, w.u, w.s, w.own):
        del x[k]
    assert columns(w)["xau_unexplained_z6"][w.at(day, 13)] is None


def test_the_old_confirmation_uses_the_day_before_with_todays_gold_move() -> None:
    w = World()
    days = weekdays(w)
    i, j = w.at(days[4], 13), w.at(days[3], 13)
    now, old = columns(w), columns(w, lagged=True)
    assert old["xau_move_z6"][i] == now["xau_move_z6"][i]
    fit = cf.two_factor([math.log(b.close / a.close) for a, b in zip(w.bars()[i - 500 : i], w.bars()[i - 499 : i + 1], strict=True)],
                        w.u[i - 499 : i + 1], w.s[i - 499 : i + 1])  # fmt: skip
    assert fit is not None
    explained = fit[0] * sum(w.u[j - 5 : j + 1]) + fit[1] * sum(w.s[j - 5 : j + 1])
    move = math.log(w.bars()[i].close / w.bars()[i - 6].close)
    assert old["xau_explained_share6"][i] == pytest.approx(explained / move, rel=1e-6)


# ---------------------------------------------------------------------------- the rules through the engine
def push(w: World, day: date, size: float, back: float = 0.0) -> None:
    """Gold alone moves by ``size`` in the six hours before 14:00 and by ``back`` in the six hours after."""
    i = w.at(day, 13)
    for k in range(i - 5, i + 1):
        w.u[k] = w.s[k] = 0.0
        w.own[k] = size / 6
    for k in range(i + 1, i + 7):
        w.u[k] = w.s[k] = w.own[k] = 0.0
        w.own[k] = back / 6


def trade_on(rows: list[dict[str, Any]], day: date) -> dict[str, Any] | None:
    found = [r for r in rows if str(r["entry"]).startswith(day.isoformat())]
    assert len(found) <= 1  # one trade a day
    return found[0] if found else None


@pytest.mark.parametrize(("size", "side"), [(0.006, "sell"), (-0.006, "buy")])
def test_b_fades_gold_alone_at_14_and_leaves_at_20(size: float, side: str) -> None:
    w = World()
    day = weekdays(w)[6]
    push(w, day, size, back=-size / 2)
    p = w.period()
    _, rows = study.simulate(study.specification("B"), p, p.inputs)
    t = trade_on(rows, day)
    assert t is not None and t["side"] == side and t["r"] > 0
    assert "T14:00" in t["entry"] and "T20:00" in t["exit"] and t["reason"] == "at_time"
    _, other = study.simulate(study.specification("B", other_side=True), p, p.inputs)
    assert trade_on(other, day) is None  # never both the rule and its control


def test_b_leaves_an_explained_move_to_its_control() -> None:
    w = World()
    day = weekdays(w)[6]
    push(w, day, 0.0)
    for k in range(w.at(day, 13) - 5, w.at(day, 13) + 1):
        w.s[k] = 0.0025  # silver leads gold up
    p = w.period()
    assert trade_on(study.simulate(study.specification("B"), p, p.inputs)[1], day) is None
    t = trade_on(study.simulate(study.specification("B", other_side=True), p, p.inputs)[1], day)
    assert t is not None and t["side"] == "sell"


@pytest.mark.parametrize(("dollar", "side"), [(-1, "buy"), (1, "sell")])
def test_a_follows_the_dollar_only_while_gold_lags(dollar: int, side: str) -> None:
    w = World()
    day = weekdays(w)[6]
    i = w.at(day, 7)
    for k in range(i - 23, i + 1):
        w.u[k], w.s[k], w.own[k] = dollar * 0.0004, 0.0, dollar * 0.8 * 0.0004  # gold stands still
    p = w.period()
    t = trade_on(study.simulate(study.specification("A"), p, p.inputs)[1], day)
    assert t is not None and t["side"] == side and "T08:00" in t["entry"]
    assert (
        trade_on(study.simulate(study.specification("A", other_side=True), p, p.inputs)[1], day)
        is None
    )
    for k in range(i - 23, i + 1):
        w.own[k] = -dollar * 0.0004  # gold went further than the dollar implies
    p = w.period()
    assert trade_on(study.simulate(study.specification("A"), p, p.inputs)[1], day) is None
    done = trade_on(study.simulate(study.specification("A", other_side=True), p, p.inputs)[1], day)
    assert done is not None and done["side"] == side


@pytest.mark.parametrize(("multiplier", "cost"), [(1.0, 0.37), (2.0, 0.74)])
def test_a_round_trip_costs_what_the_plan_says(multiplier: float, cost: float) -> None:
    w = World()
    day = weekdays(w)[6]
    push(w, day, 0.006)  # then gold stands still until the exit
    p = w.period()
    result, _ = study.simulate(study.specification("B"), p, p.inputs, multiplier)
    t = next(t for t in result.trades if t.entry_time.startswith(day.isoformat()))
    assert t.net / (t.volume * 100) == pytest.approx(-cost, abs=1e-6)
    assert abs(t.entry_price - t.stop) > 0 and t.target is None


def with_minutes(w: World, gone: dict[datetime, int]) -> study.Period:
    """The world's hours with the given minute missing from some of them (a partial hour with 59 source minutes)."""
    out = []
    for b in w.bars():
        minute = gone.get(b.time)
        if minute is None:
            out.append(b)
            continue
        inner = tuple(engine.Bar(b.time + timedelta(minutes=m), b.open, b.high, b.low, b.close, 0.2)
                      for m in range(60) if m != minute)  # fmt: skip
        out.append(engine.Bar(b.time, b.open, b.high, b.low, b.close, 0.2, True, inner))
    return study.prepare("synthetic", out, w.series(), 1)


@pytest.mark.parametrize("hour", [14, 20])
def test_a_missing_minute_in_the_entry_or_exit_hour_changes_neither_time(hour: int) -> None:
    w = World()
    day = weekdays(w)[6]
    push(w, day, 0.006, back=-0.003)
    p = with_minutes(w, {datetime(day.year, day.month, day.day, hour, tzinfo=UTC): 30})
    t = trade_on(study.simulate(study.specification("B"), p, p.inputs)[1], day)
    assert t is not None and "T14:00" in t["entry"] and "T20:00" in t["exit"]
    assert t["late"] is False and t["missing_minutes"] == (1 if hour == 14 else 0)


def test_a_decision_never_reads_an_incomplete_hour() -> None:
    w = World()
    day = weekdays(w)[6]
    push(w, day, 0.006)
    p = with_minutes(w, {datetime(day.year, day.month, day.day, 13, tzinfo=UTC): 59})
    assert trade_on(study.simulate(study.specification("B"), p, p.inputs)[1], day) is None


def test_a_missing_exit_hour_is_counted_as_a_late_exit() -> None:
    w = World()
    day = weekdays(w)[6]
    push(w, day, 0.006)
    k = w.at(day, 20)
    for x in (w.times, w.u, w.s, w.own):
        del x[k]
    p = w.period()
    t = trade_on(study.simulate(study.specification("B"), p, p.inputs)[1], day)
    assert t is not None and t["late"] is True and "T21:00" in t["exit"]


def test_the_evaluation_reports_every_pass_rule_and_can_reject() -> None:
    w = World(days=120)
    for n, day in enumerate(weekdays(w)[::3]):
        size = 0.006 if n % 2 else -0.006
        push(w, day, size, back=-size / 2)
    p = w.period()
    good = study.evaluate("B", [p, p], seeds=20)
    assert set(good["checks"]) == set(study.PLAN["pass_rules"]) - {"family", "alpha"}
    assert (
        good["checks"]["mean_net_r"] and good["checks"]["doubled_cost"] and good["level"] == 0.025
    )
    assert good["arms"]["doubled_cost"]["mean_r"] < good["arms"]["base"]["mean_r"]
    assert set(good["periods"]["synthetic"]["gates"]) == {"G1", "G2", "G3", "G4", "G5"}
    assert good["periods"]["synthetic"]["execution"]["late_exits"] == 0
    assert set(good["diagnostics"]) == {"lead_over_control_1", "season", "entry_one_hour_later"}
    silent = study.Period(
        p.name, p.bars, 60, p.inputs, {k: [None] * len(v) for k, v in p.old_inputs.items()}
    )
    assert (
        study.evaluate("B", [silent], seeds=5)["checks"]["controls"] is False
    )  # a control without trades is no win
    noise = study.evaluate("B", [World(days=120, seed=8).period()], seeds=20)
    assert noise["passed"] is False
    assert study.evaluate("A", [p], first_passed=True, seeds=5)["level"] == 0.05


# ---------------------------------------------------------------------------- limits
def test_nothing_runs_without_the_approved_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for value in (None, "yes", "0" * 64):
        if value is None:
            monkeypatch.delenv(study.ENV, raising=False)
        else:
            monkeypatch.setenv(study.ENV, value)
        with pytest.raises(study.StudyRefused, match="not_authorized"):
            study.run("B", tmp_path, tmp_path / "r.json")
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(study.StudyRefused, match="order"):  # B before A
        study.run("A", tmp_path, tmp_path / "r.json")
    with pytest.raises(study.StudyRefused, match="dataset_missing"):
        study.run("B", tmp_path, tmp_path / "r.json")
    (tmp_path / study.PLAN["dollar_silver"]).write_bytes(b"other bytes")
    with pytest.raises(study.StudyRefused, match="dataset_mismatch"):
        study.run("B", tmp_path, tmp_path / "r.json")
    assert not (tmp_path / "r.json").exists()
    body = {"plan_sha256": study.plan_sha256(), "hypothesis": "B", "passed": True}
    (tmp_path / "b.json").write_text(json.dumps({**body, "sha256": "0" * 64}))
    with pytest.raises(study.StudyRefused, match="changed"):
        study.run("A", tmp_path, tmp_path / "r.json", first_result=tmp_path / "b.json")


def test_market_periods_cannot_be_traded_around_the_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(study.ENV, raising=False)
    w = World(days=30)
    p = study.prepare("real", w.bars(), w.series(), 60, market=True)
    for call in (
        lambda: study.evaluate("B", [p]),
        lambda: study.simulate(study.specification("B"), p, p.inputs),
    ):
        with pytest.raises(study.StudyRefused, match="not_authorized"):
            call()
    assert study.readiness([p])["real"]["B"]["decision_days"] > 0


def test_the_plan_is_the_frozen_one() -> None:
    h = study.PLAN["hypotheses"]
    assert h["B"] == {"title": "Unconfirmed gold move", "decision_utc": "14:00", "exit_utc": "20:00",
                      "stop_atr14": 1.5, "size_std": 1.0, "explained_share": 0.5}  # fmt: skip
    assert h["A"] == {"title": "Unfinished dollar pass-through", "decision_utc": "08:00", "exit_utc": "16:00",
                      "stop_atr14": 2.0, "dollar_std": 1.0}  # fmt: skip
    assert (cf.WINDOW, cf.MOVE_BARS, cf.DOLLAR_BARS) == (500, 6, 24) and "C" not in h


def test_every_documented_closure_is_a_day_without_a_trade() -> None:
    for entry in holidays.ENTRIES:
        day = date.fromisoformat(entry[0])
        assert day in study.short_days(day.year), entry[:2]
    assert date(2018, 3, 30) in study.short_days(2018) and date(
        2021, 6, 18
    ) not in study.short_days(2021)
    assert all(len(study.short_days(y)) <= 14 for y in range(2018, 2026))


def test_the_new_inputs_are_not_offered_to_a_generator_and_no_campaign_supplies_them() -> None:
    offered = {v["feature"] for v in candidates.EXTERNAL_INDICATORS_V4.values()}
    assert not offered & set(spec.STUDY_FEATURES) and set(spec.STUDY_FEATURES) == set(cf.FEATURES)
    w = World(days=30)
    bars = w.bars()
    given = featurefile.external_columns([b.time + HOUR for b in bars], [b.close for b in bars], w.series(),
                                         max_staleness=3 * HOUR)  # fmt: skip
    with pytest.raises(engine.UnsupportedFeature, match="no aligned values"):
        engine.run(study.specification("B"), bars, study.CONTRACT, study.costs(), clock_rule="gmt2_gmt3_us_dst",
                   external=given)  # fmt: skip
