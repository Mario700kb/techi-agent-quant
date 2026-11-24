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


READY = {"server": "Test-Demo", "backtest_ready": True, "open": []}


def _trial(data: bytes, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "server": "Test-Demo",
        "status": READY,
        "profile_server": "Test-Demo",
        **kw,
    }
    return backtest.run_trial(v03(["profile_base", "profile_stress", "flat_0.25"]), "d" * 64, mt5_export.parse(data),
                              rule="fixed_+02", profile_result=PROFILE_RESULT, commission_per_lot=0.0,
                              swap_long_points=-48.6, swap_short_points=33.0, code_commit="test", seeds=5, **args)  # fmt: skip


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


def test_the_trial_refuses_without_readiness_or_with_another_servers_data() -> None:
    data, _ = export_bytes(n=600)
    with pytest.raises(backtest.BacktestError, match="not ready"):
        _trial(
            data,
            status={"server": "Test-Demo", "backtest_ready": False, "open": ["C-19 unresolved"]},
        )
    with pytest.raises(backtest.BacktestError, match="the export is of server"):
        _trial(
            data,
            server="Other-Demo",
            status={**READY, "server": "Other-Demo"},
            profile_server="Other-Demo",
        )
    with pytest.raises(backtest.BacktestError, match="the spread profile is of server"):
        _trial(data, profile_server="Other-Demo")


def test_every_run_of_a_trial_is_deflated_with_the_same_full_count() -> None:
    """E-1 (2026-11-24): trial_v031_IC_001 deflated run k with N = k. Now every run counts the
    prior recorded runs plus ALL runs of this trial, and its G4 and verdict follow that DSR."""
    from maq_api.factory import protocol

    data, _ = export_bytes(n=2500)
    prior = [0.05, -0.02]
    t = _trial(data, prior_trial_sharpes=prior)
    sharpes = [*prior, *(r["out_of_sample"]["daily_sharpe"] for r in t["runs"])]
    assert t["trials_counted"] == len(sharpes) == 17
    assert {r["trial_count"] for r in t["runs"]} == {17}  # run 1 and run 15 alike
    for r in t["runs"]:
        o = r["out_of_sample"]
        assert r["dsr"] == round(
            protocol.deflated(o["daily_sharpe"], sharpes, o["days"], o["skew"], o["kurtosis"]), 6
        )
        assert r["gates"]["G4_dsr"] is (r["dsr"] >= protocol.GATES["min_dsr"])
        assert r["verdict"] == protocol._verdict(r["gates"])
    gated = [r for r in t["runs"] if r["gate"]]
    assert t["verdict"] == ("INCONCLUSIVE" if any(r["verdict"] == "INCONCLUSIVE" for r in gated)
                            else "PASS" if all(r["verdict"] == "PASS" for r in gated) else "FAIL")  # fmt: skip
    # the DSR never touches the runs themselves: the digests equal those of a trial without priors
    assert [r["digest"] for r in _trial(data)["runs"]] == [r["digest"] for r in t["runs"]]


def test_the_same_inputs_give_the_same_trial() -> None:
    data, _ = export_bytes(n=1500)
    a, b = _trial(data), _trial(data)
    assert a == b and [r["digest"] for r in a["runs"]] == [r["digest"] for r in b["runs"]]


