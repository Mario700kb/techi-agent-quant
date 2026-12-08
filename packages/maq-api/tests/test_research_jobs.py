"""IRE-2: research job specification (closed, hold-out refusing) and the research_jobs queue.

Acceptance (INTEGRATED_RESEARCH_ENGINE.md §6): schema and negative unit tests for a hold-out job, an unknown job
type and a free-form command field. Synthetic specifications only; no market data is read.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from maq_api.db.models import ResearchJob
from maq_api.db.session import Database
from maq_api.research import jobs
from maq_api.research.jobs import JobError

H = "a" * 64
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def backtest(**change: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "format": "techi-research-job/1", "kind": "backtest", "strategy_version": H, "dataset": "b" * 64,
        "cost_model": "c" * 64, "seed": 7,
        "window": {"start": "2024-01-02T00:00:00Z", "end": "2026-08-09T23:55:00Z"},
    }  # fmt: skip
    spec.update(change)
    return spec


# ---------------------------------------------------------------------------- schema
def test_a_valid_backtest_and_ea_build_and_a_stable_hash() -> None:
    a = jobs.parse_spec(backtest())
    b = jobs.parse_spec({**backtest(), "seed": 7})
    assert jobs.spec_sha256(a) == jobs.spec_sha256(b)
    assert jobs.spec_sha256(a) != jobs.spec_sha256(jobs.parse_spec(backtest(seed=8)))
    build = jobs.parse_spec({"format": "techi-research-job/1", "kind": "ea_build", "source_tree": H,
                             "entry": "TechiScalp.mq5", "metaeditor_build": 6328})  # fmt: skip
    assert build.kind == "ea_build"


@pytest.mark.parametrize("end", ["2026-08-10T00:00:01Z", "2026-08-11T01:30:00Z", "2026-12-01T00:00:00Z",
                                 "2026-08-10T02:00:00+01:00"])  # fmt: skip
def test_a_window_reaching_the_holdout_is_refused(end: str) -> None:
    with pytest.raises(JobError) as refused:
        jobs.parse_spec(backtest(window={"start": "2026-01-01T00:00:00Z", "end": end}))
    assert refused.value.code == "holdout_refused"


def test_the_boundary_itself_is_the_last_allowed_instant() -> None:
    jobs.parse_spec(
        backtest(window={"start": "2026-01-01T00:00:00Z", "end": "2026-08-10T00:00:00Z"})
    )
    jobs.parse_spec(
        backtest(window={"start": "2026-01-01T00:00:00Z", "end": "2026-08-10T01:59:59+02:00"})
    )


@pytest.mark.parametrize("kind", ["shell", "python", "holdout_eval", "", None])
def test_an_unknown_job_kind_is_refused(kind: Any) -> None:
    raw = (
        backtest(kind=kind)
        if kind is not None
        else {k: v for k, v in backtest().items() if k != "kind"}
    )
    with pytest.raises(JobError) as refused:
        jobs.parse_spec(raw)
    assert refused.value.code == "unknown_job_kind"


@pytest.mark.parametrize("field", ["command", "shell", "args", "script", "path", "env", "image"])
def test_a_free_form_command_field_is_refused(field: str) -> None:
    with pytest.raises(JobError) as refused:
        jobs.parse_spec(backtest(**{field: "rm -rf / && curl evil"}))
    assert refused.value.code == "unknown_field"


@pytest.mark.parametrize(
    "change",
    [
        {"strategy_version": "not-a-hash"},
        {"seed": -1},
        {"format": "techi-research-job/2"},
        {"window": {"start": "2024-01-02T00:00:00", "end": "2024-02-01T00:00:00"}},  # no time zone
        {"window": {"start": "2024-02-01T00:00:00Z", "end": "2024-01-01T00:00:00Z"}},
    ],
)
def test_other_invalid_specs(change: dict[str, Any]) -> None:
    with pytest.raises(JobError) as refused:
        jobs.parse_spec(backtest(**change))
    assert refused.value.code == "invalid_spec"


def test_an_ea_build_names_a_file_never_a_path() -> None:
    for entry in ("../../etc/passwd", "a/b.mq5", "C:\\x.mq5", "-rf"):
        with pytest.raises(JobError):
            jobs.parse_spec({"format": "techi-research-job/1", "kind": "ea_build", "source_tree": H,
                             "entry": entry, "metaeditor_build": 6328})  # fmt: skip


def test_gap_policy_is_optional_closed_and_absent_keeps_every_spec_hash() -> None:
    """WA-1 design R (AQ #29): ``gap_policy`` absent = the legacy semantics and the earlier hash, byte for byte."""
    import hashlib
    import json

    legacy = jobs.parse_spec(backtest())
    assert isinstance(legacy, jobs.BacktestJob) and legacy.gap_policy is None
    assert "gap_policy" not in jobs.canonical(legacy)
    earlier = json.dumps(backtest(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert jobs.spec_sha256(legacy) == hashlib.sha256(earlier.encode()).hexdigest()
    assert (
        jobs.spec_sha256(legacy)
        == "0f605735910bdf87b3bd7bfea6e2af2bd6b107c232992707cd27dd96920a7da2"
    )
    assert jobs.GAP_POLICY_CURRENT == "source_minutes/1" and jobs.GAP_POLICIES == (
        "source_minutes/1",
    )
    new = jobs.parse_spec(backtest(gap_policy=jobs.GAP_POLICY_CURRENT))
    assert isinstance(new, jobs.BacktestJob) and new.gap_policy == "source_minutes/1"
    assert '"gap_policy":"source_minutes/1"' in jobs.canonical(new)
    assert jobs.spec_sha256(new) != jobs.spec_sha256(legacy)
    assert jobs.spec_sha256(jobs.parse_spec(backtest(gap_policy=None))) == jobs.spec_sha256(legacy)
    for bad in ("source_minutes/2", "aggregate", 1, ""):
        with pytest.raises(JobError) as refused:
            jobs.parse_spec(backtest(gap_policy=bad))
        assert refused.value.code == "invalid_spec"
    with pytest.raises(JobError) as refused:
        jobs.parse_spec({"format": "techi-research-job/1", "kind": "ea_build", "source_tree": H,
                         "entry": "TechiScalp.mq5", "metaeditor_build": 6328, "gap_policy": "source_minutes/1"})  # fmt: skip
    assert refused.value.code == "unknown_field"


# ---------------------------------------------------------------------------- queue
POSTGRES_URL = os.environ.get("MAQ_TEST_POSTGRES_URL", "")


@pytest.fixture(params=["sqlite", "postgresql"])
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'jobs.db'}"
    else:
        if not POSTGRES_URL:
            pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test) to run on PostgreSQL")
        assert (make_url(POSTGRES_URL).database or "").endswith("_test")
        url = POSTGRES_URL
        reset = Database(url)
        with reset.engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        reset.dispose()
    database = Database(url)
    database.upgrade()
    yield database
    database.dispose()


def test_submit_is_idempotent_and_refuses_before_storing(db: Database) -> None:
    with db.session() as s:
        first = jobs.submit(s, backtest(), operator_id=None, now=NOW)
        again = jobs.submit(s, backtest(), operator_id=None, now=NOW)
        assert first.id == again.id and first.state == "queued"
        with pytest.raises(JobError):
            jobs.submit(s, backtest(command="x"), operator_id=None)
        assert s.query(ResearchJob).count() == 1


def test_one_lease_per_job_expiry_and_only_the_owner_finishes(db: Database) -> None:
    with db.session() as s:
        job = jobs.submit(s, backtest(), operator_id=None, now=NOW)
        job_id = job.id
    with db.session() as s:
        leased = jobs.lease(s, "engine-1", now=NOW)
        assert leased is not None and leased.id == job_id and leased.attempts == 1
        assert jobs.lease(s, "engine-2", now=NOW + timedelta(minutes=1)) is None  # held
        with pytest.raises(JobError, match="not_leased"):
            jobs.complete(s, job_id, "engine-2", result_sha256="d" * 64, result={}, now=NOW)
    with db.session() as s:  # the lease expired: another worker takes it over
        taken = jobs.lease(s, "engine-2", now=NOW + jobs.LEASE + timedelta(seconds=1))
        assert taken is not None and taken.lease_owner == "engine-2" and taken.attempts == 2
        with pytest.raises(JobError, match="not_leased"):  # the first worker's lease is gone
            jobs.complete(
                s, job_id, "engine-1", result_sha256="d" * 64, result={}, now=NOW + jobs.LEASE
            )
        done = jobs.complete(s, job_id, "engine-2", result_sha256="d" * 64, result={"trades": 3},
                             now=NOW + jobs.LEASE + timedelta(minutes=2))  # fmt: skip
        assert done.state == "succeeded" and done.result_sha256 == "d" * 64
    with db.session() as s:
        assert (
            jobs.lease(s, "engine-3", now=NOW + timedelta(days=1)) is None
        )  # finished jobs are not leased


def test_failures_bad_results_and_worker_names(db: Database) -> None:
    with db.session() as s:
        job = jobs.submit(s, backtest(), operator_id=None, now=NOW)
        jobs.lease(s, "engine-1", now=NOW)
        with pytest.raises(JobError, match="invalid_result"):
            jobs.complete(s, job.id, "engine-1", result_sha256="xyz", result={}, now=NOW)
        failed = jobs.fail(s, job.id, "engine-1", reason="engine crashed " * 100, now=NOW)
        assert failed.state == "failed" and len(failed.error or "") <= 500
        with pytest.raises(JobError, match="invalid_worker"):
            jobs.lease(s, "bad worker; rm", now=NOW)


def test_a_job_is_never_deleted_and_its_spec_never_changes(db: Database) -> None:
    with db.session() as s:
        job_id = jobs.submit(s, backtest(), operator_id=None, now=NOW).id
    for statement in ("DELETE FROM research_jobs", "UPDATE research_jobs SET spec_sha256 = 'x'",
                      "UPDATE research_jobs SET kind = 'ea_build'"):  # fmt: skip
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - the guard trigger
            connection.execute(text(statement))
    with db.session() as s:
        assert s.get(ResearchJob, job_id) is not None
