"""Read-only access to the engine's hash-chained event log (``logs/events.db``).

The log belongs to ``maq_engine.EventStore``; this module opens it with
``mode=ro`` so the API can never append, and never creates it.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from maq_api.redaction import redact


def read_engine_events(
    path: Path, *, limit: int = 100, kind: str | None = None, before_seq: int | None = None
) -> tuple[bool, list[dict[str, Any]]]:
    """``(available, events)``, newest first. Unavailable when the file does not exist."""
    if not path.is_file():
        return False, []
    uri = f"{path.resolve().as_uri()}?mode=ro"
    query = "SELECT seq, event_id, ts, kind, cycle_id, payload, hash FROM events"
    clauses: list[str] = []
    params: list[str | int] = []
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if before_seq is not None:
        clauses.append("seq < ?")
        params.append(before_seq)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY seq DESC LIMIT ?"
    params.append(limit)
    try:
        # sqlite3's own context manager only commits; closing() really closes the file.
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            rows = connection.execute(query, params).fetchall()
    except sqlite3.Error:
        return False, []
    events = []
    for seq, event_id, ts, kind_, cycle_id, payload, digest in rows:
        try:
            body = json.loads(payload)
        except ValueError:
            body = {"unparseable": True}
        events.append(
            {
                "seq": seq,
                "event_id": event_id,
                "ts": ts,
                "kind": kind_,
                "cycle_id": cycle_id,
                "hash": digest,
                "payload": redact(body),
            }
        )
    return True, events
