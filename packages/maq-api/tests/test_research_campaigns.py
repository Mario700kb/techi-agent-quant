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
    assert all(p["eligible"] and not p["auto_enroll"] for p in outcome["exploratory_paper"])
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


def test_failed_gates_give_no_qualified_candidate_and_ai_never_overrides(client: TestClient, lab: dict[str, Any],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(
        qualification,
        "gates",
        lambda record: {"G1": "fail", "G2": "pass", "G3": "pass", "G5": "pass"},
    )
    key = _start(client, lab, limits={"max_generated": 2, "max_iterations": 1, "max_backtests": 40,
                                      "max_duration_hours": 24, "max_ai_usd": 1.0})  # fmt: skip
    state = _drive(client, lab, key, generator=MockGenerator(improve=False))
    assert state["outcome"]["result"] == campaigns.NO_CANDIDATE
    assert {r["strategy_version"] for r in state["outcome"]["rejected"]} == set(lab["versions"])
    assert all(any("G1 fail" in x for x in r["reasons"]) for r in state["outcome"]["rejected"])


class MockGenerator:
    """A mocked AI factory: no model is called."""

    def __init__(self, improve: bool = True) -> None:
        self.contexts: list[dict[str, Any]] = []
        self.allow_improve = improve

    def available(self) -> tuple[bool, str]:
        return True, "mock"

    def generate(self, context: dict[str, Any], count: int) -> tuple[list[dict[str, Any]], float]:
        return [_spec("SF-T-GEN-1", "buy")][:count], 0.05

    def improve(self, context: dict[str, Any]) -> tuple[dict[str, Any] | None, float]:
        self.contexts.append(context)
        if not self.allow_improve:
            return None, 0.01
        n = len(self.contexts)
        return {"hypothesis": {"title": f"Shorter holding {n}", "family": "test", "mechanism": "losses come late",
                               "prediction": {"metric": "summary.expectancy", "direction": "increase", "size": 0.1},
                               "falsification": "expectancy does not rise"},
                "spec": {**_spec(f"SF-T-IMP-{n}", "buy"), "exits": {"atr": "atr2", "stop_loss_atr": 1.0,
                                                                    "take_profit_atr": 1.5, "max_bars": 2}}}, 0.02  # fmt: skip


def test_generation_and_bounded_improvement_with_documented_hypotheses(client: TestClient,
                                                                       lab: dict[str, Any]) -> None:  # fmt: skip
    gen = MockGenerator()
    key = _start(client, lab, mode="generate", strategies=[], roles={},
                 generation={"brief": "synthetic momentum", "seed_strategies": []},
                 limits={"max_generated": 2, "max_iterations": 1, "max_backtests": 40, "max_duration_hours": 24,
                         "max_ai_usd": 1.0})  # fmt: skip
    # the improvement loop learns only from eligible development evidence (techi-dev-lesson/1): the synthetic
    # fixture stands in for authorized D data here (authorized_dev)
    state = _drive(client, lab, key, rounds=12, generator=gen, authorization="authorized_dev")
    assert state["status"] == "completed"
    assert (
        len(state["generated"]) == 2
        and state["generated"][1]["parent"] == state["generated"][0]["version"]
    )
    assert len(state["iterations"]) == 1 and state["iterations"][0]["hypothesis"].startswith("h-")
    assert gen.contexts and all(
        "development" in c for c in gen.contexts
    )  # firewall-checked, development only
    with _ctx(client).database.session() as db:
        from maq_api.services import research_hypotheses as hyp

        made = [h for h in hyp.listing(db) if h["content"]["source"] == "campaign_ai"]
        assert len(made) == 1 and made[0]["content"]["applies_to"] == [
            state["generated"][0]["version"]
        ]


def test_the_production_generator_is_unavailable_until_released(
    client: TestClient, lab: dict[str, Any]
) -> None:
    ok, why = campaigns.ReleasedFactoryGenerator().available()
    assert ok is False and "PAID_GENERATION_FROM_UI" in why
    key = _start(client, lab, mode="generate", strategies=[], roles={},
                 generation={"brief": "x", "seed_strategies": []},
                 limits={"max_generated": 1, "max_iterations": 0, "max_backtests": 4, "max_duration_hours": 1,
                         "max_ai_usd": 0.0})  # fmt: skip
    _tick(client, lab, key)
    state = _state(client, key)
    assert state["status"] == "completed" and state["outcome"]["result"] == campaigns.NO_CANDIDATE
    assert "PAID_GENERATION_FROM_UI" in state["outcome"]["reason"]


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


def test_campaign_routes_and_the_b3_preset(client: TestClient, lab: dict[str, Any]) -> None:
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
