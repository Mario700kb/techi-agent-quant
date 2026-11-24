"""Recording a backtest trial (operator decisions 2026-11-24: record trial_v031_IC_001 as FAIL with
its 15 configurations and the corrected DSR; integrity, duplicate and accounting checks).

Engine-free: the trial files are built here, so these tests run on the release branch too (the
engine branch also records a real ``run_trial`` output, test_factory_backtest.py)."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import BrokerAccount, FactoryTrial
from maq_api.factory import evidence, mt5_export
from maq_api.factory.registry import register
from maq_markets.backtest.metrics import deflated_sharpe

from .test_factory_evidence import _record_quotes, export_bytes
from .test_factory_sf2c import WEEK, tick_lines

V031 = "SF-XAU-M5-MOM-001.v0.3.1.yaml"
SERVER = "Test-Demo"
RULE = "fixed_+02"
SCENARIOS = ("profile_base", "profile_stress", "flat_0.15", "flat_0.20", "flat_0.25")
GATED = ("profile_base", "profile_stress", "flat_0.25")


def ready_version(
    make_client: Callable[..., TestClient],
) -> tuple[TestClient, str, bytes, dict[str, Any]]:
    """v0.3.1 with every evidence row of one server: backtest-ready there."""
    client = make_client()
    ctx = client.app.state.context  # type: ignore[attr-defined]
    data, quotes = export_bytes(n=2500)
    with ctx.database.session() as db:
        version, _ = register(db, Path(ctx.settings.config_dir), V031, "op")
        # C-07: the gateway's active DEMO account is on the export's server, with its quotes
        db.add(BrokerAccount(label="gw", server=SERVER, login="1000001", account_kind="demo",
                             is_active=True, status="connected"))  # fmt: skip
        _record_quotes(db, quotes)
        mt5 = evidence.mt5_evidence(db, version.id, data, "op")
        costs = evidence.broker_costs(db, version.id, server=SERVER, commission_per_lot=0.0, currency="USD",
                                      source="broker contract page, test", operator="op")  # fmt: skip
        tz = evidence.timezone_rule(db, version.id, server=SERVER, rule=RULE, source="broker statement, test",
                                    operator="op")  # fmt: skip
        sp = evidence.spread_profile_evidence(db, version.id, tick_lines(WEEK), server=SERVER, account_type="standard",
                                              representativeness="confirmed", source="live quote log, test",
                                              operator="op")  # fmt: skip
        assert evidence.status(db, version.id, SERVER)["backtest_ready"] is True
        ids = {"indicators": mt5["indicators"]["trial"], "bid_basis": mt5["bid_basis"]["trial"],
               "timezone": tz.id, "costs": costs.id, "spread_profile": sp.id}  # fmt: skip
        base = {"dataset": mt5_export.parse(data).sha256, "profile": (sp.result or {})["profile_sha256"],
                "ids": ids, "spread_profile_result": sp.result}  # fmt: skip
        return client, version.id, data, base


def _verdict(gates: dict[str, bool]) -> str:
    return "INCONCLUSIVE" if not gates["G5_trades"] else ("PASS" if all(gates.values()) else "FAIL")


def trial_file(
    version: str, base: dict[str, Any], *, seed: int = 0, passing: bool = False
) -> dict[str, Any]:
    """A trial as run_backtest.py writes it: 15 runs, recorded with the E-1 per-run N (k)."""
    runs: list[dict[str, Any]] = []
    k = 0
    for sc in SCENARIOS:
        for slip in (0.0, 0.1, 0.3):
            k += 1
            gate = sc in GATED and slip > 0
            sharpe = (0.30 if gate else -0.30) if passing else -0.10 - 0.01 * k
            ok = passing and gate
            gates = {
                "G1_expectancy": ok,
                "G2_benchmark": ok,
                "G3_drawdown": ok,
                "G4_dsr": ok,
                "G5_trades": True,
            }
            digest = hashlib.sha256(f"{seed}-{sc}-{slip}".encode()).hexdigest()
            runs.append({"scenario": sc, "slippage": slip, "gate": gate,
                         "out_of_sample": {"daily_sharpe": sharpe, "days": 274, "skew": 0.0, "kurtosis": 3.0,
                                           "trades": 1300},
                         "gates": gates, "verdict": _verdict(gates), "dsr": 0.99 if ok else 0.0,
                         "trial_count": k, "digest": {"in_sample": digest, "out_of_sample": digest[::-1]}})  # fmt: skip
    verdict = "PASS" if all(r["verdict"] == "PASS" for r in runs if r["gate"]) else "FAIL"
    return {"version_id": version, "spec_sha256": version, "server": SERVER, "dataset": base["dataset"],
            "profile_sha256": base["profile"], "code_commit": "test", "rule": RULE,
            "split": {"bars": 2500, "is_end": 1500, "oos_end": 2250}, "runs": runs, "verdict": verdict,
            "trials_counted": 15, "label": "modeled_execution_spread",
            "holdout": "not evaluated (needs a separate approval)",
            "inputs": {"snapshot_sha256": "c" * 64, "operator_approval": "operator, test approval",
                       "evidence_trials": dict(base["ids"])}}  # fmt: skip


def raw(trial: dict[str, Any]) -> bytes:
    return json.dumps(trial, indent=1, sort_keys=True, default=str).encode()


def record(client: TestClient, version: str, data: bytes, **kw: Any) -> dict[str, Any]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        args: dict[str, Any] = {"expected_sha256": hashlib.sha256(data).hexdigest(),
                                "source": "operator decision 2026-11-24, report sha test", "operator": "op", **kw}  # fmt: skip
        return evidence.record_backtest_trial(db, version, data, **args)[1]


def backtest_rows(client: TestClient) -> list[FactoryTrial]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        rows = list(
            db.scalars(
                select(FactoryTrial)
                .where(FactoryTrial.kind == "backtest")
                .order_by(FactoryTrial.id)
            )
        )
        db.expunge_all()
        return rows


def test_a_failed_trial_is_recorded_verbatim_with_its_corrected_dsr(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, base = ready_version(make_client)
    t = trial_file(version, base)
    out = record(client, version, raw(t))
    assert out["verdict"] == "FAIL" and out["runs"] == 15 and out["chain_before"]["ok"] is True
    assert out["dsr_basis"] == "per-run N as recorded 1..15 (E-1)"
    assert out["corrected_dsr_n"] == 15 and out["corrected_trial_verdict"] == "FAIL"
    assert out["accounting_after"] == {"strategy_id": "SF-XAU-M5-MOM-001", "backtest_trials": 1,
                                       "backtest_runs": 15, "verdicts": {"FAIL": 1}}  # fmt: skip
    (row,) = backtest_rows(client)
    assert (
        row.result == t and row.dataset_id == mt5_export.parse(data).sha256
    )  # verbatim, all 15 runs
    assert (
        row.verdict == "FAIL" and row.settings["trial_sha256"] == hashlib.sha256(raw(t)).hexdigest()
    )
    ev = row.settings["dsr_evidence"]
    sharpes = [r["out_of_sample"]["daily_sharpe"] for r in t["runs"]]
    assert (
        ev["n"] == 15 and ev["prior_runs"] == 0 and len(ev["runs"]) == 15 and ev["min_dsr"] == 0.95
    )
    for r, e in zip(t["runs"], ev["runs"], strict=True):
        assert e["recorded_n"] == r["trial_count"] and e["recorded_dsr"] == r["dsr"]
        assert e["dsr"] == round(
            deflated_sharpe(r["out_of_sample"]["daily_sharpe"], sharpes, 274, 0.0, 3.0), 12
        )
        assert e["G4_dsr"] is False and e["verdict"] == "FAIL"
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert evidence.verify_chain(db) == {
            "rows": 6,
            "ok": True,
            "first_bad": None,
            "head": row.row_hash,
        }
        assert evidence.prior_backtest_sharpes(db, "SF-XAU-M5-MOM-001") == sharpes
        assert evidence.prior_backtest_sharpes(db, "SF-OTHER-001") == []
        assert evidence.status(db, version, SERVER)["backtest_ready"] is True  # evidence untouched


def test_duplicates_are_refused_and_research_accounting_is_cumulative(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, _data, base = ready_version(make_client)
    first = trial_file(version, base)
    record(client, version, raw(first))
    with pytest.raises(evidence.EvidenceError, match="already recorded"):
        record(client, version, raw(first))
    # the same evaluation under other bytes (another serialisation, another approval text)
    other = {**first, "inputs": {**first["inputs"], "operator_approval": "a different text"}}
    with pytest.raises(evidence.EvidenceError, match="same evaluation is already recorded"):
        record(client, version, json.dumps(other).encode())
    # a second, different evaluation counts every earlier run in its N
    out = record(client, version, raw(trial_file(version, base, seed=1)))
    assert out["corrected_dsr_n"] == 30 and out["accounting_after"]["backtest_runs"] == 30
    assert [r.settings["dsr_evidence"]["prior_runs"] for r in backtest_rows(client)] == [0, 15]


def test_a_correction_that_would_change_the_verdict_refuses_the_file(
    make_client: Callable[..., TestClient],
) -> None:
    """A PASS recorded with the E-1 per-run N that fails G4 with the full N is never recorded."""
    client, version, _data, base = ready_version(make_client)
    with pytest.raises(evidence.EvidenceError, match="the verdict would be FAIL, not PASS"):
        record(client, version, raw(trial_file(version, base, passing=True)))
    assert backtest_rows(client) == []


def test_a_trial_that_does_not_match_the_records_is_refused(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, _data, base = ready_version(make_client)
    good = trial_file(version, base)

    def bad(change: Callable[[dict[str, Any]], None], match: str) -> None:
        t = json.loads(raw(good))
        change(t)
        with pytest.raises(evidence.EvidenceError, match=match):
            record(client, version, json.dumps(t).encode())

    with pytest.raises(evidence.EvidenceError, match="sha256 is"):
        record(client, version, raw(good), expected_sha256="0" * 64)
    bad(lambda t: t.update(verdict="PASS"), "does not follow its gate runs")
    bad(
        lambda t: t["runs"][0].update(verdict="PASS"),
        "run 1: its verdict does not follow its gates",
    )
    bad(lambda t: t["runs"][3]["out_of_sample"].pop("skew"), "run 4: no out-of-sample")
    bad(lambda t: t["runs"][2]["digest"].update(in_sample="x"), "run 3: digests missing")
    bad(lambda t: t.update(holdout="evaluated"), "never contains the hold-out")
    bad(lambda t: t.update(dataset="e" * 64), "dataset is not registered")
    bad(lambda t: t.update(server="Other-Demo"), "not 'Other-Demo'|belongs to server")
    bad(lambda t: t.update(profile_sha256="f" * 64), "another profile")
    bad(lambda t: t.update(rule="fixed_+03"), "another rule")
    bad(
        lambda t: t["inputs"]["evidence_trials"].update(costs=base["ids"]["timezone"]),
        "evidence costs",
    )
    bad(lambda t: t.update(version_id="a" * 64), "not --version")
    bad(lambda t: t.update(trials_counted=3), "trials_counted is smaller")
    bad(lambda t: t.pop("runs"), "missing runs")
    with pytest.raises(evidence.EvidenceError, match="not JSON"):
        record(client, version, b"not json")
    with pytest.raises(evidence.EvidenceError, match="name the source"):
        record(client, version, raw(good), source="")
    assert backtest_rows(client) == []


def test_the_host_command_checks_everything_and_writes_only_with_execute(
    make_client: Callable[..., TestClient],
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    from maq_api.cli import main

    client, version, _data, base = ready_version(make_client)
    data = raw(trial_file(version, base))
    sha = hashlib.sha256(data).hexdigest()
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)

    def run(*extra: str) -> int:
        monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(data)})())
        return main(["factory", "record-trial", "--version", version, "--source", "operator decision, test",
                     *extra])  # fmt: skip

    assert run() == 2  # no --trial-sha256
    capsys.readouterr()
    assert run("--trial-sha256", sha) == 0
    dry = json.loads(capsys.readouterr().out)
    assert (
        dry["dry_run"] is True
        and dry["chain_before"]["ok"] is True
        and dry["corrected_dsr_n"] == 15
    )
    assert backtest_rows(client) == []  # a dry run writes nothing
    assert run("--trial-sha256", sha, "--execute") == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is False
    assert run("--trial-sha256", sha, "--execute") == 2  # a duplicate is refused
    assert "already recorded" in capsys.readouterr().err
    assert main(["factory", "verify-chain", "--version", version]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert len(backtest_rows(client)) == 1
