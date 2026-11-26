"""v03.5.1 controlled strategy promotion (SYNTHETIC sealed fixtures only; the protected hold-out is never read).

* the sealed hold-out descriptor is registered and verified WITHOUT reading a bar; the loader is the only
  reader and refuses unless the version's one-time claim is committed, names the dataset, and the operator's
  authorization names the version; the bytes must match the descriptor before anything is parsed;
* the hold-out evaluation engine runs the frozen protocol (gates G1..G5 unchanged) and is never a trial (the
  recorded DSR N never changes); a FAIL or an INCONCLUSIVE result never validates and is final;
* operator approvals are two-step (request -> decision), need reauth (a decision: a FRESH password + TOTP),
  rest on an evidence sha256, are append-only, record the self-approval policy, and an approved decision
  records the transition with every guard re-checked (a late FAIL dominates, a changed evidence refuses);
* a synthetic hold-out outcome never promotes in a production path; the TEST-ONLY seam lets the complete
  lifecycle registered -> ... -> demo_eligible run on isolated synthetic fixtures (fake EA qualified_paper
  trades, the lifecycle clock seam), and demo_eligible never enables execution (the locks stay);
* the host CLI: the dry run reads no bar and claims nothing; --execute needs --confirm-version and the
  authorization; synthetic descriptors are refused there.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api import cli
from maq_api.db.models import (
    ConfigAuditEvent,
    FactoryApproval,
    FactoryTrial,
    StrategyApprovalDecision,
    StrategyApprovalRequest,
    StrategyHoldoutDataset,
    StrategyHoldoutEvaluation,
    StrategyLifecycleEvent,
)
from maq_api.factory import (
    evidence,
    holdout,
    holdout_dataset,
    holdout_eval,
    lifecycle,
    promotion,
    promotion_decisions,
    protocol,
    registry,
)
from maq_api.factory.spec import load
from maq_core import safety

from .test_ea_bridge import Env, _trade, make_env  # noqa: F401 - the EA environment fixture
from .test_factory_engine_sf2c import PROFILE
from .test_factory_evidence import export_bytes
from .test_factory_lifecycle import (
    V031,
    _validated,
    act,
    config_dir,
    ctx,
    make_campaign,
    make_version,
    op,
    reauth,
    refused,
    results,
)

API = "/api/v1/factory"
SERVER = "Test-Demo"
RULE = "fixed_+02"  # the export fixture's server clock is UTC + 2 h
PROFILE_RESULT = {"profile": PROFILE, "profile_sha256": "a" * 64}
#: the frozen protocol gates (SF_2_BACKTEST_LAB.md): a promotion never relaxes them
FROZEN_GATES = {"min_expectancy": 0.0, "benchmark_percentile": 0.95, "max_drawdown": 0.10, "min_dsr": 0.95,
                "min_oos_trades": 100}  # fmt: skip
LOCKS = {
    "broker_writes_locked": True,
    "manual_demo_writes_enabled": False,
    "auto_demo_writes_enabled": False,
}
IN_WINDOW_END = datetime(
    2026, 9, 1, 12, 0, tzinfo=UTC
)  # synthetic bars stamped inside the protected window


@pytest.fixture
def db(client: TestClient) -> Iterator[Session]:
    with ctx(client).database.session() as session:
        yield session


# --------------------------------------------------------------------------- synthetic records
def qualified_on(session: Session, vid: str, name: str) -> FactoryTrial:
    """A backtest PASS of ``vid`` on ``SERVER`` listed as PASS in its campaign's recorded results."""
    camp = make_campaign(session, name, vid)
    trial = evidence.append_trial(session, version_id=vid, dataset_id=None, kind=evidence.BACKTEST_KIND,
                                  settings={"synthetic": True, "campaign": name, "server": SERVER},
                                  result={"server": SERVER, "profile_sha256": "a" * 64,
                                          "runs": [{"scenario": "s", "out_of_sample": {"daily_sharpe": 0.01}}]},
                                  verdict="PASS")  # fmt: skip
    results(session, camp, [{"trial_row": trial.id, "verdict": "PASS", "candidate_id": 1}])
    return trial


def qualified(session: Session, cfg: Path, name: str) -> str:
    vid = make_version(session, cfg)
    qualified_on(session, vid, name)
    return vid


