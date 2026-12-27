"""The one-minute COMEX study on SYNTHETIC data only: closed while the broker's M1 history is in quarantine, bound to a plan of its own, and the
same conditions, checks and words as the five-minute study."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from maq_api.research import jobs
from research_engine import comex_cells as cc
from research_engine import comex_edge_study as first
from research_engine import comex_m1_study as study
from research_engine import engine, factors
from research_engine import scalp_edge_study as base
from research_engine.cross_asset_study import StudyRefused

from .ws_c_synthetic import mt5_bytes, schedule_times

MINUTE = timedelta(minutes=1)


def world(days: int, seed: int, knows: float) -> tuple[list[engine.Bar], dict[int, cc.Minute]]:
    """One-minute gold, 06:00-20:00 UTC. A burst of aggressive buying (selling) comes before a move of ``knows`` over the next minutes."""
    g, price, bars, minutes, push = random.Random(seed), 2000.0, [], {}, 0.0
    for d in range(days):
        day = datetime(2024, 3, 4, tzinfo=UTC) + timedelta(days=d)
        if day.weekday() > 4:
            continue
        for k in range(14 * 60):
            t, burst = day + timedelta(hours=6) + k * MINUTE, g.choice((-1, 1)) if g.random() < 0.01 else 0
            o = price
            price += g.gauss(0, 0.6) + push
            push = knows * burst if burst else push * 0.5
            bars.append(engine.Bar(t, round(o, 2), round(max(o, price) + 0.2, 2), round(min(o, price) - 0.2, 2), round(price, 2), 0.2))
            net, start = round(g.gauss(0, 10)) + 120 * burst, int(t.timestamp()) - cc.LEAD
            minutes[start] = cc.Minute(start, "GCJ4", o, max(o, price), min(o, price), price, ofi=round(g.gauss(0, 30)), depth=10.0, updates=50,
                                       buy=200 + max(net, 0), sell=200 + max(-net, 0), trades=9, open=o, high=max(o, price), low=min(o, price),
                                       close=price, mid_at=o)  # fmt: skip
        start = int((t + MINUTE).timestamp()) - cc.LEAD
        minutes[start] = cc.Minute(start, "GCJ4", price, price, price, price, mid_at=price)
    return bars, minutes


def test_the_quarantine_closes_every_path_to_a_price(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert study.PLAN["data"]["release"] is None  # the operator's decision, by a reviewed change
    monkeypatch.setitem(study.PLAN["data"], "cells_sha256", "0" * 64)
    monkeypatch.setitem(study.PLAN["data"], "dataset_checks", "PASS")
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    paths = [tmp_path / x for x in ("store", "cells", "out.json")]
    for closed in (lambda: study.run(*paths), lambda: study.readiness(*paths[:2]), lambda: first.load(*paths[:2], study.PLAN), lambda: study.protocol_6([], [])):
        with pytest.raises(StudyRefused, match="quarantined"):
            closed()
    monkeypatch.setitem(study.PLAN["data"], "release", "synthetic")
    monkeypatch.setitem(study.PLAN["data"], "failed_check", {"decision": None})
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    with pytest.raises(StudyRefused, match="failed_check"):
        study.run(*paths)
    monkeypatch.setitem(study.PLAN["data"], "failed_check", {"decision": "synthetic"})
    with pytest.raises(StudyRefused, match="not_authorized"):  # a released file still needs the approval of the changed plan
        study.run(*paths)


def test_it_is_a_plan_of_its_own_and_leaves_the_66_alone() -> None:
    p = study.PLAN
    assert p["budget"]["selection_units"] == len(p["groups"]) * 2 * 2 + 6 + 1 == 43 and p["budget"]["executions"] == 2 * 43 + 2 * 2 + 36 * 3
    assert set(p["groups"]) == set(first.PLAN["groups"]) and first.PLAN["budget"]["selection_units"] == 66
    assert study.plan_sha256() != first.plan_sha256() and first.PLAN["horizons_minutes"] == [5, 15, 60] and first.PLAN["bar_minutes"] == 5


def test_the_same_method_finds_knowledge_on_the_one_minute_clock() -> None:
    bars, minutes = world(190, 1, 0.8)
    window = jobs.Window(start=bars[0].time + timedelta(days=28), end=bars[-1].time + MINUTE)
    now, late = (first.market(bars, minutes, window, late=x, real=False, plan=study.PLAN) for x in (0, 1))
    for m in (now, late):
        for name in set(m.events) - {"C02_net_volume"}:
            del m.events[name]
    rows = {r["minutes"]: r for r in first.measure(now, late, study.PLAN)}
    assert set(rows) == {1, 5} and rows[5]["edge_ci_low"] > 0 and rows[5]["price"]["ci_low"] > 0
    (short, long) = study.decay(now)
    assert long["edge"]["0"] == pytest.approx(rows[5]["edge"], abs=1e-6) and long["n"] == rows[5]["n_events"]
    assert short["edge"]["0"] > 4 * abs(short["edge"]["3"]) and short["cost_share"] > long["cost_share"] > 0  # the push fades, the cost does not
    with pytest.raises(StudyRefused, match="quarantined"):
        first.market(bars, minutes, window, plan=study.PLAN, authorize=study._require_authorization)


def test_the_signals_of_protocol_6_are_judged_with_and_without_the_flow() -> None:
    bars, minutes = world(40, 2, 0.8)
    window = jobs.Window(start=bars[0].time + timedelta(days=7), end=bars[-1].time + MINUTE)
    found = study.protocol_6(bars, sorted(minutes.values(), key=lambda m: m.start), source="synthetic", window=window, resamples=50)
    assert found["decisions"] > 0 and min(found["coverage"]) >= 0.9 and found["verdict"] in ("NO-GO", "INCONCLUSIVE")
    assert set(found["on_time"]["verdicts"]) == {f"{rule}:{h}" for rule in ("veto", "confirm") for h in study.PLAN["protocol_6"]["horizons_minutes"]}
    assert found["replay"]


def test_a_signal_waits_for_the_one_being_judged_and_two_sides_are_none() -> None:
    bars, _ = world(3, 3, 0.0)
    events = {"a": [(300, 1), (305, -1), (320, -1), (400, 1)], "b": [(400, -1), (420, 1)]}
    m = base.Market(factors.view(bars), [1.0] * len(bars), 0, len(bars), 1, 0, events, market=False)
    taken = study.signals_of(m, lambda _: 0.2)
    assert [(d.t0, d.votes["system"].action) for d in taken] == [(bars[i + 1].time, a) for i, a in ((300, "BUY"), (320, "SELL"), (420, "BUY"))]
    assert taken[0].exits[5] == (bars[306].open, pytest.approx(bars[306].open + 0.2))


def test_a_released_history_runs_from_the_files_to_the_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    times = schedule_times(datetime(2024, 1, 29, tzinfo=UTC), 23 * 60 * 30, minutes=1)
    g, price, path, cells = random.Random(9), 2000.0, [], []
    for t in times:
        steps = [price, *(price + g.gauss(0, 0.5) for _ in range(3))]
        path.append((price, max(steps), min(steps), steps[-1]))
        net, start = g.randrange(-90, 90), int(t.timestamp()) - cc.LEAD
        cells.append(cc.Minute(start, "GCJ4", price, price + 0.2, price - 0.2, price, ofi=g.randrange(-50, 50), depth=9.0, updates=40,
                               buy=100 + max(net, 0), sell=100 + max(-net, 0), trades=2, open=price, high=price, low=price, close=price,
                               mid_at=price))  # fmt: skip
        price = steps[-1]
    raw = mt5_bytes(times, path=path, rule=base.CLOCK).replace(b"PERIOD_M5", b"PERIOD_M1", 1)
    raw = raw.replace(b"# tick_size=", b"# volume_min=0.01\n# volume_step=0.01\n# tick_size=", 1)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / sha).write_bytes(raw)
    cc.write(tmp_path / "cells.csv", cells)
    data = {"xauusd": sha, "cells_sha256": hashlib.sha256((tmp_path / "cells.csv").read_bytes()).hexdigest(), "dataset_checks": "synthetic", "release": "synthetic",
            "failed_check": {"decision": "synthetic"}}
    monkeypatch.setitem(study.PLAN, "data", {**study.PLAN["data"], **data})
    monkeypatch.setitem(study.PLAN, "windows", {"2024": ["2024-02-13", "2024-02-24"], "2025": ["2024-02-24", "2024-03-08"]})
    monkeypatch.setitem(study.PLAN, "protocol_6", {**study.PLAN["protocol_6"], "window": ["2024-02-13", "2024-03-08"]})
    monkeypatch.setitem(study.protocol_6.__kwdefaults__, "resamples", 20)
    monkeypatch.setattr(base, "MARKS", tmp_path / "marks")
    (tmp_path / "marks").mkdir()
    monkeypatch.setenv(study.ENV, study.plan_sha256())
    files = ["--store", str(tmp_path), "--cells", str(tmp_path / "cells.csv")]
    assert study.main(["readiness", *files]) == 0
    capsys.readouterr()
    assert study.main(["run", *files, "--out", str(tmp_path / "result.json")]) == 0
    assert set(json.loads(capsys.readouterr().out)["filter"]) == {"protocol_6"}
    report = (tmp_path / "result.RESULTS_LOCAL.md").read_text()
    assert "protocol_6" in report and "Sa shpejt humb" in report
    assert study.main(["run", *files, "--out", str(tmp_path / "again.json")]) == 3
