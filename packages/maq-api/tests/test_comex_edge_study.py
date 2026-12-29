"""The COMEX study on SYNTHETIC prices and flow only: it finds knowledge that the price does not hold, is not fooled by flow that repeats the
price, finds nothing in noise, reads nothing that arrived later, and touches real prices only once and only with the approved plan."""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api.features import orderflow as of
from maq_api.research import jobs, lab_looks
from research_engine import comex_cells as cc
from research_engine import comex_edge_study as study
from research_engine import comex_m1_study as m1
from research_engine import engine, factors
from research_engine import scalp_edge_study as base
from research_engine.cross_asset_study import StudyRefused

from .ws_c_synthetic import mt5_bytes, schedule_times

START = datetime(2024, 1, 8, tzinfo=UTC)
FIVE = timedelta(minutes=5)


def world(days: int, seed: int, *, knows: float = 0.0, momentum: float = 0.0) -> tuple[list[engine.Bar], dict[int, cc.Minute]]:
    """A random walk of gold, 05:00-20:55 UTC, and the flow of each five minutes. ``knows``: a burst of buying (selling) comes before a move of
    that many ATR. ``momentum``: a large move goes on, and the flow only repeats the move it stands beside."""
    g, price, push, out, minutes = random.Random(seed), 2000.0, 0.0, [], {}
    for d in range(days):
        day = START + timedelta(days=d)
        if day.weekday() > 4:
            continue
        for k in range(16 * 12):
            t = day + timedelta(hours=5) + k * FIVE
            burst = g.choice((-1, 1)) if g.random() < 0.02 else 0
            shock = momentum and g.random() < 0.02
            move = 7.0 * g.choice((-1, 1)) if shock else g.gauss(0, 1.0) + push
            push = knows * 1.8 * burst if knows else momentum * 1.8 * (1 if move > 0 else -1) if shock else 0.0
            o, price = price, price + move
            out.append(engine.Bar(t, round(o, 2), round(max(o, price) + 0.4, 2), round(min(o, price) - 0.4, 2), round(price, 2), 0.2))
            lean = 60 * burst if not momentum else 12 * move
            for m in range(5):
                net = round(g.gauss(0, 10) + lean)
                a, b = o + move * m / 5, o + move * (m + 1) / 5
                minutes[int(t.timestamp()) + 60 * m - cc.LEAD] = cc.Minute(
                    int(t.timestamp()) + 60 * m - cc.LEAD, "GCJ4", a, max(a, b), min(a, b), b, ofi=round(g.gauss(0, 30)), depth=10.0, updates=50,
                    buy=200 + max(net, 0), sell=200 + max(-net, 0), trades=9, open=a, high=max(a, b), low=min(a, b), close=b,
                    mid_at=o if m == 0 else a)  # fmt: skip
            minutes[int((t + FIVE).timestamp()) - cc.LEAD] = cc.Minute(  # after the last bar of a day the quote at its close
                int((t + FIVE).timestamp()) - cc.LEAD, "GCJ4", price, price, price, price, mid_at=price)  # fmt: skip
    return out, minutes


def path_world(days: int, seed: int, kind: str, size: float) -> tuple[list[engine.Bar], dict[int, cc.Minute]]:
    """Worlds in which the flow knows NOTHING beyond the price (the review of 2026-12-27). ``fade``: the price turns after every new 60-minute
    extreme and the flow is noise. ``linear``: a part of each bar's move goes on, and the flow is that move plus noise. ``walk``: neither."""
    g, price, push, out, minutes, past = random.Random(seed), 2000.0, 0.0, [], {}, []
    for d in range(days):
        day = START + timedelta(days=d)
        if day.weekday() > 4:
            continue
        for k in range(16 * 12):
            t, path = day + timedelta(hours=5) + k * FIVE, [price]
            for _ in range(20):
                path.append(path[-1] + g.gauss(0, 1.9 / 20**0.5) + push / 20)
            o, price, high, low = price, path[-1], max(path), min(path)
            out.append(engine.Bar(t, round(o, 2), round(high, 2), round(low, 2), round(price, 2), 0.2))
            old, push = past[-12:], 0.0
            if kind == "fade" and len(old) == 12:
                up, down = high > max(h for h, _ in old), low < min(x for _, x in old)
                push = 0.0 if up == down else -size if up else size
            elif kind == "linear":
                push = size * (price - o)
            past.append((high, low))
            lean = 12 * (price - o) if kind == "linear" else 0.0
            for m in range(5):
                part = [x + g.gauss(0, 0.07) for x in path[4 * m : 4 * m + 5]]
                net, start = round(g.gauss(0, 30) + lean), int(t.timestamp()) + 60 * m - cc.LEAD
                minutes[start] = cc.Minute(start, "GCJ4", part[0], max(part), min(part), part[-1], ofi=round(g.gauss(0, 30) + lean), depth=10.0,
                                           updates=50, buy=200 + max(net, 0), sell=200 + max(-net, 0), trades=9, open=1.0, high=1.0, low=1.0, close=1.0,
                                           mid_at=path[4 * m] + g.gauss(0, 0.07))  # fmt: skip
            start = int((t + FIVE).timestamp()) - cc.LEAD
            minutes[start] = cc.Minute(start, "GCJ4", price, price, price, price, mid_at=price)
    return out, minutes


