"""Why a provider gave no usable answer, by kind, from the recorded calls (``agent_outputs``). Read only.

The one classifier of a recorded error. It names a kind and never repeats the error's text; an error it does not know is ``other``.
It changes nothing: which agent is asked, its vote, its weight and the quorum do not read it.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AnalysisRun

MAX_ROWS: Final = 5000
_HTTP: Final = re.compile(r"\b(?:Error code:|HTTP) (\d{3})\b")

#: first match wins: what the provider said, before the bare status code
_TEXTS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("spending_cap", ("spending cap",)),
    ("no_credit", ("credits are depleted", "no credits remaining", "credit balance is too low", "insufficient balance", "insufficient_quota")),
    ("cut_off", ("cut off", "stopped early")),
    ("no_content", ("no content", "returned no answer")),
    ("declined", ("declined the request",)),
    ("invalid_schema", ("schema validation failed",)),
    ("invalid_json", ("no complete json", "failed to parse json", "malformed answer")),
    ("timeout", ("timed out", "timeout")),
)  # fmt: skip
_CODES: Final = {400: "invalid_request", 401: "auth", 402: "no_credit", 403: "auth", 404: "not_found", 408: "timeout", 410: "not_found", 429: "rate_limit"}
_NETWORK: Final = ("connecterror", "connection error", "apiconnectionerror", "unreachable", "readerror", "remoteprotocolerror")
#: only the operator can end these: a key, a balance or a limit at the provider
OPERATOR: Final = frozenset({"spending_cap", "no_credit", "auth"})


def kind(error: str | None, status: str | None = None) -> str:
    text = (error or "").lower()
    for name, words in _TEXTS:
        if any(w in text for w in words):
            return name
    found = _HTTP.search(error or "")
    if found is not None:
        code = int(found.group(1))
        return "provider_unavailable" if code >= 500 else _CODES.get(code, "other")
    if any(w in text for w in _NETWORK):
        return "network"
    return "timeout" if status == "timeout" else "other"


def summary(db: Session, since: datetime, until: datetime | None = None) -> dict[str, Any]:
    """Failed calls of the real runs by agent and kind, beside the partial runs they left."""
    r, o = AnalysisRun, AgentOutput
    real = [r.started_at >= since, r.simulated.is_(False), *([r.started_at < until] if until is not None else [])]
    rows = db.execute(select(o.run_id, o.agent_id, o.status, o.error, o.tokens_out, r.status.label("run"), r.started_at).join(r, r.id == o.run_id)
                      .where(*real, o.status != "ok").order_by(r.started_at.desc(), o.id).limit(MAX_ROWS)).all()  # fmt: skip
    partial = set(db.scalars(select(r.id).where(*real, r.status == "partial")))
    runs = len(db.scalars(select(r.id).where(*real)).all())
    counts: Counter[tuple[str, str]] = Counter()
    last: dict[tuple[str, str], datetime] = {}
    billed: Counter[tuple[str, str]] = Counter()
    causes: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        key = (row.agent_id, kind(row.error, row.status))
        counts[key] += 1
        billed[key] += bool(row.tokens_out)
        last.setdefault(key, row.started_at)
        if row.run_id in partial:
            causes[row.run_id].add(row.agent_id)
    share: Counter[str] = Counter(a for agents in causes.values() for a in agents)
    return {
        "runs": runs, "partial_runs": len(partial), "partial_runs_without_a_failed_call": len(partial - causes.keys()),
        "partial_runs_by_agent": [{"agent": a, "n": n} for a, n in share.most_common()],
        "failures": [{"agent": a, "kind": k, "n": n, "last_at": last[(a, k)].isoformat(), "billed": billed[(a, k)], "operator_action": k in OPERATOR}
                     for (a, k), n in counts.most_common()],
        "complete": len(rows) < MAX_ROWS,
        "note": "One partial run can name several agents. billed: the provider reported output tokens for an answer nobody could use. "
                "operator_action: only a change at the provider ends it (key, balance, limit).",
    }  # fmt: skip
