"""A7 V3: the exact market snapshot each live analysis decided on, kept with its run (no migration).

Recorded inside ``AnalysisRun.provenance["decision_snapshot"]`` (redacted like the rest of the
provenance): the snapshot the agents read, its sha256, the sha256 of every agent's system prompt and
of the output schema, and the hold-out flags. Agent answers stay in ``agent_outputs`` (model, tokens,
payload) and the ensemble in ``fusion_decisions``; together they make a run replayable on the same
input. Snapshots on or after the OD-06 boundary are monitoring records: ``learning_eligible`` is
false until the PAPER forward-data policy (OD-07) decides otherwise. Recording never changes what
the agents receive or how fusion decides.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

SCHEMA: Final = "techi-decision-snapshot/1"
PROTECTED_FROM: Final = datetime(2026, 8, 10, tzinfo=UTC)  # OD-06 A


def sha256_json(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def record(snapshot: Mapping[str, Any] | None, *, prompts: Mapping[str, str] | None = None,
           schema: Mapping[str, Any] | None = None) -> dict[str, Any] | None:  # fmt: skip
    """The provenance block of one decision; None when there was no snapshot."""
    if not snapshot:
        return None
    taken = _time(snapshot.get("timestamp"))
    protected = taken is None or taken >= PROTECTED_FROM
    return {
        "schema": SCHEMA,
        "sha256": sha256_json(snapshot),
        "taken_at": taken.isoformat() if taken else None,
        "prompt_sha256": {k: sha256_text(v) for k, v in sorted((prompts or {}).items())},
        "output_schema_sha256": sha256_json(schema) if schema is not None else None,
        "protected_window": protected,
        "learning_eligible": not protected,
        "body": dict(snapshot),
    }
