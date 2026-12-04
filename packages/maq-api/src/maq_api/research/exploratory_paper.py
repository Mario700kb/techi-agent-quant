"""Exploratory PAPER for deterministic strategies (OD-40, 2026-12-04): NOT FINANCIALLY QUALIFIED — EXPLORATORY PAPER.

An enrollment is an immutable versioned document (``config_versions`` kind ``exploratory_paper``). The research worker
replays the enrolled declarative strategy version on CLOSED market candles since its enrollment (the research engine,
in process: warm-up from earlier candles, one decision per closed bar, virtual positions only, the campaign's modeled
costs) and appends a version only when the virtual state changed (or a daily heartbeat). A replay from the candle
history is deterministic, so a restart recovers by replaying; a signal can never be taken twice.

* It is NEVER an order: this module and the replay import no broker, gateway or order path; ``maq_core.safety`` locks
  are untouched. It is not AI Fusion PAPER (``signal_paper``) and never writes its tables.
* It is never a qualification input, never learning-eligible and never shown to a generator: the candles are live data
  after the hold-out boundary (monitoring only, OD-07).
* ``EXPLORATORY_PAPER_RELEASED`` is a reviewed code constant (False): until it is released, no enrollment can be
  created and the worker replays nothing. Enrollment also needs an eligible strategy (development + robustness passed)
  and either an operator request or an authorized campaign policy (``auto_enroll`` within ``max_strategies``).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

KIND: Final = "exploratory_paper"
FORMAT: Final = "techi-exploratory-paper/1"
LABEL: Final = "NOT FINANCIALLY QUALIFIED — EXPLORATORY PAPER"
EXPLORATORY_PAPER_RELEASED: Final = False
STATUSES: Final = ("active", "suspended", "stopped")
STALE_BARS: Final = 3  # a feed older than 3 bars is stale: no new decision, the state says why
MAX_DRAWDOWN_DEFAULT: Final = 0.10  # virtual risk limit: the G3 bound; breached = suspended
SHA = re.compile(r"^[0-9a-f]{64}$")
KEYS: Final = frozenset({"format", "label", "strategy_version", "campaign", "cost_model", "symbol", "timeframe",
                         "enrolled_at", "limits", "status", "state", "reason", "broker_orders"})  # fmt: skip


def _bad(message: str, field_: str = "enrollment") -> cv.VersionError:
    return cv.VersionError(422, "invalid_enrollment", message, field_)


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    extra = set(content) - KEYS
    if extra:
        raise _bad(f"unknown field {sorted(extra)[0]}", sorted(extra)[0])
    if content.get("format") != FORMAT or content.get("label") != LABEL:
        raise _bad(f"format {FORMAT} with the label {LABEL!r}", "label")
    if content.get("broker_orders") is not False:
        raise _bad(
            "broker_orders: always false (exploratory PAPER never submits an order)",
            "broker_orders",
        )
    for key in ("strategy_version", "cost_model"):
        if not SHA.match(str(content.get(key))):
            raise _bad(f"{key}: a sha256", key)
    if content.get("status") not in STATUSES:
        raise _bad(f"status: one of {', '.join(STATUSES)}", "status")
    limits = content.get("limits") or {}
    if (
        not isinstance(limits, dict)
        or not 0 < float(limits.get("max_drawdown", 0)) <= MAX_DRAWDOWN_DEFAULT
    ):
        raise _bad("limits.max_drawdown: 0 < x <= 0.10", "limits")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Exploratory PAPER",
                               permission=Permission.OPERATE))  # fmt: skip


def enroll(session: Session, actor: str, *, strategy_version: str, campaign: str | None, cost_model: str,
           symbol: str, timeframe: str, eligible: bool, now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """Create an enrollment (refused while unreleased or for a strategy that is not eligible)."""
    if not EXPLORATORY_PAPER_RELEASED:
        raise cv.VersionError(
            409, "not_released", "exploratory PAPER is not released (EXPLORATORY_PAPER_RELEASED)"
        )
    if not eligible:
        raise cv.VersionError(
            409, "not_eligible", "only a development + robustness pass is eligible (OD-40)"
        )
    content = {"format": FORMAT, "label": LABEL, "strategy_version": strategy_version, "campaign": campaign,
               "cost_model": cost_model, "symbol": symbol, "timeframe": timeframe,
               "enrolled_at": (now or datetime.now(UTC)).isoformat(), "limits": {"max_drawdown": MAX_DRAWDOWN_DEFAULT},
               "status": "active", "state": None, "reason": "enrolled", "broker_orders": False}  # fmt: skip
    key = f"xp-{len(cv.documents(session, KIND)) + 1:04d}"
    return cv.view(
        cv.propose(session, actor, KIND, key, content, note="exploratory PAPER enrollment")
    )


def active(session: Session) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for d in cv.documents(session, KIND):
        content = dict(cv.get_version(session, KIND, d["key"], d["latest_version"]).content)
        if content["status"] == "active":
            out.append((d["key"], content))
    return out


def record_state(session: Session, actor: str, key: str, content: dict[str, Any], state: dict[str, Any],
                 *, status: str | None = None, reason: str | None = None) -> None:  # fmt: skip
    new = {
        **content,
        "state": state,
        "status": status or content["status"],
        "reason": reason or content["reason"],
    }
    cv.propose(session, actor, KIND, key, new, note=f"exploratory PAPER {new['status']}")


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        content = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        out.append({"key": d["key"], "versions": d["latest_version"], **content})
    return out
