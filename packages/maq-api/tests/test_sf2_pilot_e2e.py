"""SF2 local end-to-end pilot (synthetic, non-protected development data; mocked AI only): a Local Algorithmic
campaign and a Hybrid Evolution campaign run their whole lifecycle in process: grammar generation, batched screening
jobs on the 2024 search partition, several generations, frozen finalists, ONE look at the 2025 selection partition,
registration of the selected finalists and the EXISTING formal evaluation; pause / resume, cancellation, the release
flag, the dataset partition, the trial ledger in the DSR accounting and the promotion block without validation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import maq_api.evolution as evolution_package
from maq_api.db.models import (
    EvolutionGeneration,
    EvolutionMember,
    FactoryStrategyVersion,
    ResearchJob,
)
from maq_api.evolution import controller
from maq_api.factory import research_lab
from maq_api.research import campaigns, datasets, importer, jobs, trial_ledger
from maq_api.services import research_datasets
from research_engine import runner, screening

from . import test_research_campaigns as _rc
from .test_factory_generator import FakeModel, answer
from .test_factory_mtf_campaign import _db, family_setup, snapshot
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA
from .test_research_factory_integration import MODEL, _ai, _synthetic_parent_sample
from .test_research_rc2_corrective import _icm
from .test_ws_de_generator_v8 import v3_proposal

__all__ = ["_synthetic_parent_sample"]

EVOLUTION = {"population": 12, "generations": 3, "max_evaluations": 60, "finalists": 3, "batch_size": 20,
             "min_trades": 1, "patience": 3}  # fmt: skip


class Store(_rc.Store):
    """The test research input store plus the screening batch files (the worker's Store contract)."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        (root / "screen").mkdir(parents=True, exist_ok=True)

    def ensure_screen_batch(self, sha: str, raw: bytes) -> None:
        assert hashlib.sha256(raw).hexdigest() == sha
        (self.root / "screen" / f"{sha}.json").write_bytes(raw)

    def screen_batch(self, sha: str) -> bytes | None:
        path = self.root / "screen" / f"{sha}.json"
        return path.read_bytes() if path.exists() else None


@pytest.fixture
def pilot(make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A generator-ready M15 template, a SYNTHETIC MT5 M5 development dataset covering Nov 2024 .. Feb 2025 (the
    development span xauusd-factory-is: both partitions), staged cost documents and the SF2 release flag ON (test)."""
    client, _m5, m15, data, _ = family_setup(make_client)
    snapshot(client, m15, data, "M15")
    actor = _rc._actor(client)
    store = Store(tmp_path / "store")
    dev = _icm(n=24000, end=datetime(2025, 2, 27, 20, 0, tzinfo=UTC))
    with _db(client).session() as db:
        manifest = datasets.build(dev, source="synthetic", provenance="test", timezone_rule="fixed_+02")
        research_datasets.register(db, actor, manifest)
    (store.root / "datasets" / manifest["sha256"]).write_bytes(dev)
    store.data["datasets"][manifest["sha256"]] = {"spans": ["xauusd-factory-is"]}
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", True)
    monkeypatch.setattr(evolution_package, "LOCAL_EVOLUTION_RELEASED", True)
    return {"client": client, "m15": m15, "actor": actor, "store": store, "dev": manifest["sha256"],
            "ev": importer.EvidenceStore(tmp_path / "evidence")}  # fmt: skip


def _body(p: dict[str, Any], mode: str = "local", **evolution: Any) -> dict[str, Any]:
    generation: dict[str, Any] = {"templates": [p["m15"]], "research_mode": mode,
                                  "evolution": {**EVOLUTION, **evolution}}  # fmt: skip
    if mode == "hybrid_evolution":
        generation.update(model=MODEL)
    return {"name": f"sf2 pilot {mode}", "mode": "generate", "strategies": [], "roles": {}, "generation": generation,
            "development": {"dataset": p["dev"], "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress"]},
            "robustness": {"enabled": False, "dataset": None},
            "limits": {"max_generated": 10, "max_iterations": 0, "max_backtests": 60, "max_duration_hours": 24,
                       "max_ai_usd": 1.0},
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": None}  # fmt: skip


def _start(p: dict[str, Any], body: dict[str, Any]) -> str:
    with _db(p["client"]).session() as db:
        key = str(campaigns.create(db, p["actor"], body)["key"])
        campaigns.act(db, p["actor"], key, "start")
    return key


def _state(p: dict[str, Any], key: str) -> dict[str, Any]:
    with _db(p["client"]).session() as db:
        return campaigns.latest(db, key)[1]


def _tick(p: dict[str, Any], key: str) -> campaigns.TickResult:
    with _db(p["client"]).session() as db:
        return campaigns.tick(db, key, store=p["store"])


def _screen_worker(p: dict[str, Any]) -> int:
    """The worker for screening jobs, in process: the sandbox's run_screen on the staged inputs; the result stays on
    the job (never evidence)."""
    done = 0
    root = p["store"].root
    while True:
        with _db(p["client"]).session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("screen",))
            if leased is None:
                return done
            job_id, raw = leased.id, dict(leased.spec)
        costs = {k: (root / "costs" / v).read_bytes() for k, v in raw["costs"].items()}
        result = screening.run_screen(raw, (root / "screen" / f"{raw['batch']}.json").read_bytes(),
                                      (root / "datasets" / raw["dataset"]).read_bytes(), costs)  # fmt: skip
        digest = hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with _db(p["client"]).session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=digest, result=result)
        done += 1


def _drive(p: dict[str, Any], key: str, model: Any = None, rounds: int = 40) -> dict[str, Any]:
    lab = {"store": p["store"], "ev": p["ev"]}
    for _ in range(rounds):
        _tick(p, key)
        if model is not None:
            _ai(p, key, model)  # type: ignore[arg-type]
        _screen_worker(p)
        _rc._work(p["client"], lab, authorization="authorized_dev")
        if _state(p, key)["status"] in campaigns.TERMINAL:
            break
    return _state(p, key)


def test_local_research_runs_the_whole_lifecycle_without_any_ai_call(pilot: dict[str, Any]) -> None:
    p = pilot
    key = _start(p, _body(p))
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL, state["status"]
    assert not state.get("ai"), "local algorithmic research never queues an AI request"
    pop = state["population"]
    assert pop["phase"] == "complete" and pop["format"] == controller.EVOLUTION_FORMAT
    # OD-SF2-03: the partitions
    assert pop["partition"]["search"]["end"] == "2025-01-01T00:00:00Z" == pop["partition"]["selection"]["start"]
    with _db(p["client"]).session() as db:
        screens = list(db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen")))
        members = list(db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)))
        steps = list(db.scalars(select(EvolutionGeneration).where(EvolutionGeneration.campaign_key == key)
                                .order_by(EvolutionGeneration.id)))  # fmt: skip
        search = [j for j in screens if j.spec["purpose"] == "search"]
        looks = [j for j in screens if j.spec["purpose"] == "selection"]
        assert all(j.spec["window"]["end"] <= "2025-01-01T00:00:00Z" for j in search)
        assert len(looks) == 1 and looks[0].spec["window"]["start"] == "2025-01-01T00:00:00Z"
        # several generations, unique members, every member screened once
        gens = [s for s in steps if s.kind == "generation"]
        assert len(gens) >= 2 and len({m.member_key for m in members}) == len(members) > 0
        assert {m.origin for m in members} >= {"random"} and len({m.generation for m in members}) >= 2
        # the finalist freeze is recorded BEFORE the selection look, and the look holds only frozen finalists
        kinds = [s.kind for s in steps]
        if "selection" in kinds:
            assert kinds.index("finalists") < kinds.index("selection")
            frozen = {f["id"] for f in steps[kinds.index("finalists")].population}
            assert {x["id"] for x in steps[kinds.index("selection")].population} <= frozen
            assert len(frozen) <= 3
        # the selection outcome never feeds the population (no member is created after the freeze)
        assert max(m.generation for m in members) <= max(s.generation for s in gens)
        # screening is never evidence
        from maq_api.db.models import ResearchEvidence

        evidence_versions = set(db.scalars(select(ResearchEvidence.strategy_version)))
        assert not evidence_versions & {m.version_id for m in members if m.version_id not in
                                        {g["version"] for g in state.get("generated") or []}}  # fmt: skip
        # trial ledger: every screened hypothesis counted; the DSR accounting includes them (conservative)
        ledger = pop["ledger"]["counters"]
        assert ledger["screened"] + ledger["screen_errors"] == len(members)
        assert controller.global_burden(db) == len(members)
        acct = trial_ledger.accounting(db, {}, set())
        assert acct["components"]["evolution_screened_hypotheses"] == len(members)
        assert acct["n_sel"] >= len(members)
        registered = [g for g in state.get("generated") or [] if g["origin"] == controller.ORIGIN]
        for g in registered:  # the selected finalists enter the EXISTING formal evaluation
            row = db.get(FactoryStrategyVersion, g["version"])
            assert row is not None and str(row.source_file).startswith(f"evolution:{key}")
        assert len(registered) == len(pop["selection"]["registered"]) if pop.get("selection") else True
    import os

    if os.environ.get("SF2_PILOT_REPORT"):  # evidence for the implementation report (never needed by the assertions)
        Path(os.environ["SF2_PILOT_REPORT"]).write_text(json.dumps({
            "generations": len(gens), "members": len(members), "screen_jobs": len(search), "selection_jobs": len(looks),
            "niches": len({m.niche for m in members}), "feasible": sum(1 for m in members
                                                                     if (m.objectives or {}).get("feasible")),
            "origins": sorted({m.origin for m in members}), "ledger": ledger, "stop": pop.get("stop"),
            "finalists": len((pop.get("finalists") or {}).get("members") or []),
            "selection": {k: v for k, v in (pop.get("selection") or {}).items() if k != "looks"},
            "registered": len(registered), "campaign_status": state["status"],
            "outcome": (state.get("outcome") or {}).get("result"), "n_sel": acct["n_sel"]}, indent=1, default=str))
    if registered:
        planned = {pl.strategy_version for pl in campaigns.plan(_db(p["client"]).session(), state,
                                                                 p["store"].index())[0]}  # fmt: skip
        assert {g["version"] for g in registered} <= planned


def test_pause_resume_cancel_and_the_release_flag(pilot: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    p = pilot
    key = _start(p, _body(p))
    _tick(p, key)  # initialise
    _tick(p, key)  # submit generation 0
    with _db(p["client"]).session() as db:
        campaigns.act(db, p["actor"], key, "pause")
    before = _state(p, key)["population"]
    _tick(p, key)
    assert _state(p, key)["population"] == before  # paused: nothing moves
    with _db(p["client"]).session() as db:
        campaigns.act(db, p["actor"], key, "resume")
    _screen_worker(p)
    _tick(p, key)
    assert _state(p, key)["population"]["generation"] >= 1 or _state(p, key)["population"]["phase"] != "screening"
    _tick(p, key)
    queued = [x["job"] for x in _state(p, key)["population"]["pending"]]
    with _db(p["client"]).session() as db:
        campaigns.act(db, p["actor"], key, "cancel")
    with _db(p["client"]).session() as db:
        for sha in queued:
            job = db.scalars(select(ResearchJob).where(ResearchJob.spec_sha256 == sha)).first()
            assert job is not None and job.state == "failed" and job.error == "cancelled_by_campaign"
    monkeypatch.setattr(evolution_package, "LOCAL_EVOLUTION_RELEASED", False)
    with _db(p["client"]).session() as db, pytest.raises(Exception, match="not released"):
        campaigns.create(db, p["actor"], _body(p))


def test_hybrid_evolution_seeds_from_the_mocked_ai_generation(pilot: dict[str, Any]) -> None:
    p = pilot
    key = _start(p, _body(p, "hybrid_evolution", generations=2, max_evaluations=30))
    _tick(p, key)
    [req] = _state(p, key)["ai"]
    assert req["kind"] == "generate"
    model = FakeModel(answer(v3_proposal(), v3_proposal(indicators=["atr14", "adx14", "ema20"], entries=[
        {"side": "buy", "all": [{"op": "gt", "left": "adx14", "right": 25},
                                {"op": "gt", "left": "close", "right": "ema20"}]}],
        exits={"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 12})))  # fmt: skip
    state = _drive(p, key, model)
    assert model.calls == 1  # the seeds; no further paid call (max_iterations 0)
    with _db(p["client"]).session() as db:
        origins = {m.origin for m in db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key))}
    assert "ai_seed" in origins and state["population"]["ledger"]["counters"]["ai_generated"] >= 1


def test_the_partition_refuses_a_dataset_outside_the_development_span(pilot: dict[str, Any]) -> None:
    p = pilot
    p["store"].data["datasets"][p["dev"]] = {"spans": ["xauusd-histdata-d"]}  # reserved: never generator-visible
    key = _start(p, _body(p))
    _tick(p, key)
    pop = _state(p, key)["population"]
    assert pop["phase"] == "stopped" and "xauusd-factory-is" in pop["stop"]["detail"]
    with _db(p["client"]).session() as db:
        assert not list(db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen")))


def test_selected_finalists_enter_the_existing_formal_evaluation_and_cannot_be_promoted(
    pilot: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The selection rule forced open (test only) so that finalists reach the unchanged formal path: registered as
    generated versions (origin local_evolution), planned and backtested by the existing jobs, judged by the existing
    gates; a promotion request is refused without a recorded validation."""
    from maq_api.factory import promotion

    p = pilot
    monkeypatch.setattr(controller, "selection_passes", lambda entry, floor: entry.get("status") == "ok")
    key = _start(p, _body(p, generations=2, max_evaluations=24))
    state = _drive(p, key)
    pop = state["population"]
    registered = [g for g in state.get("generated") or [] if g["origin"] == controller.ORIGIN]
    assert registered and len(registered) == len(pop["selection"]["registered"]) <= 3
    assert pop["ledger"]["counters"]["formally_evaluated"] == len(registered)
    with _db(p["client"]).session() as db:
        backtests = [j for j in db.scalars(select(ResearchJob).where(ResearchJob.kind == "backtest"))
                     if j.spec["strategy_version"] in {g["version"] for g in registered}]  # fmt: skip
        assert backtests and all(j.state in ("succeeded", "failed") for j in backtests)
        version = registered[0]["version"]
        with pytest.raises(promotion.PromotionError) as refused:
            promotion._require_validation(db, version)
        assert refused.value.code == "validation_missing"
    assert state["status"] in campaigns.TERMINAL
    assert (state.get("outcome") or {}).get("result") in (campaigns.NO_CANDIDATE, campaigns.INCONCLUSIVE) or \
        (state.get("outcome") or {}).get("candidates") is not None  # fmt: skip
