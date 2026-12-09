"""P1-10 (audit A3-09): the explicit campaign -> research job links (``campaign_jobs``, migration 0022).

Synthetic lab only (the campaign fixtures of ``test_research_campaigns``); no market data, no paid call, no production
write. Covers the tick's writer (submitted and adopted jobs, one row per campaign for a shared job), the backfill
(exact rows for development, robustness, a shared identical job, a recovery attempt, infrastructure retries; drafts
never linked; dry run writes nothing; idempotent), the read-only consistency check (zero diffs, a missing and an
unexpected row reported), the roles and the append-only rule (ORM and, with ``MAQ_TEST_POSTGRES_URL``, PostgreSQL)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from maq_api.db.models import CampaignJob, ResearchJob
from maq_api.db.session import Database, alembic_config
from maq_api.research import campaign_jobs, campaigns, jobs

from . import test_research_campaigns as _rc
from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres
from .test_research_campaigns import _body, _ctx, _start, _state, _tick, _work
from .test_research_h9 import _all_pass, _work_first_robustness_attempt_failing

lab = _rc.lab  # the synthetic campaign fixture (two strategies, D datasets, staged cost documents)
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _rows(client: TestClient) -> set[tuple[str, str, str]]:
    with _ctx(client).database.session() as db:
        return {(r.campaign_key, r.job_id, r.role) for r in db.scalars(select(CampaignJob))}


def _jobs_by(client: TestClient, **match: Any) -> set[str]:
    """Job ids whose spec carries every given field value (``attempt=None``: no attempt field)."""
    with _ctx(client).database.session() as db:
        return {j.id for j in db.scalars(select(ResearchJob))
                if all((j.spec or {}).get(k) == v for k, v in match.items())}  # fmt: skip


def _until_done(
    client: TestClient,
    lab: dict[str, Any],
    key: str,
    work: Any,
    rounds: int = 10,
) -> dict[str, Any]:
    for _ in range(rounds):
        _tick(client, lab, key)
        work()
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    return _state(client, key)


# ---------------------------------------------------------------------------- the tick's writer
def test_the_tick_links_its_jobs_and_a_second_identical_campaign_gets_its_own_link_to_the_same_job(
    client: TestClient,
    lab: dict[str, Any],
) -> None:
    first = _start(client, lab)
    assert _tick(client, lab, first).submitted == 4
    dev = _jobs_by(client, dataset=lab["dev"])
    assert len(dev) == 4
    assert _rows(client) == {(first, j, "development") for j in dev}
    assert _tick(client, lab, first).submitted == 0
    assert len(_rows(client)) == 4  # idempotent: a repeated tick adds nothing
    with _ctx(client).database.session() as db:
        assert {r.recorded_by for r in db.scalars(select(CampaignJob))} == {"campaign_tick"}
    # the same evaluation in a second campaign: no new job (identical spec hashes), the jobs are adopted
    second = _start(client, lab, name="the same evaluation again")
    assert _tick(client, lab, second).submitted == 0
    with _ctx(client).database.session() as db:
        assert len(list(db.scalars(select(ResearchJob)))) == 4  # the queue is unchanged
    assert _rows(client) == {(k, j, "development") for k in (first, second) for j in dev}
    with _ctx(client).database.session() as db:
        report = campaign_jobs.check(db, lab["store"].index())
    assert report["ok"] and report["summary"] == {
        "missing": 0,
        "unexpected": 0,
        "pending": 0,
        "drift": 0,
        "unlinked_jobs": 0,
    }
    assert report["shared_jobs"] == 4


def test_a_link_failure_never_changes_the_campaign_step(
    client: TestClient,
    lab: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import OperationalError

    def broken(*_: Any, **__: Any) -> int:
        raise OperationalError("INSERT", {}, Exception("no such table: campaign_jobs"))

    monkeypatch.setattr(campaign_jobs, "record", broken)
    key = _start(client, lab)
    step = _tick(client, lab, key)
    assert step.submitted == 4 and "conflict" not in step.events
    assert len(_jobs_by(client, dataset=lab["dev"])) == 4 and _rows(client) == set()


# ---------------------------------------------------------------------------- backfill and check
def test_backfill_links_every_started_campaign_exactly_idempotently_and_the_check_finds_gaps(
    client: TestClient,
    lab: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Campaigns run without the writer (as before 0022), then the backfill re-derives every link:

    * P: development (4) + robustness (4, the first attempts fail technically);
    * S: the identical body, started while P runs and cancelled (rc-0022): it adopted P's 4 development jobs (one
      row per campaign); its plan now also names P's robustness jobs, but those were created AFTER S ended: drift
      (``late_job``), never recorded (a link is a fact of the run, not a recomputation);
    * R: the recovery of P: the development jobs reused (development) + 4 robustness attempt-2 jobs (recovery);
    * T: another seed whose second version fails with an infrastructure error: development, robustness of the
      passing version, and the bounded retries (retry);
    * D: a draft identical to P: never started, never linked."""
    _all_pass(monkeypatch)
    # no writer: a pre-0022 database
    monkeypatch.setattr(campaign_jobs, "record_tick", lambda *a, **k: 0)
    bad = lab["versions"][1]
    p = _start(client, lab)
    assert _tick(client, lab, p).submitted == 4
    # S adopts P's queued jobs, then is cancelled (rc-0022)
    s = _start(client, lab, name="the same evaluation again")
    assert _tick(client, lab, s).submitted == 0
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], s, "cancel")
    parent = _until_done(
        client, lab, p, lambda: _work_first_robustness_attempt_failing(client, lab)
    )
    assert parent["outcome"]["evaluation"] == "completed_with_technical_errors"
    with _ctx(client).database.session() as db:
        r = str(campaigns.create_recovery(db, lab["actor"], p, lab["store"].index())["key"])
        campaigns.act(db, lab["actor"], r, "start")
    assert _until_done(client, lab, r, lambda: _work(client, lab))["status"] == "completed"
    t = _start(client, lab, name="another seed", seed=2)
    seeded = _until_done(client, lab, t, lambda: _work(client, lab, fail={bad}))
    retries = [e for e in seeded["events"] if e["event"] == "retry"]
    assert retries
    with _ctx(client).database.session() as db:
        d = str(campaigns.create(db, lab["actor"], _body(lab, name="a draft"))["key"])
    assert _rows(client) == set()

    dev1 = _jobs_by(client, dataset=lab["dev"], seed=1)
    rob1 = _jobs_by(client, dataset=lab["rob"], seed=1, attempt=None)
    rob2 = _jobs_by(client, dataset=lab["rob"], seed=1, attempt=2)
    dev2 = _jobs_by(client, dataset=lab["dev"], seed=2)
    rob_t = _jobs_by(client, dataset=lab["rob"], seed=2)
    retry = {j for j in _jobs_by(client) if j not in dev1 | rob1 | rob2 | dev2 | rob_t}
    assert (len(dev1), len(rob1), len(rob2), len(dev2), len(rob_t)) == (4, 4, 4, 4, 2)
    assert len(retry) == len(retries) and len(retry) >= 2
    with _ctx(client).database.session() as db:
        new_specs = {e["new_spec"] for e in retries}
        assert {
            j.spec_sha256 for j in db.scalars(select(ResearchJob)) if j.id in retry
        } == new_specs
    expected = ({(k, j, "development") for k in (p, s) for j in dev1}
                | {(p, j, "robustness") for j in rob1}
                | {(r, j, "development") for j in dev1} | {(r, j, "recovery") for j in rob2}
                | {(t, j, "development") for j in dev2} | {(t, j, "robustness") for j in rob_t}
                | {(t, j, "retry") for j in retry})  # fmt: skip
    assert not any(k == d for k, _, _ in expected)

    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        dry = campaign_jobs.backfill(db, index, execute=False, now=NOW)
    assert dry["to_insert"] == len(expected) and dry["inserted"] == 0 and dry["execute"] is False
    assert _rows(client) == set()  # a dry run writes nothing
    with _ctx(client).database.session() as db:
        done = campaign_jobs.backfill(db, index, execute=True, now=NOW)
    assert done["inserted"] == len(expected) and done["recorded_before"] == 0
    assert _rows(client) == expected
    assert done["campaigns"] == 5 and done["started"] == 4 and done["unlinked_jobs"] == []
    assert done["by_role"] == {
        "development": 16,
        "recovery": 4,
        "retry": len(retry),
        "robustness": 6,
    }
    assert (
        done["shared_jobs"] == 4
    )  # P, S and R share P's development jobs; S never used P's robustness jobs
    assert {(d["campaign"], d["role"], d["kind"]) for d in done["drift"]} == {
        (s, "robustness", "late_job")
    }
    assert {d["job"] for d in done["drift"]} == rob1
    with _ctx(client).database.session() as db:
        assert {r.recorded_by for r in db.scalars(select(CampaignJob))} == {"backfill"}
        again = campaign_jobs.backfill(db, index, execute=True, now=NOW)
    assert again["to_insert"] == 0 and again["inserted"] == 0 and _rows(client) == expected
    with _ctx(client).database.session() as db:
        report = campaign_jobs.check(db, index)
    assert report["ok"] and report["summary"] == {
        "missing": 0,
        "unexpected": 0,
        "pending": 0,
        "drift": 4,
        "unlinked_jobs": 0,
    }

    # a campaign whose links were never recorded and that will not tick again: reported as missing
    u = _start(client, lab, name="never linked", seed=3)
    assert _tick(client, lab, u).submitted == 4
    with _ctx(client).database.session() as db:
        pending = campaign_jobs.check(db, index)
    # running: its next tick records them
    assert pending["ok"] and pending["summary"]["pending"] == 4
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], u, "cancel")
    with _ctx(client).database.session() as db:
        gap = campaign_jobs.check(db, index)
    assert not gap["ok"] and gap["summary"]["missing"] == 4
    assert {(m["campaign"], m["role"]) for m in gap["missing"]} == {(u, "development")}
    # a link to a job created after the campaign ended: reported as unexpected, never removed
    with _ctx(client).database.session() as db:
        campaign_jobs.record(db, p, {(next(iter(dev2)), "development")}, source="backfill", now=NOW)
    with _ctx(client).database.session() as db:
        odd = campaign_jobs.check(db, index)
    assert odd["unexpected"] == [{"campaign": p, "job": next(iter(dev2)), "role": "development",
                                  "known_campaign": True}]  # fmt: skip

    # the host command: read only check (exit 1 on findings), backfill dry run / execute, refusal without the index
    url = _ctx(client).settings.database_url
    store = tmp_path / "input-store"
    # no index: refused, never "everything unexpected"
    assert campaign_jobs.run(url, store, "check") == 2
    store.mkdir()
    (store / "index.json").write_text(json.dumps(index))
    assert campaign_jobs.run(url, store, "check") == 1
    before = _rows(client)
    assert campaign_jobs.run(url, store, "backfill") == 0 and _rows(client) == before  # dry run
    assert campaign_jobs.run(url, store, "backfill", execute=True) == 0
    assert _rows(client) - before == {(u, j, "development") for j in _jobs_by(client, seed=3)}