def test_a_symmetric_markup_on_both_sides_equals_the_raw_bars_with_the_wider_spread() -> None:
    """IC Markets Standard (measured 2026-11-24): bid = history bid - 0.05, ask = history ask + 0.05.
    Engine A: history (raw) bid bars + spread S + 0.10. Engine B: the account's own bid bars
    (raw - 0.05) + the same ask. Every trade, exit reason, fill, stop and P/L is the same (the
    indicators and conditions are shift-invariant): the raw history with the modeled Standard
    spread reconstructs the Standard account exactly, for BUY and SELL."""
    from dataclasses import replace

    from maq_api.factory import engine

    data, _ = export_bytes(n=3000)
    raw = backtest.load_bars(mt5_export.parse(data), "fixed_+02")
    std = [
        replace(b, open=b.open - 0.05, high=b.high - 0.05, low=b.low - 0.05, close=b.close - 0.05)
        for b in raw
    ]
    spec = v03(["profile_base", "profile_stress", "flat_0.25"])
    contract = backtest.contract_from(mt5_export.parse(data))
    for scenario in ("profile_base", "flat_0.25"):
        model = backtest.spread_model(spec, PROFILE_RESULT, scenario, "fixed_+02")
        costs = engine.Costs(spread_model=model, timezone_rule="fixed_+02", margin_leverage=200)
        a = engine.run(spec, raw, contract, costs)
        b = engine.run(spec, std, contract, costs)
        assert len(a.trades) >= 20 and {t.side for t in a.trades} == {"buy", "sell"}
        assert {t.reason for t in a.trades} >= {"stop", "target"}
        assert [(t.side, t.entry_index, t.exit_index, t.reason) for t in a.trades] == [
            (t.side, t.entry_index, t.exit_index, t.reason) for t in b.trades
        ]
        assert all(
            abs(x.entry_price - y.entry_price - 0.05) < 1e-9 and abs(x.net - y.net) < 1e-6
            for x, y in zip(a.trades, b.trades, strict=True)
        )
        assert {t.side for t in a.trades} <= {"buy", "sell"}


def _runner() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "run_backtest", REPO / "tools" / "factory" / "run_backtest.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_local_runner_needs_approval_readiness_and_the_recorded_dataset(
    tmp_path: Path, capsys: Any
) -> None:
    import json

    data, _ = export_bytes(n=1500)
    (tmp_path / "e.csv").write_bytes(data)
    spec = v03(["profile_base", "profile_stress", "flat_0.25"])
    snap = {"version_id": spec.version_id(), "server": "Test-Demo", "spec": spec.model_dump(mode="json"), "status": READY,
            "indicators": {"trial": 1, "dataset": mt5_export.parse(data).sha256}, "bid_basis": {"trial": 2},
            "timezone": {"trial": 3, "settings": {"rule": "fixed_+02"}},
            "costs": {"trial": 4, "settings": {"commission_per_lot_round_trip": 0.0},
                      "result": {"swap": {"swap_long": "-48.6", "swap_short": "33.0"}}},
            "spread_profile": {"trial": 5, "settings": {"server": "Test-Demo"}, "result": PROFILE_RESULT}}  # fmt: skip
    (tmp_path / "s.json").write_text(json.dumps(snap))
    run = _runner().main
    base = ["--snapshot", str(tmp_path / "s.json"), "--export", str(tmp_path / "e.csv"), "--code-commit", "test",
            "--out", str(tmp_path / "t.json")]  # fmt: skip
    assert run([*base, "--operator-approval", "ok"]) == 2  # no real approval text
    assert run([*base, "--check-only"]) == 0  # the guards and the configuration only
    check = json.loads(capsys.readouterr().out)
    assert check["status"] == "READY" and check["gate_runs"] == 6 and check["bars"] == 1500
    assert not (tmp_path / "t.json").exists()  # nothing evaluated, nothing written
    assert run([*base, "--operator-approval", "operator 2026-11-25: first offline backtest"]) == 0
    out = json.loads((tmp_path / "t.json").read_text())
    assert out["inputs"]["evidence_trials"] == {
        "indicators": 1,
        "bid_basis": 2,
        "timezone": 3,
        "costs": 4,
        "spread_profile": 5,
    }
    assert len(out["runs"]) == 15 and out["server"] == "Test-Demo"
    (tmp_path / "s.json").write_text(
        json.dumps({**snap, "status": {**READY, "backtest_ready": False, "open": ["C-19"]}})
    )
    assert run([*base, "--operator-approval", "operator 2026-11-25: first offline backtest"]) == 2
    (tmp_path / "s.json").write_text(
        json.dumps({**snap, "indicators": {"trial": 1, "dataset": "0" * 64}})
    )
    assert run([*base, "--operator-approval", "operator 2026-11-25: first offline backtest"]) == 2
    assert "not the dataset of the recorded evidence" in capsys.readouterr().err


def test_the_recorded_g4_threshold_is_the_protocols() -> None:
    from maq_api.factory import evidence, protocol

    assert protocol.GATES["min_dsr"] == evidence.MIN_DSR
    assert set(evidence.GATE_KEYS) == {
        "G1_expectancy",
        "G2_benchmark",
        "G3_drawdown",
        "G4_dsr",
        "G5_trades",
    }


