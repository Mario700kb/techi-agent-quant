"""H9 (2026-12-07): dataset / strategy compatibility before scheduling and the robustness resumption.

Synthetic data and mocked gates only; no paid call, no production write. The compatibility rule is the ONE rule
``StrategySpec.bar_spread_readers`` -> ``resolution.compatibility``, applied by the planner and by the engine."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import ResearchEvidence, ResearchJob
from maq_api.factory.spec import StrategySpec
from maq_api.research import (
    campaigns,
    datasets,
    evidence,
    importer,
    jobs,
    qualification,
    resolution,
    trial_ledger,
)
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import research_experiments as exps
from research_engine import broker, runner

from .test_research_campaigns import IMAGE, _body, _ctx, _drive, _start, _state, _tick, _work, lab  # noqa: F401
from .test_research_engine_engine import simple_spec
from .test_research_engine_external import thirdparty_bytes

SPREAD_STATS = {"trailing_days": 20}


def _gated(**filters: Any) -> dict[str, Any]:
    data = simple_spec().model_dump(mode="json", exclude_none=True)
    data["filters"] = {**(data.get("filters") or {}), **filters}
    data["costs"]["spread_statistics"] = SPREAD_STATS
    return StrategySpec.model_validate(data).model_dump(mode="json", exclude_none=True)


def _all_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qualification, "gates", lambda record: {"G1": "pass", "G2": "pass", "G3": "pass", "G5": "pass"})


def _robustness_incompatible(monkeypatch: pytest.MonkeyPatch, lab: dict[str, Any]) -> None:  # noqa: F811
    """The lab's robustness dataset lacks the capability (as HistData for a spread-gated strategy); the rest is as
    the real rule says (the synthetic strategies read no bar spread)."""
    real = campaigns._compatibility

    def fake(manifest: Any, spec: Any) -> Any:
        if manifest.get("sha256") == lab["rob"]:
            return {"format": resolution.COMPATIBILITY_FORMAT, "code": "dataset_incompatible",
                    "capability": "broker_bar_spread", "source_kind": "third_party",
                    "features": ["filters.spread_gate"], "detail": "synthetic: no broker bar spread"}  # fmt: skip
        return real(manifest, spec)

    monkeypatch.setattr(campaigns, "_compatibility", fake)


def _ack(lab: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """v03.10.2 (B): robustness enabled on a dataset that cannot run the strategies, declared explicitly."""
    return {"enabled": True, "dataset": lab["rob"], "acknowledge_unavailable": True}


def _jobs(client: TestClient) -> int:
    with _ctx(client).database.session() as db:
        return int(db.scalar(select(func.count()).select_from(ResearchJob)) or 0)


# ---------------------------------------------------------------------------- the one rule
def test_the_one_rule_reads_the_spec_and_the_engine_and_planner_share_it() -> None:
    plain = simple_spec()
    assert plain.bar_spread_readers() == [] and not runner.reads_bar_spread(plain)
    assert resolution.compatibility("third_party", plain) is None
    gated = StrategySpec.model_validate({**plain.model_dump(mode="json", exclude_none=True),
                                         "filters": {"spread_gate": "above_hour_p95"},
                                         "costs": {**plain.model_dump(mode="json", exclude_none=True)["costs"],
                                                   "spread_statistics": SPREAD_STATS}})  # fmt: skip
    assert gated.bar_spread_readers() == ["filters.spread_gate"] and runner.reads_bar_spread(gated)
    missing = resolution.compatibility("third_party", gated)
    assert missing is not None and missing["capability"] == "broker_bar_spread" and missing["features"] == [
        "filters.spread_gate"]  # fmt: skip
    assert resolution.compatibility("mt5_export", gated) is None  # a broker export has the bar spread
    assert resolution.compatibility("unknown_kind", gated) is not None  # fail closed
    # the engine no longer carries its own copy of the rule
    import inspect

    assert "spread_gate" not in inspect.getsource(runner.reads_bar_spread)


def test_a_spread_gate_without_statistics_is_still_refused_by_the_spec() -> None:
    data = simple_spec().model_dump(mode="json", exclude_none=True)
    data["filters"] = {"spread_gate": "above_hour_p95"}
    with pytest.raises(ValueError, match="spread_statistics"):
        StrategySpec.model_validate(data)


# ---------------------------------------------------------------------------- H9.1 planner
def test_an_incompatible_robustness_stage_is_unavailable_and_never_submitted(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    _all_pass(monkeypatch)
    _robustness_incompatible(monkeypatch, lab)
    key = _start(client, lab, robustness=_ack(lab))  # B: the development-only intent is explicit
    state = _drive(client, lab, key)
    assert state["status"] == "completed"
    assert _jobs(client) == 4  # development only: no job known to fail was created
    outcome = state["outcome"]
    assert outcome["result"] == "CANDIDATES" and outcome["evaluation"] == "complete"
    assert outcome["technical_failures"] == []
    for c in outcome["candidates"]:
        rob = outcome["evaluations"][c["strategy_version"]]["stages"]["robustness"]
        assert c["robustness"] == "unavailable" and rob["status"] == "unavailable"
        assert rob["unavailable"]["capability"] == "broker_bar_spread" and rob["technical"] == []
    with _ctx(client).database.session() as db:
        view = campaigns.summary(db, key, lab["store"].index())
    assert view["recoverable"] == 0 and view["progress"]["unavailable"] == 4
    assert "not_submitted" not in view["progress"]["by_state"]
    ov = view["outcome_view"]
    assert ov["backtests"] == {"runs": 4, "with_evidence": 4, "technical_failures": 0}
    assert len(ov["unavailable"]) == 2 and "Robustness unavailable for 2 version(s)" in ov["summary"]
    assert all(not p["eligible"] for p in outcome["exploratory_paper"])  # gates and eligibility unchanged
    res = view["robustness_resumption"]
    assert res["versions"] and res["missing_capabilities"] == ["broker_bar_spread"] and res["open"] is None


def test_an_incompatible_development_stage_with_the_real_rule_creates_no_job(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    from maq_api.factory import registry

    gated = {**_gated(spread_gate="above_hour_p95"), "strategy_id": "SF-T-GATED"}
    with _ctx(client).database.session() as db:
        row, _ = registry.register_spec(db, gated, "test", lab["actor"])
        version = row.id
    # a campaign recorded before v03.10.2 (never re-validated): the creation check is not applied to it
    monkeypatch.setattr(campaigns, "capability_problem", lambda *a, **k: None)
    key = _start(client, lab, strategies=[version], roles={version: {"kind": "independent_hypothesis"}})
    state = _drive(client, lab, key)
    assert state["status"] == "completed" and _jobs(client) == 0  # both datasets are third-party
    dev = state["outcome"]["evaluations"][version]["stages"]["development"]
    assert dev["status"] == "unavailable" and dev["unavailable"]["features"] == ["filters.spread_gate"]


def test_recorded_pre_h9_failures_stay_history_and_are_never_recovered(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """rc-0021: robustness jobs refused by the engine before H9. Their record and outcome stay; the live view reads
    the stage unavailable with the failed runs kept, and recovery never schedules them again."""
    _all_pass(monkeypatch)
    key = _start(client, lab)
    for _ in range(4):  # development, then robustness submitted (the pre-H9 planner: no compatibility check)
        _tick(client, lab, key)
        with _ctx(client).database.session() as db:
            queued = list(db.scalars(select(ResearchJob).where(ResearchJob.state == "queued")))
        if any(j.spec["dataset"] == lab["rob"] for j in queued):
            break
        _work(client, lab)
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                break
            jobs.fail(db, leased.id, "test-worker",
                      reason="bar_spread_unsupported: a third-party spread column is never read (filters included)")  # fmt: skip
    state = _drive(client, lab, key)
    assert state["outcome"]["evaluation"] == "completed_with_technical_errors"
    recorded = state["outcome"]
    with _ctx(client).database.session() as db:
        assert campaigns.summary(db, key, lab["store"].index())["recoverable"] == 4  # before H9's check applies
    _robustness_incompatible(monkeypatch, lab)
    with _ctx(client).database.session() as db:
        view = campaigns.summary(db, key, lab["store"].index())
        assert view["recoverable"] == 0
        with pytest.raises(cv.VersionError, match="no technically failed job"):
            campaigns.recovery_body(db, key, lab["store"].index())
    assert view["outcome"] == recorded  # the recorded outcome is never rewritten
    assert view["outcome_view"]["backtests"]["technical_failures"] == 4  # history kept
    rob = view["evaluations"][recorded["candidates"][0]["strategy_version"]]["stages"]["robustness"]
    assert rob["status"] == "unavailable" and all(r["job_state"] == "failed" for r in rob["runs"])


# ---------------------------------------------------------------------------- H9.3 resumption
def _register_substitute(client: TestClient, lab: dict[str, Any]) -> str:  # noqa: F811
    data = thirdparty_bytes(datetime(2020, 3, 2, tzinfo=UTC), n=2500, seed=13)
    manifest = datasets.build(data, source="synthetic substitute", provenance="test", timezone_rule="fixed_utc")
    with _ctx(client).database.session() as db:
        research_datasets.register(db, lab["actor"], manifest)
    (lab["store"].root / "datasets" / manifest["sha256"]).write_bytes(data)
    return str(manifest["sha256"])


def test_the_robustness_resumption_runs_only_the_missing_stage_on_a_recorded_substitute(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    _all_pass(monkeypatch)
    _robustness_incompatible(monkeypatch, lab)
    key = _start(client, lab, robustness=_ack(lab))
    parent = _drive(client, lab, key)
    candidates = sorted(c["strategy_version"] for c in parent["outcome"]["candidates"])
    substitute = _register_substitute(client, lab)
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        offered = campaigns.summary(db, key, index)["robustness_resumption"]["datasets"]
        assert [d["sha256"] for d in offered] == [substitute]  # never the development or the incompatible one
        for wrong in (lab["rob"], lab["dev"], "f" * 64):
            with pytest.raises(cv.VersionError, match="not a registered, compatible"):
                campaigns.robustness_body(db, key, index, wrong)
        made = campaigns.create_robustness(db, lab["actor"], key, index, substitute)
        child_key = str(made["key"])
        with pytest.raises(cv.VersionError, match="already resumes"):
            campaigns.robustness_body(db, key, index, substitute)
    child = _state(client, child_key)
    sub = child["robustness"]["substitution"]
    assert sorted(child["strategies"]) == candidates and child["generation"] is None
    assert child["limits"]["max_ai_usd"] == 0.0 and child["limits"]["max_generated"] == 0
    assert sub["of"] == key and sub["from"] == lab["rob"] and sub["to"] == substitute
    assert sub["reason"] == ["broker_bar_spread"] and sub["dataset"]["source"] == "synthetic substitute"
    assert child["experiment"] == parent["experiment"]
    before = _jobs(client)
    with _ctx(client).database.session() as db:
        exp_before = cv.get_version(db, exps.KIND, parent["experiment"],
                                    cv.latest_version(db, exps.KIND, parent["experiment"])).content["trials"]  # fmt: skip
        campaigns.act(db, lab["actor"], child_key, "start")
    done = _drive(client, lab, child_key)
    assert done["status"] == "completed" and done.get("ai") in (None, [])
    assert _jobs(client) - before == 4  # 2 candidates x (base + combined_stress) robustness; development reused
    for v in candidates:
        e = done["outcome"]["evaluations"][v]["stages"]
        assert e["development"]["status"] == "pass" and e["robustness"]["status"] == "pass"
    with _ctx(client).database.session() as db:
        trials = cv.get_version(db, exps.KIND, parent["experiment"],
                                cv.latest_version(db, exps.KIND, parent["experiment"])).content["trials"]  # fmt: skip
        ids = [t["evidence_id"] for t in trials]
        assert len(ids) == len(set(ids))  # nothing counted twice
        new = [t for t in trials if t["evidence_id"] not in {x["evidence_id"] for x in exp_before}]
        assert sorted(t["kind"] for t in new) == ["correlated", "correlated", "stress_scenario", "stress_scenario"]
        assert _state(client, key)["outcome"] == parent["outcome"]  # the parent is never changed


def test_a_substitution_is_validated_and_recorded_whole(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    good = {"of": "rc-0001", "from": lab["rob"], "to": "c" * 64, "reason": ["broker_bar_spread"], "versions": [],
            "dataset": {}, "experiment": None, "note": "x"}  # fmt: skip
    with _ctx(client).database.session() as db:
        for sub in ({**good, "to": "d" * 64}, {k: v for k, v in good.items() if k != "note"},
                    {**good, "of": "nope"}, {**good, "from": "c" * 64}):  # fmt: skip
            body = _body(lab, robustness={"enabled": True, "dataset": "c" * 64, "substitution": sub})
            with pytest.raises(cv.VersionError, match="robustness"):
                campaigns.create(db, lab["actor"], body)


# ---------------------------------------------------------------------------- WA-1 design R (AQ #29): T7 + T8
CURRENT = jobs.GAP_POLICY_CURRENT
GAP_FAIL = (
    "gap_open_position: a position was open across an unsupported gap (synthetic, as rc-0021)"
)


def _legacy(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    **change: Any,
) -> str:
    """A campaign recorded before WA-1 (no ``evaluation``: the legacy gap semantics), started."""
    with monkeypatch.context() as m:
        m.setattr(campaigns, "recorded_evaluation", lambda spec, linked: None)
        key = _start(client, lab, **change)
    assert "evaluation" not in _state(client, key)
    return key


def _work_legacy_robustness_failing(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """The in-process worker; a LEGACY robustness job ends with a non-infrastructure gap failure (rc-0021), a job
    under the new gap policy runs."""
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                return
            job_id, raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
            if spec.dataset == lab["rob"] and "gap_policy" not in raw:
                jobs.fail(db, job_id, "test-worker", reason=GAP_FAIL)
                continue
        document = broker.execute(spec, lab["store"].root, image=None)
        with _ctx(client).database.session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            bundle = evidence.build_docker_bundle(raw, document, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                                  authorization="synthetic")  # fmt: skip
            importer.import_bundle(
                db, bundle, store=lab["ev"], ex5_allowlist=frozenset(), actor=None
            )


def _snapshot(client: TestClient) -> tuple[dict[str, Any], set[str]]:
    with _ctx(client).database.session() as db:
        found = {j.id: (j.spec_sha256, j.state, j.error) for j in db.scalars(select(ResearchJob))}
        return found, set(db.scalars(select(ResearchEvidence.evidence_id)))


def _trials(client: TestClient, experiment: str) -> list[dict[str, Any]]:
    with _ctx(client).database.session() as db:
        return list(cv.get_version(db, exps.KIND, experiment,
                                   cv.latest_version(db, exps.KIND, experiment)).content["trials"])  # fmt: skip


def _ledger(client: TestClient) -> dict[str, Any]:
    """N_raw / N_sel with every evidence record counted (synthetic returns; the registered kinds as recorded)."""
    with _ctx(client).database.session() as db:
        returns = {i: {datetime(2024, 3, d, tzinfo=UTC).date(): 0.001 * d for d in range(4, 9)}
                   for i in db.scalars(select(ResearchEvidence.evidence_id))}  # fmt: skip
        return trial_ledger.accounting(db, returns, exps.reruns(db), exps.stress_scenarios(db),
                                       exps.reevaluations(db))  # fmt: skip


def test_a_recovery_may_change_only_the_gap_policy_and_reruns_the_development_stage(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """rc-0021: robustness failed technically (gap_open_position) under the legacy policy. The operator's explicit
    recovery under gap_policy source_minutes/1 re-runs the development stage of the same versions (new specs), decides
    the screen from the new runs, then runs robustness; the earlier records stay untouched."""
    _all_pass(monkeypatch)
    key = _legacy(client, lab, monkeypatch)
    for _ in range(8):
        _tick(client, lab, key)
        _work_legacy_robustness_failing(client, lab)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    parent = _state(client, key)
    assert (
        parent["status"] == "completed"
        and parent["outcome"]["evaluation"] == "completed_with_technical_errors"
    )
    jobs_before, evidence_before = _snapshot(client)
    led_before = _ledger(client)
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        plain = campaigns.recovery_body(
            db, key, index
        )  # the automatic / plain recovery: the evaluation unchanged
        assert plain["evaluation"] is None and plain["methodology_change"] is None
        with pytest.raises(cv.VersionError) as unknown:
            campaigns.recovery_body(db, key, index, "other/1")
        assert unknown.value.code == "invalid_gap_policy"
        child_key = str(campaigns.create_recovery(db, lab["actor"], key, index, CURRENT)["key"])
    child = _state(client, child_key)
    assert child["evaluation"] == {"gap_policy": CURRENT}
    change = child["methodology_change"]
    assert change["of"] == key and change["gap_policy"] == {"from": None, "to": CURRENT}
    assert (
        change["reason"]
        == campaigns.METHODOLOGY_REASON
        == "WA-1 design R, operator decision 2026-12-08 (AQ #29)"
    )
    assert (
        sorted(child["strategies"]) == sorted(lab["versions"])
        and child["experiment"] == parent["experiment"]
    )
    assert child["recovery"]["of"] == key and child["limits"]["max_ai_usd"] == 0.0
    with _ctx(
        client
    ).database.session() as db:  # every other change of the recorded evaluation is still refused
        version, content = campaigns.latest(db, child_key)
        for bad in ({**change, "of": "rc-0999"}, {**change, "gap_policy": {"from": CURRENT, "to": CURRENT}},
                    {**change, "reason": ""}, {k: v for k, v in change.items() if k != "note"}):  # fmt: skip
            with pytest.raises(cv.VersionError, match="methodology_change"):
                campaigns._write(
                    db,
                    lab["actor"],
                    child_key,
                    {**content, "methodology_change": bad},
                    "x",
                    version,
                )
        with pytest.raises(cv.VersionError, match="methodology_change"):
            campaigns._write(
                db, lab["actor"], key, {**parent, "methodology_change": change}, "x"
            )  # no link
        with pytest.raises(cv.VersionError) as again:
            campaigns._methodology(child, child_key, CURRENT, "development stage")
        assert again.value.code == "methodology_unchanged"
        campaigns.act(db, lab["actor"], child_key, "start")
    done = _drive(client, lab, child_key)
    assert done["status"] == "completed" and done["outcome"]["evaluation"] == "complete"
    jobs_after, evidence_after = _snapshot(client)
    assert {
        j: jobs_after[j] for j in jobs_before
    } == jobs_before  # every earlier job record, failures included
    assert evidence_before <= evidence_after and len(evidence_after - evidence_before) == 8
    with _ctx(client).database.session() as db:
        new = [j.spec for j in db.scalars(select(ResearchJob)) if j.id not in jobs_before]
    assert len(new) == 8 and all(s["gap_policy"] == CURRENT and "attempt" not in s for s in new)
    for v in lab[
        "versions"
    ]:  # the development screen is decided from the NEW runs, then robustness ran
        stages = done["outcome"]["evaluations"][v]["stages"]
        assert (
            stages["development"]["status"] == "pass" and stages["robustness"]["status"] == "pass"
        )
        assert all(
            r["evidence"] not in evidence_before for st in stages.values() for r in st["runs"]
        )
    trials = _trials(client, parent["experiment"])
    added = [t for t in trials if t["evidence_id"] in evidence_after - evidence_before]
    assert sorted(t["kind"] for t in added) == ["correlated", "correlated", "methodology_reevaluation",
                                                "methodology_reevaluation", *["stress_scenario"] * 4]  # fmt: skip
    for t in added:
        if t["kind"] == "methodology_reevaluation":
            assert (
                t["parent"] in evidence_before
            )  # the legacy development record of the SAME evaluation
    led = _ledger(client)
    assert led["n_raw"] == led_before["n_raw"] + 8  # every execution counts
    assert (
        led["n_sel"] == led_before["n_sel"] + 2
    )  # the first robustness evidence only (OD-39, current rule)
    assert led["selection"]["methodology_reevaluations_not_counted"] == 2
    assert _state(client, key)["outcome"] == parent["outcome"]  # the parent is never rewritten


def _work_first_robustness_attempt_failing(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """The in-process worker; a FIRST-attempt robustness job ends with a non-infrastructure gap failure (rc-0026), a
    recovery attempt (``attempt`` N) and every development job run."""
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                return
            job_id, raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
            if spec.dataset == lab["rob"] and "attempt" not in raw:
                jobs.fail(db, job_id, "test-worker", reason=GAP_FAIL)
                continue
        document = broker.execute(spec, lab["store"].root, image=None)
        with _ctx(client).database.session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            bundle = evidence.build_docker_bundle(raw, document, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                                  authorization="synthetic")  # fmt: skip
            importer.import_bundle(
                db, bundle, store=lab["ev"], ex5_allowlist=frozenset(), actor=None
            )


def test_a_recovery_reruns_failed_robustness_jobs_as_attempt_n_and_reuses_the_development_evidence(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """rc-0027 (recovery of rc-0026): development passed, every robustness job failed technically. The recovery
    re-plans each failed robustness job as attempt N (a NEW spec hash; before the fix the old failed spec was planned,
    the idempotent submit returned the failed job, "submitted 0", completed at once), reuses the development evidence
    (never re-run) and counts each recovered evaluation once (OD-39); the failed attempts count nothing."""
    _all_pass(monkeypatch)
    key = _start(client, lab)
    for _ in range(8):
        _tick(client, lab, key)
        _work_first_robustness_attempt_failing(client, lab)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    parent = _state(client, key)
    assert (
        parent["status"] == "completed"
        and parent["outcome"]["evaluation"] == "completed_with_technical_errors"
    )
    jobs_before, evidence_before = _snapshot(client)
    failed = {sha for sha, state, _ in jobs_before.values() if state == "failed"}
    # 2 x (base + stress) robustness jobs failed; the development stage ran
    assert len(failed) == 4 and len(evidence_before) == 4
    led_before = _ledger(client)
    trials_before = _trials(client, parent["experiment"])
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, index)
        assert body["methodology_change"] is None
        assert sorted(body["strategies"]) == sorted(lab["versions"])
        assert set(body["recovery"]["failed"]) == failed and body["recovery"]["attempt"] == 2
        assert body["recovery"]["scope"] == campaigns.RECOVERY_SCOPE_ALL
        rkey = str(campaigns.create_recovery(db, lab["actor"], key, index)["key"])
        campaigns.act(db, lab["actor"], rkey, "start")
    first = _tick(client, lab, rkey)
    assert first.submitted == 4  # the four failed robustness jobs, as attempt 2; no development job
    with _ctx(client).database.session() as db:
        new = [j for j in db.scalars(select(ResearchJob)) if j.id not in jobs_before]
    assert len(new) == 4
    assert all(j.spec["dataset"] == lab["rob"] and j.spec["attempt"] == 2 for j in new)
    assert not {j.spec_sha256 for j in new} & set(failed)  # NEW specs, never the old failed ones
    assert {campaigns._base_sha(j.spec) for j in new} == failed  # ... of the SAME evaluations
    done = _drive(client, lab, rkey)
    assert done["status"] == "completed" and done["outcome"]["evaluation"] == "complete"
    jobs_after, evidence_after = _snapshot(client)
    # every earlier record, failures included
    assert {j: jobs_after[j] for j in jobs_before} == jobs_before
    assert len(jobs_after) == len(jobs_before) + 4  # the development stage was never re-run
    assert evidence_before <= evidence_after and len(evidence_after - evidence_before) == 4
    with _ctx(client).database.session() as db:
        dev_sources = {r.evidence_id for r in db.scalars(select(ResearchEvidence))
                       if r.dataset_sha256 == lab["dev"]}  # fmt: skip
    assert dev_sources == evidence_before
    # the development screen from the reused evidence, robustness from the new runs
    for v in lab["versions"]:
        stages = done["outcome"]["evaluations"][v]["stages"]
        assert stages["development"]["status"] == "pass"
        assert stages["robustness"]["status"] == "pass"
        assert all(r["evidence"] in evidence_before for r in stages["development"]["runs"])
        assert all(r["evidence"] not in evidence_before for r in stages["robustness"]["runs"])
    with _ctx(client).database.session() as db:  # lifecycle integrity (c): reused vs executed, derived on read
        view = campaigns.summary(db, rkey, index)
    for e in view["evaluations"].values():
        assert {r.get("inherited_from") for r in e["stages"]["development"]["runs"]} == {key}
        assert {r["evidence_origin"] for r in e["stages"]["robustness"]["runs"]} == {"this_campaign"}
    assert view["evidence_provenance"] == {"new": 4, "inherited": 4, "by_campaign": {key: 4}}
    trials = _trials(client, parent["experiment"])
    assert trials[: len(trials_before)] == trials_before
    added = [t for t in trials if t["evidence_id"] in evidence_after - evidence_before]
    assert sorted(t["kind"] for t in added) == ["correlated"] * 2 + ["stress_scenario"] * 2
    # OD-39: the failed attempts counted nothing, each recovered evaluation counts once
    led = _ledger(client)
    assert led_before["n_raw"] == 4 and led["n_raw"] == led_before["n_raw"] + 4
    assert led["n_sel"] == led_before["n_sel"] + 2  # the first robustness evidence per version
    assert _state(client, key)["outcome"] == parent["outcome"]  # the parent is never rewritten


def test_a_recovery_of_development_failures_plans_robustness_jobs_unchanged(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """Only a robustness job listed in ``recovery.failed`` becomes attempt N: a recovery whose parent failed in its
    development stage plans the (first) robustness evaluation of the recovered version with the plain spec."""
    _all_pass(monkeypatch)
    bad = lab["versions"][1]
    key = _start(client, lab)
    for _ in range(8):
        _tick(client, lab, key)
        # bad's development jobs fail; the other version passes and runs robustness
        _work(client, lab, fail={bad})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    assert _state(client, key)["status"] == "completed"
    jobs_before, _ = _snapshot(client)
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, index)
        assert body["strategies"] == [bad] and len(body["recovery"]["failed"]) == 2
        rkey = str(campaigns.create_recovery(db, lab["actor"], key, index)["key"])
        campaigns.act(db, lab["actor"], rkey, "start")
        content = campaigns.latest(db, rkey)[1]
        planned, problems = campaigns.plan(db, content, index, robust_for=[bad])
    assert not problems
    rob = [p for p in planned if p.stage == "robustness"]
    assert len(rob) == 2 and all("attempt" not in p.spec for p in rob)
    assert all(p.spec["attempt"] == 2 for p in planned if p.stage == "development")
    done = _drive(client, lab, rkey)
    assert done["status"] == "completed" and done["outcome"]["evaluation"] == "complete"
    with _ctx(client).database.session() as db:
        new = [j.spec for j in db.scalars(select(ResearchJob)) if j.id not in jobs_before]
    assert sorted((s["dataset"] == lab["rob"], "attempt" in s) for s in new) == [
        (False, True), (False, True), (True, False), (True, False)]  # fmt: skip


def test_a_recovery_recorded_without_scope_replans_as_it_ran_and_its_robustness_failures_are_recoverable(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """rc-0027 as recorded: a recovery WITHOUT ``scope`` (created before 2026-12-08) re-plans exactly as it ran (the
    failed robustness specs, "submitted 0"), so its robustness runs read ``failed``, never ``not_submitted``, and stay
    recoverable: its own recovery records scope all_stages and re-runs them as attempt N. A scope other than
    all_stages is refused."""
    _all_pass(monkeypatch)
    key = _start(client, lab)
    for _ in range(8):
        _tick(client, lab, key)
        _work_first_robustness_attempt_failing(client, lab)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    jobs_before, evidence_before = _snapshot(client)
    failed = {sha for sha, state, _ in jobs_before.values() if state == "failed"}
    assert len(failed) == 4
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, index)
        assert body["recovery"]["scope"] == campaigns.RECOVERY_SCOPE_ALL == "all_stages"
        unknown = {**body, "recovery": {**body["recovery"], "scope": "robustness"}}
        with pytest.raises(cv.VersionError, match="recovery"):
            campaigns.create(db, lab["actor"], unknown, linked=True)
        recorded = {**body, "recovery": {k: v for k, v in body["recovery"].items() if k != "scope"}}
        assert set(recorded["recovery"]) == campaigns.RECOVERY_KEYS  # the rc-0027 shape
        old = str(campaigns.create(db, lab["actor"], recorded, linked=True)["key"])
        campaigns.act(db, lab["actor"], old, "start")
    # as rc-0027 ran: the old failed specs are planned, nothing new is submitted
    assert _tick(client, lab, old).submitted == 0
    for _ in range(4):
        _work_first_robustness_attempt_failing(client, lab)
        _tick(client, lab, old)
        if _state(client, old)["status"] in campaigns.TERMINAL:
            break
    assert _state(client, old)["status"] == "completed" and _snapshot(client)[0] == jobs_before
    with _ctx(client).database.session() as db:
        view = campaigns.summary(db, old, index)
    assert view["progress"]["by_state"] == {"succeeded": 4, "failed": 4}  # never "not_submitted"
    for v in lab["versions"]:
        rob = view["evaluations"][v]["stages"]["robustness"]
        assert rob["status"] == "incomplete" and {r["job_state"] for r in rob["runs"]} == {"failed"}
    assert view["recoverable"] == 4
    with _ctx(client).database.session() as db:
        again = campaigns.recovery_body(db, old, index)
        rec = again["recovery"]
        assert rec["of"] == old and rec["scope"] == campaigns.RECOVERY_SCOPE_ALL
        assert set(rec["failed"]) == failed and rec["attempt"] == 2  # max recorded attempt (1) + 1
        rkey = str(campaigns.create_recovery(db, lab["actor"], old, index)["key"])
        campaigns.act(db, lab["actor"], rkey, "start")
    assert _tick(client, lab, rkey).submitted == 4
    with _ctx(client).database.session() as db:
        new = [j for j in db.scalars(select(ResearchJob)) if j.id not in jobs_before]
    assert all(j.spec["dataset"] == lab["rob"] and j.spec["attempt"] == 2 for j in new)
    assert not {j.spec_sha256 for j in new} & failed
    assert {campaigns._base_sha(j.spec) for j in new} == failed
    done = _drive(client, lab, rkey)
    assert done["status"] == "completed" and done["outcome"]["evaluation"] == "complete"
    assert evidence_before < _snapshot(client)[1]


def _clone(db: Any, row: ResearchEvidence, tag: str, **change: Any) -> ResearchEvidence:
    """A copy of an accepted record (test only) with its own ids and the given columns changed."""
    copy = ResearchEvidence(
        **{c.name: getattr(row, c.name) for c in ResearchEvidence.__table__.columns}
    )
    copy.evidence_id, copy.duplicate_key, copy.bundle_sha256 = (
        tag * 64,
        tag[::-1] * 64,
        (tag + "0") * 32,
    )
    for k, v in change.items():
        setattr(copy, k, v)
    db.add(copy)
    db.flush()
    return copy


def test_a_methodology_reevaluation_is_validated_against_its_earlier_trial(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a re-run of the SAME job spec with the gap policy changed (legacy -> current) may carry the label;
    a forged label (same spec, engine-only change, another field changed, another cost model) is refused."""
    key = _legacy(client, lab, monkeypatch, robustness={"enabled": False, "dataset": None})
    _drive(client, lab, key)

    def doc(parent: str, child: str, with_parent: bool = True) -> dict[str, Any]:
        trials = [{"evidence_id": parent, "kind": "independent_hypothesis"}] if with_parent else []
        trials.append({"evidence_id": child, "kind": "methodology_reevaluation", "parent": parent})
        return {"format": exps.FORMAT, "title": "t", "purpose": "development", "profile": "RESEARCH",
                "trials": trials}  # fmt: skip

    with _ctx(client).database.session() as db:
        rows = list(db.scalars(select(ResearchEvidence)))
        gating = rows[0]
        stress = next(
            r for r in rows if r.strategy_version == gating.strategy_version and r is not gating
        )
        spec = dict(
            db.scalars(select(ResearchJob).where(ResearchJob.spec_sha256 == gating.job_spec_sha256))
            .one()
            .spec
        )
        assert "gap_policy" not in spec and gating.cost_model_sha256 != stress.cost_model_sha256
        good_job = jobs.submit(db, {**spec, "gap_policy": CURRENT}, operator_id=None)
        good = _clone(db, gating, "1", job_spec_sha256=good_job.spec_sha256, engine_sha256="9" * 64)
        exps._validate(doc(gating.evidence_id, good.evidence_id), db)  # the accepted case
        other_job = jobs.submit(
            db, {**spec, "gap_policy": CURRENT, "seed": spec["seed"] + 1}, operator_id=None
        )
        forged = {
            "same spec re-run": _clone(db, gating, "2"),
            "engine-only change": _clone(db, gating, "3", engine_sha256="8" * 64),
            "another field changed": _clone(db, gating, "4", job_spec_sha256=other_job.spec_sha256),
        }
        for label, row in forged.items():
            with pytest.raises(cv.VersionError, match="only the gap policy changed"):
                exps._validate(doc(gating.evidence_id, row.evidence_id), db)
            assert label
        with pytest.raises(cv.VersionError, match="cost model of its earlier trial"):
            exps._validate(doc(gating.evidence_id, stress.evidence_id), db)
        with pytest.raises(cv.VersionError, match="names its earlier trial"):
            exps._validate(doc(gating.evidence_id, good.evidence_id, with_parent=False), db)
        db.rollback()


