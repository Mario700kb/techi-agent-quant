"""Capabilities of AI Fusion 2.x: what exists, what is allowed, what is switched on.

A capability is ON only when both agree:

1. the server ceiling ``MAQ_API_FUSION2_CAPABILITIES`` (comma-separated names; default empty = nothing), and
2. the operator's stored switch (``dashboard_settings`` ``fusion2_flags``; reauth, audited). Since v03.24.0 the approved
   activation plan (``activation``, one reauthenticated approval of its sha256) may set a switch on the operator's behalf.

With an empty ceiling no database row is read, so a deployment, restart or migration can never activate
anything. ``emergency_stop`` clears every stored switch. S1 (a virtual scalping experiment) is a code constant: no
setting reaches it. It stays False until a structured scalping plan source exists (``activation.s1_gates``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.db.models import DashboardSetting
from maq_api.services.ai_accounts import ConfigError

SETTINGS_KEY: Final = "fusion2_flags"
SCALPING_S1_RELEASED: Final = False

PARALLEL_AI: Final = "parallel_ai"
VERSIONED_ENTRY: Final = "versioned_entry"
POSITION_INTELLIGENCE: Final = "position_intelligence"
POSITION_MANAGEMENT: Final = "position_management"
LOCAL_PLANS: Final = "local_plans"
STATE_SCHEDULER: Final = "state_scheduler"
SHADOW_PAPER: Final = "shadow_paper"
SCALPING_S0: Final = "scalping_s0"


@dataclass(frozen=True)
class Capability:
    name: str
    label: str
    scope: str  # what ON changes: "live_analysis", "scheduler", "shadow_ledger" or "measurement"
    requires: tuple[str, ...] = ()
    wired: bool = True  # False: the contract and engine exist, no production path calls them yet
    note: str = ""


CAPABILITIES: Final[tuple[Capability, ...]] = (
    Capability(PARALLEL_AI, "Parallel AI providers", "live_analysis",
               note="The same single call per agent, sent at the same time. Prompts, weights and limits unchanged."),
    Capability(STATE_SCHEDULER, "State-aware scheduler", "scheduler",
               note="Can only skip or delay an analysis the existing gate already allowed; never adds one."),
    Capability(SHADOW_PAPER, "Shadow PAPER ledger", "shadow_ledger",
               note="Also needs a started experiment. Never writes the baseline ledger."),
    Capability(POSITION_MANAGEMENT, "Active position management (P4, P5)", "shadow_ledger", (SHADOW_PAPER,),
               note="Moves virtual stops of the shadow ledger only."),
    Capability(LOCAL_PLANS, "Local plan manager", "shadow_ledger", (SHADOW_PAPER, VERSIONED_ENTRY),
               note="Arms and triggers virtual plans; fills go to the shadow ledger only."),
    Capability(VERSIONED_ENTRY, "Versioned MARKET / LIMIT entry", "shadow_ledger", (SHADOW_PAPER,),
               note="The baseline PAPER engine keeps its recorded v1 semantics."),
    Capability(POSITION_INTELLIGENCE, "Position intelligence", "live_analysis", (SHADOW_PAPER, POSITION_MANAGEMENT),
               note="While a position is open, the scheduled request also asks how to manage it. Advice only; no extra "
               "request, a small extra cost with a daily limit."),
    Capability(SCALPING_S0, "Scalping S0 measurement", "measurement",
               note="Passive statistics of quotes already read by the monitor. No extra gateway request."),
)  # fmt: skip
BY_NAME: Final = {c.name: c for c in CAPABILITIES}


def parse_ceiling(value: str | None) -> frozenset[str]:
    """``MAQ_API_FUSION2_CAPABILITIES``. An unknown name refuses the whole value (fail closed at start-up)."""
    names = frozenset(part.strip() for part in (value or "").split(",") if part.strip())
    unknown = sorted(names - BY_NAME.keys())
    if unknown:
        raise ValueError(f"unknown AI Fusion 2.0 capability: {', '.join(unknown)}")
    return names


def stored(db: Session) -> dict[str, Any]:
    row = db.get(DashboardSetting, SETTINGS_KEY)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


def switched_on(db: Session) -> frozenset[str]:
    """The stored switches. Only a literal ``true`` of a known name counts."""
    flags = stored(db).get("flags")
    return frozenset(n for n in BY_NAME if isinstance(flags, dict) and flags.get(n) is True)


def effective(ceiling: Iterable[str], switches: Iterable[str]) -> frozenset[str]:
    """Allowed AND switched on AND wired, with every prerequisite also effective."""
    allowed = {n for n in set(ceiling) & set(switches) if n in BY_NAME and BY_NAME[n].wired}
    while True:
        kept = {n for n in allowed if set(BY_NAME[n].requires) <= allowed}
        if kept == allowed:
            return frozenset(kept)
        allowed = kept


def active(ceiling: frozenset[str], db: Session) -> frozenset[str]:
    return effective(ceiling, switched_on(db)) if ceiling else frozenset()


# v03.24.0: these change the live analysis; they are only switched on under an approved activation, whose rollback rules
# then watch them
GUARDED: Final = (PARALLEL_AI, POSITION_INTELLIGENCE, STATE_SCHEDULER)


def lock(db: Session) -> None:
    """One writer of the switches at a time. Always taken before the audit chain's lock."""
    db.get(DashboardSetting, SETTINGS_KEY, with_for_update=True, populate_existing=True)


