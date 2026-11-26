"""v03.5.1 hold-out evaluation ENGINE tests (engine-only: this file is not in the release image, which ships
without ``factory.engine`` / ``backtest`` / ``protocol`` / ``holdout_eval``). SYNTHETIC sealed fixtures only.

* the engine applies the frozen gates (G1..G5 unchanged) and never validates without a PASS;
* a protocol FAIL is final and the hold-out is never a trial (the recorded DSR N is unchanged);
* the inputs are the passing trial's recorded evidence;
* the host command dry-runs by default and --execute needs every confirmation.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import cli
from maq_api.db.models import FactoryTrial, StrategyHoldoutEvaluation
from maq_api.factory import (
    campaign_results,
    evidence,
    holdout,
    holdout_dataset,
    holdout_eval,
    lifecycle,
    promotion,
    protocol,
    registry,
)
from maq_api.factory.spec import load

from .test_factory_engine_sf2c import PROFILE
from .test_factory_evidence import export_bytes
from .test_factory_lifecycle import (
    V031,
    config_dir,
    ctx,
    make_campaign,
    make_version,
    op,
    refused,
    results,
)
from .test_factory_promotion import (
    API,
    FROZEN_GATES,
    IN_WINDOW_END,
    RULE,
    SERVER,
    Reads,
    _args,
    count,
    qualified,
    register_sealed,
    sealed,
    sealed_source,
)

PROFILE_RESULT = {"profile": PROFILE, "profile_sha256": "a" * 64}


@pytest.fixture
def db(client: TestClient) -> Iterator[Session]:
    with ctx(client).database.session() as session:
        yield session


def test_the_release_safe_gate_copy_is_the_protocol_gates() -> None:
    """promotion / promotion_decisions read ``campaign_results.GATES`` (the release image has no protocol)."""
    assert campaign_results.GATES == protocol.GATES == FROZEN_GATES


# --------------------------------------------------------------------------- the evaluation engine
def _inputs(
    spec_data: dict[str, Any], prior: tuple[float, ...] = (0.01, -0.02)
) -> holdout_eval.EvalInputs:
    runs = holdout_eval.plan_runs(load(spec_data), profile_result=PROFILE_RESULT, rule=RULE, commission_per_lot=0.0,
                                  swap_long_points=-45.5, swap_short_points=12.25)  # fmt: skip
    return holdout_eval.EvalInputs(runs, prior, seeds=5)


def test_the_engine_applies_the_frozen_gates_and_never_validates_without_a_pass(
    tmp_path: Path,
) -> None:
    spec = registry.read_file(Path(__file__).resolve().parents[3] / "config", V031).model_dump(
        mode="json"
    )
    data, _ = export_bytes(n=600, end_utc=IN_WINDOW_END)
    from maq_api.factory import backtest, mt5_export

    export = mt5_export.parse(data)
    bars, contract = backtest.load_bars(export, RULE), backtest.contract_from(export)
    out = holdout_eval.evaluate_bars(load(spec), bars, contract, _inputs(spec))
    assert protocol.GATES == FROZEN_GATES == out["gates"]  # never relaxed, never re-parameterised
    assert len(out["runs"]) == len(backtest.plan(load(spec)))
    assert out["recorded_n"] == 2 and out["dsr_n"] == 2 + len(
        out["runs"]
    )  # E-1: the same N for every run
    for r in out["runs"]:
        assert sorted(r["gates"]) == sorted(evidence.GATE_KEYS) and r[
            "verdict"
        ] == protocol._verdict(r["gates"])
        assert r["gates"]["G5_trades"] == (r["hold_out"]["trades"] >= 100)
    gated = [r for r in out["runs"] if r["gate"]]
    assert (out["verdict"] == "PASS") == all(r["verdict"] == "PASS" for r in gated)
    assert out["bars"] == 600 and out["first_utc"] >= "2026-08-11"
    assert (
        holdout_eval.evaluate_bars(load(spec), bars, contract, _inputs(spec)) == out
    )  # deterministic
    evaluate = holdout_eval.protocol_evaluator(_inputs(spec), contract)
    outcome = evaluate(spec, holdout.SyntheticHoldout(tuple(bars)))
    assert outcome.passed is (out["verdict"] == "PASS") and outcome.metrics == out


def test_a_protocol_fail_is_final_and_the_hold_out_is_never_a_trial(
    client: TestClient, tmp_path: Path
) -> None:
    database = ctx(client).database
    path, desc = sealed(tmp_path, n=500)
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-fail")
        spec = dict(s.get(registry.FactoryStrategyVersion, vid).spec)  # type: ignore[union-attr]
        trials, accounting = (
            count(s, FactoryTrial),
            evidence.research_accounting(s, "SF-XAU-M5-MOM-001"),
        )
    dataset_id = register_sealed(database, desc)
    out = holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path),
                           evaluator=holdout_eval.protocol_evaluator(_inputs(spec)), actor=None, environ={},
                           allow_synthetic=True)  # fmt: skip
    assert (
        out["outcome"] == "failed" and out["state"] == lifecycle.FAILED
    )  # random synthetic bars never pass
    with database.session() as s:
        done = s.scalars(select(StrategyHoldoutEvaluation).where(
            StrategyHoldoutEvaluation.strategy_version_id == vid, StrategyHoldoutEvaluation.kind == "completed")).one()  # fmt: skip
        assert done.details["metrics"]["verdict"] in ("FAIL", "INCONCLUSIVE")
        assert done.details["metrics"]["gates"] == FROZEN_GATES
        assert count(s, FactoryTrial) == trials  # never a backtest trial
        assert (
            evidence.research_accounting(s, "SF-XAU-M5-MOM-001") == accounting
        )  # the recorded N unchanged
        assert lifecycle.lifecycle_state(vid, s) == lifecycle.FAILED
        assert refused(s, vid, "request_holdout") == "not_allowed"
        with pytest.raises(lifecycle.VersionLifecycleError):
            promotion.request_approval(s, vid, "mark_paper_eligible", actor=op(s), reason="try",
                                       policy=promotion.synthetic_test_policy(s))  # fmt: skip
    chain = client.get(f"{API}/promotion/{vid}").json()
    assert {x["key"]: x["status"] for x in chain["steps"]}["holdout"] == "failed"


def _evidence_rows(session: Session, vid: str) -> dict[str, int]:
    """Recorded (synthetic) evidence rows of the kinds a passing trial names: time zone, costs, profile."""
    rows = {
        "timezone": evidence.append_trial(session, version_id=vid, dataset_id=None, kind="evidence_timezone",
                                          settings={"server": SERVER, "rule": RULE}, result={}, verdict="RECORDED"),
        "costs": evidence.append_trial(session, version_id=vid, dataset_id=None, kind="evidence_broker_costs",
                                       settings={"server": SERVER, "commission_per_lot_round_trip": 7.0},
                                       result={"swap": {"swap_long": -45.5, "swap_short": 12.25}}, verdict="RECORDED"),
        "spread_profile": evidence.append_trial(session, version_id=vid, dataset_id=None,
                                                kind="evidence_spread_profile", settings={"server": SERVER},
                                                result=PROFILE_RESULT, verdict="PASS"),
    }  # fmt: skip
    return {k: v.id for k, v in rows.items()}


def test_the_inputs_are_the_passing_trials_recorded_evidence(
    client: TestClient, db: Session
) -> None:
    cfg = config_dir(client)
    bare = qualified(db, cfg, "campaign-bare")
    with pytest.raises(holdout.HoldoutError) as missing:
        holdout_eval.gather_inputs(db, bare)
    assert missing.value.code == "holdout_inputs_missing"
    vid = make_version(db, cfg)
    ids = _evidence_rows(db, vid)
    camp = make_campaign(db, "campaign-inputs", vid)
    trial = evidence.append_trial(db, version_id=vid, dataset_id=None, kind=evidence.BACKTEST_KIND,
                                  settings={"campaign": "campaign-inputs", "server": SERVER},
                                  result={"server": SERVER, "profile_sha256": "a" * 64,
                                          "inputs": {"evidence_trials": ids}, "runs": []}, verdict="PASS")  # fmt: skip
    results(db, camp, [{"trial_row": trial.id, "verdict": "PASS", "candidate_id": 1}])
    inputs, rule = holdout_eval.gather_inputs(db, vid)
    assert (
        rule == RULE
        and inputs.basis["passing_trial"] == trial.id
        and inputs.basis["server"] == SERVER
    )
    assert {r.costs.commission_per_lot for r in inputs.runs} == {7.0}
    assert {r.costs.spread_model.profile_sha256 for r in inputs.runs if r.costs.spread_model} == {
        "a" * 64
    }
    assert inputs.prior_trial_sharpes == tuple(
        evidence.prior_backtest_sharpes(db, "SF-XAU-M5-MOM-001")
    )


def test_the_host_command_dry_runs_by_default_and_execute_needs_every_confirmation(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reads = Reads(monkeypatch)
    settings = ctx(client).settings
    database = ctx(client).database
    with database.session() as s:
        vid = make_version(s, config_dir(client))
        camp = make_campaign(s, "campaign-cli", vid)
        trial = evidence.append_trial(s, version_id=vid, dataset_id=None, kind=evidence.BACKTEST_KIND,
                                      settings={"campaign": "campaign-cli", "server": SERVER},
                                      result={"server": SERVER, "profile_sha256": "a" * 64,
                                              "inputs": {"evidence_trials": _evidence_rows(s, vid)}, "runs": []},
                                      verdict="PASS")  # fmt: skip
        results(s, camp, [{"trial_row": trial.id, "verdict": "PASS", "candidate_id": 1}])
    # a synthetic descriptor is refused by the host command (tests register it through the module only)
    synth_path, synth = sealed(tmp_path, name="cli-synth")
    (tmp_path / "synth.json").write_bytes(synth.canonical())
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(tmp_path / "synth.json")),
                                settings, {}) == 0  # fmt: skip
    assert (
        json.loads(capsys.readouterr().out)["synthetic"] is True
    )  # a dry run verifies it (no bar read)
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(tmp_path / "synth.json"),
                                      execute=True, approve_sha256=synth.dataset_id()), settings, {}) == 2  # fmt: skip
    assert "synthetic hold-out descriptor is refused" in capsys.readouterr().err
    synth_id = register_sealed(database, synth)
    assert cli._factory_holdout(_args(version=vid, dataset=synth_id, file=str(synth_path), execute=True,
                                      confirm_version=vid), settings, {holdout.AUTH_ENV: vid}) == 2  # fmt: skip
    assert "synthetic hold-out source is refused" in capsys.readouterr().err
    # a real-format descriptor (structural only: its sealed file is not on this machine)
    _, real = sealed(tmp_path, n=350, synthetic=False, name="cli-real")
    descriptor = tmp_path / "real.json"
    descriptor.write_bytes(real.canonical())
    missing = str(tmp_path / "not-here.csv")
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(descriptor), file=missing),
                                settings, {}) == 0  # fmt: skip
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True and dry["ok"] is False and dry["bars_read"] == 0
    assert dry["approve_with"] == f"--execute --approve-sha256 {real.dataset_id()}"
    with database.session() as s:
        assert holdout_dataset.find(s, real.dataset_id()) is None  # a dry run writes nothing
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(descriptor), execute=True,
                                      approve_sha256="0" * 64), settings, {}) == 2  # fmt: skip
    capsys.readouterr()
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(descriptor), execute=True,
                                      approve_sha256=real.dataset_id()), settings, {}) == 0  # fmt: skip
    assert json.loads(capsys.readouterr().out)["registered"]["synthetic"] is False
    evaluate = {"version": vid, "dataset": real.dataset_id(), "file": missing}
    assert (
        cli._factory_holdout(_args(**evaluate), settings, {}) == 2
    )  # dry run: blocked, every reason listed
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is True and report["bars_read"] == 0 and report["authorized"] is False
    assert any(holdout.AUTH_ENV in b for b in report["blocked"]) and any(
        "not there" in b for b in report["blocked"]
    )
    assert report["execute_with"].startswith(f"{holdout.AUTH_ENV}={vid} ")
    assert report["recorded_n"] == len(
        evidence.prior_backtest_sharpes(database._sessions(), "SF-XAU-M5-MOM-001")
    )
    authorized = {holdout.AUTH_ENV: vid}
    assert cli._factory_holdout(_args(**evaluate, execute=True), settings, authorized) == 2
    assert "--confirm-version must repeat" in capsys.readouterr().err
    assert (
        cli._factory_holdout(
            _args(**evaluate, execute=True, confirm_version=vid), settings, authorized
        )
        == 2
    )
    assert "not there" in capsys.readouterr().err
    with database.session() as s:
        assert not holdout.claimed(
            s, vid
        )  # nothing claimed: the one-time evaluation is still unused
        assert lifecycle.lifecycle_state(vid, s) == "qualification_passed"
    assert reads.paths == []  # not one read of a sealed file by the host command's refusals
    assert cli._factory_holdout(_args(action="holdout-status", version=vid), settings, {}) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["holdout"]["status"] == "unused" and status["next"] == "holdout"
    assert os.environ.get(holdout.AUTH_ENV) is None  # the suite never authorizes a real evaluation
