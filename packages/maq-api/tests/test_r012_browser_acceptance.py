"""v03.19.3 Research 012 protocol: ISOLATED end-to-end browser acceptance (synthetic data; opt-in, never in CI).

Dashboard (the built web app in system Chrome) -> API (the real app over HTTP, password + TOTP, reauth) -> campaign
persistence -> orchestrator (the production worker's ``lifecycle_tick``) -> worker (``run_one``) -> sandbox (the
research-engine CONTAINER, network none) -> sealed evidence (``import_bundle``). Three arms (A price only, B regimes, C
regimes + the synthetic accepted feature file) are created and started in the browser under ONE pairing seed and
three different campaign keys.

    TECHI_BROWSER_ACCEPTANCE=1 TECHI_ACCEPTANCE_SANDBOX_IMAGE=<image> TECHI_PLAYWRIGHT_CORE=<.../playwright-core> \
    TECHI_ACCEPTANCE_OUT=<dir> uv run pytest packages/maq-api/tests/test_r012_browser_acceptance.py -s

The protocol's production data identities do not exist here: the frozen protocol is tested with the pilot's synthetic
template / dataset / costs (the evolution settings, seeds, floor, arms and budget are the frozen ones).
"""

from __future__ import annotations

import copy
import functools
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select

import maq_api.evolution as evolution_package
from maq_api.db.models import ResearchJob
from maq_api.factory import research_lab
from maq_api.research import campaigns, datasets, importer, protocols
from maq_api.security import totp
from maq_api.services import research_datasets
from research_engine import broker, runner

from . import test_research_campaigns as _rc
from .test_factory_mtf_campaign import _db, family_setup, snapshot
from .test_r012_protocol_hotfix import _feature_store, _members, _price_view
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA, thirdparty_bytes
from .test_research_rc2_corrective import _icm
from .test_sf2_pilot_e2e import Store, _body

pytestmark = pytest.mark.skipif(os.environ.get("TECHI_BROWSER_ACCEPTANCE") != "1",
                                reason="isolated browser acceptance: opt-in (TECHI_BROWSER_ACCEPTANCE=1)")  # fmt: skip

ROOT = Path(__file__).resolve().parents[3]
PORT = 18765
DIST = ROOT / "dashboard" / "dist"
SCRIPT = Path(__file__).parent / "browser" / "r012_wizard.cjs"
ARMS = [{"name": "R012 acceptance A price only", "information": "price_only", "seed": 12001},
        {"name": "R012 acceptance B regimes", "information": "price_regimes", "seed": 12001},
        {"name": "R012 acceptance C external", "information": "price_regimes_external", "seed": 12001}]  # fmt: skip


def _worker_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "research_worker", ROOT / "deploy" / "research-worker" / "research_worker.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def acceptance(
    make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    store_root = tmp_path / "store"
    serve = functools.partial(make_client, allowed_hosts=("testserver", "localhost", "127.0.0.1"), port=PORT,
                              static_dir=DIST, research_store_dir=store_root)  # fmt: skip
    client, _m5, m15, _data, _ = family_setup(serve)
    snapshot(client, m15, _data, "M15")
    actor = _rc._actor(client)
    store = Store(store_root)
    dev = _icm(n=24000, end=datetime(2025, 2, 27, 20, 0, tzinfo=UTC))
    with _db(client).session() as db:
        manifest = datasets.build(
            dev, source="synthetic", provenance="test", timezone_rule="fixed_+02"
        )
        research_datasets.register(db, actor, manifest)
    (store.root / "datasets" / manifest["sha256"]).write_bytes(dev)
    store.data["datasets"][manifest["sha256"]] = {"spans": ["xauusd-factory-is"]}
    # a SYNTHETIC third-party D robustness source under the reserved partition key (the production protocol names one)
    rob = thirdparty_bytes(datetime(2019, 3, 4, tzinfo=UTC), n=90000, minutes=1, seed=12)
    with _db(client).session() as db:
        rob_manifest = datasets.build(
            rob, source="synthetic", provenance="test", timezone_rule="fixed_utc"
        )
        research_datasets.register(db, actor, rob_manifest)
    (store.root / "datasets" / rob_manifest["sha256"]).write_bytes(rob)
    store.data["datasets"][rob_manifest["sha256"]] = {
        "partition": campaigns.DEFAULT_ROBUSTNESS_PARTITION
    }
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", True)
    monkeypatch.setattr(evolution_package, "LOCAL_EVOLUTION_RELEASED", True)
    p = {"rob": rob_manifest["sha256"], "client": client, "m15": m15, "actor": actor, "store": store, "dev": manifest["sha256"],
         "ev": importer.EvidenceStore(tmp_path / "evidence")}  # fmt: skip
    _feature_store(p)
    (store_root / "index.json").write_text(json.dumps(store.data), encoding="utf-8")
    # the frozen protocol with the pilot's synthetic data identities (everything else frozen)
    proto = copy.deepcopy(protocols.PROTOCOLS[protocols.R012_V4])
    base = _body(p)
    proto["campaign"].update(style=None, templates=base["generation"]["templates"],
                             development=dict(base["development"]),
                             robustness={"enabled": True, "dataset": rob_manifest["sha256"]},
                             limits={"max_generated": 5, "max_ai_usd": 0.0, "max_iterations": 0})  # fmt: skip
    monkeypatch.setitem(protocols.PROTOCOLS, protocols.R012_V4, proto)
    return p