def sealed(tmp_path: Path, *, n: int = 400, end: datetime = IN_WINDOW_END, synthetic: bool = True,
           server: str = SERVER, name: str = "sealed") -> tuple[Path, holdout_dataset.Descriptor]:  # fmt: skip
    """A SYNTHETIC sealed file (generated bars, stamped inside the window) and its descriptor."""
    data, _ = export_bytes(n=n, end_utc=end, server=server)
    path = tmp_path / f"{name}.csv"
    path.write_bytes(data)
    first = end - timedelta(minutes=5 * n)
    desc = holdout_dataset.Descriptor.model_validate({
        "format": holdout_dataset.FORMAT, "instrument": "XAUUSD", "timeframe": "M5", "server": server,
        "window": {"start": first.isoformat(), "end": end.isoformat()},
        "data": {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "rows": n},
        "provenance": {"source": "synthetic fixture (tests/test_factory_promotion.py)" if synthetic else
                       "TechiFactoryExport.mq5 (structural test descriptor, no file)",
                       "exported_by": "test", "exported_at": end.isoformat(), "sealed_by": "test"},
        "synthetic": synthetic})  # fmt: skip
    return path, desc


class Reads:
    """Counts every read of a sealed file (``holdout_dataset._read_sealed``)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.paths: list[str] = []
        real = holdout_dataset._read_sealed

        def counted(path: str) -> bytes:
            self.paths.append(path)
            return real(path)

        monkeypatch.setattr(holdout_dataset, "_read_sealed", counted)


def register_sealed(database: Any, desc: holdout_dataset.Descriptor) -> str:
    with database.session() as s:
        row = holdout_dataset.register(s, desc, actor=None, allow_synthetic=True)
        return row.id


def sealed_source(database: Any, dataset_id: str, vid: str, path: Path,
                  env: dict[str, str] | None = None) -> holdout_dataset.SealedHoldoutSource:  # fmt: skip
    return holdout_dataset.SealedHoldoutSource(database, dataset_id, vid, str(path), rule=RULE,
                                               environ={holdout.AUTH_ENV: vid} if env is None else env)  # fmt: skip


def synthetic_pass(spec: dict[str, Any], source: holdout.HoldoutSource) -> holdout.HoldoutOutcome:
    bars = source.bars()  # through the sealed loader
    return holdout.HoldoutOutcome(True, {"bars": len(bars), "synthetic": True})


def count(session: Session, model: Any) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


# --------------------------------------------------------------------------- the sealed descriptor
def test_a_descriptor_is_closed_and_a_real_one_lies_inside_the_protected_window(
    tmp_path: Path,
) -> None:
    _, desc = sealed(tmp_path)
    assert desc.dataset_id() == hashlib.sha256(desc.canonical()).hexdigest()
    assert holdout_dataset.problems(desc) == []
    body = json.loads(desc.canonical())
    with pytest.raises(holdout.HoldoutError) as extra:
        holdout_dataset.parse({**body, "bars": [1, 2, 3]})  # a descriptor never carries market data
    assert extra.value.code == "holdout_dataset_invalid"
    real = {
        **body,
        "synthetic": False,
        "provenance": {**body["provenance"], "source": "TechiFactoryExport.mq5"},
    }
    assert holdout_dataset.parse(json.dumps(real).encode()).synthetic is False
    early = {**real, "window": {"start": "2026-08-11T01:25:00+00:00", "end": real["window"]["end"]}}
    future = {
        **real,
        "window": {"start": real["window"]["start"], "end": "2099-01-01T00:00:00+00:00"},
    }
    fake = {**real, "provenance": {**real["provenance"], "source": "synthetic generator"}}
    unlabelled = {**body, "provenance": {**body["provenance"], "source": "TechiFactoryExport.mq5"}}
    for bad, fragment in ((early, "starts at or after 2026-08-11T01:30"), (future, "in the future"),
                          (fake, "cannot name a synthetic source"), (unlabelled, "starts with 'synthetic'")):  # fmt: skip
        with pytest.raises(holdout.HoldoutError) as caught:
            holdout_dataset.parse(bad)
        assert fragment in str(caught.value)
    assert datetime(2026, 8, 11, 1, 30, tzinfo=UTC) == holdout.HOLDOUT_START  # never moved


def test_register_and_verify_never_read_the_sealed_file(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = Reads(monkeypatch)
    path, desc = sealed(tmp_path)
    database = ctx(client).database
    with database.session() as s, pytest.raises(holdout.HoldoutError) as synthetic:
        holdout_dataset.register(s, desc, actor=None)  # the production default refuses synthetic
    assert synthetic.value.code == "holdout_dataset_synthetic"
    path.chmod(0o644)  # not the sealed mode (independent of the test runner's umask)
    check = holdout_dataset.verify(desc, str(path))
    assert check["ok"] and check["file"]["bytes"] == desc.data.bytes
    assert check["file"]["matches_declared_size"] is True and check["file"]["mode"] == "0644"
    assert (
        check["file"]["sealed_permissions"] is False
    )  # reported; a problem only for a real descriptor
    assert check["bars_read"] == 0
    short = holdout_dataset.Descriptor.model_validate({**json.loads(desc.canonical()),
                                                       "data": {**desc.data.model_dump(), "bytes": 5}})  # fmt: skip
    assert "declares 5" in "; ".join(holdout_dataset.verify(short, str(path))["problems"])
    dataset_id = register_sealed(database, desc)
    with database.session() as s, pytest.raises(holdout.HoldoutError) as again:
        holdout_dataset.register(s, desc, actor=None, allow_synthetic=True)
    assert again.value.code == "holdout_dataset_known"
    listed = client.get(f"{API}/holdout-datasets").json()["datasets"]
    assert [d["dataset_id"] for d in listed] == [dataset_id] and listed[0]["synthetic"] is True
    assert "bars" not in json.dumps(listed[0]["provenance"]) and listed[0]["rows"] == 400
    with database.session() as s:
        row = s.get(StrategyHoldoutDataset, dataset_id)
        assert row is not None
        audit_row = s.get(ConfigAuditEvent, row.audit_event_id)
        assert audit_row is not None and audit_row.action == holdout_dataset.AUDIT_ACTION
        with pytest.raises(RuntimeError, match="append-only"), s.begin_nested():
            row.synthetic = False
            s.flush()
    assert reads.paths == []  # registered, verified, listed: not one read of the sealed file


def test_the_loader_refuses_without_a_committed_claim_and_the_authorization(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = Reads(monkeypatch)
    database = ctx(client).database
    path, desc = sealed(tmp_path)
    other_path, other = sealed(tmp_path, n=300, name="other")
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-load")
        plain = make_version(s, config_dir(client))
    dataset_id, other_id = register_sealed(database, desc), register_sealed(database, other)

    def load(env: dict[str, str], version: str = vid) -> str:
        with pytest.raises(holdout.HoldoutError) as caught:
            holdout_dataset.load(database, dataset_id, version, str(path), rule=RULE, environ=env)
        return caught.value.code

    assert load({}) == "holdout_not_authorized"
    assert load({holdout.AUTH_ENV: plain}) == "holdout_not_authorized"  # it must name THIS version
    assert load({holdout.AUTH_ENV: vid}) == "holdout_load_needs_claim"
    with database.session() as pending:  # a claim that is not committed does not count
        pending.add(StrategyHoldoutEvaluation(strategy_version_id=vid, kind="claimed", synthetic=True,
                                              details={"dataset": dataset_id}))  # fmt: skip
        pending.flush()
        assert load({holdout.AUTH_ENV: vid}) == "holdout_load_needs_claim"
        pending.rollback()
    with database.session() as s:  # committed, but for another dataset
        s.add(StrategyHoldoutEvaluation(strategy_version_id=vid, kind="claimed", synthetic=True,
                                        details={"dataset": other_id}))  # fmt: skip
    assert load({holdout.AUTH_ENV: vid}) == "holdout_load_other_dataset"
    assert reads.paths == []  # every refusal came before the file was opened
    bars, contract = holdout_dataset.load(database, other_id, vid, str(other_path), rule=RULE,
                                          environ={holdout.AUTH_ENV: vid})  # fmt: skip
    assert len(bars) == 300 and contract.contract_size == 100 and reads.paths == [str(other_path)]
    assert all(other.window.start <= b.time <= other.window.end for b in bars)
    with pytest.raises(
        holdout.HoldoutError
    ) as tampered:  # sha256 checked before anything is parsed
        holdout_dataset.load(
            database, other_id, vid, str(path), rule=RULE, environ={holdout.AUTH_ENV: vid}
        )
    assert tampered.value.code == "holdout_load_file"
    with database.session() as s:
        s.add(StrategyHoldoutEvaluation(strategy_version_id=vid, kind="completed", outcome="failed",
                                        synthetic=True, details={"dataset": other_id}))  # fmt: skip
    with pytest.raises(holdout.HoldoutError) as completed:  # after the evaluation: never read again
        holdout_dataset.load(database, other_id, vid, str(other_path), rule=RULE,
                             environ={holdout.AUTH_ENV: vid})  # fmt: skip
    assert completed.value.code == "holdout_load_completed"
    assert len(reads.paths) == 2


def test_a_sealed_hold_out_runs_once_binds_its_dataset_and_must_fit_the_version(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = Reads(monkeypatch)
    database = ctx(client).database
    path, desc = sealed(tmp_path)
    _, elsewhere = sealed(tmp_path, n=300, server="Other-Demo", name="elsewhere")
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-once")
    dataset_id, other_id = register_sealed(database, desc), register_sealed(database, elsewhere)
    with pytest.raises(
        holdout.HoldoutError
    ) as wrong:  # another broker's data: refused before the claim
        holdout.evaluate(database, vid, source=sealed_source(database, other_id, vid, path),
                         evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip
    assert wrong.value.code == "holdout_dataset_mismatch" and "Other-Demo" in str(wrong.value)
    with database.session() as s:
        assert not holdout.claimed(s, vid)
    source = sealed_source(database, dataset_id, vid, path)
    out = holdout.evaluate(database, vid, source=source, evaluator=synthetic_pass, actor=None, environ={},
                           allow_synthetic=True)  # fmt: skip
    assert out["outcome"] == "validated" and out["synthetic"] is True and source.reads == 1
    with database.session() as s:
        rows = s.scalars(select(StrategyHoldoutEvaluation).where(
            StrategyHoldoutEvaluation.strategy_version_id == vid).order_by(StrategyHoldoutEvaluation.id)).all()  # fmt: skip
        assert [(r.kind, r.details["dataset"]) for r in rows] == [
            ("claimed", dataset_id),
            ("completed", dataset_id),
        ]
        assert lifecycle.lifecycle_state(vid, s) == "holdout_validated"
    with pytest.raises(holdout.HoldoutError) as second:
        holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path),
                         evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip
    assert second.value.code in ("holdout_needs_qualified", "holdout_already_used")
    with pytest.raises(holdout.HoldoutError):
        source.bars()  # the completed evaluation: never read again
    assert reads.paths == [str(path)]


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


# --------------------------------------------------------------------------- approvals
def _approve(
    session: Session, vid: str, action: str, policy: promotion.Policy
) -> StrategyApprovalDecision:
    req = promotion.request_approval(
        session, vid, action, actor=op(session), reason="request", policy=policy
    )
    return promotion.decide(session, req.id, "approved", actor=op(session), reason="approve",
                            evidence_sha=req.evidence_sha256, policy=policy)  # fmt: skip


def test_the_promotion_transitions_exist_only_through_an_approved_approval(
    client: TestClient,
) -> None:
    database = ctx(client).database
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-direct")
        _validated(s, vid)  # stands in for the operator's real (non-synthetic) evaluation
        assert refused(s, vid, "mark_paper_eligible") == "needs_approval"
        view = lifecycle.view(s, vid)
    paper = next(a for a in view["actions"] if a["action"] == "mark_paper_eligible")
    assert paper["approval"] is True and paper["allowed"] is True  # it may be REQUESTED
    direct = client.post(f"{API}/lifecycle/{vid}", json={"action": "mark_paper_eligible", "reason": "skip it",
                                                         **reauth(client)})  # fmt: skip
    assert (
        direct.status_code == 409
        and direct.json()["detail_msg"]["code"] == "lifecycle.needs_approval"
    )
    with database.session() as s:
        assert lifecycle.lifecycle_state(vid, s) == "holdout_validated"
        assert count(s, FactoryApproval) == 0  # the 0010 table stays unused


def test_approval_routes_need_reauth_and_a_decision_needs_a_fresh_password_and_code(
    client: TestClient,
) -> None:
    database = ctx(client).database
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-routes")
        _validated(s, vid)
    body = {"version_id": vid, "action": "mark_paper_eligible", "reason": "hold-out validated"}
    assert client.post(f"{API}/approvals", json=body).status_code == 403  # reauth required
    created = client.post(f"{API}/approvals", json={**body, **reauth(client)})
    assert created.status_code == 201, created.text
    req = created.json()
    assert req["status"] == "pending" and req["to"] == "qualified_paper_eligible"
    assert req["policy"] == {"self_approval": "allowed", "rule": "allowed", "operators": 1, "synthetic_seam": False,
                             "decisions": promotion_decisions.current().record()}  # fmt: skip
    assert req["evidence"]["holdout"]["synthetic"] is False and req["evidence"]["locks"] == LOCKS
    assert req["evidence_sha256"] == promotion.evidence_sha256(req["evidence"])
    dup = client.post(
        f"{API}/approvals", json=body
    )  # inside the reauth window: a second request is refused
    assert dup.status_code == 409 and dup.json()["error"] == "request_open"
    pending = client.get(f"{API}/approvals?status=pending").json()
    assert [r["id"] for r in pending["approvals"]] == [req["id"]] and pending["policy"][
        "self_approval"
    ] == "allowed"
    decide = f"{API}/approvals/{req['id']}/decision"
    decision = {
        "decision": "approved",
        "reason": "evidence reviewed",
        "evidence_sha256": req["evidence_sha256"],
    }
    window = client.post(decide, json=decision)  # the reauth window never covers an approval
    assert window.status_code == 403 and window.json()["error"] == "reauth_required"
    wrong = client.post(decide, json={**decision, "evidence_sha256": "0" * 64, **reauth(client)})
    assert wrong.status_code == 409 and wrong.json()["error"] == "evidence_mismatch"
    ok = client.post(decide, json={**decision, **reauth(client)})
    assert ok.status_code == 201, ok.text
    assert (
        ok.json()["status"] == "approved"
        and ok.json()["lifecycle"]["state"] == "qualified_paper_eligible"
    )
    assert ok.json()["decision"]["self_approval"] is True  # single operator: allowed, and recorded
    again = client.post(decide, json={**decision, **reauth(client)})
    assert again.status_code == 409 and again.json()["error"] == "already_decided"
    with database.session() as s:
        actions = list(s.scalars(select(ConfigAuditEvent.action).where(
            ConfigAuditEvent.action.startswith("factory.approval")).order_by(ConfigAuditEvent.id)))  # fmt: skip
        assert actions == ["factory.approval_requested", "factory.approval_refused", "factory.approval_refused",
                           "factory.approval_approved", "factory.approval_refused"]  # fmt: skip
        event = s.scalars(select(StrategyLifecycleEvent).where(
            StrategyLifecycleEvent.to_state == "qualified_paper_eligible")).one()  # fmt: skip
        assert (
            event.details["via"] == "approval" and event.details["approval"]["request"] == req["id"]
        )
        decided = s.scalars(select(StrategyApprovalDecision)).one()
        assert (
            decided.lifecycle_event_id == event.id
            and decided.evidence_sha256 == req["evidence_sha256"]
        )
        assert lifecycle.verify_lifecycle_chain(s)["ok"]
    chain = client.get(f"{API}/promotion/{vid}").json()
    status = {x["key"]: x["status"] for x in chain["steps"]}
    assert status["approval_paper"] == "met" and status["qualified_paper_eligible"] == "met"
    assert chain["next"] == "paper_active" and status["execution"] == "locked"


def test_approvals_are_never_edited_or_deleted(client: TestClient, db: Session) -> None:
    vid = qualified(db, config_dir(client), "campaign-append")
    _validated(db, vid)
    decided = _approve(db, vid, "mark_paper_eligible", promotion.production_policy(db))
    req = db.get(StrategyApprovalRequest, decided.request_id)
    assert req is not None
    for row, field, value in ((req, "reason", "rewritten"), (decided, "decision", "rejected")):
        with pytest.raises(RuntimeError, match="append-only"), db.begin_nested():
            setattr(row, field, value)
            db.flush()
        with pytest.raises(RuntimeError, match="append-only"), db.begin_nested():
            db.delete(row)
            db.flush()
    # (the database triggers of 0018: test_migrations_roundtrip.py)


def test_the_self_approval_policy_is_an_explicit_recorded_flag(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (
        promotion.production_policy(db).self_approval == "allowed"
    )  # OD-P4 default: a single operator
    monkeypatch.setattr(
        promotion_decisions, "DECISIONS", promotion_decisions.Decisions(self_approval="forbidden")
    )
    vid = qualified(db, config_dir(client), "campaign-policy")
    _validated(db, vid)
    policy = promotion.production_policy(db)
    req = promotion.request_approval(
        db, vid, "mark_paper_eligible", actor=op(db), reason="request", policy=policy
    )
    assert (
        req.policy["self_approval"] == "forbidden"
        and req.policy["decisions"]["self_approval"] == "forbidden"
    )
    with pytest.raises(promotion.PromotionError) as own:
        promotion.decide(db, req.id, "approved", actor=op(db), reason="mine", evidence_sha=req.evidence_sha256,
                         policy=policy)  # fmt: skip
    assert own.value.code == "self_approval_forbidden" and own.value.status == 403
    rejected = promotion.decide(db, req.id, "rejected", actor=op(db), reason="withdrawn by the requester",
                                evidence_sha=req.evidence_sha256, policy=policy)  # fmt: skip
    assert rejected.self_approval is True and rejected.policy["self_approval"] == "forbidden"
    assert (
        rejected.lifecycle_event_id is None
        and lifecycle.lifecycle_state(vid, db) == "holdout_validated"
    )


def test_a_changed_evidence_or_a_late_fail_refuses_the_approval(
    client: TestClient, db: Session
) -> None:
    vid = qualified(db, config_dir(client), "campaign-change")
    _validated(db, vid)
    policy = promotion.production_policy(db)
    req = promotion.request_approval(
        db, vid, "mark_paper_eligible", actor=op(db), reason="request", policy=policy
    )
    evidence.append_trial(db, version_id=vid, dataset_id=None, kind=evidence.BACKTEST_KIND,
                          settings={"synthetic": True}, result={"runs": []}, verdict="FAIL")  # fmt: skip
    with pytest.raises(promotion.PromotionError) as changed:
        promotion.decide(db, req.id, "approved", actor=op(db), reason="approve", evidence_sha=req.evidence_sha256,
                         policy=policy)  # fmt: skip
    assert changed.value.code == "evidence_changed"
    assert lifecycle.lifecycle_state(vid, db) == lifecycle.FAILED  # FAIL dominates
    with pytest.raises(
        lifecycle.VersionLifecycleError
    ):  # and no transition exists from it, approved or not
        lifecycle.transition_version(db, vid, "mark_paper_eligible", actor=op(db), reason="force",
                                     grant=lifecycle.Grant(req.id, req.evidence_sha256))  # fmt: skip
    chain = promotion.chain(db, vid)
    status = {x["key"]: x["status"] for x in chain["steps"]}
    assert status["qualification"] == "failed" and status["approval_paper"] == "blocked"
    promotion.decide(db, req.id, "rejected", actor=op(db), reason="the version failed",
                     evidence_sha=req.evidence_sha256, policy=policy)  # fmt: skip


def test_a_synthetic_hold_out_never_promotes_in_a_production_path(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = ctx(client).database
    path, desc = sealed(tmp_path)
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-synth")
    dataset_id = register_sealed(database, desc)
    holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path), evaluator=synthetic_pass,
                     actor=None, environ={}, allow_synthetic=True)  # fmt: skip
    route = client.post(f"{API}/approvals", json={"version_id": vid, "action": "mark_paper_eligible",
                                                  "reason": "synthetic", **reauth(client)})  # fmt: skip
    assert route.status_code == 409 and route.json()["error"] == "needs_holdout_validated"
    with database.session() as s:
        with pytest.raises(lifecycle.VersionLifecycleError) as service:
            promotion.request_approval(s, vid, "mark_paper_eligible", actor=op(s), reason="synthetic",
                                       policy=promotion.production_policy(s))  # fmt: skip
        assert service.value.code == "needs_holdout_validated"
        seam = promotion.synthetic_test_policy(s)
        req = promotion.request_approval(
            s, vid, "mark_paper_eligible", actor=op(s), reason="seam", policy=seam
        )
        assert req.policy["synthetic_seam"] is True and req.evidence["synthetic_seam"] is True
        with pytest.raises(
            promotion.PromotionError
        ) as mixed:  # a seam request is never decided in production
            promotion.decide(s, req.id, "approved", actor=op(s), reason="approve", evidence_sha=req.evidence_sha256,
                             policy=promotion.production_policy(s))  # fmt: skip
        assert mixed.value.code == "evidence_changed"
        s.rollback()
    decision = client.post(f"{API}/approvals/1/decision", json={"decision": "approved", "reason": "x" * 5,
                                                                "evidence_sha256": "0" * 64, **reauth(client)})  # fmt: skip
    assert decision.status_code == 404  # nothing was requested in production
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    with pytest.raises(RuntimeError, match="test suite only"):
        promotion.synthetic_test_policy()
    with database.session() as s:
        assert lifecycle.lifecycle_state(vid, s) == "holdout_validated"
        assert promotion.chain(s, vid)["holdout"]["synthetic"] is True


def test_no_production_module_reaches_the_synthetic_seam() -> None:
    """Only ``factory.promotion`` defines the seam and only it builds a lifecycle ``Grant``."""
    src = Path(__file__).resolve().parents[1] / "src"
    seam, grants = [], []
    for path in src.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(src).as_posix()
        if "synthetic_test_policy" in text or "synthetic_seam=True" in text:
            seam.append(rel)
        if "Grant(" in text:
            grants.append(rel)
    assert seam == ["maq_api/factory/promotion.py"]
    assert grants == ["maq_api/factory/promotion.py"]
    routes = (src / "maq_api" / "routes" / "factory.py").read_text()
    assert (
        "production_policy" in routes
        and "allow_synthetic" not in routes
        and "holdout.evaluate" not in routes
    )


# --------------------------------------------------------------------------- the complete synthetic lifecycle
def test_the_complete_lifecycle_with_isolated_synthetic_fixtures(
    make_env: Callable[..., Env],  # noqa: F811 - the EA environment fixture (imported above)
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """registered -> qualification_passed -> hold-out (synthetic, sealed) -> approval -> qualified_paper_eligible
    -> paper_active (EA qualified_paper portfolio) -> 8 weeks + 100 closed trades -> paper_completed -> approval
    -> demo_eligible; the locks never move and nothing trades."""
    from maq_api.ea.importer import _trade_row

    env = make_env()
    database = env.ctx.database
    with database.session() as s:
        version, _ = registry.register(s, Path(env.ctx.settings.config_dir), V031, None)
        vid = env.version_id = version.id  # the EA environment assigns this M5 version
        assert lifecycle.lifecycle_state(vid, s) == "registered"
        qualified_on(s, vid, "campaign-e2e")
        assert lifecycle.lifecycle_state(vid, s) == "qualification_passed"
        trials, accounting = (
            count(s, FactoryTrial),
            evidence.research_accounting(s, version.strategy_id),
        )
    path, desc = sealed(tmp_path)
    dataset_id = register_sealed(database, desc)
    out = holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path),
                           evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip
    assert out["state"] == "holdout_validated" and out["synthetic"] is True
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=UTC)
    clock = {"now": t0}
    monkeypatch.setattr(lifecycle, "_now", lambda: clock["now"])
    with database.session() as s:
        assert env.assign("qual-1").status_code == 404  # no portfolio yet
        seam = promotion.synthetic_test_policy(s)
        paper = _approve(s, vid, "mark_paper_eligible", seam)
        assert paper.policy["synthetic_seam"] is True
        assert lifecycle.lifecycle_state(vid, s) == "qualified_paper_eligible"
    assert env.portfolio("qual-1", kind="qualified_paper").status_code == 201
    assigned = env.assign("qual-1")
    assert assigned.status_code == 201, assigned.text
    assert assigned.json()["assignment"]["qualification"] == "qualified_paper_eligible"
    manifest = env.control("start", "qual-1", reauth=True).json()["event"]["file_id"]
    with database.session() as s:
        assert act(s, vid, "start_paper").to_state == "paper_active"
        for seq in range(1, 101):  # fake EA qualified_paper trades, STRATEGY_ONLY, after the start
            at = t0 + timedelta(hours=seq)
            s.add(_trade_row("qual-1", {**_trade(seq, 1.0, 10000.0 + seq), "manifest_id": manifest, "version_id": vid,
                                        "entry_time": (at - timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
                                        "exit_time": at.isoformat().replace("+00:00", "Z"),
                                        "bar_open_time": (at - timedelta(minutes=35)).isoformat().replace("+00:00", "Z")}))  # fmt: skip
    with database.session() as s:
        clock["now"] = t0 + timedelta(weeks=7, days=6)  # 100 trades, not yet 8 weeks
        assert lifecycle.paper_progress(s, vid)["closed_trades"] == 100
        assert refused(s, vid, "complete_paper") == "paper_requirement"
        clock["now"] = t0 + timedelta(weeks=8, hours=1)
        done = act(s, vid, "complete_paper")
        assert done.to_state == "paper_completed" and done.details["paper_progress"]["met"] is True
        # a direct action is refused (outside the seam the synthetic hold-out never counts, and no approval)
        assert refused(s, vid, "mark_demo_eligible") == "needs_holdout_validated"
        with pytest.raises(
            lifecycle.VersionLifecycleError
        ) as production:  # the chain holds a synthetic hold-out
            promotion.request_approval(s, vid, "mark_demo_eligible", actor=op(s), reason="demo",
                                       policy=promotion.production_policy(s))  # fmt: skip
        assert production.value.code == "needs_holdout_validated"
        demo = _approve(s, vid, "mark_demo_eligible", promotion.synthetic_test_policy(s))
        assert lifecycle.lifecycle_state(vid, s) == "demo_eligible"
        event = s.get(StrategyLifecycleEvent, demo.lifecycle_event_id)
        assert event is not None and event.details["approval"]["synthetic_seam"] is True
        assert [e.to_state for e in lifecycle.version_events(s, vid)] == [
            "holdout_pending", "holdout_validated", "qualified_paper_eligible", "paper_active", "paper_completed",
            "demo_eligible"]  # fmt: skip
        assert lifecycle.verify_lifecycle_chain(s)["ok"]
        assert (
            count(s, FactoryTrial) == trials
        )  # the hold-out, the approvals and PAPER are never trials
        assert evidence.research_accounting(s, version.strategy_id) == accounting  # DSR N unchanged
        assert count(s, StrategyApprovalDecision) == 2 and count(s, FactoryApproval) == 0
    chain = env.client.get(f"{API}/promotion/{vid}").json()
    status = {x["key"]: x["status"] for x in chain["steps"]}
    assert (
        chain["state"] == "demo_eligible" and status["holdout"] == "blocked"
    )  # synthetic: never real promotion
    assert all(status[k] == "met" for k in ("qualification", "approval_paper", "qualified_paper_eligible",
                                            "paper_active", "paper_requirement", "paper_completed",
                                            "approval_demo", "demo_eligible"))  # fmt: skip
    assert status["execution"] == "locked" and chain["locks"] == LOCKS
    # demo_eligible is a record: the locks hold, DEMO through the EA is refused, the gates are the frozen ones
    assert (safety.BROKER_WRITES_LOCKED, safety.MANUAL_DEMO_WRITES_ENABLED, safety.AUTO_DEMO_WRITES_ENABLED) == (
        True, False, False)  # fmt: skip
    assert env.portfolio("demo-1", kind="demo").json()["error"] == "demo_locked"
    assert protocol.GATES == FROZEN_GATES
    assert (lifecycle.PAPER_MIN_WEEKS, lifecycle.PAPER_MIN_CLOSED_TRADES) == (8, 100)


# --------------------------------------------------------------------------- the host command
def _args(**kw: Any) -> argparse.Namespace:
    base = {"action": "holdout-evaluate", "version": None, "dataset": None, "file": None, "descriptor": None,
            "execute": False, "confirm_version": None, "approve_sha256": None}  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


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
