"""SF-2D (local, synthetic only): loader, contract, scenarios plan, readiness guard, trial run."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import backtest, mt5_export
from maq_api.factory.registry import read_file
from maq_api.factory.spec import StrategySpec, load

from .test_factory_engine_sf2c import PROFILE
from .test_factory_evidence import export_bytes

REPO = Path(__file__).resolve().parents[3]
PROFILE_RESULT = {"profile": PROFILE, "profile_sha256": "a" * 64}


def v03(gates: list[str] | None = None) -> StrategySpec:
    data = read_file(REPO / "config", "SF-XAU-M5-MOM-001.v0.3.yaml").model_dump(
        mode="json", exclude_none=True
    )
    if gates is not None:
        data["costs"]["execution_spread"]["gate_scenarios"] = gates
    return load(data)


def test_bars_are_moved_to_utc_by_the_rule_per_bar_across_a_dst_change() -> None:
    times = [datetime(2026, 3, 6, 23, 50), datetime(2026, 3, 6, 23, 55),  # Friday, GMT+2
             datetime(2026, 3, 9, 1, 0), datetime(2026, 3, 9, 1, 5)]  # Monday after US DST, GMT+3  # fmt: skip
    exp = mt5_export.Export(sha256="0" * 64, meta={"point": "0.01"}, time=times, open=[1.0] * 4, high=[1.0] * 4,
                            low=[1.0] * 4, close=[1.0] * 4, spread_points=[5] * 4, mt5={})  # fmt: skip
    bars = backtest.load_bars(exp, "gmt2_gmt3_us_dst")
    assert [b.time for b in bars] == [datetime(2026, 3, 6, 21, 50, tzinfo=UTC), datetime(2026, 3, 6, 21, 55, tzinfo=UTC),
                                      datetime(2026, 3, 8, 22, 0, tzinfo=UTC), datetime(2026, 3, 8, 22, 5, tzinfo=UTC)]  # fmt: skip
    assert bars[0].spread == pytest.approx(0.05)  # the observed bar minimum, price units
    dup = mt5_export.Export(sha256="0" * 64, meta={"point": "0.01"}, time=[times[0], times[0]], open=[1.0] * 2,
                            high=[1.0] * 2, low=[1.0] * 2, close=[1.0] * 2, spread_points=[5] * 2, mt5={})  # fmt: skip
    with pytest.raises(backtest.BacktestError, match="not after the previous bar"):
        backtest.load_bars(dup, "gmt2_gmt3_us_dst")


def test_the_contract_comes_from_the_export_header() -> None:
    c = backtest.contract_from(mt5_export.parse(export_bytes(n=80)[0]))
    assert (c.tick_size, c.tick_value, c.volume_min, c.volume_step, c.point, c.contract_size) == (
        0.01,
        1.0,
        0.01,
        0.01,
        0.01,
        100.0,
    )
    assert c.value_per_price == pytest.approx(100.0)


def test_the_plan_needs_the_gate_scenarios_and_marks_the_gate_runs() -> None:
    with pytest.raises(backtest.BacktestError, match="C-19"):
        backtest.plan(v03())  # C-19 open: no gate scenarios yet
    runs = backtest.plan(v03(["flat_0.15", "flat_0.20"]))
    assert len(runs) == 5 * 3
    assert sorted((r.scenario, r.slippage) for r in runs if r.gate) == [
        ("flat_0.15", 0.1),
        ("flat_0.15", 0.3),
        ("flat_0.20", 0.1),
        ("flat_0.20", 0.3),
    ]  # zero slippage never gates


def test_the_guard_refuses_a_version_that_is_not_ready_on_that_server() -> None:
    with pytest.raises(backtest.BacktestError, match="not ready"):
        backtest.require_ready({"server": "ICMarketsSC-Demo", "backtest_ready": False,
                                "open": ["C-19 unresolved", "C-16 needs evidence"]}, "ICMarketsSC-Demo")  # fmt: skip
    with pytest.raises(backtest.BacktestError, match="not the one of server"):
        backtest.require_ready(
            {"server": "MetaQuotes-Demo", "backtest_ready": True, "open": []}, "ICMarketsSC-Demo"
        )
    backtest.require_ready(
        {"server": "ICMarketsSC-Demo", "backtest_ready": True, "open": []}, "ICMarketsSC-Demo"
    )


def _bump(line: bytes | str) -> str:
    """A hold-out bar with other prices (+5 on open/high/low/close) and another spread."""
    cells = str(line).split(",")
    for k in (1, 2, 3, 4):
        cells[k] = f"{float(cells[k]) + 5:.2f}"
    cells[6] = "99"
    return ",".join(cells)


def _trial(data: bytes, **kw: Any) -> dict[str, Any]:
    return backtest.run_trial(v03(["flat_0.15", "flat_0.20"]), "d" * 64, mt5_export.parse(data), rule="fixed_+02",
                              profile_result=PROFILE_RESULT, commission_per_lot=0.0, swap_long_points=-48.6,
                              swap_short_points=33.0, code_commit="test", seeds=5, **kw)  # fmt: skip


def test_a_trial_runs_every_scenario_before_the_hold_out_with_its_hashes() -> None:
    data, _ = export_bytes(n=2500)
    t = _trial(data)
    assert len(t["runs"]) == 15 and t["verdict"] in ("PASS", "FAIL", "INCONCLUSIVE")
    assert (
        t["dataset"] == mt5_export.parse(data).sha256
        and t["profile_sha256"] == "a" * 64
        and t["code_commit"] == "test"
    )
    assert t["split"] == {**t["split"], "bars": 2500, "is_end": 1500, "oos_end": 2250}
    assert all(
        r["label"] == "modeled_execution_spread" and r["spread_model"]["profile_sha256"] == "a" * 64
        for r in t["runs"]
    )
    assert t["trials_counted"] == 15 and t["holdout"].startswith("not evaluated")
    # the hold-out bars never reach the evaluation: changing them changes nothing
    lines = data.decode().splitlines()
    head = sum(1 for ln in lines if ln.startswith("#")) + 1
    changed = [*lines[: head + 2250], *(_bump(ln) for ln in lines[head + 2250 :])]
    t2 = _trial(("\n".join(changed) + "\n").encode())
    assert [r["digest"] for r in t2["runs"]] == [r["digest"] for r in t["runs"]]