def _browser(mode: str, cfg: dict[str, Any], out: Path) -> dict[str, Any]:
    path = out / f"browser_{mode}.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    done = subprocess.run(["node", str(SCRIPT), mode, str(path)], capture_output=True, text=True, timeout=900,
                          env={**os.environ}, check=False)  # fmt: skip
    (out / f"browser_{mode}.log").write_text(
        done.stdout + "\n--- stderr\n" + done.stderr, encoding="utf-8"
    )
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    path.unlink()  # the config holds the synthetic test secret: never kept with the evidence
    return result


def test_three_paired_arms_through_the_browser_api_worker_and_sandbox(
    acceptance: dict[str, Any],
) -> None:
    p = acceptance
    out = Path(os.environ.get("TECHI_ACCEPTANCE_OUT", "/tmp/r012-acceptance"))
    out.mkdir(parents=True, exist_ok=True)
    image = os.environ["TECHI_ACCEPTANCE_SANDBOX_IMAGE"]
    app = p["client"].app
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=PORT, lifespan="off", log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.1)
    operator = p["client"].operator
    cfg = {"base": f"http://localhost:{PORT}", "username": operator.username, "password": operator.password,
           "secret_b32": totp.b32(operator.secret), "last_step": totp.current_step(), "out": str(out / "screenshots"),
           "arms": ARMS}  # fmt: skip
    report: dict[str, Any] = {"image": image, "started_at": datetime.now(UTC).isoformat()}
    try:
        created = _browser("create", cfg, out)
        keys = created["keys"]
        report["browser_create"] = {k: v for k, v in created.items() if k != "last_step"}
        assert created["refused_create_disabled"] and created["refused_problem_shown"]
        assert len(set(keys)) == 3
        # the saved configurations: exactly what the wizard showed, nothing substituted
        with _db(p["client"]).session() as db:
            saved = {k: campaigns.latest(db, k)[1] for k in keys}
        for arm, key in zip(ARMS, keys, strict=True):
            evo = saved[key]["generation"]["evolution"]
            assert evo["pairing_seed"] == 12001 and evo["eligibility_floor"] == 780
            assert evo["protocol"] == protocols.R012_V4 and saved[key]["seed"] == 1
            assert (evo.get("information") or "price_only") == arm["information"]
            assert saved[key]["status"] == "running"
        report["saved"] = {k: {"evolution": saved[k]["generation"]["evolution"], "seed": saved[k]["seed"],
                               "status": saved[k]["status"]} for k in keys}  # fmt: skip
        # the production worker: orchestrator ticks and sandbox containers until every arm is finished
        worker = _worker_module()
        database = p["client"].app.state.context.database
        outbox = out / "outbox"
        outbox.mkdir(exist_ok=True)
        started, containers = time.monotonic(), 0
        for _ in range(400):
            worker.lifecycle_tick(database, p["store"].root)
            while worker.run_one(database, p["store"].root, "acceptance-worker", image, broker.DEFAULT_LIMITS, outbox,
                                 p["ev"], None, resources=lambda: True, admission=lambda _mb: True):  # fmt: skip
                containers += 1
            with _db(p["client"]).session() as db:
                states = {k: campaigns.latest(db, k)[1]["status"] for k in keys}
            if all(s in campaigns.TERMINAL for s in states.values()):
                break
        report["worker"] = {
            "containers": containers,
            "seconds": round(time.monotonic() - started, 1),
            "states": states,
        }
        assert all(s in campaigns.TERMINAL for s in states.values()), states
        with _db(p["client"]).session() as db:
            final = {k: campaigns.latest(db, k)[1] for k in keys}
            jobs_rows = list(db.scalars(select(ResearchJob)))
        pops = {k: final[k]["population"] for k in keys}
        assert (
            len({pop["seed"] for pop in pops.values()}) == 1
        )  # one stream seed for three campaign keys
        assert len({pop["edge"]["bank"] for pop in pops.values()}) == 1
        assert all(pop["randomness"]["pairing_seed"] == 12001 for pop in pops.values())
        gen0 = {k: [_price_view(r.spec) for r in _members(p, k) if r.generation == 0] for k in keys}
        assert gen0[keys[0]] and gen0[keys[0]] == gen0[keys[1]] == gen0[keys[2]]
        for k in keys:
            assert all(r.spec.get("min_history_bars") == 780 for r in _members(p, k))
        screen = [j for j in jobs_rows if j.kind == "screen"]
        backtests = [j for j in jobs_rows if j.kind == "backtest"]
        assert screen and all(j.state == "succeeded" for j in screen)
        assert any(
            j.spec.get("features") for j in screen
        )  # arm C screened with the staged feature file
        report["jobs"] = {"screen": len(screen), "backtest": len(backtests),
                          "backtest_succeeded": sum(1 for j in backtests if j.state == "succeeded"),
                          "screen_with_features": sum(1 for j in screen if j.spec.get("features"))}  # fmt: skip
        report["populations"] = {k: {"stream_seed": pops[k]["seed"], "bank": pops[k]["edge"]["bank"],
                                     "randomness": pops[k]["randomness"], "outcome": pops[k].get("outcome"),
                                     "generation": pops[k].get("generation"), "stop": pops[k].get("stop"),
                                     "information": (pops[k]["config"] or {}).get("information"),
                                     "gen0_members": len(gen0[k])} for k in keys}  # fmt: skip
        report["evidence"] = {"imported": sorted(x.name for x in p["ev"].root.rglob("*") if x.is_file())[:50]
                              if hasattr(p["ev"], "root") else None,
                              "outbox_left": sorted(x.name for x in outbox.iterdir())}  # fmt: skip
        report["outcomes"] = {k: (final[k].get("outcome") or {}).get("result") for k in keys}
        # the browser again: the saved configuration and the effective randomness in the campaign details
        inspected = _browser(
            "inspect", {**cfg, "last_step": created["last_step"], "keys": keys}, out
        )
        report["browser_inspect"] = {k: v for k, v in inspected.items() if k != "last_step"}
        for k in keys:
            text = inspected["randomness_text"][k]
            assert (
                "paired" in text and "12001" in text and "780" in text and pops[k]["seed"] in text
            )
        assert "Local algorithmic research" in inspected["list_text"]
        assert "AI generation" not in inspected["list_text"]
        report["verdict"] = "PASS"
    finally:
        report.setdefault("verdict", "FAIL")
        report["finished_at"] = datetime.now(UTC).isoformat()
        (out / "acceptance_report.json").write_text(
            json.dumps(report, indent=2, default=str), encoding="utf-8"
        )
        server.should_exit = True
        thread.join(timeout=10)
        print(json.dumps({"verdict": report["verdict"]}), file=sys.stderr)


