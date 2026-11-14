"""System events: write with retention, read newest first."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from maq_api.db.models import SystemEvent, utcnow
from maq_api.redaction import redact
from maq_api.status import EventCategory, Severity


class EventRecorder:
    """Appends ``SystemEvent`` rows and keeps the table below ``retention`` rows."""

    PRUNE_EVERY = 200

    def __init__(self, retention: int) -> None:
        self.retention = retention
        self._writes = 0

    def record(
        self,
        session: Session,
        category: EventCategory,
        severity: Severity,
        code: str,
        message: str,
        *,
        source: str = "maq-api",
        details: dict[str, Any] | None = None,
        ts: datetime | None = None,
    ) -> SystemEvent:
        event = SystemEvent(
            ts=ts or utcnow(),
            category=category.value,
            severity=severity.value,
            code=code[:64],
            message=redact(message),
            source=source[:64],
            details=redact(details) if details else None,
        )
        session.add(event)
        self._writes += 1
        if self._writes % self.PRUNE_EVERY == 0:
            session.flush()
            self.prune(session)
        return event

    def prune(self, session: Session) -> int:
        """Delete the oldest rows beyond the retention limit; returns how many."""
        total = session.scalar(select(func.count(SystemEvent.id))) or 0
        excess = total - self.retention
        if excess <= 0:
            return 0
        cutoff = session.scalar(
            select(SystemEvent.id).order_by(SystemEvent.id).offset(excess - 1).limit(1)
        )
        if cutoff is None:
            return 0
        result = session.execute(delete(SystemEvent).where(SystemEvent.id <= cutoff))
        return int(getattr(result, "rowcount", 0) or 0)


def list_events(
    session: Session,
    *,
    category: str | None = None,
    severity: str | None = None,
    before_id: int | None = None,
    limit: int = 100,
) -> list[SystemEvent]:
    query = select(SystemEvent).order_by(SystemEvent.id.desc()).limit(limit)
    if category:
        query = query.where(SystemEvent.category == category)
    if severity:
        query = query.where(SystemEvent.severity == severity)
    if before_id is not None:
        query = query.where(SystemEvent.id < before_id)
    return list(session.scalars(query))