def test_a_real_trial_output_is_recorded_with_its_corrected_dsr(make_client: Any) -> None:
    """End to end on synthetic data: run_trial (with E-1) -> the runner's file -> record-trial."""
    import hashlib
    import json

    from maq_api.db.models import FactoryStrategyVersion
    from maq_api.factory import evidence

    from .test_factory_trial_record import SERVER, ready_version, record

    client, version, data, base = ready_version(make_client)
    with client.app.state.context.database.session() as db:
        row = db.get(FactoryStrategyVersion, version)
        assert row is not None
        trial = backtest.run_trial(load(row.spec), version, mt5_export.parse(data), server=SERVER,
                                   status=evidence.status(db, version, SERVER), rule="fixed_+02",
                                   profile_result=base["spread_profile_result"], profile_server=SERVER,
                                   commission_per_lot=0.0, swap_long_points=-45.5, swap_short_points=33.0,
                                   code_commit="test", seeds=3)  # fmt: skip
    trial["inputs"] = {"snapshot_sha256": "c" * 64, "operator_approval": "operator, test approval",
                       "evidence_trials": base["ids"]}  # fmt: skip
    raw = json.dumps(trial, indent=1, sort_keys=True, default=str).encode()
    out = record(client, version, raw)
    assert out["dsr_basis"] == "full trial N" and out["corrected_dsr_n"] == 15
    assert out["corrected_trial_verdict"] == trial["verdict"] == out["verdict"]
    with client.app.state.context.database.session() as db:
        stored = evidence.prior_backtest_sharpes(db, "SF-XAU-M5-MOM-001")
        assert stored == [r["out_of_sample"]["daily_sharpe"] for r in trial["runs"]]
        assert evidence.verify_chain(db)["ok"] is True
    assert hashlib.sha256(raw).hexdigest() == out["trial_sha256"]


def test_a_trial_persists_daily_curves_monthly_returns_and_costs() -> None:
    """D-B4 (2026-11-24): every run of a future trial carries its daily equity and drawdown,
    its net by exit month and its cost breakdown, consistent with its metrics."""
    data, _ = export_bytes(n=2500)
    t = _trial(data)
    for r in t["runs"]:
        for seg in ("in_sample", "out_of_sample"):
            m = r[seg]
            s = m["series"]
            assert set(s) == {"daily", "monthly_net", "costs"}
            assert set(s["costs"]) == {"spread", "slippage", "swap", "commission"}
            if s["daily"]:
                assert len(s["daily"]) == m["days"]  # one mark per UTC day with a return
                # daily marks are a subset of the bar marks: never deeper than the max drawdown
                assert min(d[2] for d in s["daily"]) >= -m["max_drawdown"] * 100 - 0.01
                assert all(d[2] <= 0 for d in s["daily"])
            assert sum(s["monthly_net"].values()) == pytest.approx(m["net"], abs=0.05)
            if r["slippage"] == 0.0:
                assert s["costs"]["slippage"] == 0.0


def test_the_research_context_uses_only_bars_before_the_holdout() -> None:
    """Phase B (D-B2): the campaign's dataset statistics never read a hold-out bar; changing the
    hold-out bars changes nothing; the output is a valid pre-registration research context."""
    import importlib.util

    from maq_api.factory.campaign import ResearchContext

    spec = importlib.util.spec_from_file_location(
        "research_context", REPO / "tools" / "factory" / "research_context.py"
    )
    assert spec and spec.loader
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    data, _ = export_bytes(n=2500)
    out = tool.build(mt5_export.parse(data), "fixed_+02")
    assert (
        out["bars_used"] == 2250
        and out["last_bar_used_utc"] < out["holdout_from_utc"] < out["holdout_to_utc"]
    )
    ResearchContext.model_validate(out)
    lines = data.decode().splitlines()
    head = sum(1 for ln in lines if ln.startswith("#")) + 1
    changed = [*lines[: head + 2250], *(_bump(ln) for ln in lines[head + 2250 :])]
    again = tool.build(mt5_export.parse(("\n".join(changed) + "\n").encode()), "fixed_+02")
    assert again["statistics"] == out["statistics"]  # the hold-out never reaches the statistics
