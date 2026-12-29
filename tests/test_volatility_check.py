"""The volatility experiment on synthetic bars: what it finds, what it refuses, and that a plan starts once."""

from __future__ import annotations

import json
import math
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import timezone as tz
from maq_api.research import instruments, lab_looks, multi_asset
from research_engine import engine, market_run
from tools.research import volatility_check as vc

RULE = instruments.TIMEZONE_RULE
HOUR = timedelta(hours=1)
FLAT = {"median": dict.fromkeys(range(24), 0.3), "wide": dict.fromkeys(range(24), 0.6)}


@pytest.fixture(autouse=True)
def record(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty record of LAB trials: a new line in the real one must not move a synthetic result."""
    place = tmp_path_factory.mktemp("ledger")
    (place / lab_looks.FILE).write_text("")
    monkeypatch.setattr(multi_asset, "LEDGER", place)


def bars(
    pattern: float, days: int = 420, seed: int = 1, slow: float = 0.25, start: int = 2018
) -> list[engine.Bar]:
    """Hourly bars whose size follows the server hour (``pattern``) and a slow daily part (``slow``)."""
    rng, out, price, level = random.Random(seed), [], 1000.0, 0.0
    at = datetime(start, 1, 1, tzinfo=UTC)
    for k in range(days * 24):
        now = at + k * HOUR
        server = tz.to_server(RULE, now)
        if k % 24 == 0:
            level = 0.97 * level + rng.gauss(0, slow * 0.24)
        if server.weekday() > 4 or server.hour == 0:
            continue
        size = math.exp(pattern * math.cos((server.hour - 15) / 24 * 2 * math.pi) + level)
        steps = [0.0]
        for _ in range(12):
            steps.append(steps[-1] + rng.gauss(0, size / 3.5))
        out.append(
            engine.Bar(now, price, price + max(steps), price + min(steps), price + steps[-1], 0)
        )
        price += steps[-1]
    return out


def measured(pattern: float, **more: Any) -> dict[str, Any]:
    return vc.measure(bars(pattern, **more), HOUR, RULE, FLAT)


def test_a_daily_rhythm_is_found_and_a_market_without_one_is_not() -> None:
    rhythm, none = measured(0.5), measured(0.0, slow=0.0)
    assert rhythm["years"] and vc.passes([rhythm]) == {
        "1_error": True,
        "2_saving": True,
        "3_wide": True,
    }
    assert all(y["lower_than_atr14_by"] > 0.2 for y in rhythm["years"].values())
    saved = rhythm["saving"]["median"]
    assert saved["actual"] > saved["simple"] > saved["atr14"]
    assert not vc.passes([none])["1_error"]
    assert not vc.passes([rhythm, none])["1_error"]  # every window counts


def test_the_rhythm_alone_does_not_pass_when_the_usual_hour_knows_as_much() -> None:
    """Without clusters the plain mean of the hour is as good: the best reference decides, not ATR14."""
    got = measured(0.5, slow=0.0)
    assert all(y["best_reference"] == "usual_hour" for y in got["years"].values())
    assert not vc.passes([got])["1_error"]


def test_a_forecast_reads_completed_bars_only() -> None:
    made = bars(0.4, days=90)
    cut = made[: len(made) // 2 + 400]
    changed = [
        *cut[:-1],
        engine.Bar(cut[-1].time, 1.0, 900.0, 0.5, 2.0, 0),
    ]  # the last bar becomes another one
    a, b = (vc.forecasts(x, HOUR, RULE) for x in (cut, changed))
    assert a[-1]["time"] == b[-1]["time"] and a[-1]["actual"] != b[-1]["actual"]
    assert {f: a[-1][f] for f in vc.FORECASTS} == {f: b[-1][f] for f in vc.FORECASTS}
    assert vc.forecasts(made, HOUR, RULE)[: len(a)] == a
    levelled = vc.level(a + a), vc.level(a + b)
    assert levelled[0][-2] == levelled[1][-2]


def test_no_forecast_bridges_the_break_or_the_warm_up() -> None:
    made = bars(0.4, days=90)
    before = {b.time for b in made}
    rows = vc.forecasts(made, HOUR, RULE)
    assert all(r["time"] - HOUR in before for r in rows)
    assert rows[0]["time"] - made[0].time >= timedelta(days=40)


def test_an_hour_without_a_measured_spread_is_counted_and_left_out() -> None:
    holes = {k: {h: c for h, c in v.items() if h != 5} for k, v in FLAT.items()}
    full, part = (vc.measure(bars(0.5, days=120), HOUR, RULE, c) for c in (FLAT, holes))
    assert full["without_a_measured_spread"] == 0 < part["without_a_measured_spread"]
    assert part["bars"] == full["bars"] - part["without_a_measured_spread"]


def unit(ok: bool) -> dict[str, dict[str, Any]]:
    return {"w": measured_ok if ok else measured_bad}


measured_ok: dict[str, Any] = {
    "years": {"2020": {"lower_than_the_best_by": 0.05}},
    "saving": {s: {"actual": 0.2, "simple": 0.12, "atr14": 0.1} for s in vc.SPREADS},
}
measured_bad: dict[str, Any] = {
    "years": {"2020": {"lower_than_the_best_by": 0.049}},
    "saving": {s: {"actual": 0.2, "simple": 0.119, "atr14": 0.1} for s in vc.SPREADS},
}


@pytest.mark.parametrize(
    ("bad", "verdict"),
    [
        ((), "GO"),
        (("DE40 H1",), "GO"),
        (("DE40 H1", "US500 H1"), "NO-GO"),
        (("XAUUSD H1",), "NO-GO"),
        (("XAUUSD M15",), "NO-GO"),
    ],
)
def test_go_needs_gold_twice_and_four_of_five_others(bad: tuple[str, ...], verdict: str) -> None:
    names = [u[0] for u in vc.units()]
    assert len(names) == 7
    assert vc.decide({n: unit(n not in bad) for n in names})["verdict"] == verdict


def test_a_window_without_a_tested_year_fails() -> None:
    empty = {"years": {}, "saving": {}}
    assert not any(vc.passes([measured_ok, empty]).values())


def test_a_plan_runs_once_and_only_when_it_was_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data, costs, marks = (tmp_path / n for n in ("data", "costs", "marks"))
    for folder in (data, costs, marks):
        folder.mkdir()
    for s in instruments.SYMBOLS:
        (costs / f"{s}.json").write_text(s)
    read: list[str] = []

    def file(_files: Any, symbol: str, window: str) -> Path:
        path = data / f"{symbol}_{window}"
        path.write_text(path.name)
        return path

    made = bars(0.5, days=130)
    monkeypatch.setattr(vc, "_file", file)
    monkeypatch.setattr(vc, "hourly_costs", lambda _raw, _symbol: FLAT)
    monkeypatch.setattr(vc, "bars_of", lambda raw, *_a: read.append(raw.decode()) or made)
    plan = vc.build_plan({}, costs, marks)
    sha = vc.plan_sha256(plan)
    assert plan["trials"] == {"n_sel": 7, "n_raw": 19} and "2022" in plan["never_read"]
    with pytest.raises(vc.Refused, match="not approved"):
        vc.run({}, costs, marks, "0" * 64)
    assert not read and not list(marks.iterdir())
    done = vc.run({}, costs, marks, sha)
    assert (
        done["verdict"] in ("GO", "NO-GO")
        and len(read) == 19
        and set(done["units"]) == set(plan["inputs"])
    )
    assert set(done["passes"]) == set(plan["inputs"])
    assert "1000." not in json.dumps(done["units"])
    with pytest.raises(vc.Refused, match="already started"):
        vc.run({}, costs, marks, sha)
    (costs / "DE40.json").write_text("other")
    assert vc.plan_sha256(vc.build_plan({}, costs, marks)) != sha


def test_a_run_that_cannot_finish_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("costs", "marks"):
        (tmp_path / name).mkdir()
    marks = tmp_path / "marks"
    source = tmp_path / "bars"
    source.write_text("x")
    for s in instruments.SYMBOLS:
        (tmp_path / "costs" / f"{s}.json").write_text("{}")  # no valid cost file
    monkeypatch.setattr(vc, "_file", lambda *_a: source)
    monkeypatch.setattr(vc.multi_asset_study, "catalogue", lambda _dirs: {})
    monkeypatch.setattr(vc, "bars_of", lambda *_a: bars(0.5, days=3))
    sha = vc.plan_sha256(vc.build_plan({}, tmp_path / "costs", marks))

    def start(out: Path) -> int:
        given = {"--data": tmp_path, "--costs": tmp_path / "costs", "--marks": marks, "--out": out}
        return vc.main(["run", *(str(x) for kv in given.items() for x in kv), "--approve-sha256", sha])

    assert start(tmp_path / "missing" / "out.json") == 3 and "a folder that exists" in capsys.readouterr().err
    assert start(tmp_path / "out.json") == 3 and "nothing was started" in capsys.readouterr().err
    monkeypatch.setattr(vc, "hourly_costs", lambda _raw, _symbol: FLAT)
    monkeypatch.setattr(vc, "bars_of", lambda *_a: [])
    assert start(tmp_path / "out.json") == 3 and "no bars" in capsys.readouterr().err
    assert not list(marks.iterdir())
    (marks / "multi_asset_a.started.json").write_text(
        json.dumps({"plan_sha256": "a", "trials": {"units": 12}})
    )
    assert vc.plan_sha256(vc.build_plan({}, tmp_path / "costs", marks)) != sha  # another folder


def test_the_plan_binds_every_reader_of_the_bars() -> None:
    names = {m.__name__.rsplit(".", 1)[-1] for m in vc.CODE}
    assert {"mt5_export", "backtest", "datasets", "instrument_spans", "spans", "market_run"} <= names


def test_gold_hours_are_made_of_complete_five_minute_bars(monkeypatch: pytest.MonkeyPatch) -> None:
    start = datetime(2024, 3, 5, 8, tzinfo=UTC)
    five = [
        engine.Bar(start + timedelta(minutes=5 * k), 10.0, 11.0 + k, 9.0, 10.0, 0)
        for k in range(36)
        if k != 13
    ]
    monkeypatch.setattr(market_run, "read_bars", lambda _raw, _s: market_run.Read(five, 5, "x", {}))
    hours = vc.bars_of(b"", "XAUUSD", 60, "h1_2024_2025")
    assert [(b.time.hour, b.high) for b in hours] == [
        (8, 22.0),
        (10, 46.0),
    ]  # the hour with a hole is dropped
    assert vc.bars_of(b"", "XAUUSD", 5, "h1_2019_2020") == []  # outside the window
