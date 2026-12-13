"""F23 (independent audit 2026-12-13): read-only research-worker lease status (``techi-worker-leases/1``).

Derived from ``research_jobs`` only (no new column, no write): a lease records only its expiry, so the lease start is
``lease_expires_at - jobs.LEASE`` (every production lease uses the default TTL; reported as ``derived``).

* ``active``: leased jobs whose lease has not expired; the OLDEST one is reported with its age;
* ``expired``: leased jobs whose lease expired (the worker died or stalled; ``jobs.lease`` hands them out again);
* ``stuck``: true when an expired lease exists, or the oldest active lease is older than ``STUCK_AFTER`` (the worker
  gives up waiting for the launcher after the wall limit + its margin, 900 + 120 s, then fails the job; a lease older
  than that is not progressing);
* ``oldest_queued_age_seconds``: queue lag of the oldest queued job.

Bounded: three aggregate / ``LIMIT 1`` queries on the ``(state, created_at)`` index, whatever the table size. A
heartbeat (``deploy/research-worker/healthcheck.py``) says the worker loop is alive; this says whether jobs move.
Neither says that a backtest succeeded.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from maq_api.db.models import ResearchJob
from maq_api.research import jobs

FORMAT: Final = "techi-worker-leases/1"
#: the worker's launcher wait (wall 900 s + margin 120 s) plus one minute of staging / recording
STUCK_AFTER: Final = timedelta(seconds=900 + 120 + 60)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def leasable(session: Session, kind: str, *, now: datetime | None = None) -> bool:
    """Is a job of ``kind`` waiting to be leased (queued, or leased with an expired lease)? Read only, ``LIMIT 1``;
    the same condition as ``jobs.lease``."""
    now = now or datetime.now(UTC)
    found = session.scalar(
        select(ResearchJob.id)
        .where(ResearchJob.kind == kind,
               or_(ResearchJob.state == "queued",
                   (ResearchJob.state == "leased") & (ResearchJob.lease_expires_at <= now)))
        .limit(1)
    )  # fmt: skip
    return found is not None


def lease_report(session: Session, *, now: datetime | None = None,
                 stuck_after: timedelta = STUCK_AFTER) -> dict[str, Any]:  # fmt: skip
    """The lease status above. Never writes; never raises for an empty table."""
    now = now or datetime.now(UTC)
    leased = ResearchJob.state == "leased"
    active = int(session.scalar(select(func.count()).select_from(ResearchJob)
                                .where(leased, ResearchJob.lease_expires_at > now)) or 0)  # fmt: skip
    expired = int(session.scalar(select(func.count()).select_from(ResearchJob)
                                 .where(leased, ResearchJob.lease_expires_at <= now)) or 0)  # fmt: skip
    row = session.scalars(
        select(ResearchJob).where(leased, ResearchJob.lease_expires_at > now)
        .order_by(ResearchJob.lease_expires_at, ResearchJob.id).limit(1)
    ).first()  # fmt: skip
    oldest: dict[str, Any] | None = None
    age: float | None = None
    if row is not None and (expires := _aware(row.lease_expires_at)) is not None:
        started = expires - jobs.LEASE
        age = max(0.0, (now - started).total_seconds())
        oldest = {"job_id": row.id, "kind": row.kind, "lease_owner": row.lease_owner,
                  "attempts": row.attempts, "leased_at": started.isoformat(), "leased_at_basis": "derived",
                  "lease_expires_at": expires.isoformat(), "age_seconds": round(age, 1)}  # fmt: skip
    queued_at = _aware(session.scalar(select(func.min(ResearchJob.created_at))
                                      .where(ResearchJob.state == "queued")))  # fmt: skip
    stuck = expired > 0 or (age is not None and age > stuck_after.total_seconds())
    return {
        "format": FORMAT,
        "active": active,
        "expired": expired,
        "oldest_active": oldest,
        "stuck": stuck,
        "stuck_after_seconds": int(stuck_after.total_seconds()),
        "oldest_queued_age_seconds": None
        if queued_at is None
        else round(max(0.0, (now - queued_at).total_seconds()), 1),
        "notice": "liveness of the job queue only; never evidence that a backtest succeeded",
    }