def test_a_cancelled_twin_never_expects_the_jobs_its_twin_created_after_it_ended(
    client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA repro (P1-10 MEDIUM 1): identical P and S, S cancelled after adopting the development jobs, P continues to
    robustness. The writer was right (S linked what it used); the check is consistent and reports S's robustness
    specs as drift; the backfill records nothing for S."""
    _all_pass(monkeypatch)
    p = _start(client, lab)
    assert _tick(client, lab, p).submitted == 4
    s = _start(client, lab, name="the same evaluation again")
    assert _tick(client, lab, s).submitted == 0
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], s, "cancel")
    done = _until_done(client, lab, p, lambda: _work(client, lab))
    assert done["status"] == "completed"
    rob = _jobs_by(client, dataset=lab["rob"])
    assert len(rob) == 4
    assert {(k, r) for k, _, r in _rows(client)} == {
        (p, "development"),
        (s, "development"),
        (p, "robustness"),
    }
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        report = campaign_jobs.check(db, index)
        dry = campaign_jobs.backfill(db, index, execute=False)
        exp, late, ended = campaign_jobs.classify(db, s, campaigns.latest(db, s)[1], index)
    assert (
        report["ok"] and report["summary"]["missing"] == 0 and report["summary"]["unexpected"] == 0
    )
    assert {(d["campaign"], d["job"], d["kind"]) for d in report["drift"]} == {
        (s, j, "late_job") for j in rob
    }
    assert dry["to_insert"] == 0
    assert (
        ended is not None and {j for j, _ in late} == rob and {r for _, r in exp} == {"development"}
    )


def test_a_stopped_limit_campaign_never_expects_specs_a_later_campaign_submitted(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """A stopped_limit campaign leaves specs unsent; a later campaign with the same specs (as a continuation would)
    submits them. Those jobs are drift of the stopped campaign, never missing links."""
    a = lab["versions"][0]
    limits = {**_body(lab)["limits"], "max_backtests": 2}
    stopped = _start(client, lab, limits=limits)
    assert _tick(client, lab, stopped).submitted == 2
    _work(
        client, lab, fail={a}
    )  # an infrastructure failure: no evidence, the retry would need budget
    _tick(client, lab, stopped)
    assert _state(client, stopped)["status"] == "stopped_limit"
    first = _jobs_by(client, strategy_version=a, seed=1)
    later = _start(client, lab, name="the same specs later")
    assert _tick(client, lab, later).submitted >= 2
    unsent = _jobs_by(client, strategy_version=lab["versions"][1], seed=1)
    assert len(first) == 2 and len(unsent) == 2
    with _ctx(client).database.session() as db:
        report = campaign_jobs.check(db, lab["store"].index())
    assert report["ok"] and report["summary"]["missing"] == 0 and report["summary"]["pending"] == 0
    assert {(d["campaign"], d["job"], d["kind"]) for d in report["drift"]} == {
        (stopped, j, "late_job") for j in unsent
    }
    assert {j for k, j, _ in _rows(client) if k == stopped} == first


def test_index_drift_is_drift_and_foreign_links_stay_unexpected(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """The index's cost choice changes after a campaign ended: its recorded links are no longer derived (drift
    ``not_derived``, the jobs existed while it ran). A link of an unknown campaign, or to a job created after its
    campaign ended, stays ``unexpected``."""
    c = _start(client, lab)
    assert _tick(client, lab, c).submitted == 4
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], c, "cancel")
    e = _start(client, lab, name="later", seed=5)
    assert _tick(client, lab, e).submitted == 4
    after = sorted(_jobs_by(client, seed=5))[0]
    index = lab["store"].index()
    index["costs"]["0" * 64] = {
        "profile": "cp-0001",
        "scenario": "base",
    }  # sorts first: another gating cost
    with _ctx(client).database.session() as db:
        drifted = campaign_jobs.check(db, index)
    assert drifted["ok"] and drifted["summary"]["unexpected"] == 0
    assert {(d["campaign"], d["kind"]) for d in drifted["drift"]} == {
        (c, "not_derived"),
        (e, "not_derived"),
    }
    assert (
        sum(d["campaign"] == c for d in drifted["drift"]) == 2
    )  # the two gating links (base); stress unchanged
    with _ctx(client).database.session() as db:
        campaign_jobs.record(db, "rc-9999", {(after, "development")}, source="backfill")
        campaign_jobs.record(db, c, {(after, "development")}, source="backfill")
    with _ctx(client).database.session() as db:
        foreign = campaign_jobs.check(db, index)
    assert not foreign["ok"]
    assert {(u["campaign"], u["job"], u["known_campaign"]) for u in foreign["unexpected"]} == {
        ("rc-9999", after, False),
        (c, after, True),
    }


def test_any_writer_failure_leaves_the_tick_unchanged(
    client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> int:
        raise ValueError("not a database error")

    monkeypatch.setattr(campaign_jobs, "record", broken)
    key = _start(client, lab)
    step = _tick(client, lab, key)
    assert step.submitted == 4 and "conflict" not in step.events
    assert _rows(client) == set() and _state(client, key)["status"] == "running"


def test_the_command_cannot_run_without_the_table_or_the_database(
    tmp_path: Path, capsys: Any
) -> None:
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "0021_trading_terminals")
    store = tmp_path / "store"
    store.mkdir()
    (store / "index.json").write_text(json.dumps({"costs": {"a" * 64: {}}}))
    for action in ("check", "backfill"):
        capsys.readouterr()
        assert campaign_jobs.run(url, store, action) == 2
        captured = capsys.readouterr()
        assert captured.out == "" and len(captured.err.strip().splitlines()) == 1
        assert "0022_campaign_jobs" in json.loads(captured.err)["error"]
    assert campaign_jobs.run("postgresql+psycopg://u:p@127.0.0.1:1/none_test", store, "check") == 2
    assert "could not be read" in capsys.readouterr().err


def _savepoint_db(url: str) -> Iterator[Database]:
    command.upgrade(alembic_config(url), "head")
    db = Database(url)
    try:
        with db.engine.begin() as connection:
            connection.execute(
                text("DROP TABLE campaign_jobs")
            )  # the writer meets a real database error
        yield db
    finally:
        db.dispose()


@pytest.fixture(params=["sqlite", "postgresql"])
def broken_links_db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    if request.param == "sqlite":
        yield from _savepoint_db(f"sqlite:///{tmp_path / 'savepoint.db'}")
        return
    if not POSTGRES_URL:
        pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test) to run on PostgreSQL")
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    try:
        yield from _savepoint_db(url)
    finally:
        reset_postgres(url)


def test_a_real_database_error_in_the_writer_keeps_the_tick_transaction_usable(
    broken_links_db: Database,
) -> None:
    """QA LOW 2: the writer's savepoint. On PostgreSQL an error aborts the whole transaction unless it happens inside
    a savepoint: the tick's own writes before AND after the failed link insert must still commit."""
    planned = [campaigns.Planned("development", "gating", "v" * 64, "base", {}, "1" * 64)]
    with broken_links_db.session() as s:
        s.add(ResearchJob(id="j1", kind="backtest", spec={}, spec_sha256="1" * 64, state="queued",
                          attempts=0, created_at=NOW))  # fmt: skip
        s.flush()
        content = {"events": [{"event": "start"}]}
        assert campaign_jobs.record_tick(s, "rc-0001", content, planned, NOW) == 0
        s.add(ResearchJob(id="j2", kind="backtest", spec={}, spec_sha256="2" * 64, state="queued",
                          attempts=0, created_at=NOW))  # fmt: skip
        s.flush()
    with broken_links_db.session() as s:
        assert sorted(s.scalars(select(ResearchJob.id))) == ["j1", "j2"]


