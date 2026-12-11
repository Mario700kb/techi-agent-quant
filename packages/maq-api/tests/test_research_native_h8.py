"""H8: native research integration (capability, plan, comparison, summary); synthetic fixtures only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from maq_api.research import native
from maq_api.research import windows_package as wp

PARITY = {"ema20": {"kind": "ema", "period": 20, "source": "close", "exclude_current": False}}
V1 = {"format": "techi-strategy/1", "indicators": {"ema20": dict(PARITY["ema20"])}}
V2_WINDOW = {"format": "techi-strategy/2", "indicators": {"ema20": dict(PARITY["ema20"])},
             "filters": {"time_window": [{"start": "08:00", "end": "12:00"}]}}  # fmt: skip
V2_H1 = {"format": "techi-strategy/2", "indicators": {"ema50_h1": {"kind": "ema", "period": 50, "timeframe": "H1"}}}
EX5 = "c" * 64
ALLOW = {EX5: {"name": "Synthetic.ex5", "role": "research"}}
EXEC = native.Executor("synthetic", EX5, "TechiSynth\\Synthetic.ex5", ("techi-strategy/1",),
                       lambda spec: {"InpFast": 20, "InpEnabled": True})  # fmt: skip
ARGS = {"version_id": "a" * 64, "executor": EXEC, "allowlist": ALLOW, "package_id": "h8-synth-001", "symbol": "XAUUSD",
            "period": "M15", "d_window": (date(2025, 1, 1), date(2025, 12, 31)), "from_date": date(2025, 2, 3),
            "to_date": date(2025, 6, 30)}  # fmt: skip


def cap(spec, **kw):
    return native.capability_report(spec, parity=PARITY, **kw)


def test_gaps_are_structured():
    r = cap(V2_WINDOW)
    assert r["status"] == native.RESEARCH_ENGINE_ONLY and not r["native_package"]
    assert {g["code"] for g in r["gaps"]} >= {"format_not_verified", "time_window_not_mql5_verified"}
    r = cap(V2_H1)
    assert any(g["code"] == "h1_indicator_not_mql5_verified" for g in r["gaps"])
    assert r["reasons"]


def test_verified_without_executor_and_with():
    assert cap(V1, executors={})["status"] == native.NO_EXECUTOR
    assert cap(V1, executors={"s": EXEC})["status"] == native.ELIGIBLE
    # the registered spec interpreter is accepted (H8 2026-12-11) but its own matrix decides: this fragment does not
    # even load, so it stays unsupported (acceptance never widens what the interpreter runs)
    assert all(e.accepted for e in native.NATIVE_EXECUTORS.values())
    assert cap(V1)["status"] == native.INTERPRETER_UNSUPPORTED


def test_plan_deterministic_and_refusals():
    s1, p1 = native.plan(V1, **ARGS)
    _s2, p2 = native.plan(V1, **ARGS)
    assert p1 == p2 and p1["ex5_sha256"] == EX5 and p1["tester"]["spread_mode"] == native.SPREAD_MODE
    assert isinstance(s1, wp.PackageSpec) and s1.to_date <= wp.LATEST_TO_DATE
    with pytest.raises(native.NativeError) as e:
        native.plan(V2_WINDOW, **ARGS)
    assert e.value.code == native.RESEARCH_ENGINE_ONLY
    with pytest.raises(native.NativeError) as e:
        native.plan(V1, **{**ARGS, "to_date": date(2026, 8, 9), "d_window": (date(2025, 1, 1), date(2026, 12, 31))})
    assert e.value.code == "invalid_package_spec"
    with pytest.raises(native.NativeError) as e:
        native.plan(V1, **{**ARGS, "from_date": date(2024, 12, 1)})
    assert e.value.code == "window_outside_d"
    # H1-D1 G8: a caller-supplied D window never opens V
    wide = {
        **ARGS,
        "d_window": (date(2022, 1, 1), date(2025, 12, 31)),
        "from_date": date(2023, 6, 1),
    }
    with pytest.raises(native.NativeError) as e:
        native.plan(V1, **wide)
    assert e.value.code == "invalid_package_spec" and "span register" in str(e.value)
    with pytest.raises(native.NativeError) as e:
        native.plan(V1, **{**ARGS, "allowlist": {EX5: {"name": "x", "role": "execution_reference"}}})
    assert e.value.code == "ex5_not_allow_listed"


def test_real_allowlist_has_exactly_the_accepted_h8_spec_executor():
    path = Path(__file__).parents[3] / "config" / "research" / "ex5_allowlist.json"
    entries = native.load_allowlist(path)
    executors = {sha for sha, e in entries.items() if e["role"] == "research_executor"}
    assert executors == {native.SPEC_INTERPRETER.ex5_sha256}  # the H8 EX5 only, research role only
    assert all(e.accepted and e.ex5_sha256 in executors for e in native.NATIVE_EXECUTORS.values())


def manifest(source, net=100.0, trades=50, dd=20.0, version="a" * 64):
    return {"source": source, "evidence_id": source[:3] * 21 + "x", "identity": {"strategy_version": version},
            "dataset": {"instrument": "XAUUSD", "timeframe": "M15", "window_start": "w0", "window_end": "w1"},
            "metrics": {"trades": trades, "net": net, "max_drawdown": dd}}  # fmt: skip


def test_compare_verdicts():
    py = manifest("docker_engine")
    ok = native.compare(py, manifest("mt5_native_tester", net=105, trades=51, dd=21))
    assert ok["verdict"] == "within_tolerance" and ok["gate_effect"] == "none"
    bad = native.compare(py, manifest("mt5_native_tester", net=10))
    assert bad["verdict"] == "outside_tolerance" and bad["metrics"]["net"]["status"] == "outside"
    other = native.compare(py, manifest("mt5_native_tester", version="b" * 64))
    assert other["verdict"] == "not_comparable"
    assert native.compare(py, manifest("docker_engine"))["verdict"] == "not_comparable"
    assert ok == native.compare(py, manifest("mt5_native_tester", net=105, trades=51, dd=21))


def test_validate_native_evidence_refuses_garbage():
    r = native.validate_native_evidence(b"not a zip", issued_nonces=frozenset(), used_nonces=frozenset(),
                                        ex5_allowlist=frozenset())  # fmt: skip
    assert not r["ok"] and r["code"]


def test_summary_shape():
    s = native.summary(V2_H1, version_id="v" * 64)
    assert s["qualification"] == "none" and s["native_execution_claimed"] is False
    assert s["stages"]["capability"] == native.RESEARCH_ENGINE_ONLY and s["plan"] is None
    assert set(s) == {"format", "version_id", "capability", "plan", "comparison", "stages", "qualification",
                      "native_execution_claimed"}  # fmt: skip


def test_cli_native_commands(tmp_path, capsys):
    import json

    from maq_api import cli

    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(V2_H1))
    assert cli.main(["research", "native", "capability", "--spec-file", str(spec)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == native.RESEARCH_ENGINE_ONLY
    args = ["research", "native", "plan", "--spec-file", str(spec), "--ex5-sha256", "0" * 64,
            "--package-id", "p-1", "--from", "2025-02-03", "--to", "2025-06-30", "--out", str(tmp_path / "o")]  # fmt: skip
    assert cli.main(args) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "BLOCKED" and out["reasons"] and not (tmp_path / "o").exists()
    py, nat = tmp_path / "py.json", tmp_path / "nat.json"
    py.write_text(json.dumps(manifest("docker_engine")))
    nat.write_text(json.dumps(manifest("mt5_native_tester", net=101)))
    assert cli.main(["research", "native", "compare", "--python", str(py), "--native", str(nat)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "within_tolerance"