def window(bars: list[engine.Bar], skip: int = 30) -> jobs.Window:
    return jobs.Window(start=bars[0].time + timedelta(days=skip), end=bars[-1].time + FIVE)


def measured(made: tuple[list[engine.Bar], dict[int, cc.Minute]], monkeypatch: pytest.MonkeyPatch, *names: str) -> dict[tuple[str, int], dict[str, Any]]:
    bars, minutes = made
    now, late = (study.market(bars, minutes, window(bars), late=x, real=False) for x in (0, 1))
    for m in (now, late):
        for name in set(m.events) - set(names):
            del m.events[name]
    monkeypatch.setitem(study.PLAN, "horizons_minutes", [5])
    return {(r["factor"], r["minutes"]): r for r in study.measure(now, late)}


def test_flow_that_knows_more_than_the_price_passes_every_check(monkeypatch: pytest.MonkeyPatch) -> None:
    row = measured(world(300, 1, knows=0.9), monkeypatch, "C02_net_volume")["C02_net_volume", 5]
    assert row["edge_ci_low"] > 0 and row["price"]["ci_low"] > 0.3
    assert row["confirm"]["price"] and row["confirm"]["direction"] and row["confirm"]["overlap"]


def test_flow_that_only_repeats_the_price_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    """The price goes on after a large move and the flow stands beside it: a plain test finds an "edge of the flow"."""
    row = measured(world(300, 2, momentum=0.9), monkeypatch, "C02_net_volume")["C02_net_volume", 5]
    assert row["edge_ci_low"] > 0
    assert row["confirm"]["price"] is False


@pytest.mark.parametrize(("kind", "size", "name"), [("fade", 2.5, "C05_exhaustion"), ("linear", 0.3, "C01_quote_imbalance")])
def test_a_price_effect_is_never_sold_as_flow(monkeypatch: pytest.MonkeyPatch, kind: str, size: float, name: str) -> None:
    """Both worlds gave GO before the review: a plain edge above the costs, and flow that knows nothing."""
    rows = {w: list(measured(path_world(230, seed, kind, size), monkeypatch, name, "C09_placebo").values()) for w, seed in (("2024", 1), ("2025", 2))}
    mine = [r for rs in rows.values() for r in rs if r["factor"] == name]
    assert all(r["edge_ci_low"] > 0 for r in mine) and not all(r["confirm"]["price"] for r in mine)
    assert study.decide(rows)["factors"][name]["verdict"] == "NO-GO"


def test_gc_ahead_is_not_the_five_seconds_between_two_clocks() -> None:
    """GC and gold are one walk with a little noise: the sign of the difference must not come from the first or last seconds of the bar."""
    bars, minutes = path_world(90, 7, "walk", 0.0)
    m = study.market(bars, minutes, window(bars), real=False)
    late = study.market(bars, minutes, window(bars), late=1, real=False)
    events = m.events["C08_gc_ahead"]
    against = sum(s * (bars[i].close - bars[i].open) < 0 for i, s in events) / len(events)
    assert len(events) > 200 and 0.4 < against < 0.6
    assert late.events["C08_gc_ahead"] == [(i + 1, s) for i, s in events if bars[i + 1].time - bars[i].time == FIVE]


def test_the_price_alone_is_measured_on_the_same_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    bars, minutes = path_world(230, 3, "linear", 0.4)
    monkeypatch.setitem(study.PLAN, "horizons_minutes", [5])
    m = study.market(bars, minutes, window(bars), real=False)
    (row,) = study.price_only(m)
    assert row["factor"] == "P10_price_only" and row["edge_ci_low"] > 0  # what goes on after a move needs no COMEX data
    with pytest.raises(StudyRefused, match="not_authorized"):
        study.price_only(study.replace(m, market=True))


def test_the_splits_describe_every_event_once_and_decide_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    bars, minutes = world(120, 1, knows=0.9)
    change = START.date() + timedelta(days=60)
    for k, c in minutes.items():
        if datetime.fromtimestamp(k, UTC).date() >= change:
            c.contract = "GCM4"
    row = measured((bars, minutes), monkeypatch, "C02_net_volume")["C02_net_volume", 5]
    assert set(row["splits"]) == {"side", "session", "volatility", "trend", "quarter", "contract"}
    assert all(sum(x["n"] for x in parts.values()) == row["n_events"] for parts in row["splits"].values())
    m = study.market(bars, minutes, window(bars), real=False)
    assert len(m.near_roll) == 5 and change in m.near_roll and row["splits"]["contract"]["near_roll"]["n"] > 0
    rows = {w: [dict(row), {**row, "factor": "C09_placebo", "p": 0.9}] for w in ("2024", "2025")}
    before = study.decide(rows)["factors"]["C02_net_volume"]
    for rs in rows.values():
        rs[0]["splits"] = {}
    assert study.decide(rows)["factors"]["C02_net_volume"] == before


