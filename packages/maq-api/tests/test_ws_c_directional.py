"""WS-C ``techi-directional/1``: NON-GATING directional diagnostics and ``maq-api research directional`` (SYNTHETIC
bars and trades only)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maq_api.cli import main as cli
from maq_api.research import dataset_profile as dp
from maq_api.research import directional, evidence

from .ws_c_synthetic import D_START, RULE, mt5_bytes, price_path, schedule_times

N = 276 * 12


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def trade(i: int, side: str, times: list[datetime], opens: list[float], a: int, b: int, *, spread: float = 0.2,
          volume: float = 0.1) -> dict[str, Any]:  # fmt: skip
    """A SYNTHETIC trade entering at bar ``a``'s open and leaving at bar ``b``'s open (spread paid on the entry)."""
    sign = 1 if side == "buy" else -1
    entry = opens[a] + spread if side == "buy" else opens[a]
    exit_ = opens[b] if side == "buy" else opens[b] + spread
    gross = sign * (exit_ - entry) * 100 * volume
    return {"trade_id": i, "side": side, "entry_time": iso(times[a]), "entry_price": round(entry, 2),
            "exit_time": iso(times[b]), "exit_price": round(exit_, 2), "volume": volume, "stop": "", "target": "",
            "entry_reason": f"entry_{side}", "exit_reason": "time", "gross": round(gross, 6), "commission": 0.0,
            "swap": 0.0, "spread_cost": "", "slippage_cost": "", "net": round(gross, 6), "mfe": "", "mae": ""}  # fmt: skip


def market(
    path: list[tuple[float, float, float, float]],
) -> tuple[bytes, list[datetime], list[float]]:
    times = schedule_times(D_START, len(path))
    return mt5_bytes(times, path=path), times, [p[0] for p in path]


def result_json(rows: list[dict[str, Any]], dataset: str | None) -> bytes:
    return json.dumps({"format": "techi-research-result/1", "dataset": dataset, "trade_list": rows,
                       "trades_sha256": evidence.sha256(evidence.canonical(rows))}).encode()  # fmt: skip


def bundle(rows: list[dict[str, Any]], dataset: str) -> bytes:
    trades = evidence.trades_csv(rows)
    body = {"format": evidence.FORMAT, "dataset": {"sha256": dataset},
            "files": {evidence.TRADES: {"sha256": evidence.sha256(trades), "bytes": len(trades)}}}  # fmt: skip
    return evidence._zip(
        {evidence.MANIFEST: evidence.canonical(evidence._seal(body)), evidence.TRADES: trades}
    )


def run(data: bytes, rows: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    loaded = dp.load(data, timezone_rule=RULE)
    return directional.diagnose(
        directional.read_evidence(result_json(rows, loaded.export.sha256)), loaded, **kw
    )


def rising() -> tuple[bytes, list[datetime], list[float]]:
    return market(price_path(N, drift=0.05, seed=2))


# ---------------------------------------------------------------------------- the answer
def test_long_holds_in_a_rising_market_are_explained_by_the_drift() -> None:
    data, times, opens = rising()
    rows = [
        trade(k, "buy", times, opens, a, a + 60) for k, a in enumerate(range(300, N - 100, 150))
    ]
    d = run(data, rows)
    a = d["answer"]
    assert d["diagnostic"] is True and d["gating"] is False and d["generator_visible"] is False
    assert (
        a["verdict"] == "largely_explained_by_directional_drift" and a["basis"] == "volume_weighted"
    )
    assert a["long_share_of_trades"] == 1.0 and a["market_rising_over_trade_span"] is True
    assert a["drift_share_of_strategy_move"] > 0.5
    assert d["side_mix"]["buy"]["trades"] == len(rows) and d["by_side"]["sell"]["trades"] == 0
    assert d["by_side"]["buy"]["share_of_net"] == 1.0
    assert "price units" in a["text"] and a["verdict"] in a["text"]


def test_timing_in_a_driftless_market_is_not_explained_by_drift() -> None:
    period = 276
    path = price_path(N, drift=0.0, seed=8, wave=1.0, period=period, noise=0.05)
    data, times, opens = market(path)
    rows = []
    for k in range(1, N // period - 1):
        block = range(k * period, (k + 1) * period)
        low = min(block, key=lambda i: opens[i])
        high = max(range(low + 1, low + period // 2), key=lambda i: opens[i])
        rows.append(trade(k, "buy", times, opens, low, high))
    d = run(data, rows)
    a = d["answer"]
    assert a["verdict"] == "not_explained_by_directional_drift"
    assert a["timing_component"] > 10 * abs(a["drift_component"])


def test_shorts_in_a_rising_market_have_no_positive_result() -> None:
    data, times, opens = rising()
    rows = [
        trade(k, "sell", times, opens, a, a + 60) for k, a in enumerate(range(300, N - 100, 150))
    ]
    d = run(data, rows)
    assert (
        d["answer"]["verdict"] == "no_positive_result"
        and d["answer"]["long_share_of_trades"] == 0.0
    )


def test_the_decomposition_adds_up_and_every_grouping_covers_every_trade() -> None:
    data, times, opens = rising()
    rows = [trade(k, "buy" if k % 3 else "sell", times, opens, a, a + 40 + k % 7)
            for k, a in enumerate(range(300, N - 100, 97))]  # fmt: skip
    d = run(data, rows)
    for basis in ("unit_exposure", "volume_weighted"):
        x = d["decomposition"][basis]
        total = x["drift_component"] + x["timing_component"] + x["execution_component"]
        assert abs(total - x["strategy_move"]) < 1e-4
        assert x["sell_and_hold_over_intervals"] == -x["buy_and_hold_over_intervals"]
    money = d["decomposition"]["money"]
    assert money["value_per_price_unit_per_lot"] == 100.0
    assert abs(money["gross"] - sum(r["gross"] for r in rows)) < 1e-4
    used = d["evidence"]["trades_used"]
    assert used == len(rows) and d["evidence"]["trades_with_approximate_prices"] == 0
    assert sum(v["trades"] for v in d["sessions"].values()) == used
    for kind in ("market", "volatility", "volatility_change"):
        assert sum(v["trades"] for v in d["retrospective_regimes"][kind].values()) == used
    assert d["retrospective_regimes"]["retrospective"] is True
    assert d["retrospective_regimes"]["decision_time_input"] is False
    assert run(data, rows) == d and len(d["sha256"]) == 64


# ---------------------------------------------------------------------------- refusals and inputs
def test_trades_in_the_protected_window_are_refused() -> None:
    data, times, opens = rising()
    rows = [trade(1, "buy", times, opens, 300, 360)]
    rows[0]["exit_time"] = "2026-08-10T00:00:00Z"
    with pytest.raises(directional.DirectionalRefused) as refused:
        run(data, rows)
    assert refused.value.code == "holdout_refused"


def test_other_bars_an_unverified_clock_and_tampered_evidence_are_refused() -> None:
    data, times, opens = rising()
    rows = [trade(1, "buy", times, opens, 300, 360)]
    loaded = dp.load(data, timezone_rule=RULE)
    other = directional.read_evidence(result_json(rows, "f" * 64))
    with pytest.raises(directional.DirectionalRefused) as mismatch:
        directional.diagnose(other, loaded)
    assert mismatch.value.code == "dataset_mismatch"
    assert (
        directional.diagnose(other, loaded, allow_other_dataset=True)["bars"]["dataset_match"]
        is False
    )
    with pytest.raises(directional.DirectionalRefused) as clock:
        directional.diagnose(other, dp.load(data), allow_other_dataset=True)
    assert clock.value.code == "clock_unverified"
    tampered = json.loads(result_json(rows, None))
    tampered["trade_list"][0]["net"] = 999
    with pytest.raises(directional.DirectionalRefused) as changed:
        directional.read_evidence(json.dumps(tampered).encode())
    assert changed.value.code == "tampered"
    good = bundle(rows, loaded.export.sha256)
    assert directional.read_evidence(good).kind == "bundle"
    body = {"format": evidence.FORMAT, "dataset": {"sha256": loaded.export.sha256},
            "files": {evidence.TRADES: {"sha256": "0" * 64, "bytes": 1}}}  # fmt: skip
    bad = evidence._zip({evidence.MANIFEST: evidence.canonical(evidence._seal(body)),
                         evidence.TRADES: evidence.trades_csv(rows)})  # fmt: skip
    with pytest.raises(directional.DirectionalRefused) as listed:
        directional.read_evidence(bad)
    assert listed.value.code == "tampered"
    unsealed = evidence._zip({evidence.MANIFEST: evidence.canonical({**body, "evidence_id": "1" * 64}),
                              evidence.TRADES: evidence.trades_csv(rows)})  # fmt: skip
    with pytest.raises(directional.DirectionalRefused) as sealed:
        directional.read_evidence(unsealed)
    assert sealed.value.code == "tampered"


def test_trades_outside_the_bars_are_counted_and_none_inside_refuses() -> None:
    data, times, opens = rising()
    rows = [trade(1, "buy", times, opens, 300, 360)]
    early = dict(
        rows[0], trade_id=2, entry_time="2020-01-06T10:00:00Z", exit_time="2020-01-06T12:00:00Z"
    )
    d = run(data, [*rows, early])
    assert d["evidence"]["trades_outside_bars"] == 1 and d["evidence"]["trades_used"] == 1
    with pytest.raises(directional.DirectionalRefused) as none:
        run(data, [early])
    assert none.value.code == "no_overlap"


def test_a_bare_trades_csv_is_accepted() -> None:
    _, times, opens = rising()
    rows = [trade(1, "buy", times, opens, 300, 360)]
    parsed = directional.read_evidence(evidence.trades_csv(rows))
    assert parsed.kind == "trades_csv" and parsed.dataset_sha256 is None and len(parsed.rows) == 1


# ---------------------------------------------------------------------------- the host command
def test_the_command_is_read_only_and_prints_a_labelled_diagnostic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data, times, opens = rising()
    rows = [
        trade(k, "buy", times, opens, a, a + 60) for k, a in enumerate(range(300, N - 100, 150))
    ]
    bars, ev = tmp_path / "synthetic_m5.csv", tmp_path / "evidence.zip"
    bars.write_bytes(data)
    ev.write_bytes(bundle(rows, dp.load(data).export.sha256))
    before = sorted(p.name for p in tmp_path.iterdir())
    args = [
        "research",
        "directional",
        "--evidence",
        str(ev),
        "--bars",
        str(bars),
        "--timezone-rule",
        RULE,
    ]
    assert cli(args) == 0
    out = capsys.readouterr().out
    assert "DIAGNOSTIC, non-gating" in out and "largely_explained_by_directional_drift" in out
    assert cli([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["format"] == "techi-directional/1"
    assert sorted(p.name for p in tmp_path.iterdir()) == before  # nothing written
    assert cli(["research", "directional", "--evidence", str(ev), "--bars", str(bars)]) == 3
    assert "clock_unverified" in capsys.readouterr().err


def test_the_native_research_command_still_parses_as_before(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli(["research", "native"])
    assert "required" in capsys.readouterr().err


def test_the_command_refuses_holdout_bars(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    late = schedule_times(datetime(2026, 8, 10, 1, 0, tzinfo=UTC), 50)
    bars, ev = tmp_path / "bars.csv", tmp_path / "trades.csv"
    bars.write_bytes(mt5_bytes(late))
    ev.write_bytes(evidence.trades_csv([]))
    assert cli(["research", "directional", "--evidence", str(ev), "--bars", str(bars)]) == 3
    assert "holdout_refused" in capsys.readouterr().err


# ---------------------------------------------------------------------------- techi-market-adjusted/1 (learning view)
def test_open_minutes_count_only_the_hours_the_market_is_open() -> None:
    def at(text: str) -> float:
        return directional._open_minutes(datetime.fromisoformat(text))

    # winter: the day closes at 22:00 UTC, reopens at 23:00; the week closes on Friday and reopens on Sunday
    assert at("2025-01-15T12:30+00:00") - at("2025-01-15T11:00+00:00") == 90
    assert at("2025-01-15T23:30+00:00") - at("2025-01-15T21:30+00:00") == 60
    assert at("2025-01-19T23:30+00:00") - at("2025-01-17T21:30+00:00") == 60
    assert at("2025-01-18T15:00+00:00") == at("2025-01-17T22:00+00:00") == at("2025-01-19T23:00+00:00")
    # summer: one hour earlier in UTC; a whole week across the clock change of 2025-03-09 is 5 x 23 hours
    assert at("2025-07-16T22:30+00:00") - at("2025-07-16T20:30+00:00") == 60
    assert at("2025-03-13T16:00+00:00") - at("2025-03-06T17:00+00:00") == 5 * 23 * 60


def test_the_learning_view_agrees_with_the_bar_based_separation() -> None:
    """One formula: the recorded fills give the drift ``diagnose`` reads from the bars, spread over open-market
    minutes instead of calendar minutes."""
    data, times, opens = rising()
    rows = [trade(k, "buy" if k % 3 else "sell", times, opens, a, a + 60)
            for k, a in enumerate(range(300, N - 100, 97))]  # fmt: skip
    money = run(data, rows)["decomposition"]["money"]
    view = directional.from_fills(rows)
    assert view["status"] == "available" and view["generator_visible"] is False and view["gating"] is False
    first = datetime.fromisoformat(rows[0]["entry_time"])
    last = max(datetime.fromisoformat(r["exit_time"]) for r in rows)

    def signed(minutes: Any) -> float:
        return sum((1 if r["side"] == "buy" else -1) * minutes(datetime.fromisoformat(r["entry_time"]),
                                                               datetime.fromisoformat(r["exit_time"])) for r in rows)  # fmt: skip

    def calendar(a: datetime, b: datetime) -> float:
        return (b - a).total_seconds() / 60

    def is_open(a: datetime, b: datetime) -> float:
        return directional._open_minutes(b) - directional._open_minutes(a)

    ratio = (signed(is_open) / is_open(first, last)) / (signed(calendar) / calendar(first, last))
    assert view["whole"]["market_part"] == pytest.approx(money["drift_component"] * ratio, rel=0.02)
    assert view["whole"]["gross"] == pytest.approx(money["gross"], abs=0.01)
    w = view["whole"]
    assert w["market_part"] + w["strategy_part"] == pytest.approx(w["gross"], abs=0.02)
    for key in ("trades", "gross", "net", "market_part", "strategy_part"):
        total = sum(view["by_side"][s][key] for s in ("buy", "sell"))
        assert total == pytest.approx(w[key], abs=0.03)
    assert directional.from_fills(evidence.read_trades(evidence.trades_csv(rows))) == view  # stored text rows


def test_an_intraday_long_gets_its_whole_share_of_the_market_move() -> None:
    """Held for five open hours, never overnight: calendar minutes would leave about a third of its drift to nights and
    weekends, and call that part skill."""
    data, times, opens = rising()
    rows = [trade(k, "buy", times, opens, a, a + 60) for k, a in enumerate(range(300, N - 100, 97))
            if times[a + 60] - times[a] == 60 * (times[301] - times[300])]  # fmt: skip
    calendar = run(data, rows)["decomposition"]["money"]["drift_component"]
    assert directional.from_fills(rows)["whole"]["market_part"] > 1.3 * calendar > 0


def test_profit_of_longs_that_is_only_the_market_is_named_as_such() -> None:
    """The learning error this view exists for: in a rising market random longs win and random shorts lose, which reads
    like "trade the long side only". Without the market's move neither side earns anything."""
    _, times, opens = rising()
    rows = [trade(k, "buy" if k % 2 else "sell", times, opens, a, a + 60, spread=1.0)
            for k, a in enumerate(range(300, N - 100, 60))]  # fmt: skip
    view = directional.from_fills(rows, benchmark_median=0.0)
    buy, sell = view["by_side"]["buy"], view["by_side"]["sell"]
    assert buy["net"] > 0 > sell["net"] and view["market_move"] > 0
    assert buy["net_without_market"] < 0 and view["sides_carried_by_market"] == ["buy"]
    assert buy["market_part"] > 0 > sell["market_part"]


