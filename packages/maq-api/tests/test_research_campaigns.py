"""Automated research lifecycle (2026-12-04): synthetic data and mocked AI only; no paid call, no production write."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import MarketCandle, Operator, ResearchEvidence, ResearchJob
from maq_api.factory import registry
from maq_api.research import (
    campaigns,
    datasets,
    evidence,
    exploratory_paper,
    importer,
    jobs,
    qualification,
)
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import research_experiments as exps
from research_engine import broker, runner

from .test_research_engine_engine import simple_spec
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA, thirdparty_bytes

IMAGE = "sha256:" + "e" * 64


def _ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def _actor(client: TestClient) -> str:
    with _ctx(client).database.session() as db:
        return str(db.scalars(select(Operator)).one().id)


def _spec(sid: str, side: str = "buy", version: str = "0.1") -> dict[str, Any]:
    data = simple_spec(side=side).model_dump(mode="json", exclude_none=True)
    return {**data, "strategy_id": sid, "version": version}


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        for folder in ("strategies", "datasets", "costs"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        self.data: dict[str, Any] = {"strategies": {}, "datasets": {}, "costs": {}}

    def index(self) -> dict[str, Any]:
        return self.data

    def ensure_strategy(self, version_id: str, spec: Any) -> None:
        (self.root / "strategies" / f"{version_id}.json").write_text(json.dumps(spec))
        self.data["strategies"][version_id] = {"strategy_id": spec["strategy_id"]}


@pytest.fixture
def lab(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    """Two registered strategies, a D development dataset (factory IS span), a D robustness dataset (HistData span),
    the base and combined_stress cost documents of a synthetic modeled profile: all registered or staged."""
    actor = _actor(client)
    store = Store(tmp_path / "store")
    dev_data = thirdparty_bytes(datetime(2024, 3, 4, tzinfo=UTC), n=2500, seed=11)
    rob_data = thirdparty_bytes(datetime(2019, 3, 4, tzinfo=UTC), n=2500, seed=12)
    with _ctx(client).database.session() as db:
        versions = []
        for sid, side in (("SF-T-A", "buy"), ("SF-T-B", "sell")):
            row, _ = registry.register_spec(db, _spec(sid, side), "test", actor)
            versions.append(row.id)
        shas = []
        for data in (dev_data, rob_data):
            manifest = datasets.build(
                data, source="synthetic", provenance="test", timezone_rule="fixed_utc"
            )
            research_datasets.register(db, actor, manifest)
            shas.append(manifest["sha256"])
            (store.root / "datasets" / manifest["sha256"]).write_bytes(data)
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="gmt2_gmt3_us_dst", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    ev_store = importer.EvidenceStore(tmp_path / "evidence")
    return {
        "actor": actor,
        "store": store,
        "versions": versions,
        "dev": shas[0],
        "rob": shas[1],
        "ev": ev_store,
    }


def _body(lab: dict[str, Any], **change: Any) -> dict[str, Any]:
    body = {"name": "synthetic campaign", "mode": "existing", "strategies": lab["versions"],
            "roles": {lab["versions"][0]: {"kind": "independent_hypothesis"},
                      lab["versions"][1]: {"kind": "variant", "parent": lab["versions"][0]}},
            "generation": None,
            "development": {"dataset": lab["dev"], "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress"]},
            "robustness": {"enabled": True, "dataset": lab["rob"]},
            "limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                       "max_ai_usd": 0.0},
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": None}  # fmt: skip
    body.update(change)
    return body


def _work(
    client: TestClient,
    lab: dict[str, Any],
    fail: set[str] = frozenset(),  # type: ignore[assignment]
    authorization: str = "synthetic",
) -> int:
    """The worker, in process: lease, run the engine (synthetic data), complete or fail, seal and import evidence."""
    done = 0
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                return done
            job_id, raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
        if spec.strategy_version in fail:
            with _ctx(client).database.session() as db:
                jobs.fail(
                    db,
                    job_id,
                    "test-worker",
                    reason="broker_error: no launcher result before the deadline",
                )
            done += 1
            continue
        document = broker.execute(spec, lab["store"].root, image=None)
        with _ctx(client).database.session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            bundle = evidence.build_docker_bundle(raw, document, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                                  authorization=authorization)  # fmt: skip
            importer.import_bundle(
                db, bundle, store=lab["ev"], ex5_allowlist=frozenset(), actor=None
            )
        done += 1


def _tick(client: TestClient, lab: dict[str, Any], key: str, **kw: Any) -> campaigns.TickResult:
    with _ctx(client).database.session() as db:
        return campaigns.tick(db, key, store=lab["store"], **kw)


def _state(client: TestClient, key: str) -> dict[str, Any]:
    with _ctx(client).database.session() as db:
        return campaigns.latest(db, key)[1]


def _start(client: TestClient, lab: dict[str, Any], **change: Any) -> str:
    with _ctx(client).database.session() as db:
        key = str(campaigns.create(db, lab["actor"], _body(lab, **change))["key"])
        campaigns.act(db, lab["actor"], key, "start")
    return key


def _drive(
    client: TestClient,
    lab: dict[str, Any],
    key: str,
    rounds: int = 8,
    authorization: str = "synthetic",
    **kw: Any,
) -> dict[str, Any]:
    for _ in range(rounds):
        _tick(client, lab, key, **kw)
        _work(client, lab, authorization=authorization)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    return _state(client, key)


def test_a_campaign_runs_screen_stress_g2_and_ends_with_a_recorded_outcome(client: TestClient,
                                                                            lab: dict[str, Any]) -> None:  # fmt: skip
    key = _start(client, lab)
    first = _tick(client, lab, key)
    assert (
        first.submitted == 4
    )  # 2 versions x (gating + 1 mandatory stress): the development screen
    again = _tick(client, lab, key)
    assert again.submitted == 0  # idempotent: the same specs are never queued twice
    state = _drive(client, lab, key)
    assert state["status"] == "completed"
    outcome = state["outcome"]
    assert outcome["result"] in ("CANDIDATES", campaigns.NO_CANDIDATE)
    assert outcome["executions"] >= 4
    with _ctx(client).database.session() as db:
        rows = list(db.scalars(select(ResearchEvidence)))
        assert all(
            r.metrics["benchmark"]["seeds"] == 200 for r in rows
        )  # G2 sealed in every record
        exp = cv.get_version(
            db,
            exps.KIND,
            state["experiment"],
            cv.latest_version(db, exps.KIND, state["experiment"]),
        )
        kinds = sorted(t["kind"] for t in exp.content["trials"])
        assert (
            kinds.count("stress_scenario") >= 2
            and "independent_hypothesis" in kinds
            and "variant" in kinds
        )
        assert all(t.get("parent") for t in exp.content["trials"] if t["kind"] == "stress_scenario")
    for e in outcome["evaluations"].values():
        dev = e["stages"]["development"]
        assert dev["status"] in ("pass", "fail", "incomplete") and len(dev["runs"]) == 2
        assert all("G2" in r["gates"] for r in dev["runs"])
    assert outcome["exploratory_paper"] and all(p["label"] == qualification.EXPLORATORY_LABEL
                                                for p in outcome["exploratory_paper"])  # fmt: skip


def test_passing_versions_get_robustness_ranking_and_paper_eligibility(client: TestClient, lab: dict[str, Any],
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(
        qualification,
        "gates",
        lambda record: {"G1": "pass", "G2": "pass", "G3": "pass", "G5": "pass"},
    )
    key = _start(client, lab)
    state = _drive(client, lab, key)
    outcome = state["outcome"]
    assert outcome["result"] == "CANDIDATES" and len(outcome["candidates"]) == 2
    assert all(
        c["robustness"] == "pass" for c in outcome["candidates"]
    )  # the second D source ran for both
    assert outcome["executions"] == 8  # 4 development + 4 robustness
    # both stages passed, but on synthetic bars: never a reason for PAPER (test_edge_first_flow.py has the eligible case)
    assert {(p["eligible"], p["auto_enroll"], p["reason"]) for p in outcome["exploratory_paper"]} == {(False, False, "passed on synthetic data: no evidence")}  # fmt: skip
    # P0-06: dev + robustness pass is a robust candidate, never "qualified" (no formal qualification record exists)
    with _ctx(client).database.session() as db:
        view = campaigns.summary(db, key, lab["store"].index())
    assert set(view["verdicts"].values()) == {"robust_candidate"} and len(view["verdicts"]) == 2
    assert view["outcome"] == outcome  # the recorded outcome is unchanged
    assert set(view["verdicts"]) == {c["strategy_version"] for c in outcome["candidates"]}
    order = [c["strategy_version"] for c in outcome["candidates"]]
    assert order == [
        c["strategy_version"] for c in campaigns.rank(outcome["evaluations"])["candidates"]
    ]  # deterministic
    with _ctx(client).database.session() as db:
        exp = cv.get_version(
            db,
            exps.KIND,
            state["experiment"],
            cv.latest_version(db, exps.KIND, state["experiment"]),
        )
        assert (
            sum(1 for t in exp.content["trials"] if t["kind"] == "correlated") == 2
        )  # robustness: counted


def _evaluation(dev: str, rob: str | None) -> dict[str, Any]:
    stages: dict[str, Any] = {"development": {"status": dev, "runs": []}}
    if rob is not None:
        stages["robustness"] = {"status": rob, "runs": []}
    return {"strategy_version": "v", "stages": stages}


@pytest.mark.parametrize(
    ("dev", "rob", "lifecycle", "expected"),
    [
        (
            "pass",
            "pass",
            None,
            "robust_candidate",
        ),  # no formal qualification record: never "qualified"
        ("pass", "pass", "backtested", "robust_candidate"),
        ("pass", "pass", "qualification_passed", "qualified"),  # the existing formal state
        ("pass", "pass", "paper_active", "qualified"),
        ("pass", None, None, "development_candidate_robustness_pending"),  # robustness not run
        ("pass", "pending", None, "development_candidate_robustness_pending"),
        ("pass", "unavailable", None, "development_candidate_robustness_pending"),
        # rc-0021 shape: development + stress pass, robustness incomplete (gap_open_position) -> NOT qualified
        ("pass", "incomplete", None, "development_candidate_robustness_incomplete"),
        (
            "pass",
            "incomplete",
            "qualification_passed",
            "development_candidate_robustness_incomplete",
        ),
        ("pass", "fail", None, "robustness_failed"),
        ("fail", "pass", "qualification_passed", None),  # not a development candidate
        ("incomplete", None, None, None),
    ],
)
def test_the_candidate_verdict_never_calls_a_development_candidate_qualified(
    dev: str, rob: str | None, lifecycle: str | None, expected: str | None
) -> None:
    verdict = campaigns.candidate_verdict(_evaluation(dev, rob), lifecycle)
    assert verdict == expected
    assert verdict is None or verdict in campaigns.VERDICTS
    if lifecycle is None:
        assert verdict != "qualified"


def test_rc_0021_like_candidates_are_listed_but_not_qualified(client: TestClient) -> None:
    evaluations = {"a" * 64: _evaluation("pass", "incomplete"), "b" * 64: _evaluation("pass", None),
                   "c" * 64: _evaluation("fail", None)}  # fmt: skip
    with _ctx(client).database.session() as db:
        verdicts = campaigns.candidate_verdicts(
            db, evaluations, {"candidates": [{"strategy_version": v} for v in ("a" * 64, "b" * 64)]}
        )
        assert (
            campaigns.candidate_verdicts(db, evaluations) == {}
        )  # no recorded outcome, no verdicts
        late = {**evaluations, "d" * 64: _evaluation("pass", "pass")}  # finished after the outcome
        assert "d" * 64 not in campaigns.candidate_verdicts(
            db, late, {"candidates": [{"strategy_version": "a" * 64}]}
        )
    assert verdicts == {"a" * 64: "development_candidate_robustness_incomplete",
                        "b" * 64: "development_candidate_robustness_pending"}  # fmt: skip
    ranked = campaigns.rank(evaluations)
    assert [c["strategy_version"] for c in ranked["candidates"]] == [
        "a" * 64,
        "b" * 64,
    ]  # old fields unchanged


def test_failed_gates_give_no_qualified_candidate_and_ai_never_overrides(client: TestClient, lab: dict[str, Any],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(
        qualification,
        "gates",
        lambda record: {"G1": "fail", "G2": "pass", "G3": "pass", "G5": "pass"},
    )
    key = _start(client, lab, limits={"max_generated": 2, "max_iterations": 1, "max_backtests": 40,
                                      "max_duration_hours": 24, "max_ai_usd": 1.0})  # fmt: skip
    state = _drive(
        client, lab, key
    )  # no AI is released: gates decide alone, nothing overrides them
    assert state["outcome"]["result"] == campaigns.NO_CANDIDATE
    assert {r["strategy_version"] for r in state["outcome"]["rejected"]} == set(lab["versions"])
    assert all(any("G1 fail" in x for x in r["reasons"]) for r in state["outcome"]["rejected"])


def test_the_production_generator_is_unavailable_until_released(
    client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.factory import research_lab

    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", False)
    ok, why = campaigns.generation_status()
    assert ok is False and "PAID_GENERATION_FROM_UI" in why
    # a generate campaign needs a generator-ready template (none here)
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as refused:
        campaigns.create(db, lab["actor"], _body(lab, mode="generate", strategies=[], roles={}, limits={**_body(lab)["limits"], "max_generated": 1},
                                                     generation={"model": "claude-opus-5-5",
                                                                 "templates": [lab["versions"][0]]}))  # fmt: skip
    assert "generator-ready template" in refused.value.message
    # the factory-backed generation and improvement path: test_research_factory_integration.py


def test_cancel_withdraws_queued_jobs_and_stops_the_campaign(
    client: TestClient, lab: dict[str, Any]
) -> None:
    key = _start(client, lab)
    assert _tick(client, lab, key).submitted == 4
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "cancel")
        states = [j.state for j in db.scalars(select(ResearchJob))]
        errors = {j.error for j in db.scalars(select(ResearchJob))}
    assert states == ["failed"] * 4 and errors == {"cancelled_by_campaign"}
    assert _tick(client, lab, key).submitted == 0 and _state(client, key)["status"] == "cancelled"
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError):
        campaigns.act(db, lab["actor"], key, "resume")


def test_a_job_withdrawn_by_another_campaigns_cancel_is_queued_again_unchanged(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """rc-0022 / rc-0023 (2026-12-07): two campaigns plan the same specifications (jobs are shared by spec hash);
    cancelling the first withdraws the queued jobs; the running second campaign queues the SAME jobs again (never
    leased, no attempt, so nothing is repeated and no seed changes) without spending its backtest budget on them."""
    first = _start(client, lab)
    assert _tick(client, lab, first).submitted == 4
    second = _start(
        client,
        lab,
        name="the same evaluation again",
        limits={**_body(lab)["limits"], "max_backtests": 4},
    )
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], first, "cancel")
        before = {j.spec_sha256: j.spec for j in db.scalars(select(ResearchJob))}
    assert len(before) == 4
    assert (
        _tick(client, lab, second).submitted == 4
    )  # within max_backtests 4: the withdrawn jobs never ran
    with _ctx(client).database.session() as db:
        rows = list(db.scalars(select(ResearchJob)))
        assert {j.state for j in rows} == {"queued"} and {j.error for j in rows} == {None}
        assert {
            j.spec_sha256: j.spec for j in rows
        } == before  # the same specifications, no new job
    assert sum(e["event"] == "requeued_withdrawn" for e in _state(client, second)["events"]) == 4
    assert _state(client, first)["status"] == "cancelled"  # the cancelled campaign stays cancelled
    final = _drive(client, lab, second)
    assert final["status"] == "completed" and final["outcome"]["evaluation"] != "incomplete"
    # a job that ran and failed is never re-queued by this rule (only never-leased withdrawn jobs are)
    with _ctx(client).database.session() as db:
        assert campaigns.requeue_withdrawn(db, next(iter(before))) is False


def test_a_job_withdrawn_by_another_campaign_is_recoverable_but_never_after_its_own_cancel(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """rc-0023 completed with jobs that rc-0022's cancel withdrew: recovery may run them (attempt N of the same
    evaluation); a campaign that withdrew its own jobs (cancel or limit) keeps that decision final."""
    key = _start(client, lab)
    assert _tick(client, lab, key).submitted == 4
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "cancel")
        content = campaigns.latest(db, key)[1]
        planned, _, state = campaigns._planned_state(db, content, lab["store"].index())
        assert campaigns._recoverable(planned, state, content) == []  # its own cancel: final
        assert (
            campaigns._recoverable(planned, state) == []
        )  # no campaign context: unchanged (conservative)
        other = {
            **content,
            "events": [{"event": "created"}, {"event": "start"}, {"event": "completed"}],
        }
        assert (
            len(campaigns._recoverable(planned, state, other)) == 4
        )  # withdrawn by another campaign


def test_pause_resume_and_restart_recovery_from_derived_state(
    client: TestClient, lab: dict[str, Any]
) -> None:
    key = _start(client, lab)
    _tick(client, lab, key)
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "pause")
    _work(
        client, lab
    )  # the queued jobs still run (the worker owns them); the campaign takes no step while paused
    assert _tick(client, lab, key).submitted == 0 and _state(client, key)["status"] == "paused"
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "resume")
    # a "restarted worker": nothing kept in memory, the next tick derives everything from jobs and evidence
    state = _drive(client, lab, key)
    assert state["status"] == "completed"
    with _ctx(client).database.session() as db:
        specs = [j.spec_sha256 for j in db.scalars(select(ResearchJob))]
    assert len(specs) == len(set(specs))  # nothing was queued twice


def test_a_failing_strategy_never_stops_the_campaign_and_retries_are_bounded(client: TestClient,
                                                                             lab: dict[str, Any]) -> None:  # fmt: skip
    key = _start(client, lab)
    bad = lab["versions"][1]
    for _ in range(8):
        _tick(client, lab, key)
        _work(client, lab, fail={bad})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(client, key)
    assert state["status"] == "completed"
    retries = [e for e in state["events"] if e["event"] == "retry"]
    assert (
        0 < len(retries) <= campaigns.MAX_RETRIES * 2
    )  # two specs of the failing version, at most 2 retries each
    incomplete = {i["strategy_version"]: i for i in state["outcome"]["incomplete"]}
    # rc2: a technical failure is a readable TECHNICAL reason, never a financial gate reason, and the campaign
    # outcome is INCONCLUSIVE (never NO_QUALIFIED_CANDIDATE over runs that produced no evidence)
    assert bad in incomplete and incomplete[bad]["technical"]
    assert all(t["kind"] == "technical" and t["reason"] for t in incomplete[bad]["technical"])
    assert not any("job" in r for r in incomplete[bad]["reasons"])
    assert state["outcome"]["evaluation"] == "completed_with_technical_errors"
    assert state["outcome"]["result"] in (campaigns.INCONCLUSIVE, "CANDIDATES")
    good = state["outcome"]["evaluations"][lab["versions"][0]]["stages"]["development"]
    assert good["status"] in ("pass", "fail", "incomplete") and all(
        r["evidence"] for r in good["runs"]
    )


def test_limits_stop_the_campaign_automatically(client: TestClient, lab: dict[str, Any]) -> None:
    key = _start(client, lab, limits={"max_generated": 0, "max_iterations": 0, "max_backtests": 2,
                                      "max_duration_hours": 24, "max_ai_usd": 0.0})  # fmt: skip
    assert _tick(client, lab, key).submitted == 2
    state = _drive(client, lab, key)
    assert state["status"] == "stopped_limit"
    assert any(e["event"] == "limit_reached" for e in state["events"])


def test_g2_is_deterministic_sealed_and_fails_closed(lab: dict[str, Any]) -> None:
    spec = simple_spec()
    data = (lab["store"].root / "datasets" / lab["dev"]).read_bytes()
    cost = next(sha for sha, c in lab["store"].data["costs"].items() if c["scenario"] == "base")
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": spec.version_id(),
           "dataset": lab["dev"], "cost_model": cost, "seed": 1,
           "window": {"start": "2024-03-06T00:00:00+00:00", "end": "2024-03-12T00:00:00+00:00"}}  # fmt: skip
    strategy = json.dumps(spec.model_dump(mode="json", exclude_none=True)).encode()
    costs = (lab["store"].root / "costs" / cost).read_bytes()
    one = runner.run_backtest(job, strategy, data, costs)["benchmark"]
    two = runner.run_backtest(job, strategy, data, costs)["benchmark"]
    assert one == two and one["seeds"] == 200 and one["seed_first"] == 0 and one["seed_last"] == 199
    assert one["g2_pass"] == (one["trades"] > 0 and one["strategy_net"] > one["p95"])
    output = {"result": runner.run_backtest(job, strategy, data, costs)}
    output["result_sha256"] = runner.result_sha256(output["result"])
    bundle = evidence.build_docker_bundle(job, output, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                          authorization="synthetic")  # fmt: skip
    manifest = evidence.validate(bundle)
    assert manifest.benchmark is not None and manifest.benchmark.p95 == one["p95"]
    import io
    import zipfile

    files = {
        n: zipfile.ZipFile(io.BytesIO(bundle)).read(n)
        for n in zipfile.ZipFile(io.BytesIO(bundle)).namelist()
    }
    raw = json.loads(files[evidence.MANIFEST])
    raw["benchmark"]["g2_pass"] = not raw["benchmark"]["g2_pass"]
    body = {k: v for k, v in raw.items() if k != "evidence_id"}
    raw["evidence_id"] = evidence.sha256(evidence.canonical(body))
    forged = evidence._zip({**files, evidence.MANIFEST: evidence.canonical(raw)})
    with pytest.raises(evidence.EvidenceError, match="benchmark"):
        evidence.validate(forged)
    assert (
        qualification.gates({"metrics": {"expectancy": 1, "max_drawdown": 1}, "trades": 200})["G2"]
        == "not_evaluated"
    )


def test_exploratory_paper_is_unreleased_virtual_and_never_an_order(client: TestClient, lab: dict[str, Any],
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from research_engine import exploratory

    source = Path(exploratory.__file__).read_text() + Path(exploratory_paper.__file__).read_text()
    for forbidden in (
        "maq_brokers",
        "order_send",
        "submit(",
        "require_broker_write",
        "import signal_paper",
        "services.signal_paper",
    ):
        assert forbidden not in source
    cost = next(sha for sha, c in lab["store"].data["costs"].items() if c["scenario"] == "base")
    with _ctx(client).database.session() as db:
        with pytest.raises(cv.VersionError, match="not released"):
            exploratory_paper.enroll(db, lab["actor"], strategy_version=lab["versions"][0], campaign=None,
                                     cost_model=cost, symbol="XAUUSD", timeframe="M5", eligible=True)  # fmt: skip
        assert exploratory.tick(db, lab["actor"], lab["store"].root) == 0
    monkeypatch.setattr(exploratory_paper, "EXPLORATORY_PAPER_RELEASED", True)
    start = datetime(2026, 11, 30, tzinfo=UTC)
    raw = thirdparty_bytes(start, n=600, seed=5).decode().splitlines()
    rows = [r.split(",") for r in raw if r and r[0].isdigit()]
    with _ctx(client).database.session() as db:
        with pytest.raises(cv.VersionError, match=r"only a development"):
            exploratory_paper.enroll(db, lab["actor"], strategy_version=lab["versions"][0], campaign=None,
                                     cost_model=cost, symbol="XAUUSD", timeframe="M5", eligible=False)  # fmt: skip
        for r in rows:
            t = datetime.strptime(r[0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
            db.add(MarketCandle(engine="mt5", symbol="XAUUSD", timeframe="M5", open_time=t,
                                close_time=t + timedelta(minutes=5), open=r[1], high=r[2], low=r[3], close=r[4],
                                volume=1, source="rest"))  # fmt: skip
        db.flush()
        enrolled_at = datetime.strptime(rows[560][0], "%Y.%m.%d %H:%M:%S").replace(
            tzinfo=UTC
        )  # few trades: below the 10 % virtual drawdown limit
        exploratory_paper.enroll(db, lab["actor"], strategy_version=lab["versions"][0], campaign="rc-0001",
                                 cost_model=cost, symbol="XAUUSD", timeframe="M5", eligible=True, now=enrolled_at)  # fmt: skip
        last = datetime.strptime(rows[-1][0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
        assert (
            exploratory.tick(db, lab["actor"], lab["store"].root, now=last + timedelta(minutes=6))
            == 1
        )
        assert (
            exploratory.tick(db, lab["actor"], lab["store"].root, now=last + timedelta(minutes=7))
            == 0
        )  # unchanged
        stale = exploratory.tick(db, lab["actor"], lab["store"].root, now=last + timedelta(hours=2))
        state = exploratory_paper.listing(db)[0]
    assert state["label"] == exploratory_paper.LABEL and state["broker_orders"] is False
    assert (
        stale == 1 and state["state"]["status"] == "stale" and state["state"]["broker_orders"] == 0
    )
    assert state["state"]["learning_eligible"] is False and state["state"]["closed_trades"]


def test_campaign_routes_and_the_b3_preset(client: TestClient, lab: dict[str, Any],
                                          monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.factory import research_lab

    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", False)
    body = client.get("/api/v1/research/campaigns").json()
    assert (
        body["generation"]["available"] is False
        and "PAID_GENERATION_FROM_UI" in body["generation"]["reason"]
    )
    assert body["trial_accounting"]["binding"] == "N_sel" and body["exploratory_label"]
    assert client.get("/api/v1/research/campaigns/rc-9999").status_code == 404
    assert client.get("/api/v1/research/exploratory-paper").json()["released"] is False
    index = {"strategies": {f"{i:064x}": {"strategy_id": n} for i, n in enumerate(
        ["SF-XAU-B3-H5-VEX", "SF-XAU-B3-H5-VEX-V1", "SF-XAU-B3-H1-TSM", "SF-XAU-B3-H1-TSM-V1", "SF-XAU-B3-H3-SPB",
         "SF-XAU-B3-H3-SPB-V1"])},
             "datasets": {"a" * 64: {"spans": ["xauusd-factory-is"]},
                          "b" * 64: {"partition": "XAUUSD_M1_HISTDATA_D_2018-01_2021-11"}}}  # fmt: skip
    preset = campaigns.b3_preset(index)
    assert preset is not None and len(preset["strategies"]) == 6
    assert (
        preset["development"]["stress_scenarios"] == ["combined_stress"]
        and preset["robustness"]["dataset"] == "b" * 64
    )
    assert sum(1 for r in preset["roles"].values() if r["kind"] == "variant") == 3
    # v03.9.4-rc3: the AI-generation defaults come from the same registered index (OD-42 policy); missing = fail closed
    index["costs"] = {
        "c" * 64: {"profile": "cp-0001", "scenario": "base"},
        "d" * 64: {"profile": "cp-0001", "scenario": "combined_stress"},
    }
    defaults = campaigns.resolved_defaults(index)
    assert defaults["problems"] == [] and defaults["development"] == {
        "dataset": "a" * 64,
        "cost_profile": "cp-0001",
        "gating_scenario": "base",
        "stress_scenarios": ["combined_stress"],
    }
    assert defaults["robustness"] == {"enabled": True, "dataset": "b" * 64}
    missing = campaigns.resolved_defaults({"datasets": {}, "costs": {}})
    assert missing["development"]["dataset"] is None and len(missing["problems"]) == 3
    assert "defaults" in body and isinstance(body["defaults"]["problems"], list)
    # the organisation of registered versions is read from existing records; nothing is stored or deleted
    with _ctx(client).database.session() as db:
        catalog = campaigns.strategy_catalog(db)
    assert set(lab["versions"]) <= set(catalog)
    assert all(
        c["category"] in ("template", "generated", "variant", "hypothesis", "archived")
        for c in catalog.values()
    )
    inputs = client.get("/api/v1/research/inputs").json()
    assert all("category" in s and "failed" in s for s in inputs.get("strategies", []))


def test_a_virtual_drawdown_breach_suspends_the_enrollment(client: TestClient, lab: dict[str, Any],
                                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from research_engine import exploratory

    monkeypatch.setattr(exploratory_paper, "EXPLORATORY_PAPER_RELEASED", True)
    cost = next(sha for sha, c in lab["store"].data["costs"].items() if c["scenario"] == "base")
    rows = [r.split(",") for r in thirdparty_bytes(datetime(2026, 11, 30, tzinfo=UTC), n=600, seed=5).decode()
            .splitlines() if r and r[0].isdigit()]  # fmt: skip
    with _ctx(client).database.session() as db:
        for r in rows:
            t = datetime.strptime(r[0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
            db.add(MarketCandle(engine="mt5", symbol="XAUUSD", timeframe="M5", open_time=t,
                                close_time=t + timedelta(minutes=5), open=r[1], high=r[2], low=r[3], close=r[4],
                                volume=1, source="rest"))  # fmt: skip
        db.flush()
        start = datetime.strptime(rows[100][0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
        exploratory_paper.enroll(db, lab["actor"], strategy_version=lab["versions"][0], campaign=None,
                                 cost_model=cost, symbol="XAUUSD", timeframe="M5", eligible=True, now=start)  # fmt: skip
        last = datetime.strptime(rows[-1][0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
        assert (
            exploratory.tick(db, lab["actor"], lab["store"].root, now=last + timedelta(minutes=6))
            == 1
        )
        state = exploratory_paper.listing(db)[0]
        assert (
            exploratory.tick(db, lab["actor"], lab["store"].root, now=last + timedelta(hours=1))
            == 0
        )
    assert (
        state["status"] == "suspended"
        and "drawdown" in state["reason"]
        and state["state"]["max_drawdown"] > 0.10
    )


def test_merged_histdata_robustness_dataset_registers_and_runs(tmp_path: Path) -> None:
    """Two consecutive registered partitions merge into one D dataset that the A6 register and the runner accept."""
    import hashlib
    import importlib.machinery
    import importlib.util

    path = Path(__file__).resolve().parents[3] / "deploy" / "research-worker" / "merge_histdata.py"
    loader = importlib.machinery.SourceFileLoader("merge_histdata", str(path))
    spec_ = importlib.util.spec_from_loader("merge_histdata", loader)
    assert spec_ is not None
    merger = importlib.util.module_from_spec(spec_)
    loader.exec_module(merger)
    a = thirdparty_bytes(datetime(2019, 2, 4, tzinfo=UTC), n=1200, minutes=1, seed=1)
    last_a = [r for r in a.decode().splitlines() if r and r[0].isdigit()][-1][:19]
    b_start = datetime.strptime(last_a, "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC) + timedelta(
        minutes=1
    )
    b = thirdparty_bytes(b_start, n=1200, minutes=1, seed=2)
    files = [(hashlib.sha256(x).hexdigest(), x) for x in (a, b)]
    merged = merger.merge(files, "2019-02", "2019-02")
    head = {
        x[2:].split("=", 1)[0]: x[2:].split("=", 1)[1]
        for x in merged.decode().splitlines()
        if x.startswith("#")
    }
    assert head["partition"] == "XAUUSD_M1_HISTDATA_D_2019-02_2019-02" and head["rows"] == str(
        sum(1 for r in merged.decode().splitlines() if r and r[0].isdigit()))  # fmt: skip
    manifest = datasets.build(
        merged, source="synthetic", provenance="merged", timezone_rule="fixed_utc"
    )
    assert manifest["classification"]["registered"]["span_class"] == "D"
    with pytest.raises(SystemExit, match="increase"):
        merger.merge(list(reversed(files)), "x", "y")
    with pytest.raises(SystemExit, match="hash"):
        merger.merge([("0" * 64, a)], "x", "y")


def test_the_mt5_candle_recorder_stores_closed_bars_once(client: TestClient) -> None:
    from types import SimpleNamespace

    from maq_api.services import mt5_candles

    now = datetime(2026, 12, 4, 12, 7, tzinfo=UTC)
    bars = [SimpleNamespace(time=datetime(2026, 12, 4, 11, 50, tzinfo=UTC) + timedelta(minutes=5 * i), open=1.0,
                            high=2.0, low=0.5, close=1.5, tick_volume=3) for i in range(4)]  # fmt: skip
    closed = mt5_candles.closed(bars, 5, now)
    assert [b.time.minute for b in closed] == [50, 55, 0]  # 12:05 is still forming at 12:07
    with _ctx(client).database.session() as db:
        assert mt5_candles.store(db, "XAUUSD", "M5", closed, 5) == 3
        assert mt5_candles.store(db, "XAUUSD", "M5", closed, 5) == 0  # idempotent
        rows = list(db.scalars(select(MarketCandle).where(MarketCandle.engine == "mt5")))
    assert len(rows) == 3 and all(r.source == "rest" for r in rows)


# ---------------------------------------------------------------------------- WA-1 design R (AQ #29): the gap policy
def test_new_campaigns_record_and_plan_every_job_with_the_current_gap_policy(client: TestClient,
                                                                            lab: dict[str, Any]) -> None:  # fmt: skip
    key = _start(client, lab)
    content = _state(client, key)
    assert content["evaluation"] == {"gap_policy": jobs.GAP_POLICY_CURRENT}
    assert "methodology_change" not in content
    assert _tick(client, lab, key).submitted == 4
    with _ctx(client).database.session() as db:
        specs = [j.spec for j in db.scalars(select(ResearchJob))]
        planned, _ = campaigns.plan(db, content, lab["store"].index())
    assert len(specs) == 4 and all(s["gap_policy"] == jobs.GAP_POLICY_CURRENT for s in specs)
    assert planned and all(p.spec["gap_policy"] == jobs.GAP_POLICY_CURRENT for p in planned)


def test_a_campaign_recorded_before_wa1_re_plans_to_its_legacy_jobs(client: TestClient, lab: dict[str, Any],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """``evaluation`` absent (every campaign recorded before WA-1) = the legacy semantics: the planned specs and their
    hashes are exactly the pre-WA-1 ones (the absent field is never serialized)."""
    with monkeypatch.context() as m:
        m.setattr(campaigns, "recorded_evaluation", lambda spec, linked: None)
        key = _start(client, lab)
    legacy = _state(client, key)
    assert "evaluation" not in legacy
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        old, _ = campaigns.plan(db, legacy, index)
        new, _ = campaigns.plan(
            db, {**legacy, "evaluation": {"gap_policy": jobs.GAP_POLICY_CURRENT}}, index
        )
    assert len(old) == len(new) == 4
    for a, b in zip(old, new, strict=True):
        assert "gap_policy" not in a.spec and '"gap_policy"' not in jobs.canonical(
            jobs.parse_spec(a.spec)
        )
        assert (
            b.spec == {**a.spec, "gap_policy": jobs.GAP_POLICY_CURRENT}
            and a.spec_sha256 != b.spec_sha256
        )
        legacy = {k: v for k, v in b.spec.items() if k != "gap_policy"}
        assert a.spec_sha256 == jobs.spec_sha256(jobs.parse_spec(legacy))
    _tick(client, lab, key)
    with _ctx(client).database.session() as db:
        submitted = {j.spec_sha256: j.spec for j in db.scalars(select(ResearchJob))}
    assert set(submitted) == {p.spec_sha256 for p in old} and all(
        "gap_policy" not in s for s in submitted.values()
    )


@pytest.mark.parametrize("forged", [
    {"evaluation": {"gap_policy": "other/1"}},
    {"evaluation": {"gap_policy": "source_minutes/1", "engine": "x"}},
    {"evaluation": "source_minutes/1"},
    {"methodology_change": {"of": "rc-0001", "gap_policy": {"from": None, "to": "source_minutes/1"},
                            "reason": "x", "note": "x"}},
])  # fmt: skip
def test_a_fresh_campaign_cannot_choose_another_evaluation_or_claim_a_methodology_change(
        client: TestClient, lab: dict[str, Any], forged: dict[str, Any]) -> None:  # fmt: skip
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as refused:
        campaigns.create(db, lab["actor"], _body(lab, **forged))
    assert refused.value.code == "invalid_campaign"


def test_a_validation_span_dataset_never_enters_a_campaign(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """H1-D1 G3: a registered dataset in the validation span (synthetic bars with V timestamps) is refused at
    creation (new and linked bodies, development or robustness), by the planner and before a paid AI step, so its
    sha never reaches a job or a generator payload."""
    v_data = thirdparty_bytes(datetime(2022, 6, 6, tzinfo=UTC), n=2500, seed=13)
    with _ctx(client).database.session() as db:
        manifest = datasets.build(
            v_data, source="synthetic", provenance="test", timezone_rule="fixed_utc"
        )
        assert manifest["classification"]["registered"]["span_class"] == "V"
        research_datasets.register(db, lab["actor"], manifest)
        v = str(manifest["sha256"])
        dev = {**_body(lab)["development"], "dataset": v}
        for change, linked in (({"development": dev}, False), ({"robustness": {"enabled": True, "dataset": v}}, False),
                               ({"robustness": {"enabled": False, "dataset": v}}, False),
                               ({"development": dev}, True)):  # fmt: skip
            with pytest.raises(cv.VersionError) as refused:
                campaigns.create(db, lab["actor"], _body(lab, **change), linked=linked)
            message = refused.value.message
            assert refused.value.status == 422 and "validation_span_refused" in message
            assert "development spans only" in message
        assert campaigns.protected_dataset_problem(db, _body(lab)) is None
        content = {**_body(lab, robustness={"enabled": True, "dataset": v}), "generated": []}
        index = lab["store"].index()
        planned, problems = campaigns.plan(db, content, index, robust_for=lab["versions"])
    assert planned and all(p.stage == "development" for p in planned)
    codes = [p["code"] for p in problems if p.get("code") == "protected_dataset"]
    assert codes == ["protected_dataset"]
    assert not any(p.spec["dataset"] == v for p in planned)


def test_the_robustness_picker_applies_the_whole_dataset_rule(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """H1-D1 G3: a dataset whose run windows are D but whose first bars lie in V (synthetic bars, late December 2023)
    is never offered as a robustness dataset, exactly as creation would refuse it; a D dataset still is."""
    edge = thirdparty_bytes(datetime(2023, 12, 26, tzinfo=UTC), n=2500, seed=14)
    clean = thirdparty_bytes(datetime(2019, 6, 3, tzinfo=UTC), n=2500, seed=15)
    shas = []
    with _ctx(client).database.session() as db:
        for data in (edge, clean):
            manifest = datasets.build(
                data, source="synthetic", provenance="test", timezone_rule="fixed_utc"
            )
            research_datasets.register(db, lab["actor"], manifest)
            shas.append(str(manifest["sha256"]))
        picker = campaigns.robustness_datasets(db, _body(lab), lab["versions"])
        offered = {d["sha256"] for d in picker}
        refused = campaigns.protected_dataset_problem(
            db, _body(lab, robustness={"enabled": True, "dataset": shas[0]})
        )
    assert shas[0] not in offered and shas[1] in offered
    assert refused is not None and "validation_span_refused" in refused


def _listing_per_document(db: Any) -> list[dict[str, Any]]:
    """The campaign list as it was read before (every version of every campaign, then the latest one per campaign)."""
    out = []
    for d in cv.documents(db, campaigns.KIND):
        row = cv.get_version(db, campaigns.KIND, d["key"], d["latest_version"])
        c = row.content
        view = campaigns.outcome_view(c.get("outcome"), c.get("status"),
                                      campaigns.ai_failures(db, c) if c.get("ai") else None, c.get("ai") or [])  # fmt: skip
        out.append({"key": d["key"], "version": d["latest_version"], "name": c["name"], "mode": c["mode"],
                    "status": c["status"], "strategies": len(c["strategies"]) + len(c.get("generated") or []),
                    "outcome": (view or {}).get("result"), "evaluation": (view or {}).get("evaluation"),
                    "recovery_of": (c.get("recovery") or {}).get("of"), "created_at": row.created_at,
                    "lifecycle_automatic": (c.get("lifecycle") or {}).get("automatic") is True,
                    # v03.19.3: additive fields, read from the same latest version
                    "research_mode": (c.get("generation") or {}).get("research_mode") if c.get("generation") else None,
                    "qualification_stage": campaigns.qualification_stage(c.get("outcome"))})  # fmt: skip
    return sorted(out, key=lambda r: str(r["key"]), reverse=True)


def test_the_campaign_list_reads_only_the_latest_versions_with_identical_output(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """Perf (GET /research/campaigns): one query for the campaign documents whatever their number of versions, and the
    output byte-identical to the per-document reading (finished, cancelled, paused and draft campaigns)."""
    from fastapi.encoders import jsonable_encoder
    from sqlalchemy import event

    done = _start(client, lab)
    _drive(client, lab, done)
    keys = [_start(client, lab) for _ in range(3)]
    with _ctx(client).database.session() as db:
        for _ in range(4):  # many versions per campaign
            campaigns.act(db, lab["actor"], keys[0], "pause")
            campaigns.act(db, lab["actor"], keys[0], "resume")
        campaigns.act(db, lab["actor"], keys[1], "cancel")
        campaigns.act(db, lab["actor"], keys[2], "pause")
        campaigns.create(db, lab["actor"], _body(lab, name="draft"))
        db.commit()
    engine = _ctx(client).database.engine
    with _ctx(client).database.session() as db:
        statements: list[str] = []

        def count(_c: Any, _cur: Any, statement: str, *_a: Any) -> None:
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", count)
        try:
            new = campaigns.listing(db)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        old = _listing_per_document(db)
    assert len(new) == 5 and {r["status"] for r in new} == {"completed", "running", "cancelled", "paused", "draft"}
    assert json.dumps(jsonable_encoder(new)) == json.dumps(jsonable_encoder(old))  # byte-identical, same order
    assert len(statements) == 1  # was 1 + one per campaign, reading every version of every campaign


# ---------------------------------------------------------------------------- lifecycle integrity (2026-12-09)
def _job_rows(client: TestClient) -> list[tuple[str, str]]:
    with _ctx(client).database.session() as db:
        return sorted((j.spec_sha256, j.state) for j in db.scalars(select(ResearchJob)))


def test_repeated_ticks_never_submit_a_job_twice_and_never_complete_before_every_job_ended(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """(a)/(b): the first tick submits the plan once; further ticks (no worker in between) submit nothing, every spec
    exists once, and the campaign stays running while any planned job is queued."""
    key = _start(client, lab)
    first = _tick(client, lab, key)
    assert first.submitted > 0
    rows = _job_rows(client)
    assert len(rows) == first.submitted and len({sha for sha, _ in rows}) == len(rows)
    for _ in range(3):
        assert _tick(client, lab, key).submitted == 0
        assert _job_rows(client) == rows
        assert _state(client, key)["status"] == "running" and _state(client, key)["outcome"] is None
    done = _drive(client, lab, key)
    assert done["status"] == "completed"
    with _ctx(client).database.session() as db:
        planned, _, state = campaigns._planned_state(db, done, lab["store"].index())
    assert all(state[p.spec_sha256]["state"] in ("succeeded", "failed") for p in campaigns.executable(planned))
    shas = [sha for sha, _ in _job_rows(client)]
    assert len(shas) == len(set(shas))  # never a duplicate spec, robustness included


def _work_without_evidence(client: TestClient, lab: dict[str, Any], missing: set[str]) -> None:
    """The in-process worker; the jobs of ``missing`` versions SUCCEED but their evidence is never imported (an
    import refused after the run, the bundle kept in the outbox)."""
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                return
            job_id, raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
        document = broker.execute(spec, lab["store"].root, image=None)
        with _ctx(client).database.session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            if spec.strategy_version in missing:
                continue
            bundle = evidence.build_docker_bundle(raw, document, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                                  authorization="synthetic")  # fmt: skip
            importer.import_bundle(db, bundle, store=lab["ev"], ex5_allowlist=frozenset(), actor=None)


def test_a_succeeded_job_without_evidence_is_never_a_pass_or_a_complete_evaluation(
    client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) DEFECT fixed: a stage whose jobs all SUCCEEDED but whose evidence was never imported read ``pass`` (no gate
    value at all) and the evaluation ``complete``: a candidate without evidence. Now the run is a technical gap
    (``evidence_missing``): the stage is incomplete, the evaluation completed_with_technical_errors, never a
    candidate and never NO_QUALIFIED_CANDIDATE."""
    monkeypatch.setattr(qualification, "gates", lambda record: {"G1": "fail", "G2": "pass", "G3": "pass", "G5": "pass"})
    good, gap = lab["versions"]
    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    for _ in range(8):
        _tick(client, lab, key)
        _work_without_evidence(client, lab, {gap})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    done = _state(client, key)
    out = done["outcome"]
    assert done["status"] == "completed" and out["evaluation"] == "completed_with_technical_errors"
    assert out["result"] == campaigns.INCONCLUSIVE  # every evaluated version failed G1, but the gap is no conclusion
    assert gap not in {c["strategy_version"] for c in out["candidates"]}
    stage = out["evaluations"][gap]["stages"]["development"]
    assert stage["status"] == "incomplete" and all(r["evidence_missing"] for r in stage["runs"])
    assert {t["code"] for t in stage["technical"]} == {"evidence_missing"}
    assert {t["code"] for t in out["technical_failures"]} == {"evidence_missing"}
    assert out["evaluations"][good]["stages"]["development"]["status"] == "fail"
    assert campaigns.completeness({"v": {"stages": {"development": {"runs": [
        {"job_state": "succeeded", "evidence": None, "evidence_missing": True}]}}}}, []) == "completed_with_technical_errors"