def test_noise_gives_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {w: list(measured(world(260, seed), monkeypatch, "C02_net_volume", "C04_absorption", "C09_placebo").values()) for w, seed in (("a", 5), ("b", 6))}
    found = study.decide(rows)
    assert found["void"] is False and "GO" not in {v["verdict"] for v in found["factors"].values()}


def test_nothing_that_arrived_later_changes_an_event() -> None:
    bars, minutes = world(40, 3, knows=0.9)
    v = factors.view(bars)
    whole, _ = study.conditions(v, study.flows(bars, minutes))
    i = 25 * 192 + 100
    at = int((bars[i].time + FIVE).timestamp()) - cc.LEAD
    cut = {k: m for k, m in minutes.items() if k + 60 <= at}
    cut[at] = cc.Minute(at, "GCJ4", 0, 0, 0, 0, mid_at=minutes[at].mid_at)  # of the cell that is just beginning only the quote at the close
    assert len(cut) < len(minutes)
    short, _ = study.conditions(factors.view(bars[: i + 1]), study.flows(bars[: i + 1], cut))
    assert {k: [e for e in x if e[0] <= i] for k, x in whole.items()} == short and any(short.values())


def test_the_nine_conditions_say_what_the_plan_says() -> None:
    n = 14
    times = [datetime(2024, 3, 5, 9, tzinfo=UTC) + k * FIVE for k in range(n)]
    v = factors.View([engine.Bar(t, 100, 101, 99, 100, 0.2) for t in times], [1.0] * n, times, [date(2024, 3, 5)] * n)
    flat = study.Flow("GCJ4", 0, 100, 100, 0.0, 100.1, 99.9, 100.0, 100.0)

    def last(**change: Any) -> dict[str, int]:
        found = [flat] * (n - 1) + [study.Flow("GCJ4", *(change.get(k, getattr(flat, k)) for k in study.Flow.__slots__[1:]))]
        with pytest.MonkeyPatch.context() as patch:  # "usual" is 1 for every figure
            patch.setattr(study, "usual", lambda _, xs: [1.0] * len(xs))
            events, ready = study.conditions(v, found)
        assert ready[-1]
        return {k[:3]: s for k, e in events.items() for i, s in e if i == n - 1}

    assert last() == {}
    assert last(pressure=-3.0) == {"C01": -1}
    assert last(delta=5) == {"C02": 1, "C03": 1, "C04": -1}  # strong buying that moved nothing
    assert last(high=101.0, delta=-1) == {"C03": -1, "C05": -1}
    assert last(close=102.0, high=102.0, delta=1) == {"C06": 1}
    assert last(close=102.0, high=102.0, delta=-1) == {"C05": -1, "C07": -1}
    assert last(at=102.0) == {"C08": 1}  # only the quote at the very close counts for it


def test_a_missing_row_is_never_a_go() -> None:
    """Every horizon needs its row in every window: nothing measured is not a pass."""
    row = {"factor": "C01_quote_imbalance", "h": 1, "minutes": 5, "p": 0.0001, "edge": 0.2, "edge_ci_low": 0.1, "net_combined_stress": 0.2,
           "folds_positive": 4, "n_eff": 500, "confirm": {"price": True}}  # fmt: skip
    both = {w: [dict(row), {**row, "factor": "C09_placebo", "p": 0.9}] for w in ("2024", "2025")}
    assert study.decide(both)["factors"]["C01_quote_imbalance"]["passed_minutes"] == [5]
    both["2025"].pop(0)
    view = study.decide(both)["factors"]["C01_quote_imbalance"]
    assert view["passed_minutes"] == [] and view["verdict"] == "INCONCLUSIVE"


def test_too_little_data_is_said_and_a_void_study_says_nothing_else() -> None:
    row = {"factor": "C01_quote_imbalance", "h": 1, "minutes": 5, "p": 0.0001, "edge": 0.2, "edge_ci_low": 0.1, "net_combined_stress": 0.2,
           "folds_positive": 4, "n_eff": 500, "confirm": {"price": True, "late": True}, "price": {"enough": True}}  # fmt: skip

    def verdict(placebo: float = 0.9, **second: Any) -> str:
        rows = {w: [{**row, **(second if w == "2025" else {})}, {**row, "factor": "C09_placebo", "p": placebo}] for w in ("2024", "2025")}
        return str(study.decide(rows)["factors"]["C01_quote_imbalance"]["verdict"])

    assert verdict() == "GO"
    assert verdict(n_eff=90) == "INCONCLUSIVE"  # everything else holds
    thin = {**row, "n_eff": 40, "p": 0.04, "folds_positive": 2}
    weak = {w: [dict(thin), {**row, "factor": "C09_placebo", "p": 0.9}] for w in ("2024", "2025")}
    assert study.decide(weak)["factors"]["C01_quote_imbalance"]["verdict"] == "INCONCLUSIVE"  # 40 sessions close nothing
    assert verdict(n_eff=90, confirm={"price": True, "late": False}) == "INCONCLUSIVE"  # 90 sessions pass nothing and close nothing
    assert verdict(confirm={"price": True, "late": False}) == "NO-GO"
    assert verdict(confirm={"price": False, "late": True}) == "NO-GO"
    assert verdict(confirm={"price": False, "late": True}, price={"enough": False}) == "INCONCLUSIVE"
    assert verdict(placebo=0.0001) == "VOID"


