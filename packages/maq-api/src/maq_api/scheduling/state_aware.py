"""State-aware refinement of the scheduler gate (v03.23.0). OFF unless the ``state_scheduler`` capability is active.

It runs AFTER ``gate.decide`` and can only turn a ``start`` into a ``skip``: no daily or hourly limit, cooldown, base
interval or account budget is read, raised or bypassed here, so the number of paid analyses can only fall.

States, first match: ``plan_active``, ``position_new`` (younger than 15 minutes), ``position_stable``,
``no_position``. With a position or a plan, the same trigger for the same state is not analysed twice; any other
material market change passes. Starvation protection: when the last analysis is older than
twice the periodic interval, whatever the gate allowed passes.

While the capability is off, ``measure`` records what this policy WOULD have done next to what the gate did: the starts it
would have skipped and the moments it would have asked for an analysis of an open position. Nothing is started for them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.scheduling.gate import Decision

NEW_POSITION: Final = timedelta(minutes=15)
MATERIAL: Final = frozenset({"strategy_setup", "breakout", "trend_change", "volatility_expansion"})


@dataclass(frozen=True)
class TradingState:
    position_id: str | None = None
    position_opened_at: datetime | None = None
    plan_id: str | None = None
    symbol: str | None = (
        None  # the trigger's instrument: another instrument's position never counts
    )

    def name(self, now: datetime) -> str:
        if self.plan_id is not None:
            return "plan_active"
        if self.position_id is None:
            return "no_position"
        new = self.position_opened_at is not None and now - self.position_opened_at < NEW_POSITION
        return "position_new" if new else "position_stable"

    def key(self, trigger: Mapping[str, Any]) -> str:
        return "|".join(
            (
                self.symbol or "-",
                self.plan_id or "-",
                self.position_id or "-",
                str(trigger.get("key")),
            )
        )


def refine(decision: Decision, state: TradingState, *, now: datetime, last_start: datetime | None,
           last_state_key: str | None, settings: Mapping[str, Any]) -> Decision:  # fmt: skip
    """The gate's decision, or a skip with a ``state_*`` code."""
    if decision.action != "start" or decision.trigger is None:
        return decision
    trigger = decision.trigger
    periodic = timedelta(minutes=int(settings.get("periodic_context_minutes", 60)))
    if last_start is None or now - last_start >= 2 * periodic:
        return decision  # starvation protection
    name = state.name(now)
    if (
        name != "no_position"
        and last_state_key is not None
        and state.key(trigger) == last_state_key
    ):
        return Decision(
            "skip",
            "state_unchanged",
            trigger,
            f"{name}: the same state was analysed at {last_start}",
        )
    if trigger.get("kind") in MATERIAL:
        return decision
    if name == "plan_active":
        return Decision(
            "skip", "state_plan_active", trigger, "a local plan is waiting; no material change"
        )
    if name == "position_new":
        return Decision(
            "skip", "state_position_new", trigger, "the position is younger than 15 minutes"
        )
    if name == "position_stable" and now - last_start < periodic:
        return Decision(
            "skip",
            "state_position_stable",
            trigger,
            "a stable position was analysed within the period",
        )
    return decision


EXPIRING: Final = timedelta(minutes=30)
ADVERSE_R: Final = -0.5
RECENT: Final = timedelta(minutes=30)
KEEP_SEEN: Final = 60
BASIS: Final = "started_runs"  # SCH-3: before v03.35.0 every refused start counted as well


def wanted(state: TradingState, *, now: datetime, last_start: datetime | None, expires_at: datetime | None,
           current_r: float | None) -> str | None:  # fmt: skip
    """The position event that would deserve an analysis of its own, highest priority first; None: no such event."""
    if state.position_id is None or (last_start is not None and now - last_start < RECENT):
        return None
    if current_r is not None and current_r <= ADVERSE_R:
        return "position_adverse"
    if expires_at is not None and timedelta(0) < expires_at - now <= EXPIRING:
        return "position_expiring"
    return None


def renewed(record: Mapping[str, Any] | None, now: datetime) -> dict[str, Any]:
    """The stored counters. Counters of the earlier basis are kept apart under ``earlier`` and the count begins again."""
    old = dict(record or {})
    if not old or old.get("basis") == BASIS:
        return {**old, "basis": BASIS}
    kept = {k: old.get(k) for k in ("since", "gate_starts", "would_skip", "would_ask")}
    return {"basis": BASIS, "since": now.isoformat(), "seen": list(old.get("seen") or []), "earlier": {**kept, "until": now.isoformat()}}


def measure(record: Mapping[str, Any] | None, gate: Decision, refined: Decision, extra: str | None,
            state: TradingState, now: datetime) -> dict[str, Any]:  # fmt: skip
    """The comparison counters after one scheduler tick (a pure function of the stored record). The caller keeps the count of a
    start only when the run has started (SCH-3)."""
    old = renewed(record, now)
    out: dict[str, Any] = {
        "since": old.get("since") or now.isoformat(), "gate_starts": int(old.get("gate_starts") or 0),
        "would_skip": dict(old.get("would_skip") or {}), "would_ask": dict(old.get("would_ask") or {}),
        "seen": list(old.get("seen") or []), "last": old.get("last"), "basis": BASIS,
        **({"earlier": old["earlier"]} if old.get("earlier") else {}),
    }  # fmt: skip
    if gate.action == "start":
        out["gate_starts"] += 1
        if refined.action != "start":
            out["would_skip"][refined.code] = int(out["would_skip"].get(refined.code) or 0) + 1
        out["last"] = {"at": now.isoformat(), "gate": gate.code, "policy": refined.code}
    elif extra is not None:
        key = f"{extra}|{state.position_id}"  # one event per position, however many ticks see it
        if key not in out["seen"]:
            out["seen"] = [*out["seen"], key][-KEEP_SEEN:]
            out["would_ask"][extra] = int(out["would_ask"].get(extra) or 0) + 1
    return out