def test_the_cli_command_is_wired_and_refuses_without_the_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    from maq_api.cli import main

    monkeypatch.setenv("MAQ_API_DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    monkeypatch.delenv("MAQ_RESEARCH_STORE_DIR", raising=False)
    assert main(["db", "upgrade"]) == 0
    assert main(["research-campaign-jobs", "check"]) == 2
    assert "MAQ_RESEARCH_STORE_DIR" in capsys.readouterr().err
    store = tmp_path / "store"
    store.mkdir()
    (store / "index.json").write_text(
        json.dumps({"costs": {"a" * 64: {"profile": "p", "scenario": "base"}}})
    )
    capsys.readouterr()
    assert main(["research-campaign-jobs", "check", "--store", str(store)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


# ---------------------------------------------------------------------------- roles
def _planned(stage: str, spec: dict[str, Any], version: str = "v" * 64) -> campaigns.Planned:
    return campaigns.Planned(stage, "gating", version, "base", spec, "s" * 64)


def test_roles_name_why_the_campaign_uses_the_job() -> None:
    plain: dict[str, Any] = {"events": [{"event": "start"}]}
    assert campaign_jobs.role_of(plain, _planned("development", {"seed": 1})) == "development"
    assert campaign_jobs.role_of(plain, _planned("robustness", {"seed": 1})) == "robustness"
    variant = {
        **plain,
        "generated": [{"version": "o" * 64, "origin": campaigns.OPTIMIZATION_ORIGIN}],
    }
    assert campaign_jobs.role_of(variant, _planned("development", {}, "o" * 64)) == "optimization"
    assert campaign_jobs.role_of(variant, _planned("robustness", {}, "o" * 64)) == "robustness"
    recovery = {**plain, "recovery": {"of": "rc-0001", "attempt": 3, "failed": []}}
    assert campaign_jobs.role_of(recovery, _planned("development", {"attempt": 3})) == "recovery"
    assert campaign_jobs.role_of(recovery, _planned("robustness", {"attempt": 3})) == "recovery"
    # an earlier attempt's evidence reused, and the parent's own evidence reused: not this campaign's attempt
    assert campaign_jobs.role_of(recovery, _planned("development", {"attempt": 2})) == "development"
    assert campaign_jobs.role_of(recovery, _planned("development", {})) == "development"
    change = {**recovery, "methodology_change": {"gap_policy": jobs.GAP_POLICY_CURRENT}}
    assert (
        campaign_jobs.role_of(
            change, _planned("development", {"gap_policy": jobs.GAP_POLICY_CURRENT})
        )
        == "recovery"
    )
    assert (
        campaign_jobs.role_of(
            plain, _planned("development", {"gap_policy": jobs.GAP_POLICY_CURRENT})
        )
        == "development"
    )
    retried = {
        **plain,
        "events": [{"event": "retry", "new_spec": "b" * 64}, {"event": "retry", "spec": "x"}],
    }
    assert campaign_jobs.retry_specs(retried) == ["b" * 64]
    assert not campaign_jobs.started({"events": [{"event": "created"}]})


def test_links_are_append_only_for_the_orm_and_refuse_an_unknown_role(
    client: TestClient,
    lab: dict[str, Any],
) -> None:
    key = _start(client, lab)
    _tick(client, lab, key)
    with _ctx(client).database.session() as db:
        row = db.scalars(select(CampaignJob)).first()
        assert row is not None
        row.role = "robustness"
        with pytest.raises(RuntimeError, match="append-only"):
            db.flush()
        db.rollback()
    with _ctx(client).database.session() as db:
        row = db.scalars(select(CampaignJob)).first()
        db.delete(row)
        with pytest.raises(RuntimeError, match="append-only"):
            db.flush()
        db.rollback()
    with _ctx(client).database.session() as db:
        with pytest.raises(DatabaseError):
            db.execute(text("UPDATE campaign_jobs SET role = 'robustness'"))
        db.rollback()
        with pytest.raises(ValueError, match="unknown role"):
            campaign_jobs.record(db, key, {("j", "gating")}, source="backfill")
        with pytest.raises(ValueError, match="source"):
            campaign_jobs.record(db, key, set(), source="operator")
    assert len(_rows(client)) == 4


# ---------------------------------------------------------------------------- PostgreSQL (MAQ_TEST_POSTGRES_URL)
@pytest.fixture
def pg() -> Iterator[Database]:
    if not POSTGRES_URL:
        pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test) to run on PostgreSQL")
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    command.upgrade(alembic_config(url), "head")
    db = Database(url)
    try:
        yield db
    finally:
        db.dispose()
        reset_postgres(url)


def test_postgres_links_are_idempotent_shared_and_append_only_for_every_writer(
    pg: Database,
) -> None:
    with pg.session() as s:
        for n in (1, 2):
            s.add(ResearchJob(id=f"j{n}", kind="backtest", spec={}, spec_sha256=str(n) * 64, state="queued",
                              attempts=0, created_at=NOW))  # fmt: skip
    with pg.session() as s:
        assert campaign_jobs.record(s, "rc-0001", {("j1", "development"), ("j2", "robustness")},
                                    source="campaign_tick", now=NOW) == 2  # fmt: skip
        assert (
            campaign_jobs.record(s, "rc-0002", {("j1", "development")}, source="backfill", now=NOW)
            == 1
        )
    # idempotent; a concurrent identical row is skipped by the unique constraint
    with pg.session() as s:
        assert (
            campaign_jobs.record(s, "rc-0001", {("j1", "development")}, source="backfill", now=NOW)
            == 0
        )
        s.execute(
            campaign_jobs.pg_insert(CampaignJob)
            .values(
                [
                    {
                        "campaign_key": "rc-0001",
                        "job_id": "j1",
                        "role": "development",
                        "recorded_by": "backfill",
                        "created_at": NOW,
                    }
                ]
            )
            .on_conflict_do_nothing(index_elements=["campaign_key", "job_id", "role"])
        )
    with pg.session() as s:
        assert campaign_jobs.recorded(s) == {"rc-0001": {("j1", "development"), ("j2", "robustness")},
                                             "rc-0002": {("j1", "development")}}  # fmt: skip
    for statement in ("UPDATE campaign_jobs SET role = 'retry'", "DELETE FROM campaign_jobs",
                      "TRUNCATE campaign_jobs"):  # fmt: skip
        with pytest.raises(DatabaseError, match="append-only"), pg.engine.begin() as connection:
            connection.execute(text(statement))
    with pg.engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM campaign_jobs")).scalar_one() == 3
