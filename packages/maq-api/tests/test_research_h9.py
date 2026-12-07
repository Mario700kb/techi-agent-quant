"""H9 (2026-12-07): dataset / strategy compatibility before scheduling and the robustness resumption.

Synthetic data and mocked gates only; no paid call, no production write. The compatibility rule is the ONE rule
``StrategySpec.bar_spread_readers`` -> ``resolution.compatibility``, applied by the planner and by the engine."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import ResearchJob
from maq_api.factory.spec import StrategySpec
from maq_api.research import campaigns, datasets, jobs, qualification, resolution
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import research_experiments as exps
from research_engine import runner

from .test_research_campaigns import _body, _ctx, _drive, _start, _state, _tick, _work, lab  # noqa: F401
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