def test_a_robustness_resumption_with_a_methodology_change_re_decides_the_development_screen(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    _all_pass(monkeypatch)
    _robustness_incompatible(monkeypatch, lab)
    key = _legacy(client, lab, monkeypatch, robustness=_ack(lab))
    parent = _drive(client, lab, key)
    assert parent["status"] == "completed"
    substitute = _register_substitute(client, lab)
    jobs_before, evidence_before = _snapshot(client)
    led_before = _ledger(client)
    good, bad = lab["versions"]
    real_record = campaigns._record

    def record(row: Any, parent_id: str | None = None) -> dict[str, Any]:
        return {
            **real_record(row, parent_id),
            "_version": row.strategy_version,
            "_dataset": row.dataset_sha256,
        }

    def gates(
        r: Mapping[str, Any],
    ) -> dict[str, str]:  # the new development run of ``bad`` fails its screen
        failing = (
            r["evidence_id"] not in evidence_before
            and r["_version"] == bad
            and r["_dataset"] == lab["dev"]
        )
        return {"G1": "fail" if failing else "pass", "G2": "pass", "G3": "pass", "G5": "pass"}

    monkeypatch.setattr(campaigns, "_record", record)
    monkeypatch.setattr(qualification, "gates", gates)
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        child_key = str(
            campaigns.create_robustness(db, lab["actor"], key, index, substitute, CURRENT)["key"]
        )
    child = _state(client, child_key)
    assert (
        child["evaluation"] == {"gap_policy": CURRENT} and child["methodology_change"]["of"] == key
    )
    assert child["robustness"]["substitution"]["to"] == substitute
    assert "re-run under gap_policy" in child["robustness"]["substitution"]["note"]
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], child_key, "start")
    done = _drive(client, lab, child_key)
    assert done["status"] == "completed"
    with _ctx(client).database.session() as db:
        new = [j.spec for j in db.scalars(select(ResearchJob)) if j.id not in jobs_before]
    assert len(new) == 6 and all(
        s["gap_policy"] == CURRENT for s in new
    )  # dev 2 x 2, robustness for ``good`` only
    assert {s["strategy_version"] for s in new if s["dataset"] == substitute} == {good}
    ev = done["outcome"]["evaluations"]
    assert ev[good]["stages"]["robustness"]["status"] == "pass"
    assert (
        ev[bad]["stages"]["development"]["status"] == "fail"
        and "robustness" not in ev[bad]["stages"]
    )
    added = [
        t for t in _trials(client, parent["experiment"]) if t["evidence_id"] not in evidence_before
    ]
    assert sorted(t["kind"] for t in added) == ["correlated", "methodology_reevaluation", "methodology_reevaluation",
                                                *["stress_scenario"] * 3]  # fmt: skip
    led = _ledger(client)
    assert led["n_raw"] == led_before["n_raw"] + 6 and led["n_sel"] == led_before["n_sel"] + 1
    assert _state(client, key)["outcome"] == parent["outcome"]