def view(ceiling: frozenset[str], db: Session) -> list[dict[str, Any]]:
    switches = switched_on(db)
    on = effective(ceiling, switches)
    return [{"name": c.name, "label": c.label, "scope": c.scope, "requires": list(c.requires), "note": c.note,
             "wired": c.wired, "server_allowed": c.name in ceiling, "switched_on": c.name in switches,
             "active": c.name in on} for c in CAPABILITIES]  # fmt: skip


def _store(db: Session, actor: str | None, flags: dict[str, bool], action: str, summary: str,
           severity: str) -> None:  # fmt: skip
    from maq_api.security import audit

    value = {"flags": flags, "updated_by": actor, "updated_at": datetime.now(UTC).isoformat()}
    row = db.get(DashboardSetting, SETTINGS_KEY)
    if row is None:
        db.add(DashboardSetting(key=SETTINGS_KEY, value=value))
    else:
        row.value = value
    audit.append(db, action=action, target_type="fusion2", target_id=SETTINGS_KEY, actor=actor,
                 severity=severity, summary=summary, details={"flags": flags})  # fmt: skip


def update(
    db: Session, actor: str | None, ceiling: frozenset[str], changes: dict[str, bool], reason: str = ""
) -> frozenset[str]:
    """Store switches (the caller did the reauth). Refuses what the server ceiling does not allow."""
    lock(db)
    unknown = sorted(set(changes) - BY_NAME.keys())
    if unknown:
        raise ConfigError(422, "unknown_capability", ", ".join(unknown), unknown[0])
    for name, value in changes.items():
        if value and not BY_NAME[name].wired:
            raise ConfigError(
                409, "not_released", f"{name} has no production path in this release", name
            )
        if value and name not in ceiling:
            raise ConfigError(
                409, "server_ceiling", f"{name} is not allowed by the server configuration", name
            )
    flags = {n: n in switched_on(db) for n in BY_NAME} | changes
    on = effective(ceiling, {n for n, v in flags.items() if v})
    missing = sorted(n for n, v in changes.items() if v and n not in on)
    if missing:
        needs = sorted({r for n in missing for r in BY_NAME[n].requires} - on)
        raise ConfigError(
            409,
            "missing_prerequisite",
            f"{', '.join(missing)} also needs {', '.join(needs)}",
            missing[0],
        )
    # dependents of a switched-off prerequisite and names outside the ceiling are cleared, so nothing comes back later
    # without its own confirmation
    flags = {n: n in on for n in BY_NAME}
    why = f" ({reason})" if reason else ""
    _store(db, actor, flags, "config.fusion2_flags",
           f"AI Fusion switches: {', '.join(sorted(on)) or 'all off'}{why}"[:250], "warning")  # fmt: skip
    return on


def emergency_stop(db: Session, actor: str | None, reason: str) -> None:
    """Every switch off. Risk-reducing: no reauth. The baseline PAPER engine is not touched."""
    _store(db, actor, dict.fromkeys(BY_NAME, False), "fusion2.emergency_stop",
           f"AI Fusion 2.0 experimental functions stopped: {reason}"[:250], "warning")  # fmt: skip
