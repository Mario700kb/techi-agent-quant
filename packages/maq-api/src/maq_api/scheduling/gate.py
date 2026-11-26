"""May a scanner event (or the periodic context) start an AI analysis now? Pure and deterministic.

The checks run in a fixed order and the first refusal wins (its code is logged):

1. ``busy``                  one analysis at a time (the existing ``AnalysisService.active``).
2. ``max_runs_per_day``      the schedule's scheduled runs today (``sched-`` requests, UTC day).
3. ``duplicate``             the same trigger (kind, timeframe, direction, strategy version)
                             already started an analysis within ``dedup_minutes``.
4. ``cooldown``              fewer than ``cooldown_minutes`` (>= 10) since the last start.
5. ``max_cycles_per_hour``   starts within the last 60 minutes.
6. ``account_limit``         a selected agent's AI account has no call left today (scheduled runs
                             keep the plain ``daily_call_limit``; the v03.4.8 reserve applies to
                             the other callers, see ``analysis_schedule.reserved_calls``).
7. ``dry_run``               everything passed, but the mode is in dry run: no AI call.

A refused trigger is dropped (it is not queued until the cooldown ends: a setup is time-bound);
only a start that could not happen for a reason outside this gate (stale data, an account refusal
at create) may be re-tried, at most ``retry_budget`` times (default 0) and never by re-calling a
provider: the retry is a new scheduled request after a new freshness check.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from maq_api.scheduling.scanner import TIMEFRAME_MINUTES, ScanEvent
from maq_api.scheduling.settings import EVENT_KINDS, NON_TRIGGERS, Mode

BAR_EVENTS = frozenset({"trend_change", "momentum_change", "volatility_expansion", "breakout"})
PENDING_MAX_AGE = timedelta(minutes=15)


@dataclass(frozen=True)
class GateInput:
    mode: Mode
    settings: Mapping[str, Any]
    now: datetime
    events: Sequence[ScanEvent]
    analysis_timeframe: str
    busy: bool = False
    runs_today: int = 0
    max_runs_per_day: int = 40
    starts: Sequence[
        datetime
    ] = ()  # AI analyses started by this scheduler (real, or virtual in dry run)
    last_periodic_at: datetime | None = None
    recent_triggers: Mapping[str, str] = field(default_factory=dict)  # key -> ISO time
    pending: Mapping[str, Any] | None = None
    account_block: str | None = None


@dataclass(frozen=True)
class Decision:
    action: str  # idle | start | skip
    code: str
    trigger: dict[str, Any] | None = None
    detail: str = ""


def trigger_key(event: ScanEvent) -> str:
    return "|".join((event.kind, event.timeframe or "-", event.direction or "-",
                     str(event.detail.get("version_id") or "")))  # fmt: skip


def candidate(inp: GateInput) -> dict[str, Any] | None:
    """The trigger of this tick: a pending retry, the highest-priority event, or the periodic run."""
    cfg = inp.settings
    if (
        inp.pending
        and inp.now - datetime.fromisoformat(inp.pending["created_at"]) <= PENDING_MAX_AGE
    ):
        return {**inp.pending, "retry": True}
    if inp.mode is Mode.FIXED_INTERVAL:
        return None
    wanted = set(cfg.get("trigger_events") or [])
    context_tfs = set(cfg.get("context_timeframes") or [])
    eligible = [
        e for e in inp.events
        if e.kind in wanted and e.kind not in NON_TRIGGERS
        and (e.kind not in BAR_EVENTS or e.timeframe in context_tfs)
    ]  # fmt: skip
    eligible.sort(key=lambda e: EVENT_KINDS.index(e.kind))
    if eligible:
        first = eligible[0]
        return {"key": trigger_key(first), "kind": first.kind, "timeframe": first.timeframe,
                "direction": first.direction, "events": [e.dedup_key for e in eligible],
                "version_id": first.detail.get("version_id"),
                "created_at": inp.now.isoformat(), "attempts": 0}  # fmt: skip
    if inp.mode is Mode.ADAPTIVE_HYBRID:
        period = timedelta(minutes=int(cfg.get("periodic_context_minutes", 60)))
        due_at = inp.last_periodic_at + period if inp.last_periodic_at else None
        if due_at is None or inp.now >= due_at:
            closes = [e for e in inp.events if e.kind == "candle_closed"
                      and e.timeframe == inp.analysis_timeframe]  # fmt: skip
            step = timedelta(minutes=TIMEFRAME_MINUTES.get(inp.analysis_timeframe, 15))
            late = due_at is not None and inp.now - due_at >= step  # no aligned close seen
            if closes or late:
                bar = closes[0].bar_time.isoformat() if closes and closes[0].bar_time else "late"
                return {"key": f"periodic|{inp.analysis_timeframe}|{bar}", "kind": "periodic",
                        "timeframe": inp.analysis_timeframe, "direction": None,
                        "events": [e.dedup_key for e in closes], "version_id": None,
                        "created_at": inp.now.isoformat(), "attempts": 0}  # fmt: skip
    return None


def decide(inp: GateInput) -> Decision:
    trigger = candidate(inp)
    if trigger is None:
        return Decision("idle", "no_trigger")
    cfg = inp.settings
    if inp.busy:
        return Decision("skip", "busy", trigger, "another analysis is running")
    if inp.runs_today >= inp.max_runs_per_day:
        return Decision("skip", "max_runs_per_day", trigger,
                        f"{inp.runs_today}/{inp.max_runs_per_day} scheduled runs today")  # fmt: skip
    if trigger["kind"] != "periodic" and not trigger.get("retry"):
        seen = inp.recent_triggers.get(trigger["key"])
        window = timedelta(minutes=int(cfg.get("dedup_minutes", 60)))
        if seen is not None and inp.now - datetime.fromisoformat(seen) < window:
            return Decision("skip", "duplicate", trigger, f"same trigger started at {seen}")
    starts = sorted(inp.starts)
    cooldown = timedelta(minutes=max(10, int(cfg.get("cooldown_minutes", 10))))
    if starts and inp.now - starts[-1] < cooldown:
        return Decision("skip", "cooldown", trigger,
                        f"last start {starts[-1].isoformat()}, cooldown {cooldown}")  # fmt: skip
    hour = [s for s in starts if inp.now - s < timedelta(hours=1)]
    if len(hour) >= int(cfg.get("max_cycles_per_hour", 2)):
        return Decision("skip", "max_cycles_per_hour", trigger,
                        f"{len(hour)} start(s) in the last hour")  # fmt: skip
    if inp.account_block:
        return Decision("skip", "account_limit", trigger, inp.account_block)
    if cfg.get("dry_run", True):
        return Decision("skip", "dry_run", trigger, "dry run: no AI call")
    return Decision("start", "start", trigger)
