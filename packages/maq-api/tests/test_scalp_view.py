"""P1 (2026-12-21): the read-only view of the preregistered scalping study (``GET /research/scalp-study``).

SYNTHETIC jobs and evidence only: no backtest runs, no evaluation, no bootstrap. The study's jobs are ordinary
``backtest`` research jobs queued with ``scalp_study.plan`` + ``jobs.submit`` (as ``maq-api research-scalp submit``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from maq_api.db.models import DashboardSetting, ResearchJob
from maq_api.db.session import Database
from maq_api.permissions import ROUTE_PERMISSIONS, Permission
from maq_api.research import executions, jobs, scalp_study, scalp_view

from .native_acceptance_support import evidence_row
from .test_db_pool import nested_by_route
from .test_migrations_roundtrip import postgres_guard, reset_postgres

API = "/api/v1/research/scalp-study"
POSTGRES = os.environ.get("MAQ_TEST_POSTGRES_URL", "")
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
DATASET = "d" * 64
#: one distinct cost file per preregistered scenario (content-addressed in the research input store)
COSTS = {scenario: f"{i:x}".rjust(64, "c") for i, scenario in enumerate(scalp_study.SCENARIOS.values())}


def make_store(root: Path) -> Path:
    for folder in ("datasets", "costs", "strategies"):
        (root / folder).mkdir(parents=True)
    (root / "datasets" / DATASET).write_text("# source=histdata\n# symbol=XAUUSD\n# timeframe=PERIOD_M1\ntime,open\n")
    for scenario, sha in COSTS.items():
        doc = {"format": "techi-research-costs/2", "cost_profile": {"key": "cp-raw", "version": 2},
               "scenario": {"id": scenario}}  # fmt: skip
        (root / "costs" / sha).write_text(json.dumps(doc))
    (root / "index.json").write_text(json.dumps({"datasets": {DATASET: {
        "first_utc": "2018-01-01T00:00:00+00:00", "last_utc": "2019-12-31T23:59:00+00:00", "class": "D",
        "partition": "2018-2019"}}}))  # fmt: skip
    return root


def seed(session: Any, now: datetime) -> dict[str, Any]:
    """The 90 development jobs: 3 succeeded and 1 failed (10 min apart), 2 running, 1 with an expired lease, the
    rest queued; plus one unrelated job (filtered out) that holds a lease."""
    planned = scalp_study.plan("development", DATASET, COSTS)
    rows = [jobs.submit(session, p.spec, operator_id=None, now=now - timedelta(hours=2)) for p in planned]
    first = now - timedelta(minutes=45)
    for i, row in enumerate(rows[:4]):
        row.state = "failed" if i == 3 else "succeeded"
        row.lease_owner = "worker-1"
        row.attempts = 1
        row.finished_at = first + timedelta(minutes=10 * i)
        row.lease_expires_at = row.finished_at - timedelta(minutes=5) + jobs.LEASE  # ran for 5 minutes
        if i == 3:
            row.error = "sandbox exited 137 (memory)"
        else:
            row.result = {"large": "x" * 1000}
            row.result_sha256 = "e" * 64
    for row in rows[4:6]:
        row.state, row.lease_owner, row.attempts = "leased", "worker-1-s1", 1
        row.lease_expires_at = now + jobs.LEASE - timedelta(minutes=3)
    stale = rows[6]
    stale.state, stale.lease_owner, stale.lease_expires_at = "leased", "worker-1", now - timedelta(minutes=1)
    other = jobs.submit(session, {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": "a" * 64,
                                  "dataset": DATASET, "cost_model": COSTS["base"], "seed": 1,
                                  "window": scalp_study.window("development")}, operator_id=None)  # fmt: skip
    other.state, other.lease_owner, other.lease_expires_at = "leased", "worker-2", now + timedelta(minutes=20)
    session.flush()
    for i, row in enumerate(rows[:3]):
        ev = evidence_row(f"{i + 1:x}".rjust(64, "9"), row.spec["strategy_version"], "docker_engine", net=-12.5 + i,
                          trades=40 + i, drawdown=30.0, ex5=None, imported_at=now - timedelta(minutes=30),
                          session=session)  # fmt: skip
        ev.job_spec_sha256 = row.spec_sha256
        ev.financial_verdict = "negative"
        session.add(ev)
    session.add(DashboardSetting(key=executions.LIVE_KEY, value={
        "name": f"techi-research-{rows[4].id[:12]}-n1", "kind": "backtest", "sampled_at": now.isoformat(),
        "memory_current_bytes": 512 * 2**20, "memory_peak_bytes": 700 * 2**20, "cpu_usec": 9_000_000,
        "memory_limit_bytes": 2 * 2**30, "cpus": 1.0}))  # fmt: skip
    session.flush()
    return {"rows": rows, "planned": planned, "other": other}


@pytest.fixture(params=["sqlite", "postgresql"])
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    if request.param == "postgresql":
        if not POSTGRES:
            pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test)")
        reset_postgres(postgres_guard(POSTGRES))
    database = Database(POSTGRES if request.param == "postgresql" else f"sqlite:///{tmp_path / 's.db'}")
    database.upgrade()
    yield database
    database.dispose()


@pytest.fixture(autouse=True)
def _fresh_scenarios() -> Iterator[None]:
    scalp_view._SCENARIO_BY_COST.clear()
    yield
    scalp_view._SCENARIO_BY_COST.clear()


def test_counts_progress_parallel_and_eta_projection(db: Database, tmp_path: Path) -> None:
    store = make_store(tmp_path / "inputs")
    with db.session() as session:
        seeded = seed(session, NOW)
        cost = lambda sha: {"profile": "cp-raw", "profile_version": 2,  # noqa: E731
                            "scenario": json.loads((store / "costs" / sha).read_text())["scenario"]["id"]}  # fmt: skip
        body = scalp_view.view(session, describe_cost=cost, describe_dataset=lambda sha: {"sha256": sha}, now=NOW)
    dev, robust = body["stages"]
    assert dev["planned"] == 90 and dev["submitted"] == 90 and dev["status"] == "in_progress"
    assert dev["counts"] == {"queued": 83, "leased": 3, "succeeded": 3, "failed": 1, "stale": 1}
    assert dev["finished"] == 4 and dev["running"] == 2 and dev["progress_pct"] == pytest.approx(4.4)
    assert robust["status"] == "not_submitted" and robust["planned"] is None and robust["progress_pct"] is None
    assert body["status"] == "running" and body["current_stage"] == "development"
    assert body["parallel"] == {"study_running": 2, "all_running": 3, "stale_leases": 1}
    eta = body["eta_projection"]
    # 4 finished, 10 minutes apart: 3 intervals in 30 minutes = 6 per hour; 86 remaining -> 14.33 h
    assert eta["kind"] == "projection" and eta["remaining"] == 86 and eta["rate_per_hour"] == 6.0
    assert eta["seconds_remaining"] == 86 * 600
    assert body["decision"]["status"] == "pending" and "not a decision" in body["decision"]["note"]
    assert body["study"]["prereg_sha256"] == scalp_study.PREREG_SHA256 and body["study"]["is_campaign"] is False
    assert len(body["rows"]) == 90  # the unrelated job is not listed
    assert seeded["other"].id not in {r["job_id"] for r in body["rows"]}
    by_job = {r["job_id"]: r for r in body["rows"]}
    first, failed = by_job[seeded["rows"][0].id], by_job[seeded["rows"][3].id]
    assert (first["variant"], first["scenario"], first["stage"], first["state"]) == ("B0", "base", "development",
                                                                                     "completed")  # fmt: skip
    assert first["evidence_id"] and first["trades"] == 40 and first["net"] == -12.5
    assert first["financial_verdict"] == "negative" and first["run_seconds"] == 300.0
    assert failed["state"] == "failed" and failed["error"] == "sandbox exited 137 (memory)"
    assert failed["evidence_id"] is None and failed["net"] is None
    assert by_job[seeded["rows"][6].id]["state"] == "stale"
    assert body["resources"] == [{
        "job_id": seeded["rows"][4].id, "variant": "B0", "scenario": seeded["planned"][4].scenario,
        "memory_current_bytes": 512 * 2**20, "memory_peak_bytes": 700 * 2**20, "memory_limit_bytes": 2 * 2**30,
        "cpu_usec": 9_000_000, "cpus": 1.0, "sampled_at": NOW.isoformat(), "live": True, "stale": False}]  # fmt: skip
    assert body["cost_profiles"] == [{"profile": "cp-raw", "version": 2}]
    assert body["datasets"] == [{"sha256": DATASET, "stages": ["development"], "detail": {"sha256": DATASET}}]
    assert {c["scenario"] for c in body["cost_models"]} == set(scalp_study.SCENARIOS.values())


def test_eta_is_null_below_three_finished_jobs(db: Database) -> None:
    with db.session() as session:
        planned = scalp_study.plan("development", DATASET, COSTS)
        rows = [jobs.submit(session, p.spec, operator_id=None) for p in planned]
        for i, row in enumerate(rows[:2]):
            row.state, row.finished_at = "succeeded", NOW - timedelta(minutes=10 * i)
        session.flush()
        body = scalp_view.view(session, now=NOW)
    assert body["eta_projection"] is None and body["status"] == "queued"
    assert body["stages"][0]["finished"] == 2
    assert {r["scenario"] for r in body["rows"]} == {None}  # no input store: the scenario is not guessed


def test_no_study_job_is_not_submitted(db: Database) -> None:
    with db.session() as session:
        body = scalp_view.view(session, now=NOW)
    assert body["status"] == "not_submitted" and body["rows"] == [] and body["eta_projection"] is None
    assert body["stages"][0]["planned"] == 90 and body["stages"][0]["progress_pct"] == 0.0
    assert body["parallel"]["study_running"] == 0 and body["resources"] is None


def test_the_result_column_is_never_loaded(db: Database) -> None:
    statements: list[str] = []

    def capture(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    with db.session() as session:
        seed(session, NOW)
        session.commit()
    event.listen(db.engine, "before_cursor_execute", capture)
    try:
        with db.session() as session:
            scalp_view.view(session, now=NOW)
    finally:
        event.remove(db.engine, "before_cursor_execute", capture)
    job_selects = [s for s in statements if "FROM research_jobs" in s]
    assert job_selects, statements
    assert not [s for s in job_selects if "research_jobs.result," in s or "research_jobs.result " in s
                or s.rstrip().endswith("research_jobs.result")]  # fmt: skip


def test_the_route_is_read_only_classified_and_needs_a_session(make_client: Any, tmp_path: Path) -> None:
    assert ROUTE_PERMISSIONS[("GET", API)] is Permission.READ
    anonymous = make_client(authenticated=False)
    assert anonymous.get(API).status_code == 401


def test_the_route_serves_the_study_with_store_labels_and_one_connection(make_client: Any, tmp_path: Path) -> None:
    store = make_store(tmp_path / "inputs")
    client: TestClient = make_client(research_store_dir=store)
    database = client.app.state.context.database  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    with database.session() as session:
        seeded = seed(session, now)
        session.commit()
    response = client.get(API)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert body["format"] == scalp_view.FORMAT and body["status"] == "running"
    assert body["stages"][0]["counts"]["succeeded"] == 3 and body["parallel"]["study_running"] == 2
    assert body["eta_projection"]["kind"] == "projection"
    by_job = {r["job_id"]: r for r in body["rows"]}
    for planned, row in zip(seeded["planned"], seeded["rows"], strict=True):
        assert by_job[row.id]["variant"] == planned.variant and by_job[row.id]["scenario"] == planned.scenario
    costs = {c["sha256"]: c["detail"] for c in body["cost_models"]}
    assert costs[COSTS["base"]]["profile"] == "cp-raw" and costs[COSTS["base"]]["scenario"] == "base"
    assert body["datasets"][0]["detail"]["span_class"] == "D"
    assert nested_by_route(client, ["research/scalp-study"]) == {}  # AQ #16: never a second pooled connection
    with database.session() as session:  # GET has no side effect
        assert session.scalar(select(ResearchJob.state).where(ResearchJob.id == seeded["rows"][10].id)) == "queued"


def test_monitor_titles_name_the_study_and_the_wait_reason_counts_leases(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAQ_RESEARCH_STORE_DIR", str(make_store(tmp_path / "inputs")))
    with db.session() as session:
        seeded = seed(session, NOW)
        body = executions.monitor(session, now=NOW)
    items = {i["ref"]: i for i in body["items"] if i["type"] == "backtest_job"}
    queued = items[seeded["rows"][10].id]
    planned = seeded["planned"][10]
    assert queued["title"].endswith(f"scalp study {planned.variant} · {planned.scenario} · development")
    # two study jobs and the unrelated one hold live leases: three sandboxes, never "one sandbox at a time"
    assert queued["wait_reason"] == (
        "waiting for the research worker (3 sandboxes running in parallel; slot and memory admission)"
    )
    assert "scalp study" not in items[seeded["other"].id]["title"]


def test_wait_reason_wording() -> None:
    assert "no sandbox running" in executions.wait_reason(0)
    assert "1 sandbox running" in executions.wait_reason(1)
    assert "one sandbox at a time" not in executions.wait_reason(4)


def test_a_failed_job_is_never_shown_as_finished_and_a_pause_gives_no_projection(db: Database) -> None:
    with db.session() as session:
        rows = [jobs.submit(session, p.spec, operator_id=None) for p in scalp_study.plan("development", DATASET, COSTS)]
        for i, row in enumerate(rows):
            row.state, row.finished_at = "succeeded", NOW - timedelta(days=2, minutes=i)
        session.flush()
        assert scalp_view.view(session, now=NOW)["status"] == "finished"
        rows[5].state, rows[5].error = "failed", "synthetic"
        session.flush()
        body = scalp_view.view(session, now=NOW)
        assert body["status"] == "incomplete" and body["stages"][0]["status"] == "incomplete"
        assert body["progress_pct"] == 100.0 and body["eta_projection"] is None
        rows[5].state = "succeeded"
        # the second stage: its projection never uses the first stage's rate or the days between them
        second = [jobs.submit(session, {**p.spec, "window": scalp_study.window("robustness")}, operator_id=None)
                  for p in scalp_study.plan("development", DATASET, COSTS)[:10]]  # fmt: skip
        second[0].state, second[0].finished_at = "succeeded", NOW - timedelta(minutes=10)
        session.flush()
        body = scalp_view.view(session, now=NOW)
        assert body["current_stage"] == "robustness" and body["eta_projection"] is None
        assert body["decision"]["status"] == "robustness_pending" and body["status"] == "queued"
        for i in (1, 2):
            second[i].state, second[i].finished_at = "succeeded", NOW - timedelta(minutes=10 - 5 * i)
        session.flush()
        eta = scalp_view.view(session, now=NOW)["eta_projection"]
        assert eta["remaining"] == 7 and eta["finished_used"] == 3 and eta["rate_per_hour"] == 12.0
