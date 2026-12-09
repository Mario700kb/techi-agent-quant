"""P1-10: the explicit campaign -> research job links (``campaign_jobs``, migration 0022; audit A3-09).

A research job is identified by its specification hash, so identical specifications of several campaigns share ONE
job (``research_jobs.spec_sha256`` is UNIQUE). The campaign -> job relation used to be implicit only: every reader
re-plans the campaign document (``campaigns.plan``) and looks the jobs up by hash. This module records it explicitly,
one append-only row per (campaign, job, role); a job shared by two campaigns has a row for each.

The ONE rule (``links``): the jobs a STARTED campaign uses are

* every job whose spec hash the campaign plans (``campaigns._planned_state``: development, robustness for the
  development passes, recovery attempts, reused attempts, optimization variants; H9-unavailable runs too when an
  earlier job of that spec exists), whether the campaign submitted it or adopted the job of another campaign; and
* every infrastructure retry it submitted (``retry`` events, ``new_spec``: a new seed, so a new spec).

Roles (``role_of``): ``recovery`` (a recovery attempt of this campaign, or a re-run under its recorded methodology
change), ``robustness``, ``optimization`` (a Python parameter variant), ``development`` (anything else planned, reused
evidence included), ``retry``.

Writers: ``campaigns.tick`` (``record_tick``: the same rule, in the tick's transaction, right after its submissions)
and the host command ``maq-api research-campaign-jobs backfill`` (dry run unless ``--execute``). Nothing here changes
which jobs are submitted, withdrawn or adopted, a job, a campaign version or an outcome; no reader uses the table yet.
``check`` is read only: it re-derives the expected links and reports ``missing`` / ``unexpected`` rows and the
non-failing ``drift``. A link is a fact of the run: a finished campaign never expects a job created after it ended."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from maq_api.db.models import CampaignJob, ResearchJob
from maq_api.research import campaigns
from maq_api.services import config_versions as cv

ROLES: Final = ("development", "robustness", "recovery", "optimization", "retry")
SOURCES: Final = ("campaign_tick", "backfill")
CHECK_FORMAT: Final = "techi-campaign-jobs-check/1"
BACKFILL_FORMAT: Final = "techi-campaign-jobs-backfill/1"
#: statuses whose links the tick still writes: a link missing there is ``pending`` (the next tick records it)
LIVE: Final = ("running", "paused")
#: the events that end a campaign (``act`` cancel; ``tick`` completed / stopped_limit / generation_unavailable)
TERMINAL_EVENTS: Final = ("cancel", "completed", "stopped_limit", "generation_unavailable")

Link = tuple[str, str]  # (job id, role)
log = logging.getLogger(__name__)


class CheckError(RuntimeError):
    """The check / backfill could not run (not an inconsistency)."""


def started(content: Mapping[str, Any]) -> bool:
    """Only a campaign that was started ever used a job (a draft only previews its plan)."""
    return any(e.get("event") == "start" for e in content.get("events") or [])


def role_of(content: Mapping[str, Any], p: campaigns.Planned) -> str:
    rec = content.get("recovery")
    if rec is not None:
        if p.spec.get("attempt") is not None and int(p.spec["attempt"]) == int(
            rec.get("attempt") or 0
        ):
            return "recovery"
        if (content.get("methodology_change") is not None and p.stage == "development"
                and "gap_policy" in p.spec):  # fmt: skip
            return "recovery"  # WA-1: every development job of the parent's evaluation re-run under the new policy
    if p.stage == "robustness":
        return "robustness"
    generated = next(
        (g for g in content.get("generated") or [] if g.get("version") == p.strategy_version), None
    )
    if (generated or {}).get("origin") == campaigns.OPTIMIZATION_ORIGIN:
        return "optimization"
    return "development"


def retry_specs(content: Mapping[str, Any]) -> list[str]:
    return sorted({str(e["new_spec"]) for e in content.get("events") or []
                   if e.get("event") == "retry" and isinstance(e.get("new_spec"), str)})  # fmt: skip


def _derived(
    session: Session, content: Mapping[str, Any], planned: Iterable[campaigns.Planned]
) -> dict[Link, datetime]:
    """(job id, role) -> the job's ``created_at`` for THIS plan's specs and recorded retries that have a job."""
    planned = list(planned)
    shas = {p.spec_sha256 for p in planned} | set(retry_specs(content))
    if not shas:
        return {}
    jobs = {sha: (job_id, _aware(at)) for sha, job_id, at in session.execute(
        select(ResearchJob.spec_sha256, ResearchJob.id, ResearchJob.created_at)
        .where(ResearchJob.spec_sha256.in_(sorted(shas)))).all()}  # fmt: skip
    out = {(jobs[p.spec_sha256][0], role_of(content, p)): jobs[p.spec_sha256][1]
           for p in planned if p.spec_sha256 in jobs}  # fmt: skip
    out |= {(jobs[sha][0], "retry"): jobs[sha][1] for sha in retry_specs(content) if sha in jobs}
    return out


def links(
    session: Session, content: Mapping[str, Any], planned: Iterable[campaigns.Planned]
) -> set[Link]:
    """The (job id, role) pairs of THIS plan: planned specs and recorded retries that have a job. Read only. The
    tick's writer uses it while the campaign runs (every job it reads then is one it uses)."""
    return set(_derived(session, content, planned))


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def terminal_at(session: Session, key: str, content: Mapping[str, Any]) -> datetime | None:
    """When a finished campaign ended (its LAST recorded terminal event: cancel / completed / stopped_limit /
    generation_unavailable), or None while it is not terminal. A terminal campaign without such an event ends at the
    creation of its latest version (the version that recorded the terminal status)."""
    if content.get("status") not in campaigns.TERMINAL:
        return None
    times = [campaigns._aware(e["at"]) for e in content.get("events") or []
             if e.get("event") in TERMINAL_EVENTS and e.get("at")]  # fmt: skip
    if times:
        return max(times)
    version = cv.latest_version(session, campaigns.KIND, key)
    created = cv.get_version(session, campaigns.KIND, key, version).created_at
    return _aware(created) if created is not None else None


