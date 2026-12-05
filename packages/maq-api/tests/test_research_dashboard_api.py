"""UI-4 research dashboard API and the OD-10 promotion switch (SYNTHETIC fixtures only; no broker, no paid call)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.research import evidence, importer
from maq_api.research.importer import EvidenceStore
from tests.auth_support import PASSWORD, fresh_code

from .test_research_evidence import docker_bundle
from .test_research_windows_package import ALLOW, collection, package, seal

API = "/api/v1/research"


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@pytest.fixture
def allowlist(tmp_path: Path) -> Path:
    path = tmp_path / "ex5_allowlist.json"
    entries = [{"ex5_sha256": h, "name": "TechiScalpResearchEA.ex5", "role": "research", "source_rev": "synthetic",
                "compiler": {"metaeditor_build": 6328}, "recorded": "2026-12-01",
                "evidence": "synthetic test fixture", "rebuild_verified": False} for h in ALLOW]  # fmt: skip
    path.write_text(
        json.dumps({"format": "techi-ex5-allowlist/1", "note": "test", "entries": entries})
    )
    return path


@pytest.fixture
def lab(make_client: Any, tmp_path: Path, allowlist: Path) -> TestClient:
    client: TestClient = make_client(
        research_evidence_dir=tmp_path / "store", research_ex5_allowlist=allowlist
    )
    return client


def backtest(**change: Any) -> dict[str, Any]:
    return {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": "a" * 64, "dataset": "b" * 64,
            "cost_model": "c" * 64, "seed": 7,
            "window": {"start": "2024-01-02T00:00:00Z", "end": "2026-08-09T23:55:00Z"}, **change}  # fmt: skip


# ---------------------------------------------------------------------------- OD-10: promotion stays off
def test_promotion_approvals_and_transitions_are_disabled_by_default(client: TestClient) -> None:
    body = {"version_id": "a" * 64, "action": "mark_paper_eligible", "reason": "release check"}
    for path, payload in (
        ("/api/v1/factory/approvals", body),
        ("/api/v1/factory/approvals/1/decision", {"decision": "approved", "reason": "x" * 3, "evidence_sha256": "b" * 64}),
        (f"/api/v1/factory/lifecycle/{'a' * 64}", {"action": "mark_paper_eligible", "reason": "release check"}),
        (f"/api/v1/factory/lifecycle/{'a' * 64}", {"action": "mark_demo_eligible", "reason": "release check"}),
    ):  # fmt: skip
        response = client.post(path, json={**payload, **reauth(client)})
        assert response.status_code == 403 and response.json()["error"] == "promotion_disabled", (
            path,
            response.text,
        )
    overview = client.get(f"{API}/overview").json()
    assert overview["capabilities"]["promotion_enabled"] is False


# ---------------------------------------------------------------------------- jobs
def test_jobs_are_queued_once_and_refused_before_the_holdout(client: TestClient) -> None:
    created = client.post(f"{API}/jobs", json={"spec": backtest()})
    assert created.status_code == 201 and created.json()["state"] == "queued"
    again = client.post(f"{API}/jobs", json={"spec": backtest()})
    assert again.json()["id"] == created.json()["id"]
    late = client.post(f"{API}/jobs", json={"spec": backtest(window={"start": "2026-07-01T00:00:00Z",
                                                                       "end": "2026-08-11T00:00:00Z"})})  # fmt: skip
    assert late.status_code == 422 and late.json()["code"] == "holdout_refused"
    assert (
        client.post(f"{API}/jobs", json={"spec": {**backtest(), "command": "rm -rf /"}}).json()[
            "code"
        ]
        == "unknown_field"
    )
    listing = client.get(f"{API}/jobs").json()["jobs"]
    assert [j["id"] for j in listing] == [created.json()["id"]]
    assert client.get(f"{API}/jobs/{created.json()['id']}").json()["result"] is None
    assert client.get(f"{API}/overview").json()["jobs"]["queued"] == 1
    assert client.get(f"{API}/inputs").json() == {"configured": False, "strategies": [], "datasets": [],
                                                  "cost_models": []}  # fmt: skip


def test_registered_inputs_are_listed_by_name(make_client: Any, tmp_path: Path) -> None:
    store = tmp_path / "inputs"
    for folder in ("strategies", "datasets", "costs"):
        (store / folder).mkdir(parents=True)
    (store / "strategies" / f"{'d' * 64}.json").write_text(
        '{"strategy_id": "SF-T", "version_label": "0.1"}'
    )
    (store / "datasets" / ("e" * 64)).write_bytes(b"x")
    (store / "costs" / ("f" * 64)).write_bytes(b"y")
    (store / "datasets" / "notes.txt").write_text("ignored")
    data = make_client(research_store_dir=store).get(f"{API}/inputs").json()
    assert data["strategies"] == [{"sha256": "d" * 64, "strategy_id": "SF-T", "label": "0.1", "version": None,
                                   "timeframe": None, "status": None, "warmup_bars": None,
                                   # v03.9.4-rc3: organisation from existing records (an unregistered staged file)
                                   "category": "unregistered", "failed": False, "generator_ready": False,
                                   "parent": None}]  # fmt: skip
    assert data["datasets"] == ["e" * 64] and data["cost_models"] == ["f" * 64]


def test_inputs_carry_human_names_ranges_costs_and_boundaries(
    make_client: Any, tmp_path: Path
) -> None:
    """The dashboard selects by name; the request still carries only the immutable hashes."""
    store = tmp_path / "inputs"
    for folder in ("strategies", "datasets", "costs"):
        (store / folder).mkdir(parents=True)
    strategy = {"strategy_id": "SF-XAU-T", "version": "0.1", "timeframe": "M5", "status": "RESEARCH",
                "indicators": {"ema_fast": {"kind": "ema", "period": 20}, "atr": {"kind": "atr", "period": 50}}}  # fmt: skip
    (store / "strategies" / f"{'a' * 64}.json").write_text(json.dumps(strategy))
    head = ["# format=techi-thirdparty-bars/1", "# source=histdata", "# partition=2019-03", "# symbol=XAUUSD",
            "# timeframe=PERIOD_M1", "# clock_rule=techi-histdata-clock/1", "# first_bar=2019.03.01 00:00:00",
            "# last_bar=2019.03.29 20:59:00", "time,open", "2019.03.01 00:00:00,1,1"]  # fmt: skip
    (store / "datasets" / ("b" * 64)).write_text("\n".join(head))
    costs = {"format": "techi-research-costs/2", "cost_profile": {"key": "cp-0002", "version": 1},
             "scenario": {"id": "base"}, "execution": {"commission_per_lot_round_turn": {
                 "value": 0, "status": "provisional", "zero_reason": "standard_account_cost_in_spread"}}}  # fmt: skip
    (store / "costs" / ("c" * 64)).write_text(json.dumps(costs))
    (store / "index.json").write_text(
        json.dumps({"costs": {"c" * 64: {"name": "Standard (modeled)"}}})
    )
    data = make_client(research_store_dir=store).get(f"{API}/inputs").json()
    assert data["strategies"][0]["warmup_bars"] == 50 and data["strategies"][0]["timeframe"] == "M5"
    assert data["dataset_details"] == [{
        "sha256": "b" * 64, "symbol": "XAUUSD", "timeframe": "PERIOD_M1", "source": "histdata", "partition": "2019-03",
        "first_bar": "2019-03-01T00:00:00Z", "last_bar": "2019-03-29T20:59:00Z",
        "clock_rule": "techi-histdata-clock/1", "span_class": "D"}]  # fmt: skip
    detail = data["cost_details"][0]
    assert (detail["profile"], detail["scenario"], detail["name"]) == (
        "cp-0002",
        "base",
        "Standard (modeled)",
    )
    assert detail["commission_zero_reason"] == "standard_account_cost_in_spread"
    bounds = data["boundaries"]
    assert bounds["holdout_from"].startswith("2026-08-10")
    assert {s["id"] for s in bounds["spans"]} >= {"xauusd-histdata-d", "xauusd-holdout"}


# ---------------------------------------------------------------------------- imports and the native workflow
def test_import_needs_a_store_and_a_reauth(client: TestClient, lab: TestClient) -> None:
    body = {"filename": "bundle.zip", "content_b64": b64(docker_bundle())}
    assert client.post(f"{API}/evidence/import", json={**body, **reauth(client)}).status_code == 503
    assert lab.post(f"{API}/evidence/import", json=body).json()["error"] == "reauth_required"
    imported = lab.post(f"{API}/evidence/import", json={**body, **reauth(lab)})
    assert imported.status_code == 201 and imported.json()["source"] == "docker_engine"
    again = lab.post(f"{API}/evidence/import", json={**body, **reauth(lab)})
    assert again.status_code == 200 and again.json()["status"] == "unchanged"
    bad = lab.post(
        f"{API}/evidence/import",
        json={"filename": "x.zip", "content_b64": b64(b"not a zip"), **reauth(lab)},
    )
    assert bad.status_code == 422 and bad.json()["error"] == "refused"
    assert (
        lab.post(
            f"{API}/evidence/import", json={**body, "content_b64": "%%%", **reauth(lab)}
        ).status_code
        == 422
    )


def test_the_native_workflow_registers_seals_and_imports(lab: TestClient) -> None:
    pkg = package()
    registered = lab.post(
        f"{API}/packages", json={"filename": "p.zip", "content_b64": b64(pkg), **reauth(lab)}
    )
    assert registered.status_code == 201 and registered.json()["package_id"] == "ire4-synthetic-001"
    listed = lab.get(f"{API}/packages").json()["packages"]
    assert listed[0]["state"] == "awaiting_collection" and listed[0]["revision"] == 2
    coll = collection(pkg)
    sealed = lab.post(f"{API}/packages/ire4-synthetic-001/seal",
                      json={"filename": "c.zip", "content_b64": b64(coll), **reauth(lab)})  # fmt: skip
    assert sealed.status_code == 201, sealed.text
    body = sealed.json()
    assert body["source"] == "mt5_native_tester" and body["engineering_verdict"] == "PASS"
    assert body["promotion_eligible"] is False and body["seal"]["terminal_build"] == 4755
    resealed = lab.post(f"{API}/packages/ire4-synthetic-001/seal",
                        json={"filename": "c.zip", "content_b64": b64(coll), **reauth(lab)})  # fmt: skip
    assert (
        resealed.json()["status"] == "unchanged"
        and resealed.json()["evidence_id"] == body["evidence_id"]
    )
    assert lab.get(f"{API}/packages").json()["packages"][0]["state"] == "evidence_imported"
    unknown = lab.post(
        f"{API}/packages/nope/seal",
        json={"filename": "c.zip", "content_b64": b64(coll), **reauth(lab)},
    )
    assert unknown.json()["code"] == "unknown_package"


# ---------------------------------------------------------------------------- results
def test_equity_drawdown_and_comparison(lab: TestClient, tmp_path: Path) -> None:
    database = lab.app.state.context.database  # type: ignore[attr-defined]
    store = EvidenceStore(tmp_path / "store")
    pkg = package()
    with database.session() as s:
        importer.register_package(s, pkg, ex5_allowlist=ALLOW, store=store)
        native = importer.import_bundle(
            s, seal(collection(pkg), pkg)[0], store=store, ex5_allowlist=ALLOW
        ).key
        docker = importer.import_bundle(
            s, docker_bundle(), store=store, ex5_allowlist=frozenset()
        ).key
    curve = lab.get(f"{API}/evidence/{native}/equity").json()
    assert [p["equity"] for p in curve["points"]] == [38.1, 16.9]
    assert [p["drawdown"] for p in curve["points"]] == [0.0, -21.2] and curve[
        "max_drawdown"
    ] == 21.2
    compared = lab.get(f"{API}/compare", params={"ids": f"{native},{docker}"}).json()
    assert [i["source"] for i in compared["items"]] == ["mt5_native_tester", "docker_engine"]
    assert compared["items"][0]["statuses"] == {"engineering": "PASS", "financial": "positive",
                                                "qualification": "not_qualified", "eligibility": "native_reference",
                                                "learning_eligible": False, "promotion_eligible": False}  # fmt: skip
    assert "never equivalent" in compared["notice"]
    assert lab.get(f"{API}/compare", params={"ids": native}).status_code == 422
    assert lab.get(f"{API}/compare", params={"ids": f"{native},{'0' * 64}"}).status_code == 404
    assert lab.get(f"{API}/evidence/{'0' * 64}/equity").status_code == 404
    overview = lab.get(f"{API}/overview").json()
    assert overview["evidence"]["total"] == 2 and overview["packages"] == 1
    assert evidence.FORMAT == "techi-research-evidence/1"


def test_research_writes_need_their_permissions(make_client: Any) -> None:
    anonymous = make_client(authenticated=False)
    assert anonymous.get(f"{API}/overview").status_code == 401
    assert anonymous.post(f"{API}/jobs", json={"spec": backtest()}).status_code in {401, 403}