def test_two_contracts_or_a_missing_minute_give_no_figure() -> None:
    bars, minutes = world(3, 1)
    key = int(bars[50].time.timestamp()) - cc.LEAD
    gone = {k: m for k, m in minutes.items() if k != key}
    assert study.flows(bars, gone)[50] is None and study.flows(bars, minutes)[50] is not None
    minutes[key].contract = "GCM4"
    assert study.flows(bars, minutes)[50] is None


def test_what_is_left_out_touches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    bars, minutes = world(60, 5, knows=3.0)
    day = min(b.time.date() for b in bars if b.time - bars[0].time > timedelta(days=35))
    plan = {**study.PLAN, "data": {**study.PLAN["data"], "left_out_days": [str(day)]}}
    wild = {k: replace(m, buy=m.buy * 90, ofi=m.ofi * 90) if datetime.fromtimestamp(k, UTC).date() == day else m for k, m in minutes.items()}
    a, b = (study.market(bars, x, window(bars), real=False, plan=plan) for x in (minutes, wild))
    assert a.events == b.events and a.view.atr == b.view.atr  # not even as a part of what is usual on the days after it
    assert all(x is None for x, t in zip(a.view.atr, a.view.london, strict=True) if t.date() == day) and any(a.view.atr)
    assert a.events != study.market(bars, wild, window(bars), real=False, plan={**plan, "data": {**plan["data"], "left_out_days": []}}).events
    out = study.left_out({"data": {"left_out_days": ["2024-02-06"]}})
    assert [out(date.fromisoformat(d)) for d in ("2024-02-06", "2024-02-07")] == [True, False]
    why = study.PLAN["data"]["left_out_why"].values()
    assert {x for xs in why for x in xs} == set(study.PLAN["data"]["left_out_days"])  # each with its reason


def test_the_plan_is_complete_and_bound() -> None:
    p = study.PLAN
    assert p["budget"]["selection_units"] == len(p["groups"]) * 3 * 2 + 12 == 66 and p["budget"]["executions"] == 2 * 66 + 3 * 2
    assert p["hours_london"] == base.PLAN["hours_london"] and p["protocol"]["bootstrap"]["seed"] == base.PLAN["protocol"]["bootstrap"]["seed"]
    assert p["windows"]["2025"][1] == p["filter"]["window"][1] == "2025-09-25"  # the last development day is the 24th
    before = study.plan_sha256()
    p["event"] += " "
    try:
        assert study.plan_sha256() != before
    finally:
        p["event"] = p["event"][:-1]
    assert study.plan_sha256() == before


def test_real_data_need_the_approved_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    bars, minutes = world(2, 1)
    with pytest.raises(StudyRefused, match="not_authorized"):
        study.market(bars, minutes, window(bars, 0))
    with pytest.raises(StudyRefused, match="not_authorized"):
        study.filters(b"", [])
    failed = study.PLAN["data"]["failed_check"]
    monkeypatch.setitem(study.PLAN["data"], "failed_check", {**failed, "decision": None})
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(StudyRefused, match="failed_check"):  # the right plan, but nobody decided about the check that fails
        study.run(tmp_path, tmp_path / "cells", tmp_path / "out.json")
    monkeypatch.setitem(study.PLAN["data"], "failed_check", {**failed, "decision": "synthetic"})
    monkeypatch.setitem(study.PLAN["data"], "cells_sha256", None)  # a plan without its data cannot be approved
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(StudyRefused, match="not_authorized"):
        study.run(tmp_path, tmp_path / "cells", tmp_path / "out.json")
    monkeypatch.setitem(study.PLAN["data"], "cells_sha256", "0" * 64)
    monkeypatch.setitem(study.PLAN["data"], "dataset_checks", None)
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(StudyRefused, match="not_authorized"):  # a history that did not pass its checks cannot be approved
        study.run(tmp_path, tmp_path / "cells", tmp_path / "out.json")
    monkeypatch.setitem(study.PLAN["data"], "dataset_checks", "19 of 19 PASS")
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    marks = tmp_path / "marks"
    marks.mkdir()
    monkeypatch.setattr(base, "MARKS", marks)
    for mark in (marks / f"comex_edge_{study.plan_sha256()}.started.jsonl", tmp_path / f"comex_edge_{study.plan_sha256()}.started"):
        mark.touch()  # in the ledger, or beside the data: another checkout of the code finds the second one
        with pytest.raises(StudyRefused, match="already_run"):
            study.run(tmp_path, tmp_path / "cells", tmp_path / "out.json")
        mark.unlink()