def test_the_formal_stage_reaches_sealed_evidence_through_the_sandbox(acceptance: dict[str, Any],
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """The formal branch of the same path: finalist registration -> formal backtest jobs -> sandbox containers ->
    evidence bundles imported. Synthetic data carry no edge, so the ECONOMIC finalist rule and the one selection look
    are bypassed HERE ONLY (test-only plumbing; never a production path) to make the formal stage run."""
    from maq_api.db.models import ResearchEvidence
    from maq_api.evolution import controller

    p = acceptance
    out = Path(os.environ.get("TECHI_ACCEPTANCE_OUT", "/tmp/r012-acceptance"))
    out.mkdir(parents=True, exist_ok=True)
    image = os.environ["TECHI_ACCEPTANCE_SANDBOX_IMAGE"]
    monkeypatch.setattr(controller, "finalist_eligible", lambda row: row.status == "screened")
    monkeypatch.setattr(controller, "selection_passes", lambda *_a, **_k: True)
    body = _body(p, population=25, generations=5, max_evaluations=125, finalists=5, mutation_rate=0.6,
                 crossover_rate=0.3, immigrants=0.15, niche_cap=0.25, batch_size=100, min_trades=40, patience=3,
                 max_hours=2, fitness="techi-sf2-fitness/2", research_schema="techi-sf22-research/1",
                 mechanisms={"families": list(protocols.SIX_FAMILIES), "direction": "any", "session_ranges": False},
                 eligibility_floor=780, pairing_seed=12002, protocol=protocols.R012_V4)  # fmt: skip
    body["robustness"] = {"enabled": True, "dataset": p["rob"], "acknowledge_unavailable": True}
    body["limits"] = {"max_generated": 5, "max_iterations": 0, "max_backtests": 20, "max_duration_hours": 24,
                      "max_ai_usd": 0.0}  # fmt: skip
    body["name"] = "R012 acceptance formal stage A 12002"
    with _db(p["client"]).session() as db:
        key = str(campaigns.create(db, p["actor"], body)["key"])
        campaigns.act(db, p["actor"], key, "start")
    worker = _worker_module()
    database = p["client"].app.state.context.database
    outbox = out / "outbox_formal"
    outbox.mkdir(exist_ok=True)
    containers = 0
    for _ in range(400):
        worker.lifecycle_tick(database, p["store"].root)
        while worker.run_one(database, p["store"].root, "acceptance-worker", image, broker.DEFAULT_LIMITS, outbox,
                             p["ev"], None, resources=lambda: True, admission=lambda _mb: True):  # fmt: skip
            containers += 1
        with _db(p["client"]).session() as db:
            state = campaigns.latest(db, key)[1]
        if state["status"] in campaigns.TERMINAL:
            break
    with _db(p["client"]).session() as db:
        backtests = list(db.scalars(select(ResearchJob).where(ResearchJob.kind == "backtest")))
        evidence = list(db.scalars(select(ResearchEvidence)))
        specs = [j.spec for j in backtests]
    report = {"key": key, "status": state["status"], "containers": containers,
              "registered": len(state.get("generated") or []),
              "backtests": len(backtests), "backtests_succeeded": sum(1 for j in backtests if j.state == "succeeded"),
              "evidence_records": len(evidence), "outbox_left": sorted(x.name for x in outbox.iterdir()),
              "outcome": (state.get("outcome") or {}).get("result"),
              "evaluation": (state.get("outcome") or {}).get("evaluation"),
              "randomness": state["population"].get("randomness"),
              "bypassed_for_plumbing_only": ["controller.finalist_eligible", "controller.selection_passes"]}  # fmt: skip
    (out / "formal_stage_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    assert state["status"] in campaigns.TERMINAL
    assert report["registered"] >= 1 and backtests and all(j.state == "succeeded" for j in backtests)
    assert len(evidence) >= len(backtests) and not report["outbox_left"]  # every run sealed and imported
    assert state["population"]["randomness"]["pairing_seed"] == 12002
    assert all(s.get("dataset") for s in specs)
