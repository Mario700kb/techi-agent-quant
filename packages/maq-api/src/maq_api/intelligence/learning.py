"""A7 Learning Engine evidence ingestion with STRICT learning eligibility.

``ingest`` takes a ``techi-ai-evidence/1`` document and returns the only records a future Learning
Engine may use. Eligibility is re-derived here and never trusted from a flag alone: a record is
accepted only if it says ``learning_eligible: true`` AND it was opened and closed before the OD-06
boundary AND its linked decision snapshot (when present) was taken before it AND it carries no price
level. Everything else is excluded with its reason and counted. Protected-window evidence is
monitoring only (OD-07 open): it is never accepted, whatever its flags say. No learning, tuning or
selection happens here; this is the gate in front of it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

DATASET_SCHEMA: Final = "techi-learning-dataset/1"
EVIDENCE_SCHEMA: Final = "techi-ai-evidence/1"
PROTECTED_FROM: Final = datetime(2026, 8, 10, tzinfo=UTC)  # OD-06 A
PRICE_KEYS: Final = frozenset({"entry_price", "stop_loss", "take_profit", "exit_price", "last_price",
                               "bid", "ask", "open", "high", "low", "close", "price"})  # fmt: skip
REQUIRED: Final = (
    "trade_id",
    "run_id",
    "epoch",
    "opened_at",
    "closed_at",
    "decision",
    "plan",
    "outcome",
)


class EvidenceRejected(ValueError):
    pass


def _time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    return {k for v in value for k in _keys(v)} if isinstance(value, list) else set()


def why_excluded(record: Mapping[str, Any]) -> str | None:
    """The first reason this record may not be learned from; None when it is eligible."""
    missing = [k for k in REQUIRED if k not in record]
    if missing:
        return "malformed"
    if record.get("learning_eligible") is not True:
        return "flagged_not_eligible"
    opened, closed = _time(record.get("opened_at")), _time(record.get("closed_at"))
    if opened is None or closed is None:
        return "malformed"
    if opened >= PROTECTED_FROM or closed >= PROTECTED_FROM:
        return "protected_window"
    snapshot = record.get("snapshot")
    if isinstance(snapshot, dict) and snapshot.get("protected_window"):
        return "protected_window"
    if _keys(record) & PRICE_KEYS:
        return "price_level_present"
    return None


def ingest(evidence: Mapping[str, Any]) -> dict[str, Any]:
    if evidence.get("schema") != EVIDENCE_SCHEMA:
        raise EvidenceRejected(f"expected {EVIDENCE_SCHEMA}")
    records = list(evidence.get("records") or [])
    accepted: list[Mapping[str, Any]] = []
    excluded: Counter[str] = Counter()
    for record in records:
        reason = why_excluded(record)
        if reason is None:
            accepted.append(record)
        else:
            excluded[reason] += 1
    source = hashlib.sha256(json.dumps(records, sort_keys=True, default=str).encode()).hexdigest()
    return {
        "schema": DATASET_SCHEMA,
        "source_schema": EVIDENCE_SCHEMA,
        "source_sha256": source,
        "records_in": len(records),
        "accepted": len(accepted),
        "excluded": dict(excluded),
        "rules": [
            "learning_eligible must be true",
            "opened and closed before 2026-08-10T00:00Z (OD-06 A)",
            "linked snapshot not in the protected window",
            "no price level anywhere in the record",
            "protected-window evidence is monitoring only until OD-07",
        ],
        "records": accepted,
    }