def test_a_fault_shows_its_type_and_no_value(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def fails(*_: Any) -> Any:
        raise ValueError("2345.6")

    monkeypatch.setattr(study, "load", fails)
    assert study.main(["readiness", "--store", str(tmp_path), "--cells", str(tmp_path / "x")]) == 1
    said = capsys.readouterr()
    assert said.err == "FAILED ValueError\n" and "2345" not in said.out


def test_only_words_leave_the_computer() -> None:
    row = {"factor": "C01_quote_imbalance", "h": 1, "minutes": 5, "p": 0.9, "edge": 0.123456, "edge_ci_low": -0.1, "net_combined_stress": -0.2,
           "folds_positive": 1, "n_eff": 500, "confirm": {"price": False}}  # fmt: skip
    windows = {w: [dict(row), {**row, "factor": "C09_placebo"}] for w in ("2024", "2025")}
    body: dict[str, Any] = {"plan_sha256": "a", "sha256": "b", "standing": "EXPLORATORY", "rows": windows, "decisions": study.decide(windows), "trials": {"selection_units": 66},
            "filter": {"x.yaml": {"verdict": "NO-GO", "runs": [0.123456]}}}  # fmt: skip
    text = json.dumps(study.shown(body))
    assert "123" not in text and study.shown(body)["flow"] == {"C01_quote_imbalance": "NO-GO"}
    assert study.shown(body)["reached"]["C01_quote_imbalance_5_min"] == "nothing" and study.shown(body)["standing"] == "EXPLORATORY"


@pytest.mark.parametrize(("low", "net", "word"), [((0.1, 0.1), (0.2, 0.2), "net_edge"), ((0.1, 0.1), (0.2, -0.2), "gross_edge"),
                                                  ((0.1, -0.1), (0.2, 0.2), "one_window_only"), ((-0.1, None), (0.2, 0.2), "nothing")])  # fmt: skip
def test_how_far_a_condition_came_is_one_word(low: tuple[Any, Any], net: tuple[float, float], word: str) -> None:
    rows = {w: [{"factor": "C02", "minutes": 15, "edge_ci_low": a, "net_combined_stress": b}] for w, a, b in zip(("2024", "2025"), low, net, strict=True)}
    body = {"rows": rows, "decisions": {"void": False, "factors": {"C02": {"passed_minutes": []}}}}
    assert study.words(body) == {"C02_15_min": word} and set(study.PLAN["words"]) >= {word, "passed"}


def test_the_decision_on_the_failed_check_is_for_the_first_study_only() -> None:
    known = study.PLAN["data"]["failed_check"]
    assert known["decision"] and known["standing"] == "EXPLORATORY" and known["months"] == ["2025-01", "2025-08"]
    assert m1.PLAN["data"]["failed_check"]["decision"] is None and m1.PLAN["data"]["release"] is None


def test_a_filter_needs_the_correction_for_three_templates() -> None:
    def result(p: float, said: str = "adds_value", late: str = "adds_value", ok: bool = True) -> dict[str, Any]:
        def one(word: str) -> dict[str, Any]:
            return {"verdicts": {"veto:15": word}, "runs": [{"tests": {"veto:15": {"p_adjusted": p}}}] * 2}

        return {"on_time": one(said), "one_minute_later": one(late), "price": {"veto:15": {"ok": ok}}}

    assert [study.filter_verdict(result(p), 3) for p in (0.008, 0.02)] == ["GO", "NO-GO"]
    assert study.filter_verdict(result(0.008, late="no_added_value_shown"), 3) == "NO-GO"
    assert study.filter_verdict(result(0.008, ok=False), 3) == "NO-GO"  # the price alone explains it
    assert study.filter_verdict(result(1.0, "not_enough_changes"), 3) == "INCONCLUSIVE"


def test_the_templates_are_judged_from_the_export_to_the_verdict() -> None:
    times = schedule_times(datetime(2024, 1, 29, tzinfo=UTC), 276 * 45)
    g, flow = random.Random(4), []
    for t in times:
        for k in range(5):
            net = g.choice((-90, 90))
            flow.append(cc.Minute(int(t.timestamp()) + 60 * k - cc.LEAD, "GCJ4", 1, 1, 1, 1, buy=100 + max(net, 0), sell=100 + max(-net, 0), trades=2,
                                  open=1.0, high=1.0, low=1.0, close=1.0))  # fmt: skip
    path, price = [], 2000.0
    for _ in times:
        steps = [price, *(price + g.gauss(0, 1) for _ in range(3))]
        path.append((price, max(steps), min(steps), steps[-1]))
        price = steps[-1]
    found = study.filters(mt5_bytes(times, path=path, rule=base.CLOCK), flow, source="synthetic", resamples=20)
    assert set(found) == set(study.PLAN["filter"]["templates"])
    assert all(r["decisions"] > 0 and min(r["coverage"]) >= 0.9 and r["verdict"] in ("NO-GO", "INCONCLUSIVE") for r in found.values())
    m5 = found["SF-XAU-M5-MOM-001.v0.5.yaml"]
    assert m5["on_time"]["runs"] != m5["one_minute_later"]["runs"]  # the second look reads other cells


def test_a_filter_that_only_repeats_the_price_is_no_go(monkeypatch: pytest.MonkeyPatch) -> None:
    """The review's world: a bar's move goes on, and the aggressors traded with that move. ``confirm`` then keeps better signals, for free."""
    name = "SF-XAU-M5-MOM-001.v0.5.yaml"
    monkeypatch.setitem(study.PLAN["filter"], "templates", {name: study.PLAN["filter"]["templates"][name]})
    # the rule reads one hour of cells; with the whole session before each decision the result is the same and takes five times as long
    monkeypatch.setattr(study.comex_replay, "_SESSION", timedelta(minutes=90))
    bars, minutes = path_world(420, 5, "linear", 0.13)
    g = random.Random(1)
    for b in bars:
        for k in range(5):
            c, net = minutes[int(b.time.timestamp()) + 60 * k - cc.LEAD], round(45 * (b.close - b.open) + g.gauss(0, 60))
            c.buy, c.sell = 200 + min(max(net, 0), 380), 200 + min(max(-net, 0), 380)
    raw = mt5_bytes([b.time for b in bars], path=[(b.open, b.high, b.low, b.close) for b in bars], rule=base.CLOCK)
    found = study.filters(raw, sorted(minutes.values(), key=lambda m: m.start), source="synthetic", resamples=1000)[name]
    plain = {t for t, v in found["on_time"]["verdicts"].items() if v == "adds_value"}
    assert plain and not any(found["price"][t]["ok"] for t in plain) and found["verdict"] == "NO-GO"


def test_what_the_price_explains_is_a_plane_without_the_own_session() -> None:
    days = [date(2024, 1, 1) + timedelta(days=k) for k in range(5)]
    g, points = random.Random(1), []
    for d in days:
        for _ in range(200):
            a, b = g.uniform(-1, 1), g.uniform(-1, 1)
            points.append(("x", d, a, b, 0.5 + 2 * a - b + (100.0 if d == days[0] else 0.0)))
    after = study.explained(points)
    value, n = after("x", days[0], 0.5, -0.5)
    assert n == 800 and value == pytest.approx(0.5 + 1 + 0.5, abs=0.01)
    assert after("y", days[0], 0, 0) == (0.0, 0)


# --------------------------------------------------------------------------- the cells
HEAD = "ts_recv,ts_event,instrument_id,action,side,price,size,flags,sequence,bid_px_00,ask_px_00,bid_sz_00,ask_sz_00"
T0 = int(datetime(2024, 6, 4, 9, tzinfo=UTC).timestamp())
NAMES_ = {("7", "2024-06-04"): "GCQ4", ("8", "2024-06-04"): "GCZ4"}


def line(second: float, *, act: str = "A", side: str = "N", price: float = 0, size: int = 0, bid: float = 2000.0, ask: float = 2000.1, bs: int = 5, as_: int = 5,
         seq: int = 1, flags: int = 0, instrument: int = 7) -> str:  # fmt: skip
    t = round((T0 + second) * 1000) * 1_000_000
    px = [round(x * 10) * 100_000_000 for x in (price, bid, ask)]
    return f"{t},{t - 1000},{instrument},{act},{side},{px[0]},{size},{flags},{seq},{px[1]},{px[2]},{bs},{as_}\n"


def test_cells_hold_what_arrived_until_five_seconds_before_the_minute() -> None:
    made, r = cc.add([HEAD + "\n", line(0), line(54.9, act="T", side="B", price=2000.1, size=3), line(55.1, act="T", side="A", price=2000.0, size=2, seq=2)], NAMES_)
    assert [m.start - T0 for m in made] == [-5, 55] and [(m.buy, m.sell) for m in made] == [(3, 0), (0, 2)]
    c = made[0].cell
    assert c.end <= datetime.fromtimestamp(T0 + 55, UTC) and c.known_at(timedelta(seconds=2)) < datetime.fromtimestamp(T0 + 60, UTC)
    assert (r.trades, r.volume, r.duplicates, r.bad_trades, r.backwards) == (2, 5, 0, 0, 0)


def test_the_quote_imbalance_is_that_of_the_paper() -> None:
    rows = [line(1), line(2, bs=9), line(3, bs=9, as_=2), line(4, bid=2000.1, ask=2000.2, bs=4, as_=6), line(5, bid=2000.0, ask=2000.2, bs=7, as_=6)]
    made, _ = cc.add([HEAD + "\n", *rows], NAMES_)
    # +4 joined the bid; +3 left the ask; a higher bid of 4 and the ask of 2 gone; the bid of 4 gone
    assert made[0].ofi == 4 + 3 + (4 + 2) - 4
    assert made[0].mid_close == pytest.approx(2000.1) and made[0].updates == 5


def test_a_change_of_contract_is_no_flow_and_no_move() -> None:
    made, r = cc.add([HEAD + "\n", line(1), line(70, instrument=8, bid=2050.0, ask=2050.1, bs=50), line(130, instrument=8, bid=2050.0, ask=2050.1, bs=51)], NAMES_)
    assert [(m.contract, m.ofi) for m in made] == [("GCQ4", 0), ("GCZ4", 0), ("GCZ4", 1)] and [c for c, _ in r.contracts] == ["GCQ4", "GCZ4"]
    _, back = cc.add([HEAD + "\n", line(1), line(70, instrument=8), line(130)], NAMES_)
    assert [c for c, _ in back.contracts] == ["GCQ4", "GCZ4", "GCQ4"]  # a change back is seen
    alone, _ = cc.add([HEAD + "\n", line(1), line(3, bs=9), line(70)], NAMES_)
    among, r = cc.add([HEAD + "\n", line(1), line(2, instrument=9, bs=99), line(3, bs=9), line(69, instrument=9), line(70)], NAMES_)
    assert among == alone and r.wrong_contract == 2  # rows of a contract nobody asked for change nothing
    both, r = cc.add([HEAD + "\n", line(1), line(20, instrument=8)], NAMES_)
    assert both == [] and r.mixed_minutes == 1


@pytest.mark.parametrize(("step", "lag", "shift"), [(0.0, 0, 0), (45.0, 0, 0), (45.0, 2, 600)])
def test_the_step_between_two_contracts_is_no_move_of_the_price(step: float, lag: int, shift: int) -> None:
    from tools.research import comex_dataset as tool

    g, price, path = random.Random(4), 2000.0, []
    for _ in range(3000):
        price += g.gauss(0, 1.0)
        path.append(price)
    t0 = int(datetime(2024, 7, 2, tzinfo=UTC).timestamp())
    cells = [cc.Minute(t0 + 300 * k - 65, "GCQ4" if k < 2000 else "GCZ4", x, x, x, x + (step if k >= 2000 else 0)) for k, x in enumerate(path)]
    gold = SimpleNamespace(times=[datetime.fromtimestamp(t0 + 300 * (k - 1), UTC) for k in range(lag, 3000)], prices={"close": path[: 3000 - lag]})
    (month,) = tool.months(cells, gold).values()  # type: ignore[arg-type]
    assert month["available"] and month["shift_seconds"] == shift and month["correlation"] > 0.99
    assert (month["correlation_unshifted"] > 0.99) == (lag == 0)


def test_faults_are_counted_and_nothing_is_repaired() -> None:
    rows = [line(1), line(2, act="T", side="B", price=2000.1, size=1, seq=5), line(3, act="T", side="B", price=2000.1, size=1, seq=6),
            line(2, act="T", side="B", price=2000.1, size=1, seq=5), line(4, flags=4), line(5, bid=2000.2, ask=2000.1), line(6, instrument=9)]  # fmt: skip
    _, r = cc.add([HEAD + "\n", *rows], NAMES_)
    assert (r.backwards, r.duplicates, r.unreliable, r.crossed, r.wrong_contract, r.rows) == (1, 1, 1, 1, 1, 7)
    _, r = cc.add([HEAD + "\n", line(3), line(2, flags=8), line(4)], NAMES_)
    assert (r.backwards, r.unreliable) == (0, 1)  # one fault, counted once
    early = line(2).split(",")
    early[1] = str(int(early[0]) + 5)
    _, r = cc.add([HEAD + "\n", line(1), ",".join(early), line(3, flags=4), line(86400)], NAMES_)
    assert r.before_event == 1 and r.days == {"2024-06-04": [3, 1, 1], "2024-06-05": [1, 0, 0]}
    with pytest.raises(ValueError, match="missing"):
        cc.add(["a,b\n"], {})


def test_the_file_of_cells_comes_back_as_it_was(tmp_path: Path) -> None:
    _, minutes = world(1, 1)
    cells = list(minutes.values())
    cc.write(tmp_path / "x.csv", cells)
    assert cc.read((tmp_path / "x.csv").read_text().splitlines()) == cells
    assert cc.join([cells[:5], cells[4:]]) == cells[:4] + cells[5:]  # the shared minute is dropped
    with pytest.raises(ValueError, match="order"):
        cc.join([cells[5:], cells[:5]])
    assert math.isclose(of.imbalance([cells[0].cell]) or 0.0, (cells[0].buy - cells[0].sell) / (cells[0].buy + cells[0].sell))


def test_the_quote_at_the_full_minute_is_the_last_before_it() -> None:
    rows = [line(-10), line(-3, bid=2001.0, ask=2001.1), line(0.5, bid=2002.0, ask=2002.1), line(50, bid=2003.0, ask=2003.1), line(100)]
    made, r = cc.add([HEAD + "\n", *rows], NAMES_)
    assert [m.mid_at for m in made] == [0.0, pytest.approx(2001.05), pytest.approx(2003.05)]
    contract, looks = r.clock[T0]
    assert contract == "GCQ4" and looks[:4] == [0.0] * 4 and looks[4:7] == [pytest.approx(x) for x in (0.0, 2000.05, 2001.05)][:3]
    assert looks[7] == pytest.approx(2002.05)
    _, r = cc.add([HEAD + "\n", line(-10), line(1, instrument=8, bid=2050.0, ask=2050.1), line(40, instrument=8, bid=2050.0, ask=2050.1)], NAMES_)
    assert r.clock[T0][0] == "GCZ4" and r.clock[T0][1][:7] == [0.0] * 7  # nothing of the old contract stays


@pytest.mark.parametrize(("ahead", "best"), [(0, 0), (10, -10), (-10, 10)])
def test_a_broker_clock_that_runs_ahead_is_seen(ahead: int, best: int) -> None:
    from tools.research import comex_dataset as tool

    g, price, path = random.Random(3), 2000.0, []
    for _ in range(300 * 60):  # one step a 5 seconds
        price += g.gauss(0, 0.2)
        path.append(price)
    t0 = int(datetime(2024, 6, 4, tzinfo=UTC).timestamp())
    r = cc.Report()
    for k in range(300, len(path) - 300, 60):
        r.clock[t0 + 5 * k] = ("GCQ4", [path[k + j] for j in range(-6, 7)])
    ends = range(300, len(path) - 300, 60)
    gold = SimpleNamespace(times=[datetime.fromtimestamp(t0 + 5 * k - 300, UTC) for k in ends], prices={"close": [path[k - ahead // 5] for k in ends]})
    (found,) = tool.broker_clock([r], gold).values()  # type: ignore[arg-type]
    assert found["seconds"] == best


def test_the_one_run_from_the_files_to_the_local_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The whole path on synthetic files: a fault after the first measured price would cost the only run."""
    times = schedule_times(datetime(2024, 1, 29, tzinfo=UTC), 276 * 60)
    g, price, path, cells = random.Random(9), 2000.0, [], []
    for t in times:
        steps = [price, *(price + g.gauss(0, 1) for _ in range(3))]
        path.append((price, max(steps), min(steps), steps[-1]))
        for k in range(5):
            mid, net, start = price + (steps[-1] - price) * k / 5, g.randrange(-90, 90), int(t.timestamp()) + 60 * k - cc.LEAD
            cells.append(cc.Minute(start, "GCJ4" if t < times[8000] else "GCM4", mid, mid + 0.3, mid - 0.3, mid, ofi=g.randrange(-50, 50), depth=9.0,
                                   updates=40, buy=100 + max(net, 0), sell=100 + max(-net, 0), trades=2, open=mid, high=mid, low=mid, close=mid,
                                   mid_at=mid))  # fmt: skip
        price = steps[-1]
    raw = mt5_bytes(times, path=path, rule=base.CLOCK).replace(b"# tick_size=", b"# volume_min=0.01\n# volume_step=0.01\n# tick_size=", 1)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / sha).write_bytes(raw)
    cc.write(tmp_path / "cells.csv", cells)
    data = {"xauusd": sha, "cells_sha256": hashlib.sha256((tmp_path / "cells.csv").read_bytes()).hexdigest(), "dataset_checks": "synthetic",
            "failed_check": {**study.PLAN["data"]["failed_check"], "decision": "synthetic"}}
    monkeypatch.setitem(study.PLAN, "data", {**study.PLAN["data"], **data})
    monkeypatch.setitem(study.PLAN, "windows", {"2024": ["2024-02-12", "2024-03-10"], "2025": ["2024-03-10", "2024-04-20"]})
    monkeypatch.setattr(factors, "MIN_CONTROL_DAYS", 10)  # the synthetic windows have a few weeks, the real ones a year
    monkeypatch.setattr(base, "MARKS", tmp_path / "marks")
    (tmp_path / "marks").mkdir()
    monkeypatch.setattr(study.filters, "__kwdefaults__", {**(study.filters.__kwdefaults__ or {}), "resamples": 20})
    files = ["--store", str(tmp_path), "--cells", str(tmp_path / "cells.csv")]
    assert study.main(["readiness", *files]) == 0
    ready = json.loads(capsys.readouterr().out)["readiness"]
    assert ready["2024"]["with_flow"] > 0.99 * ready["2024"]["bars_in_hours"] > 1000
    assert study.main(["run", *files, "--out", str(tmp_path / "result.json")]) == 3  # not approved
    capsys.readouterr()
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    wrong = ["--store", str(tmp_path / "nowhere"), *files[2:]]
    assert study.main(["run", *wrong, "--out", str(tmp_path / "result.json")]) != 0 and not list((tmp_path / "marks").iterdir())  # not a run
    assert study.main(["run", *files, "--out", str(Path(study.__file__).with_name("result.json"))]) == 3
    assert "inside_the_repository" in capsys.readouterr().err
    assert study.main(["run", *files, "--out", str(tmp_path / "result.json")]) == 0
    said = json.loads(capsys.readouterr().out)
    assert set(said) == {"plan_sha256", "standing", "void", "flow", "reached", "filter", "trials", "result_sha256"} and len(said["flow"]) == 8
    assert len(said["reached"]) == 27 and set(said["reached"].values()) <= {*study.PLAN["words"], "VOID"} - {"what"}
    row = json.loads(lab_looks.line(said, study=study.FORMAT, at="2026-12-27", commit="abc"))
    assert row["verdict"] in {"EXPLORATORY", "VOID"} and row["n_sel"] == 66 and lab_looks.read([json.dumps(row)])
    body = json.loads((tmp_path / "result.json").read_text())
    assert [len(r) for r in body["rows"].values()] == [27, 27] and [len(r) for r in body["price_only"].values()] == [3, 3]
    report = (tmp_path / "result.RESULTS_LOCAL.md").read_text()
    assert all(x in report for x in ("Ekzekutim eksplorues", "## Verdikti", "C08_gc_ahead", "SF-XAU-H1-MOM-001", "near_roll"))
    assert study.main(["run", *files, "--out", str(tmp_path / "again.json")]) == 3 and "already_run" in capsys.readouterr().err