def classify(session: Session, key: str, content: Mapping[str, Any], index: Mapping[str, Any]
             ) -> tuple[set[Link], set[Link], datetime | None]:  # fmt: skip
    """``(expected, late, ended_at)`` of one campaign. Read only.

    A link is a FACT of the campaign's run, never a recomputation (A3-09): for a finished campaign only jobs that
    existed when it ended are expected; a job of an identical spec created LATER by another campaign (a cancelled
    campaign's robustness spec run by its twin, a stopped_limit campaign's unsent spec submitted by a continuation)
    is ``late``: reported as drift, never recorded."""
    if not started(content):
        return set(), set(), None
    planned, _, _ = campaigns._planned_state(session, content, index)
    derived = _derived(session, content, planned)
    ended = terminal_at(session, key, content)
    # a retry is the campaign's own recorded submission (its ``retry`` event names the spec): always a fact, even when
    # the completing tick submitted it after its start time (the time of its terminal event)
    expected_ = {
        link for link, at in derived.items() if ended is None or at <= ended or link[1] == "retry"
    }
    return expected_, set(derived) - expected_, ended


def expected(session: Session, content: Mapping[str, Any], index: Mapping[str, Any],
             key: str | None = None) -> set[Link]:  # fmt: skip
    """The links a campaign should have (time-bounded for a finished campaign when ``key`` is given). Read only."""
    if key is None:
        if not started(content):
            return set()
        planned, _, _ = campaigns._planned_state(session, content, index)
        return links(session, content, planned)
    return classify(session, key, content, index)[0]


def recorded(session: Session, key: str | None = None) -> dict[str, set[Link]]:
    query = select(CampaignJob.campaign_key, CampaignJob.job_id, CampaignJob.role)
    if key is not None:
        query = query.where(CampaignJob.campaign_key == key)
    out: dict[str, set[Link]] = {}
    for campaign_key, job_id, role in session.execute(query).all():
        out.setdefault(str(campaign_key), set()).add((str(job_id), str(role)))
    return out


def record(session: Session, key: str, wanted: Iterable[Link], *, source: str,
           now: datetime | None = None) -> int:  # fmt: skip
    """Insert the links not yet recorded (idempotent; a concurrent writer's identical row is skipped by the unique
    constraint, never updated). Returns the number of new rows."""
    if source not in SOURCES:
        raise ValueError(f"source: one of {SOURCES}")
    have = recorded(session, key).get(key, set())
    rows = [{"campaign_key": key, "job_id": job, "role": role, "recorded_by": source,
             "created_at": now or datetime.now(UTC)} for job, role in sorted(set(wanted) - have)]  # fmt: skip
    if not rows:
        return 0
    bad = sorted({role for _, role in set(wanted)} - set(ROLES))
    if bad:
        raise ValueError(f"unknown role(s): {bad}")
    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    statement = (
        insert(CampaignJob)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["campaign_key", "job_id", "role"])
        .returning(
            CampaignJob.id
        )  # only the rows actually inserted (rowcount is -1 for a multi-row insert)
    )
    return len(session.execute(statement).all())


