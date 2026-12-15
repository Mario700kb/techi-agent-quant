"""State-aware refinement of the scheduler gate (v03.23.0). OFF unless the ``state_scheduler`` capability is active.

It runs AFTER ``gate.decide`` and can only turn a ``start`` into a ``skip``: no daily or hourly limit, cooldown, base
interval or account budget is read, raised or bypassed here, so the number of paid analyses can only fall.

States, first match: ``plan_active``, ``position_new`` (younger than 15 minutes), ``position_stable``,
``no_position``. With a position or a plan, the same trigger for the same state is not analysed twice; any other
material market change passes. Starvation protection: when the last analysis is older than
twice the periodic interval, whatever the gate allowed passes.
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
