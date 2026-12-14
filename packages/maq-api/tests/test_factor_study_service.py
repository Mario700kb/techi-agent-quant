"""AD-05 / AD-06: market factor studies in the Research Laboratory (service, routes, worker tick, trial ledger).
SYNTHETIC datasets only; no sandbox container (the tick's store and classifier are fakes)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import Operator, ResearchJob
from maq_api.research import datasets, factor_studies, trial_ledger
from maq_api.services import research_datasets as dsets
from research_engine import factors, runner
from tests.auth_support import PASSWORD, fresh_code

from .test_factor_study import export
from .ws_c_synthetic import schedule_times

API = "/api/v1/research/factor-studies"
COSTS = {"base": "b" * 64, "combined_stress": "c" * 64}


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def _ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def _datasets(client: TestClient) -> tuple[str, str]:
    a = export(schedule_times(datetime(2024, 3, 4, tzinfo=UTC), 3000), seed=1)
    b = export(schedule_times(datetime(2019, 3, 4, tzinfo=UTC), 3000), seed=2)
    with _ctx(client).database.session() as db:
        actor = db.scalars(select(Operator.id).where(Operator.username == "operator")).one()
        for raw in (a, b):
            dsets.register(db, str(actor), datasets.build(raw, source="synthetic-mt5", provenance="test"))
    return runner.sha256(a), runner.sha256(b)


def _body(client: TestClient, a: str, b: str, **over: Any) -> dict[str, Any]:
    return {"name": "FS-1 synthetic", "spans": [
        {"dataset": a, "costs": COSTS, "window": {"start": "2024-03-05T00:00:00+00:00", "end": "2024-03-20T00:00:00+00:00"}},
        {"dataset": b, "costs": COSTS, "window": {"start": "2019-03-05T00:00:00+00:00", "end": "2019-03-20T00:00:00+00:00"}}],
        **reauth(client), **over}  # fmt: skip


def test_the_api_constants_pin_the_engine_catalog_and_protocol() -> None:
    assert factors.catalog_sha256() == factor_studies.CATALOG_SHA256
    assert factor_studies.PROTOCOL == factors.PROTOCOL_DEFAULTS
    assert tuple(factors.FACTORS) == factor_studies.FACTORS and factor_studies.HORIZONS == factors.HORIZONS
    assert factor_studies.NSEL_CAP == 72 and factor_studies.BATCH_FORMAT == factors.BATCH_FORMAT
    assert {k: m for k, (m, _) in factors.FACTORS.items()} == factor_studies.MECHANISMS


def test_a_draft_counts_nothing_a_start_counts_every_look_and_the_cap_holds(client: TestClient) -> None:
    a, b = _datasets(client)
    view = client.get(API).json()
    assert view["budget"] == {**view["budget"], "cap": 72, "used": 0, "left": 72}
    assert {d["sha256"] for d in view["datasets"]} >= {a, b}
    created = client.post(API, json=_body(client, a, b))
    assert created.status_code == 201, created.text
    key = created.json()["key"]
    assert created.json()["status"] == "draft" and created.json()["looks"] == 72
    with _ctx(client).database.session() as db:
        before = trial_ledger.accounting(db, {}, set())
    assert before["components"]["factor_looks"] == 0
    started = client.post(f"{API}/{key}/actions", json={"action": "start", **reauth(client)})
    assert started.status_code == 201, started.text
    with _ctx(client).database.session() as db:
        after = trial_ledger.accounting(db, {}, set())
    assert after["n_sel"] == before["n_sel"] + 72 and after["n_raw"] == before["n_raw"] + 72
    assert after["components"]["factor_looks"] == 72 and after["status"] == "complete"
    second = client.post(API, json=_body(client, a, b, name="FS-1 again"))
    assert second.status_code == 422 and second.json()["error"] == "budget_exceeded"


def test_spans_must_be_d_registered_mt5_and_distinct(client: TestClient) -> None:
    a, b = _datasets(client)
    late = _body(client, a, b)
    late["spans"][0]["window"] = {"start": "2025-10-06T00:00:00+00:00", "end": "2025-10-20T00:00:00+00:00"}
    refused = client.post(API, json=late)
    assert refused.status_code == 422 and refused.json()["error"] == "span_refused"
    unknown = _body(client, "e" * 64, b)
    assert client.post(API, json=unknown).json()["error"] == "unknown_dataset"
    same = _body(client, a, b)
    same["spans"][1] = dict(same["spans"][0])
    assert client.post(API, json=same).json()["error"] == "invalid_spans"


class FakeStore:
    def __init__(self) -> None:
        self.batches: dict[str, bytes] = {}

    def ensure_factor_batch(self, sha: str, raw: bytes) -> None:
        assert runner.sha256(raw) == sha
        self.batches[sha] = raw


def test_the_worker_tick_submits_one_job_per_span_then_records_the_classification(client: TestClient) -> None:
    a, b = _datasets(client)
    key = client.post(API, json=_body(client, a, b)).json()["key"]
    client.post(f"{API}/{key}/actions", json={"action": "start", **reauth(client)})
    store = FakeStore()
    seen: dict[str, Any] = {}

    def classify(rows: dict[str, list[dict[str, Any]]], protocol: dict[str, Any]) -> dict[str, Any]:
        seen["rows"] = rows
        return {"factors": {"F02_london_orb_break": {"class": "REJECTED"}}, "rows_tested": 72}

    with _ctx(client).database.session() as db:
        assert factor_studies.tick(db, key, store=store, classify=classify) == ["submitted 2"]
    with _ctx(client).database.session() as db:
        assert factor_studies.tick(db, key, store=store, classify=classify) == []  # jobs still queued
        jobs_ = db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen")).all()
        assert len(jobs_) == 2 and all(j.spec["purpose"] == "factor_study" for j in jobs_)
        batch = store.batches[jobs_[0].spec["batch"]]
        assert factor_studies.BATCH_FORMAT.encode() in batch and factor_studies.CATALOG_SHA256.encode() in batch
        for j in jobs_:
            j.state, j.result = "succeeded", {"engine_sha256": "e" * 64, "factor_study": {
                "catalog_sha256": factor_studies.CATALOG_SHA256, "h1_bars": 600, "rows": [{"factor": "F02", "h": 1}]}}
    with _ctx(client).database.session() as db:
        assert factor_studies.tick(db, key, store=store, classify=classify) == ["finished"]
    detail = client.get(f"{API}/{key}").json()
    assert detail["status"] == "finished" and detail["results"]["complete"] is True
    assert detail["results"]["classification"]["factors"]["F02_london_orb_break"]["class"] == "REJECTED"
    assert len(seen["rows"]) == 2
    listing = client.get(API).json()["studies"]
    assert listing[0]["classes"] == {"F02_london_orb_break": "REJECTED"}


def test_a_cancelled_running_study_withdraws_queued_jobs_and_keeps_its_looks(client: TestClient) -> None:
    a, b = _datasets(client)
    key = client.post(API, json=_body(client, a, b)).json()["key"]
    client.post(f"{API}/{key}/actions", json={"action": "start", **reauth(client)})
    with _ctx(client).database.session() as db:
        factor_studies.tick(db, key, store=FakeStore(), classify=lambda r, p: {})
    cancelled = client.post(f"{API}/{key}/actions", json={"action": "cancel", **reauth(client)})
    assert cancelled.status_code == 201 and cancelled.json()["status"] == "cancelled"
    with _ctx(client).database.session() as db:
        states = {j.state for j in db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen"))}
        assert states == {"failed"}
        assert trial_ledger.accounting(db, {}, set())["components"]["factor_looks"] == 72  # started: counted for good
