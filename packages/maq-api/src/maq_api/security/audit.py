"""Hash-chained, append-only audit log (``config_audit_events``; DATABASE_DESIGN §3.6).

``hash = SHA-256(prev_hash || canonical JSON of the event)``. The first event links to
``GENESIS``. ``prev_hash`` is UNIQUE, so two writers that read the same tip cannot both append
(the second insert fails, failing that transaction closed): the chain cannot fork. Details
are redacted before they are stored; no secret, code, token or password is ever recorded.
"""

from __future__ import annotations

import hashlib
import json
import threading
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from maq_api.db.models import ConfigAuditEvent
from maq_api.redaction import redact

GENESIS = "0" * 64
_LOCK = threading.Lock()


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="microseconds")


AUDIT_CHAIN_LOCK = 724002  # pg advisory lock key of the config audit chain (factory chain: 724001)


def event_hash(prev_hash: str, *, ts: datetime, actor: str | None, ip: str | None, action: str,
               severity: str, target_type: str, target_id: str | None, summary: str,
               details: dict[str, Any]) -> str:  # fmt: skip
    body = json.dumps(
        {"ts": _iso(ts), "actor": actor, "ip": ip, "action": action, "severity": severity,
         "target_type": target_type, "target_id": target_id, "summary": summary,
         "details": details},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str,
    )  # fmt: skip
    return hashlib.sha256((prev_hash + body).encode()).hexdigest()


AUDIT_LOCK_TIMEOUT = "10s"  # the longest an audited write waits for another writer's transaction


def _serialized(session: Session) -> AbstractContextManager[object]:
    """Serialize writers of the chain head.

    PostgreSQL: a transaction-scoped advisory lock only. Concurrent writers (threads, processes)
    wait for each other until COMMIT instead of reading the same head and failing the second
    transaction with an IntegrityError. The lock is re-entrant within a transaction, so a
    transaction may append several events. No process-local lock is held as well: the advisory
    lock outlives ``append()`` (until COMMIT), and a ``threading.Lock`` held while waiting for it
    would form a cycle PostgreSQL cannot detect (v03.4.6, review F-1: transaction B holds the
    advisory lock between two appends, thread A holds the threading lock and waits in PostgreSQL,
    B waits for the threading lock, and every audited write of the process hangs). The wait is
    bounded by ``AUDIT_LOCK_TIMEOUT``; the session's own ``lock_timeout`` is restored afterwards.

    SQLite (development, tests): one writer per process; UNIQUE(prev_hash) refuses a fork.
    """
    if session.get_bind().dialect.name != "postgresql":
        return _LOCK
    lock_chain(session)
    return nullcontext()


def lock_chain(session: Session) -> None:
    """PostgreSQL: take the chain's advisory lock now, held until the transaction ends (bounded
    wait, ``AUDIT_LOCK_TIMEOUT``). A caller that reads state, decides and then appends (the
    Strategy Router's "nothing new to record" check, review F-4) takes it before its reads, so two
    concurrent identical requests cannot both decide to write. SQLite: nothing (``append`` holds
    the process lock)."""
    if session.get_bind().dialect.name != "postgresql":
        return
    previous = session.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
    session.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": AUDIT_LOCK_TIMEOUT})
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_CHAIN_LOCK})
    session.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": previous})


def append(
    session: Session, *, action: str, target_type: str, summary: str,
    target_id: str | None = None, details: dict[str, Any] | None = None,
    actor: str | None = None, ip: str | None = None, severity: str = "info",
) -> ConfigAuditEvent:  # fmt: skip
    clean = redact(details or {})
    clean = clean if isinstance(clean, dict) else {"value": clean}
    clean = json.loads(json.dumps(clean, default=str))  # what JSON/JSONB will give back
    with _serialized(session):
        last = session.scalars(
            select(ConfigAuditEvent).order_by(ConfigAuditEvent.id.desc()).limit(1)
        ).first()
        prev = last.hash if last else GENESIS
        ts = datetime.now(UTC)
        fields: dict[str, Any] = {
            "actor": actor, "ip": ip, "action": action[:48], "severity": severity,
            "target_type": target_type[:32], "target_id": target_id, "summary": summary[:255],
            "details": clean,
        }  # fmt: skip
        row = ConfigAuditEvent(
            ts=ts, actor_operator_id=actor, actor_ip=ip, action=fields["action"],
            severity=severity, target_type=fields["target_type"], target_id=target_id,
            summary=fields["summary"], details=clean, prev_hash=prev,
            hash=event_hash(prev, ts=ts, **fields),
        )  # fmt: skip
        session.add(row)
        session.flush()  # an IntegrityError here (concurrent writer) fails the transaction
        return row


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    events: int
    first_bad_id: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Anchor:
    """``<id> <hash>`` of one chain event, kept outside the database (A-1, D-52)."""

    id: int
    hash: str

    def __str__(self) -> str:
        return f"{self.id} {self.hash}"

    @classmethod
    def parse(cls, text: str) -> Anchor:
        parts = text.replace(":", " ").split()
        if (len(parts) != 2 or not parts[0].isdigit() or len(parts[1]) != 64
                or any(c not in "0123456789abcdef" for c in parts[1])):  # fmt: skip
            raise ValueError("an anchor is '<id> <64 lower-case hex>' (from `maq-api audit head`)")
        return cls(int(parts[0]), parts[1])


def head(session: Session) -> Anchor | None:
    """The newest event as an anchor; ``None`` for an empty chain."""
    last = session.scalars(
        select(ConfigAuditEvent).order_by(ConfigAuditEvent.id.desc()).limit(1)
    ).first()
    return Anchor(last.id, last.hash) if last else None


def verify_chain(session: Session, anchor: Anchor | None = None) -> ChainReport:
    """Recompute the chain. With ``anchor``, the event at ``anchor.id`` must carry that hash:
    a chain rewritten consistently, or cut off before the anchor, then fails."""
    prev = GENESIS
    count = 0
    anchor_seen = anchor is None
    for row in session.scalars(select(ConfigAuditEvent).order_by(ConfigAuditEvent.id)):
        count += 1
        if row.prev_hash != prev:
            return ChainReport(False, count, row.id, "broken link")
        expected = event_hash(
            prev, ts=row.ts, actor=row.actor_operator_id, ip=row.actor_ip, action=row.action,
            severity=row.severity, target_type=row.target_type, target_id=row.target_id,
            summary=row.summary, details=row.details or {},
        )  # fmt: skip
        if row.hash != expected:
            return ChainReport(False, count, row.id, "hash mismatch (modified row)")
        if anchor is not None and row.id == anchor.id:
            if row.hash != anchor.hash:
                return ChainReport(False, count, row.id, "anchor mismatch (chain rewritten)")
            anchor_seen = True
        prev = row.hash
    if not anchor_seen:
        return ChainReport(False, count, None, "anchor not found (chain truncated)")
    return ChainReport(True, count)


def record_host_action(settings: Any, action: str, details: dict[str, Any],
                       severity: str = "warning") -> None:  # fmt: skip
    """Audit a host-side CLI action (secrets / admin). Raises if the table does not exist."""
    from maq_api.db.session import Database

    database = Database(settings.database_url)
    try:
        if "config_audit_events" not in inspect(database.engine).get_table_names():
            raise RuntimeError("audit table absent (migration 0004 not applied)")
        with database.session() as session:
            append(session, action=action, target_type="host", summary=f"host action {action}",
                   details=details, severity=severity)  # fmt: skip
    finally:
        database.dispose()