def record_tick(session: Session, key: str, content: Mapping[str, Any], planned: Sequence[campaigns.Planned],
                now: datetime | None = None) -> int:  # fmt: skip
    """The tick's writer: the links of this tick's plan, inside a savepoint of the tick's transaction. A failure is
    logged and leaves the campaign step untouched (the daily ``check`` reports the gap; ``backfill`` closes it): the
    links never change a submission, a withdrawal or a state transition."""
    try:
        with session.begin_nested():
            return record(
                session, key, links(session, content, planned), source="campaign_tick", now=now
            )
    # any failure: the links never change the campaign step (logged; the daily check reports the gap)
    except Exception as error:
        log.warning("campaign %s: campaign_jobs links not recorded: %s", key, type(error).__name__)
        return 0


# ---------------------------------------------------------------------------- reconciliation (host command)
def _campaigns(session: Session) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for doc in cv.documents(session, campaigns.KIND):
        _, content = campaigns.latest(session, str(doc["key"]))
        out.append((str(doc["key"]), content))
    return out


def _job_times(session: Session, ids: Iterable[str]) -> dict[str, datetime]:
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    return {str(j): _aware(at) for j, at in session.execute(
        select(ResearchJob.id, ResearchJob.created_at).where(ResearchJob.id.in_(wanted))).all()}  # fmt: skip


def reconcile(session: Session, index: Mapping[str, Any]) -> dict[str, Any]:
    """Expected vs recorded links of every campaign, plus the jobs no campaign links. Read only, deterministic.

    * ``missing``     expected (time-bounded), not recorded, in a finished campaign (a FAILURE);
    * ``pending``     the same in a running / paused campaign (its next tick records it);
    * ``drift``       NOT a failure: ``late_job`` = the current plan names a job created after the campaign ended
                      (never recorded); ``not_derived`` = a recorded link the current plan no longer derives (index
                      ``cost_sha`` choice, reused-attempt evidence) whose job existed while the campaign ran;
    * ``unexpected``  a FAILURE: a recorded link of an unknown campaign, or to a job created after its campaign ended."""
    have = recorded(session)
    exp: dict[str, set[Link]] = {}
    late: dict[str, set[Link]] = {}
    ended: dict[str, datetime | None] = {}
    status: dict[str, str] = {}
    campaign_docs = _campaigns(session)
    for key, content in campaign_docs:
        status[key] = str(content.get("status"))
        exp[key], late[key], ended[key] = classify(session, key, content, index)
    times = _job_times(session, (job for v in have.values() for job, _ in v))
    missing: list[dict[str, Any]] = []
    unexpected: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    drift: list[dict[str, Any]] = []
    for key in sorted(set(exp) | set(have)):
        mine = have.get(key, set())
        for job, role in sorted(exp.get(key, set()) - mine):
            item = {"campaign": key, "job": job, "role": role}
            (pending if status.get(key) in LIVE else missing).append(item)
        for job, role in sorted(late.get(key, set()) - mine):
            drift.append({"campaign": key, "job": job, "role": role, "kind": "late_job"})
        for job, role in sorted(mine - exp.get(key, set())):
            item = {"campaign": key, "job": job, "role": role}
            cut = ended.get(key)
            at = times.get(job)
            if (
                key in exp
                and at is not None
                and (cut is None or at <= cut)
                and (job, role) not in late.get(key, set())
            ):
                drift.append({**item, "kind": "not_derived"})
            else:
                unexpected.append({**item, "known_campaign": key in exp})
    union = {link for v in exp.values() for link in v} | {link for v in have.values() for link in v}
    linked_jobs = {job for job, _ in union}
    by_job: dict[str, set[str]] = {}
    for key, values in exp.items():
        for job, _ in values:
            by_job.setdefault(job, set()).add(key)
    unlinked = [{"job": j.id, "spec_sha256": j.spec_sha256, "kind": j.kind, "state": j.state,
                 "strategy_version": (j.spec or {}).get("strategy_version")}
                for j in session.scalars(select(ResearchJob).order_by(ResearchJob.created_at, ResearchJob.id))
                if j.id not in linked_jobs]  # fmt: skip
    by_role: dict[str, int] = {}
    for values in exp.values():
        for _, role in values:
            by_role[role] = by_role.get(role, 0) + 1
    return {
        "campaigns": len(exp),
        "started": sum(1 for _, c in campaign_docs if started(c)),
        "expected": sum(len(v) for v in exp.values()),
        "recorded": sum(len(v) for v in have.values()),
        "by_role": dict(sorted(by_role.items())),
        "distinct_jobs": len({job for v in exp.values() for job, _ in v}),
        "shared_jobs": sum(1 for v in by_job.values() if len(v) > 1),
        "missing": missing,
        "unexpected": unexpected,
        "pending": pending,
        "drift": drift,
        "unlinked_jobs": unlinked,
        "_expected": exp,
    }


