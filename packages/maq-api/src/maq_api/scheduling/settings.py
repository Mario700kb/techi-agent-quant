"""Scheduler mode and controls (v03.5.0; ADR-0018 Amendment 3 stays the cost confirmation).

The mode applies to the MT5 schedule profile only (``analysis_schedule.MT5_PROFILE``); the crypto
profile keeps its fixed interval. Everything else of Amendment 3 is unchanged: the schedule must be
ON (reauth), the server ceiling and the panel switch must allow paid analysis, one analysis at a
time, ``max_runs_per_day`` and every AI account's ``daily_call_limit``.

* ``FIXED_INTERVAL`` (default, today's behaviour): ``AnalysisScheduler._tick`` runs exactly as in
  v03.4.11. With no stored row, or a row in this mode, nothing of this package runs in a tick
  (no scanner, no extra broker read, no extra row).
* ``EVENT_DRIVEN``: an AI analysis starts only on a scanner event listed in ``trigger_events``.
* ``ADAPTIVE_HYBRID``: a periodic context analysis every ``periodic_context_minutes`` (started on
  the first closed candle of the analysis timeframe after it is due) plus event-driven analyses.

Both new modes are disabled by default, start in ``dry_run`` (decisions are logged, no AI call)
and are bounded by: ``cooldown_minutes`` (>= 10) between two AI analyses, deduplication of the same
trigger within ``dedup_minutes``, ``max_cycles_per_hour``, ``retry_budget`` (0 = a trigger that
could not start is dropped; it never re-calls a provider: provider retries stay forbidden).
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from maq_api.db.models import DashboardSetting
from maq_api.services.ai_accounts import ConfigError

SETTINGS_KEY = "analysis_scheduler_mode"
STATE_KEY = "analysis_scheduler_mode_state"


class Mode(StrEnum):
    FIXED_INTERVAL = "FIXED_INTERVAL"
    EVENT_DRIVEN = "EVENT_DRIVEN"
    ADAPTIVE_HYBRID = "ADAPTIVE_HYBRID"


# Scanner event kinds (scanner.py). The order is the trigger priority (first wins).
EVENT_KINDS = (
    "strategy_setup",
    "context_expired",
    "breakout",
    "trend_change",
    "volatility_expansion",
    "momentum_change",
    "spread_normalized",
    "session_transition",
    "candle_closed",
    "spread_widened",
)
# Never an AI trigger: they only describe the market (candle_closed aligns the periodic run).
NON_TRIGGERS = frozenset({"candle_closed", "spread_widened"})
SCAN_TIMEFRAMES = ("M5", "M15", "H1")

MIN_COOLDOWN, MAX_COOLDOWN = 10, 240  # minutes; 10 is the floor for AI (operator spec)
MAX_CYCLES_CAP = 3  # operator decision 2026-12-17: a hard limit an hour; a higher stored value counts as 3
MAX_RETRY_BUDGET = 3
MIN_PERIODIC, MAX_PERIODIC = 30, 240
MIN_TTL, MAX_TTL = 5, 240

DEFAULTS: dict[str, Any] = {
    "mode": Mode.FIXED_INTERVAL.value,
    "dry_run": True,
    "entry_timeframe": "M5",
    "context_timeframes": ["M15", "H1"],
    "periodic_context_minutes": 60,
    "cooldown_minutes": 10,
    "dedup_minutes": 60,
    "max_cycles_per_hour": 2,
    "retry_budget": 0,
    "trigger_events": ["strategy_setup", "context_expired", "breakout", "trend_change"],
    "atr_expansion_factor": 1.3,
    "spread_wide_multiple": 2.0,
    "breakout_lookback": 10,
    "context_enabled": False,
    "context_ttl_minutes": 60,
}

# The proposed test configuration (operator brief 2026-11-26). Stored here as data, NOT active:
# applying it is an explicit, reauthenticated, audited settings change (PUT /scheduler/settings
# with ``apply_profile``), and it still starts in dry run.
PROFILES: dict[str, dict[str, Any]] = {
    "xau-m5-entry-m15-h1-context": {
        "label": "XAUUSD: M5 entry evaluation, M15/H1 context, AI context every 60 min",
        "active": False,
        "settings": {
            "mode": Mode.ADAPTIVE_HYBRID.value,
            "dry_run": True,
            "entry_timeframe": "M5",
            "context_timeframes": ["M15", "H1"],
            "periodic_context_minutes": 60,
            "cooldown_minutes": 10,
            "dedup_minutes": 60,
            "max_cycles_per_hour": 3,
            "retry_budget": 0,
            "trigger_events": [
                "strategy_setup",
                "context_expired",
                "breakout",
                "trend_change",
                "volatility_expansion",
            ],
            "context_enabled": True,
            "context_ttl_minutes": 60,
        },
        "notes": [
            "The analysis timeframe stays the schedule's own (M15 today); the scanner evaluates "
            "strategy entries on closed M5 bars and the trend/momentum context on M15 and H1.",
            "At most 24 periodic runs a day plus event-driven runs, all inside max_runs_per_day "
            "and each account's daily_call_limit (scheduled runs keep the v03.4.8 reserve).",
        ],
    }
}


def _get(db: Session, key: str) -> dict[str, Any]:
    row = db.get(DashboardSetting, key)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


def _put(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.get(DashboardSetting, key)
    if row is None:
        db.add(DashboardSetting(key=key, value=value))
    else:
        row.value = value


def stored(db: Session) -> dict[str, Any]:
    return _get(db, SETTINGS_KEY)


def load(db: Session) -> dict[str, Any]:
    """The effective settings. An unreadable or unknown stored mode is FIXED_INTERVAL (fail safe)."""
    merged = {**DEFAULTS, **{k: v for k, v in stored(db).items() if k in DEFAULTS}}
    if merged["mode"] not in Mode.__members__:
        merged["mode"] = Mode.FIXED_INTERVAL.value
    merged["max_cycles_per_hour"] = min(int(merged["max_cycles_per_hour"]), MAX_CYCLES_CAP)
    return merged


def mode(db: Session) -> Mode:
    return Mode(load(db)["mode"])


def state(db: Session) -> dict[str, Any]:
    return _get(db, STATE_KEY)


def put_state(db: Session, **changes: Any) -> None:
    _put(db, STATE_KEY, {**state(db), **changes})


def _int(changes: dict[str, Any], key: str, low: int, high: int, code: str) -> int:
    try:
        value = int(changes[key])
    except (TypeError, ValueError):
        raise ConfigError(422, code, f"{low} to {high}", key) from None
    if not low <= value <= high:
        raise ConfigError(422, code, f"{low} to {high}", key)
    return value


def validate(changes: dict[str, Any]) -> dict[str, Any]:
    """Only known keys, inside their bounds. Unknown keys are an error (never stored)."""
    unknown = sorted(set(changes) - set(DEFAULTS))
    if unknown:
        raise ConfigError(422, "unknown_setting", ", ".join(unknown), unknown[0])
    clean: dict[str, Any] = {}
    for key, value in changes.items():
        if value is None:
            continue
        if key == "mode":
            if value not in Mode.__members__:
                raise ConfigError(422, "invalid_mode", ", ".join(Mode.__members__), "mode")
            clean[key] = value
        elif key in ("dry_run", "context_enabled"):
            if not isinstance(value, bool):
                raise ConfigError(422, "invalid_flag", "true or false", key)
            clean[key] = value
        elif key == "entry_timeframe":
            if value not in SCAN_TIMEFRAMES:
                raise ConfigError(422, "invalid_timeframe", ", ".join(SCAN_TIMEFRAMES), key)
            clean[key] = value
        elif key == "context_timeframes":
            chosen = list(dict.fromkeys(value)) if isinstance(value, list) else None
            if chosen is None or len(chosen) > 2 or any(t not in SCAN_TIMEFRAMES for t in chosen):
                raise ConfigError(422, "invalid_timeframe", "up to two of M5, M15, H1", key)
            clean[key] = chosen
        elif key == "trigger_events":
            chosen = list(dict.fromkeys(value)) if isinstance(value, list) else None
            allowed = [k for k in EVENT_KINDS if k not in NON_TRIGGERS]
            if chosen is None or any(k not in allowed for k in chosen):
                raise ConfigError(422, "invalid_events", ", ".join(allowed), key)
            clean[key] = [k for k in EVENT_KINDS if k in chosen]  # canonical priority order
        elif key == "cooldown_minutes":
            clean[key] = _int(changes, key, MIN_COOLDOWN, MAX_COOLDOWN, "invalid_cooldown")
        elif key == "dedup_minutes":
            clean[key] = _int(changes, key, 5, 24 * 60, "invalid_dedup")
        elif key == "max_cycles_per_hour":
            clean[key] = _int(changes, key, 1, MAX_CYCLES_CAP, "invalid_max_cycles")
        elif key == "retry_budget":
            clean[key] = _int(changes, key, 0, MAX_RETRY_BUDGET, "invalid_retry_budget")
        elif key == "periodic_context_minutes":
            clean[key] = _int(changes, key, MIN_PERIODIC, MAX_PERIODIC, "invalid_periodic")
        elif key == "context_ttl_minutes":
            clean[key] = _int(changes, key, MIN_TTL, MAX_TTL, "invalid_ttl")
        elif key == "breakout_lookback":
            clean[key] = _int(changes, key, 5, 100, "invalid_lookback")
        elif key in ("atr_expansion_factor", "spread_wide_multiple"):
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise ConfigError(422, "invalid_factor", "1.05 to 5", key) from None
            if not 1.05 <= number <= 5.0:
                raise ConfigError(422, "invalid_factor", "1.05 to 5", key)
            clean[key] = number
    return clean


def update(db: Session, actor: str, clean: dict[str, Any],
           apply_profile: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Store the change (audited). Switching mode always restarts in a clean mode state."""
    from maq_api.security import audit

    if apply_profile is not None:
        if apply_profile not in PROFILES:
            raise ConfigError(422, "unknown_profile", ", ".join(PROFILES), "apply_profile")
        clean = {**validate(dict(PROFILES[apply_profile]["settings"])), **clean}
    before = load(db)
    after = {**before, **clean}
    now = datetime.now(UTC).isoformat()
    _put(db, SETTINGS_KEY, {**after, "updated_by": actor, "updated_at": now,
                            **({"profile": apply_profile} if apply_profile else {})})  # fmt: skip
    if after["mode"] != before["mode"]:
        _put(db, STATE_KEY, {"mode_since": now, "scan": {}, "pending": None, "triggers": {}})
        from maq_api.services.analysis_schedule import MT5_PROFILE

        schedule = _get(db, MT5_PROFILE.state_key)
        if schedule.pop("last_cause", None):  # the next refusal is recorded again (A04-01)
            _put(db, MT5_PROFILE.state_key, schedule)
    audit.append(db, action="config.analysis_scheduler_mode", target_type="analysis",
                 target_id=SETTINGS_KEY, actor=actor,
                 severity="warning" if after["mode"] != before["mode"] else "info",
                 summary=f"scheduler mode {after['mode']}"
                 f"{' (dry run)' if after['dry_run'] and after['mode'] != 'FIXED_INTERVAL' else ''}"
                 f"{f', profile {apply_profile}' if apply_profile else ''}",
                 details={k: after[k] for k in DEFAULTS})  # fmt: skip
    return after
