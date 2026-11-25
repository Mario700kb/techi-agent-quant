"""SF-MTF v03.4.7: the backtest path for DERIVED M15 / H1 bars (SYNTHETIC data only, no real dataset).

The M5 protocol split comes first; M5 bars ``[0, oos_end)`` are aggregated with the out-of-sample start as
a boundary (a straddling bucket is dropped), the random benchmark runs on the same derived out-of-sample
bars, the trial records ``source_timeframe`` / ``method`` / ``bars_sha256``, and the engine takes its bar
step from the template timeframe. M5 trials are unchanged (pinned in ``test_factory_mtf_pins.py``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import backtest, engine, mt5_export, protocol
from maq_api.factory import timeframes as tfs
from maq_api.factory.registry import read_file
from maq_api.factory.spec import StrategySpec

from .test_factory_backtest import PROFILE_RESULT, READY, _bump, _trial, v03
from .test_factory_engine import GOLD
from .test_factory_evidence import export_bytes

REPO = Path(__file__).resolve().parents[3]
RULE = "fixed_+02"


def template(tf: str) -> StrategySpec:
    return read_file(REPO / "config", f"SF-XAU-{tf}-MOM-001.v0.4.yaml")


def derived_trial(data: bytes, tf: str, **kw: Any) -> dict[str, Any]:
    return backtest.run_trial(template(tf), "d" * 64, mt5_export.parse(data), server="Test-Demo", status=READY,
                              rule=RULE, profile_result=PROFILE_RESULT, profile_server="Test-Demo",
                              commission_per_lot=0.0, swap_long_points=-48.6, swap_short_points=33.0,
                              code_commit="test", seeds=5, **kw)  # fmt: skip


def test_the_templates_are_new_versions_of_their_own_timeframe_with_the_m5_frozen_sections() -> (
    None
):
    m5 = v03(["profile_base", "profile_stress", "flat_0.25"])
    base = read_file(REPO / "config", "SF-XAU-M5-MOM-001.v0.3.1.yaml")
    for tf, max_bars, before_break in (("M15", 4, 30), ("H1", 1, 60)):
        spec = template(tf)
        assert (
            spec.timeframe == tf
            and spec.strategy_id == f"SF-XAU-{tf}-MOM-001"
            and spec.version == "0.4"
        )
        assert spec.exits.max_bars == max_bars
        assert not any("unresolved" in b for b in spec.blockers())  # only evidence is needed
        assert spec.filters is not None and spec.filters.rollover is not None
        assert spec.filters.rollover.before_break_minutes >= tfs.minutes_of(
            tf
        )  # never enter the break bar
        assert spec.filters.rollover.before_break_minutes == before_break
        # costs, execution and the gates are the M5 template's; only the bar-counted fields differ
        assert spec.costs == base.costs and spec.execution == base.execution
        assert spec.risk.model_copy(update={"cooldown_bars": 3}) == base.risk
        c20 = next(c for c in spec.conventions if c.id == "C-20")
        assert (
            c20.decision is not None
            and "NOT claimed" in c20.decision
            and "techi-aggregate/1" in c20.decision
        )
        assert spec.version_id() != base.version_id() != m5.version_id()


def test_m5_bars_are_unchanged_and_m5_only_feeds_m5() -> None:
    export = mt5_export.parse(export_bytes(n=2500)[0])
    tb = backtest.trial_bars(v03(), export, RULE)
    m5 = backtest.load_bars(export, RULE)
    assert (
        tb.bars == m5[: protocol.split(len(m5)).oos_end]
        and tb.is_end is None
        and tb.derived is None
    )
    for tf in ("M1", "M30", "H4", "D1"):
        spec = template("H1").model_copy(update={"timeframe": tf})
        with pytest.raises(backtest.BacktestError, match="no backtest path"):
            backtest.trial_bars(spec, export, RULE)


@pytest.mark.parametrize("tf", ["M15", "H1"])
def test_derived_bars_split_on_m5_first_and_never_straddle_a_boundary(tf: str) -> None:
    data, _ = export_bytes(n=2500)
    export = mt5_export.parse(data)
    tb = backtest.trial_bars(template(tf), export, RULE)
    m5 = backtest.load_bars(export, RULE)
    sp = protocol.split(len(m5))
    oos_from, holdout_from = m5[sp.is_end].time, m5[sp.oos_end].time
    span = timedelta(minutes=tfs.minutes_of(tf))
    assert tb.is_end is not None and tb.derived is not None and tb.split == sp
    ins, oos = tb.bars[: tb.is_end], tb.bars[tb.is_end :]
    assert all(b.time + span <= oos_from for b in ins)  # in-sample buckets end before the OOS start
    assert all(oos_from <= b.time and b.time + span <= holdout_from for b in oos)
    d = tb.derived
    assert (d["timeframe"], d["source_timeframe"], d["method"], d["broker_verified"]) == (tf, "M5",
                                                                                         "techi-aggregate/1", False)  # fmt: skip
    assert (
        d["is_bars"] == len(ins) and d["oos_bars"] == len(oos) and d["m5_end_index"] == sp.oos_end
    )
    assert d["boundaries_utc"] == [oos_from.isoformat()]
    ref = tfs.aggregate_export(export, RULE, tf, end=sp.oos_end, boundaries_utc=[oos_from])
    assert d["bars_sha256"] == ref.provenance["bars_sha256"] == tfs.bars_sha256(ref.bars)
    # the synthetic grid (bars at :10/:40 of an hour) makes the H1 buckets straddle both boundaries
    if tf == "H1":
        assert d["dropped_boundary"] == 2
    # the derived spread column is the bucket minimum (price units), never a cost
    assert all(b.spread == pytest.approx(0.23) for b in tb.bars)


@pytest.mark.parametrize("tf", ["M15", "H1"])
def test_a_derived_trial_records_its_provenance_and_never_reads_the_hold_out(tf: str) -> None:
    data, _ = export_bytes(n=2500)
    t = derived_trial(data, tf)
    d = t["derived"]
    assert (
        t["timeframe"] == tf
        and d["method"] == "techi-aggregate/1"
        and d["source_timeframe"] == "M5"
    )
    # the protocol split recorded with the trial stays the M5 one (comparable, hold-out boundary unchanged)
    assert t["split"] == {**t["split"], "bars": 2500, "is_end": 1500, "oos_end": 2250}
    # each run is evaluated on the derived bars with the derived M5 boundary (never len * 2 // 3)
    assert all(
        r["split"] == {"is_end": d["is_bars"], "oos_end": d["bars"], "bars": d["bars"]}
        for r in t["runs"]
    )
    assert len(t["runs"]) == 15 and t["holdout"].startswith("not evaluated")
    # hold-out prices never matter: change every hold-out bar
    lines = data.decode().splitlines()
    head = sum(1 for ln in lines if ln.startswith("#")) + 1
    changed = [*lines[: head + 2250], *(_bump(ln) for ln in lines[head + 2250 :])]
    t2 = derived_trial(("\n".join(changed) + "\n").encode(), tf)
    assert [r["digest"] for r in t2["runs"]] == [r["digest"] for r in t["runs"]]
    assert t2["derived"]["bars_sha256"] == d["bars_sha256"]


def test_an_m5_trial_keeps_exactly_its_keys() -> None:
    t = _trial(export_bytes(n=2500)[0])
    assert "derived" not in t and "timeframe" not in t
    assert all(r["split"]["is_end"] == 1500 for r in t["runs"])


def test_evaluate_takes_the_derived_boundary_only_when_given() -> None:
    bars = [engine.Bar(datetime(2026, 11, 2, tzinfo=UTC) + timedelta(hours=i), 100.0, 100.5, 99.5, 100.0, 0.2)
            for i in range(300)]  # fmt: skip
    spec = template("H1")
    costs = engine.Costs()
    assert protocol.evaluate(spec, bars, GOLD, costs, seeds=3)["split"]["is_end"] == 200
    assert protocol.evaluate(spec, bars, GOLD, costs, seeds=3, is_end=180)["split"]["is_end"] == 180
    for bad in (0, 300):
        with pytest.raises(ValueError, match="is_end must split"):
            protocol.evaluate(spec, bars, GOLD, costs, seeds=3, is_end=bad)


def _h1_spec(buffer: int) -> StrategySpec:
    return StrategySpec.model_validate({
        "strategy_id": "SF-TEST", "version": "0.1", "status": "RESEARCH", "engine": "agent_quant_mt5",
        "instrument": "XAUUSD", "timeframe": "H1", "type": "test",
        "indicators": {"atr2": {"kind": "atr", "period": 2}},
        "entries": [{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "open"}]}],
        "exits": {"atr": "atr2", "stop_loss_atr": 20.0, "max_bars": 1},
        "risk": {"risk_per_trade": 0.01, "max_positions": 1, "cooldown_bars": 0},
        "filters": {"weekend_close_buffer_minutes": buffer},
    })  # fmt: skip


def test_the_engine_takes_the_bar_step_from_the_template_not_from_the_first_two_bars() -> None:
    """The first two H1 bars are two hours apart (a dropped first bucket). The last Friday close must be the
    last Friday bar + ONE hour (the template step), so an entry at Friday 20:00 UTC lies inside a 60-minute
    buffer before the 21:00 close. An inferred two-hour step would have placed the close at 22:00."""
    times = [datetime(2026, 11, 6, 8, tzinfo=UTC)]
    times += [datetime(2026, 11, 6, h, tzinfo=UTC) for h in range(10, 21)]  # Friday 10:00 .. 20:00
    for day in range(9, 14):  # Monday 9 .. Friday 13 November, 00:00 .. 20:00 UTC
        times += [datetime(2026, 11, day, h, tzinfo=UTC) for h in range(0, 21)]
    signal = datetime(
        2026, 11, 13, 19, tzinfo=UTC
    )  # the only up bar: entry at its next open (20:00)
    bars = [engine.Bar(t, 100.0, 100.6, 99.4, 100.5 if t == signal else 99.9, 0.2) for t in times]
    assert engine.bar_step_minutes(_h1_spec(60)) == 60 and bars[1].time - bars[0].time == timedelta(
        hours=2
    )
    blocked = engine.run(_h1_spec(60), bars, GOLD, engine.Costs())
    assert blocked.trades == [] and blocked.skipped.get("weekend_buffer") == 1
    allowed = engine.run(_h1_spec(30), bars, GOLD, engine.Costs())  # 20:00 < 21:00 - 30 min
    assert [t.entry_time[:16] for t in allowed.trades] == ["2026-11-13T20:00"]
