"""The scheduler gate (v03.5.0; scheduling.gate): cooldown, dedup, max per hour, quota, dry run."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.scheduling.gate import GateInput, decide
from maq_api.scheduling.scanner import ScanEvent
from maq_api.scheduling.settings import DEFAULTS, PROFILES, Mode, validate

NOW = datetime(2026, 11, 26, 9, 0, 5, tzinfo=UTC)
LIVE = {**DEFAULTS, "dry_run": False}


def ev(kind: str, tf: str | None = "M15", direction: str | None = "up", **detail: Any) -> ScanEvent:
    bar = datetime(2026, 11, 26, 8, 45, tzinfo=UTC)
    return ScanEvent(kind, "XAUUSD", bar + timedelta(minutes=15), tf, bar, direction, detail)


def inp(**changes: Any) -> GateInput:
    base = GateInput(mode=Mode.EVENT_DRIVEN, settings=LIVE, now=NOW, events=[ev("trend_change")],
                     analysis_timeframe="M15")  # fmt: skip
    return replace(base, **changes)


def test_fixed_interval_never_triggers_from_events() -> None:
    assert decide(inp(mode=Mode.FIXED_INTERVAL)).code == "no_trigger"


def test_an_eligible_event_starts_and_the_priority_order_holds() -> None:
    events = [ev("trend_change"), ev("breakout", direction="down"),
              ev("strategy_setup", direction="sell", version_id="v1")]  # fmt: skip
    decision = decide(inp(events=events, settings={**LIVE, "trigger_events": ["trend_change",
                                                                             "breakout", "strategy_setup"]}))  # fmt: skip
    assert decision.action == "start" and decision.trigger is not None
    assert decision.trigger["kind"] == "strategy_setup" and decision.trigger["version_id"] == "v1"
    assert len(decision.trigger["events"]) == 3


def test_descriptive_events_and_unlisted_kinds_never_trigger() -> None:
    events = [
        ev("candle_closed", direction=None),
        ev("spread_widened", tf=None, direction=None),
        ev("momentum_change"),
    ]  # momentum_change is not in the default trigger list
    assert decide(inp(events=events)).code == "no_trigger"
    # a bar event on a timeframe outside context_timeframes is ignored (M5 trend noise)
    assert decide(inp(events=[ev("trend_change", tf="M5")])).code == "no_trigger"


def test_default_settings_are_a_dry_run() -> None:
    decision = decide(inp(settings=DEFAULTS))
    assert decision.action == "skip" and decision.code == "dry_run"


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"busy": True}, "busy"),
        ({"runs_today": 40, "max_runs_per_day": 40}, "max_runs_per_day"),
        ({"starts": [NOW - timedelta(minutes=9, seconds=59)]}, "cooldown"),
        (
            {"starts": [NOW - timedelta(minutes=40), NOW - timedelta(minutes=20)]},
            "max_cycles_per_hour",
        ),
        (
            {"account_block": "gpt: daily limit reached (48/48 real calls today, UTC)"},
            "account_limit",
        ),
        (
            {
                "recent_triggers": {
                    "trend_change|M15|up|": (NOW - timedelta(minutes=59)).isoformat()
                }
            },
            "duplicate",
        ),
    ],
)
def test_every_control_refuses_with_its_own_code(changes: dict[str, Any], code: str) -> None:
    decision = decide(inp(**changes))
    assert decision.action == "skip" and decision.code == code


def test_the_cooldown_and_the_hour_window_release_on_time() -> None:
    assert decide(inp(starts=[NOW - timedelta(minutes=10)])).action == "start"
    assert (
        decide(inp(starts=[NOW - timedelta(minutes=61), NOW - timedelta(minutes=20)])).action
        == "start"
    )
    old = {"trend_change|M15|up|": (NOW - timedelta(minutes=60)).isoformat()}
    assert decide(inp(recent_triggers=old)).action == "start"  # dedup window (60 min) passed
    # the opposite direction is another trigger
    other = {"trend_change|M15|down|": NOW.isoformat()}
    assert decide(inp(recent_triggers=other)).action == "start"


def test_the_cooldown_has_a_floor_of_ten_minutes() -> None:
    lax = {**LIVE, "cooldown_minutes": 1}
    assert decide(inp(settings=lax, starts=[NOW - timedelta(minutes=5)])).code == "cooldown"
    with pytest.raises(Exception, match="10 to 240"):
        validate({"cooldown_minutes": 5})


def test_adaptive_periodic_run_aligns_to_a_closed_candle_of_the_analysis_timeframe() -> None:
    adaptive = {**LIVE, "trigger_events": []}
    close = ev("candle_closed", direction=None)
    # never ran: due now, but only on a closed M15 bar
    assert decide(inp(mode=Mode.ADAPTIVE_HYBRID, settings=adaptive, events=[])).code == "no_trigger"
    first = decide(inp(mode=Mode.ADAPTIVE_HYBRID, settings=adaptive, events=[close]))
    assert first.action == "start" and first.trigger and first.trigger["kind"] == "periodic"
    # 30 min after the last periodic run: not due yet (60 min)
    early = inp(mode=Mode.ADAPTIVE_HYBRID, settings=adaptive, events=[close],
                last_periodic_at=NOW - timedelta(minutes=30))  # fmt: skip
    assert decide(early).code == "no_trigger"
    # due but no aligned close for a whole bar: start anyway (scan gap)
    late = inp(mode=Mode.ADAPTIVE_HYBRID, settings=adaptive, events=[],
               last_periodic_at=NOW - timedelta(minutes=76))  # fmt: skip
    assert decide(late).action == "start"
    # an event-driven trigger takes precedence over the periodic run
    both = inp(mode=Mode.ADAPTIVE_HYBRID, settings={**LIVE}, events=[close, ev("breakout")])
    assert decide(both).trigger["kind"] == "breakout"  # type: ignore[index]
    # EVENT_DRIVEN never runs periodically
    assert decide(inp(events=[close])).code == "no_trigger"


def test_a_pending_retry_comes_first_and_ages_out() -> None:
    pending = {"key": "breakout|M15|up|", "kind": "breakout", "timeframe": "M15", "direction": "up",
               "events": [], "version_id": None, "attempts": 1,
               "created_at": (NOW - timedelta(minutes=5)).isoformat()}  # fmt: skip
    decision = decide(inp(events=[], pending=pending))
    assert decision.action == "start" and decision.trigger and decision.trigger["retry"] is True
    # a retry is not refused as a duplicate of itself, but still waits for the cooldown
    assert (
        decide(
            inp(events=[], pending=pending, recent_triggers={pending["key"]: NOW.isoformat()})
        ).action
        == "start"
    )
    stale = {**pending, "created_at": (NOW - timedelta(minutes=16)).isoformat()}
    assert decide(inp(events=[], pending=stale)).code == "no_trigger"


def test_the_proposed_test_profile_is_stored_but_not_active_and_valid() -> None:
    profile = PROFILES["xau-m5-entry-m15-h1-context"]
    assert profile["active"] is False
    clean = validate(dict(profile["settings"]))
    assert clean["mode"] == "ADAPTIVE_HYBRID" and clean["dry_run"] is True
    assert clean["entry_timeframe"] == "M5" and clean["context_timeframes"] == ["M15", "H1"]
    assert clean["periodic_context_minutes"] == 60 and clean["cooldown_minutes"] == 10
    assert DEFAULTS["mode"] == "FIXED_INTERVAL" and DEFAULTS["retry_budget"] == 0


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"mode": "TURBO"}, "invalid_mode"),
        ({"max_cycles_per_hour": 7}, "invalid_max_cycles"),
        ({"retry_budget": 4}, "invalid_retry_budget"),
        ({"trigger_events": ["candle_closed"]}, "invalid_events"),
        ({"context_timeframes": ["M1"]}, "invalid_timeframe"),
        ({"dry_run": "no"}, "invalid_flag"),
        ({"surprise": 1}, "unknown_setting"),
    ],
)
def test_settings_validation(changes: dict[str, Any], code: str) -> None:
    from maq_api.services.ai_accounts import ConfigError

    with pytest.raises(ConfigError) as error:
        validate(changes)
    assert error.value.code == code