def check(session: Session, index: Mapping[str, Any]) -> dict[str, Any]:
    """READ ONLY consistency check: ``missing`` (expected, not recorded; a running or paused campaign's gap is
    ``pending``: its next tick records it), ``unexpected`` (a foreign recorded link), ``drift`` (late jobs and links
    the current plan no longer derives; never a failure) and the jobs no campaign links (informational: a job queued
    by hand through ``POST /research/jobs`` belongs to none). ``ok`` = no missing and no unexpected."""
    report = reconcile(session, index)
    report.pop("_expected")
    summary = {
        k: len(report[k]) for k in ("missing", "unexpected", "pending", "drift", "unlinked_jobs")
    }
    return {"format": CHECK_FORMAT, "checked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            **report, "summary": summary, "ok": not (summary["missing"] or summary["unexpected"])}  # fmt: skip


def backfill(session: Session, index: Mapping[str, Any], *, execute: bool, now: datetime | None = None
             ) -> dict[str, Any]:  # fmt: skip
    """Record the expected links that are missing (``pending`` ones too), idempotently. Never a ``late_job`` (a job
    created after its campaign ended), never deletes or rewrites a row, a job or a campaign version; ``unexpected`` and
    ``drift`` rows are reported, never removed. Dry run unless ``execute``."""
    report = reconcile(session, index)
    exp: dict[str, set[Link]] = report.pop("_expected")
    have = recorded(session)
    todo = {
        key: values - have.get(key, set())
        for key, values in exp.items()
        if values - have.get(key, set())
    }
    inserted = 0
    if execute:
        for key in sorted(todo):
            inserted += record(session, key, todo[key], source="backfill", now=now)
    return {"format": BACKFILL_FORMAT, "execute": execute, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "campaigns": report["campaigns"], "started": report["started"], "expected": report["expected"],
            "recorded_before": report["recorded"], "to_insert": sum(len(v) for v in todo.values()),
            "inserted": inserted, "by_role": report["by_role"], "shared_jobs": report["shared_jobs"],
            "distinct_jobs": report["distinct_jobs"], "drift": report["drift"],
            "unexpected": report["unexpected"], "unlinked_jobs": report["unlinked_jobs"],
            "per_campaign": {key: len(values) for key, values in sorted(todo.items())}}  # fmt: skip


def read_index(store: Path | None) -> dict[str, Any]:
    """The research input store index, read whole (as the worker's ``WorkerStore`` reads it). Without it the planner
    resolves no cost document and every link would look unexpected, so a missing or unusable index refuses."""
    if store is None:
        raise CheckError("--store or MAQ_RESEARCH_STORE_DIR is required (the research input store)")
    try:
        data = json.loads((store / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CheckError("the research input store index is not readable") from error
    if not isinstance(data, dict) or not data.get("costs"):
        raise CheckError("the research input store index lists no cost document")
    return data


def run(database_url: str, store: Path | None, action: str, execute: bool = False) -> int:
    """``check``: 0 consistent, 1 findings, 2 cannot run. ``backfill``: 0 done (or dry run), 2 cannot run."""
    from maq_api.db.session import Database

    try:
        index = read_index(store)
    except CheckError as error:
        print(
            json.dumps({"format": CHECK_FORMAT, "ok": False, "error": str(error)}), file=sys.stderr
        )
        return 2
    database = None
    try:
        database = Database(database_url)
        with database.session() as session:
            if action == "check":
                report = check(session, index)
                code = 0 if report["ok"] else 1
            else:
                report = backfill(session, index, execute=execute)
                code = 0
            if not (action == "backfill" and execute):
                session.rollback()  # read only: nothing of a check or a dry run is ever committed
    except (
        SQLAlchemyError,
        OSError,
        ValueError,
    ) as error:  # schema without the table, no connection, a bad URL
        message = f"the database could not be read ({type(error).__name__}); is the schema at 0022_campaign_jobs?"
        print(json.dumps({"format": CHECK_FORMAT, "ok": False, "error": message}), file=sys.stderr)
        return 2
    finally:
        if database is not None:
            database.dispose()
    print(json.dumps(report, indent=1, sort_keys=True, default=str))
    return code