def test_timing_survives_when_the_market_part_is_removed() -> None:
    _, times, opens = rising()
    rows = []
    for k, a in enumerate(range(300, N - 100, 60)):  # a perfect-foresight side: skill by construction, both sides
        rows.append(trade(k, "buy" if opens[a + 40] > opens[a] else "sell", times, opens, a, a + 40))
    view = directional.from_fills(rows, benchmark_median=1.0)
    assert view["whole"]["net"] > 0 and view["whole"]["net_without_market"] > 0
    assert view["benchmark"]["net_above_benchmark"] == pytest.approx(view["whole"]["net"] - 1.0, abs=0.01)


@pytest.mark.parametrize(("change", "reason"), [
    ({"volume": ""}, "volume"), ({"exit_time": ""}, "time"), ({"side": "?"}, "side"),
    ({"entry_time": "2026-08-10T00:00:00Z", "exit_time": "2026-08-10T01:00:00Z"}, "protected"),
])  # fmt: skip
def test_missing_or_protected_data_is_unavailable_never_estimated(change: dict[str, Any], reason: str) -> None:
    _, times, opens = rising()
    rows = [trade(k, "buy", times, opens, a, a + 60) for k, a in enumerate((300, 500, 700))]
    view = directional.from_fills([*rows[:2], {**rows[2], **change}])
    assert view["status"] == "unavailable" and reason in view["reason"] and "whole" not in view
    assert directional.from_fills(rows[:1])["status"] == "unavailable"
    small = directional.from_fills(rows)
    assert small["sufficient"] is False and small["benchmark"] == {"available": False}


def test_the_summary_counts_each_version_once_and_keeps_small_samples_apart() -> None:
    _, times, opens = rising()
    longs = [trade(k, "buy", times, opens, a, a + 60, spread=1.0) for k, a in enumerate(range(300, N - 100, 60))]
    carried = directional.from_fills(longs, benchmark_median=1e9)
    small = directional.from_fills(longs[:5])
    out = directional.market_summary({"a": ("H1", carried), "b": ("H1", small),
                                      "c": ("M15", directional.from_fills([]))})  # fmt: skip
    assert out["timeframes"]["H1"] == {
        "versions": 2, "unavailable": 0, "small_sample": 1, "net_positive": 1, "net_positive_without_market": 0,
        "compared": 1, "above_benchmark": 0, "net_positive_and_both": 0}  # fmt: skip
    assert out["timeframes"]["M15"]["unavailable"] == 1 and out["gating"] is False