def test_a_hold_out_refusal_is_never_offered_for_recovery() -> None:
    """(d): a job refused for reading protected hold-out data is never re-run by a recovery (the other technical
    failures stay recoverable)."""
    def planned(n: int) -> campaigns.Planned:
        return campaigns.Planned("development", "gating", "v" * 64, "base", {}, f"{n}" * 64, None)

    plan = [planned(1), planned(2), planned(3)]
    state = {plan[0].spec_sha256: {"state": "failed", "evidence": None, "error": "holdout_refused: window"},
             plan[1].spec_sha256: {"state": "failed", "evidence": None, "error": "broker_error: no launcher"},
             plan[2].spec_sha256: {"state": "succeeded", "evidence": "e" * 64, "error": None}}  # fmt: skip
    assert [p.spec_sha256 for p in campaigns._recoverable(plan, state, {"events": []})] == [plan[1].spec_sha256]


def _accounting_views(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    from maq_api.research import trial_ledger
    from maq_api.routes.research_learning import _all_returns
    from maq_api.services import research_experiments as exps

    with _ctx(client).database.session() as db:
        view = campaigns.trial_view(db)
        led = trial_ledger.public(trial_ledger.accounting(db, _all_returns(db), exps.reruns(db),
                                                          exps.stress_scenarios(db), exps.reevaluations(db)))  # fmt: skip
    return view, led


def test_trial_accounting_is_one_derivation_across_views(client: TestClient, lab: dict[str, Any]) -> None:
    """(e): the campaign header (``trial_view``), the ledger (``trial_ledger.public``) and the learning page report
    the same N_raw / N_sel after a campaign with non-synthetic evidence; the DSR rule and N are unchanged."""
    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    _drive(client, lab, key, authorization="authorized_dev")
    view, led = _accounting_views(client)
    assert view["n_raw"] > 0 and view == {k: led[k] for k in ("n_raw", "n_sel", "binding", "format")}
    learning = client.get("/api/v1/research/learning").json()["trial_accounting"]
    assert (learning["n_raw"], learning["n_sel"]) == (view["n_raw"], view["n_sel"])


def test_the_learning_page_counts_every_record_beyond_its_comparison_window(
    client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """D5 (fixed 2026-12-09): the learning page's ledger and DSR basis count every accepted record, also beyond the
    comparison window (MAX_COMPARED)."""
    from maq_api.routes import research_learning

    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    _drive(client, lab, key, authorization="authorized_dev")
    monkeypatch.setattr(research_learning, "MAX_COMPARED", 1)  # stands for > 200 records in production
    view, _ = _accounting_views(client)
    learning = client.get("/api/v1/research/learning").json()["trial_accounting"]
    assert (learning["n_raw"], learning["n_sel"]) == (view["n_raw"], view["n_sel"])
