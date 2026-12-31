"""The frozen protocols of Scalping Experimental PAPER and the technical conditions of an activation.

Version 2 is the one that can be activated: it reads the quotes of its own terminal (*****870, Raw Spread). Version 1 read
primary's; an experiment running under it keeps its protocol and its source until it ends. Neither changes, replaces, passes or
waits for S0 (``SQ-XAU-S0-01``) or S1 (``SQ-XAU-SCALP-01``). Version 2 judges the hourly measurement of its own terminal
(``services.feed_meter``) with limits fixed here before any result.

Meeting every gate means technical readiness for a virtual experiment. It says nothing about a trading edge.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import Fusion2Event
from maq_api.market_source import EA_SCALPING, PRIMARY, RAW_SPREAD, Source, SourceUnavailable
from maq_api.scalping import config as cfg
from maq_api.scalping import ledger, schedule, session
from maq_api.scalping.risk import MIN_PLAN_REWARD_RISK
from maq_api.scalping.signals import SIGNALS, SIGNALS_V2
from maq_api.services import config_versions as cv

#: Version 1 read primary's quotes (Standard account). Version 2 reads its own terminal (OD-47, operator 2026-12-19).
EXPERIMENT_V1: Final = "SQ-XAU-SCALP-PAPER-01"
EXPERIMENT: Final = "SQ-XAU-SCALP-PAPER-02"
MAX_TRADING_DAYS: Final = 60
MAX_CLOCK_AHEAD_SECONDS: Final = 2.0  # a quote further ahead of the server has no trustworthy age
COVERAGE: Final[dict[str, float]] = {
    "window_days": 7, "good_session_hours_min": 20, "session_days_min": 2, "polls_per_hour_min": 1500,
    "complete_hours_share": 0.90, "good_hours_share": 0.95, "latest_hours": 3, "sampling_interval_p95_s": 5.0,
    "quote_age_p95_s": 5.0, "quote_interval_p95_s": 10.0, "gap_share_max": 0.02, "unavailable_share_max": 0.05,
    "spread_p95_bps": 3.0,
}  # fmt: skip
COVERAGE_CACHE: Final = timedelta(minutes=10)  # for the panel only
PROTOCOL_V1: Final[dict[str, Any]] = {
    "format": "techi-scalping-paper-protocol/1", "key": EXPERIMENT_V1, "instrument": cfg.INSTRUMENT,
    "question": "Does the local engine execute, limit and record short virtual XAUUSD positions as specified?",
    "account": {"initial_balance_usd": cfg.INITIAL_BALANCE, "separate_from": "Intraday PAPER, shadow experiments, DEMO"},
    "hard_limits": cfg.APPROVED_BOUNDS, "signals": SIGNALS,
    "sizing": "planned loss = stop distance + exit slippage + commission, on the lower of balance and equity, rounded down",
    "sessions": "weekdays inside the configured UTC hours; no entry when the market closes within the holding time, and none on "
                "US and year-end holidays with a closed or shortened session",
    "entry_rules": ["one position per signal", "no opposite position while one is open", "no entry at a worse or near-equal "
                    "price than an open one on the same side (no grid, no averaging), checked for the signal and again at the fill", "all positions count as fully "
                    "correlated"],
    "fills": {"entry": "the first later quote: ask (BUY) or bid (SELL) plus slippage", "stop_loss": "the observed price or "
              "worse, plus slippage", "take_profit": "the level, never better, less slippage",
              "time_limit": "the observed price, less slippage"},
    "protection": "the stop, the target and the time limit never change; no breakeven move, no trailing",
    "ambiguity": f"after more than {ledger.MAX_GAP_SECONDS:g} s without a new quote nobody knows what happened. A first "
                 "quote beyond the stop closes at that observed price. A first quote beyond the target closes at that observed price, "
                 "never better than the target, as 'gap_unresolved': neither a stop nor a target that nobody saw is recorded. Between the two "
                 "the position goes on until its exit. A result after a gap can be better than reality was. Every result after a gap is inconclusive, or administrative. A new quote that arrives older than that opens nothing and "
                 "reaches no target, but still closes at the stop, the time limit, the daily breaker or an operator's stop, "
                 "never at a better price than the target; the same old quote read again closes nothing",
    "evidence": f"inconclusive: a gap, a late quote, a changed quote source or clock, or a holding time below {ledger.MIN_RELIABLE_HOLD_SECONDS:g} s; "
                "administrative: daily breaker, emergency stop, kill switch. Both are reported apart, never dropped. "
                "Only a gain with reliable evidence counts for position size, the daily loss or any other risk limit; a loss always counts",
    "daily_breaker": "UTC day; baseline = the higher of balance and equity at its first usable quote, before any exit; realized + unrealized + costs; "
                     "at the limit every virtual position is closed and no entry follows until the next day",
    "quotes": f"a quote more than {MAX_CLOCK_AHEAD_SECONDS:g} s ahead of the server opens nothing; one the monitor no longer calls "
              "current closes nothing. The monitor's poll is about every 2 s; not a tick stream. No claim about fills, stops or targets within a poll",
    "costs": "commission and slippage are assumptions, not broker evidence",
    "coverage_gate": COVERAGE,
    "primary_endpoint": "share of positions by close reason and evidence class (technical; no profitability claim)",
    "data_use": "prospective quotes after the activation only; no historical replay, no protected data",
    "stopping": ["any isolation, ledger or limit violation (automatic halt)", f"{MAX_TRADING_DAYS} completed trading days"],
    "promotion": "none; a result only supports a separate operator decision",
}  # fmt: skip
#: Frozen: an experiment activated under it goes on under it, on primary, until it ends. It can no longer be activated.
PROTOCOL_V1_SHA256: Final = cv.sha256(PROTOCOL_V1)
PROTOCOL: Final[dict[str, Any]] = {
    **PROTOCOL_V1, "format": "techi-scalping-paper-protocol/2", "key": EXPERIMENT,
    "source": {"terminal": EA_SCALPING, "account_type": RAW_SPREAD, "account": "the one bound to this terminal, with its own "
               "quotes, spread, symbol specification, currency and leverage", "failover": "none: without this terminal's quote nothing "
               "opens and nothing closes; no other terminal is ever asked", "a changed account": "opens nothing; a position held across "
               "it is inconclusive"},
    "account": {**PROTOCOL_V1["account"], "carried_over": "the virtual balance goes on from an earlier experiment; its results do not"},
    "quotes": f"a quote more than {MAX_CLOCK_AHEAD_SECONDS:g} s ahead of the server opens nothing; one the terminal's own monitor no longer "
              "calls current closes nothing. That monitor polls about every 2 s; not a tick stream. No claim about fills, stops or targets "
              "within a poll",
    "costs": "spread: paid through this terminal's own quotes. Commission: the provisional Raw Spread tariff of 7 USD per lot and round "
             "trip, not verified on a statement. Slippage: an assumption. None of them is broker evidence",
    "coverage_measurement": "hourly aggregates of this terminal's own quotes (feed_hour), from the same account as at the activation; S0 "
                            "measures primary and does not count here",
    "earlier_experiments": f"{EXPERIMENT_V1} read primary (Standard). Its positions and results stay as recorded and are never pooled with these",
}  # fmt: skip
PROTOCOL_SHA256: Final = cv.sha256(PROTOCOL)
#: The protocols judged on polled quotes (about every 2 s).
POLLED: Final = frozenset({PROTOCOL_V1_SHA256, PROTOCOL_SHA256})

# ---------------------------------------------------------------- version 3: every tick (MT-4, operator 2026-12-20)
EXPERIMENT_V3: Final = "SQ-XAU-SCALP-PAPER-03"
MAX_ENTRY_AGE_SECONDS: Final = 1.5  # of the latest tick, for a signal or a fill
COVERAGE_V3: Final[dict[str, float]] = {
    "window_days": 7, "good_session_hours_min": 20, "session_days_min": 2, "open_seconds_per_hour_min": 3000,
    "complete_hours_share": 0.90, "good_hours_share": 0.95, "latest_hours": 3,
    "ticks_per_hour_min": 500, "alive_share_min": 0.995, "losses_per_hour_max": 0, "longest_outage_s": 10.0,
    "gateway_to_decision_p95_ms": 250.0, "gateway_to_decision_p99_ms": 1000.0, "broker_to_api_p95_ms": 1500.0,
    "collection_interval_p95_ms": 250.0, "audited_minutes_min": 50, "audit_match_min": 0.999, "spread_p95_bps": 3.0,
}  # fmt: skip
PROTOCOL_V3: Final[dict[str, Any]] = {
    **PROTOCOL, "format": "techi-scalping-paper-protocol/3", "key": EXPERIMENT_V3,
    "question": "Does the local engine execute, limit and record short virtual XAUUSD positions as specified, judged on every tick?",
    "source": {**PROTOCOL["source"], "transport": "techi-ticks/1: the terminal's own ticks in order, numbered without a hole, through its gateway's "
               "read-only stream. The gateway asks the terminal about every 100 ms"},
    "fills": {"entry": "the latest tick when the engine next runs after the reservation, at most 1.5 s old and later than the signal's: "
              "ask (BUY) or bid (SELL) plus slippage", "stop_loss": "the first tick at or beyond the stop, at that tick's price, less slippage",
              "take_profit": "the level, never better, less slippage, at the first tick at or beyond it", "time_limit": "the first tick whose "
              "own time is past it, or in a quiet market the latest one when the stream lives and it is at most 10 s old; never better than the target; "
              "less slippage"},
    "ambiguity": "a hole in the stream's numbers is a gap, however short: the first tick behind it closes at the stop at its own price, and beyond the "
                 "target as 'gap_unresolved', never better than the target. A quiet market is no gap: heartbeats prove the source. Ticks "
                 "read back after a short interruption are applied in order; one that arrives more than 3 s after its time still reaches the "
                 "stop and the time limit, never the target, and opens nothing",
    "evidence": f"inconclusive: a gap, a late tick, a changed source or clock, or fewer than {ledger.MIN_TICKS} ticks or {ledger.MIN_TICK_HOLD_SECONDS:g} s "
                "between the fill and the exit; administrative: daily breaker, emergency stop, kill switch. Both are reported apart, never dropped. "
                "Only a gain with reliable evidence counts for position size, the daily loss or any other risk limit; a loss always counts",
    "daily_breaker": f"{PROTOCOL['daily_breaker']}. Judged whenever the engine runs a pass: at each tick that reaches a level, at each fill or signal, and otherwise about once "
                     "a second. It, the emergency stop and the kill switch close only at a tick of the living stream that is at most 10 s old",
    "quotes": f"a tick more than {MAX_CLOCK_AHEAD_SECONDS:g} s ahead of the server opens nothing. Without a living stream nothing opens and nothing "
              "closes, and no other terminal and no polled quote is used. Only when the server's permission is taken away does the experiment end, and its "
              "open positions are then protected with polled quotes of the same terminal; their results are inconclusive. What the broker never sent to the terminal is unknown: MT5 numbers no ticks",
    "coverage_gate": COVERAGE_V3,
    "coverage_measurement": "hourly aggregates of the live stream (tick_hour), from the same account as at the activation, each minute compared with "
                            "the terminal's own tick history; feed_hour and S0 do not count here",
    "earlier_experiments": f"{EXPERIMENT_V1} and {EXPERIMENT} were judged on polled quotes. Their positions and results stay as recorded and are "
                           "never pooled with these",
}  # fmt: skip
PROTOCOL_V3_SHA256: Final = cv.sha256(PROTOCOL_V3)

# ---------------------------------------------------------------- version 4: the broker's whole session (operator 2026-12-21, AQ #31)
EXPERIMENT_V4: Final = "SQ-XAU-SCALP-PAPER-04"
#: Live conditions of an entry on top of version 3's, fixed before any result of version 4.
LIVE_V4: Final[dict[str, float]] = {"tick_window_s": 60, "ticks_in_window_min": 20, "settled_s": 300}
PROTOCOL_V4: Final[dict[str, Any]] = {
    **PROTOCOL_V3, "format": "techi-scalping-paper-protocol/4", "key": EXPERIMENT_V4,
    "question": "Does the local engine execute, limit and record short virtual XAUUSD positions as specified, judged on every tick, "
                "throughout the broker's valid sessions (Asia, Europe, America)?",
    "sessions": {
        "schedule": "the broker's XAUUSD hours in New York time, so the US clock change is part of it: from Sunday 18:00 to Friday 17:00, "
                    "with a break from 17:00 to 18:00 on Monday to Thursday. A session runs from one reopening to the next close and "
                    "carries the New York date of its close",
        "evidence_of_the_schedule": "the broker's own M5 bars of 2018-2021 and 2024-2025 (a 60-minute break in 796 of 798 cases) and its "
                                    "live quotes of December 2026; no other broker's hours",
        "reopen_guard_minutes": schedule.REOPEN_GUARD.total_seconds() / 60,
        "close_guard_minutes": schedule.CLOSE_GUARD.total_seconds() / 60,
        "entries": "only while the schedule is open, not within the reopen guard after a Sunday or daily reopening, and only when the "
                   "position's whole holding time plus the close guard ends before the next close",
        "holidays": "no entry in a session whose date is a US or year-end holiday with a closed or shortened market (the same dates as "
                    "the earlier versions); the broker's exact hours of such a day are not known here",
        "configuration": "the configured UTC hours (session_start_hour, session_end_hour) are not used by this version",
    },
    "live_conditions": {
        "every condition of version 3": "a living stream, a tick at most 1.5 s old, spread and quote limits, cooldowns, risk limits",
        "ticks_in_window": f"at least {LIVE_V4['ticks_in_window_min']:g} ticks in the last {LIVE_V4['tick_window_s']:g} s",
        "settled": f"no new stream, reported loss, disconnection or other problem of the stream in the last {LIVE_V4['settled_s']:g} s",
        "record": "every refused entry is recorded with its reason; a signal judged in a blocked minute (with a current tick and current bars) "
                  "is recorded once with every blocker, and the bar stays open for a later pass of the same minute; nothing is recorded "
                  "while the disk is low",
    },
    "daily_breaker": "per trading session (from its reopening to its close), never per UTC date. Baseline: the higher of balance and equity at "
                     "the first usable tick of the session, plus every loss already booked in that session by any experiment of this account, "
                     "so neither midnight, a restart nor a change of protocol gives a second budget. Realized + unrealized + costs; at the limit "
                     "every virtual position is closed and no entry follows until the next session. Judged at every pass, as in version 3",
    "trading_days": "trading sessions on weekdays that are not holiday sessions, counted from the activation",
    "coverage_gate": COVERAGE_V3,
    "coverage_measurement": "hourly aggregates of the live stream (tick_hour), as in version 3, judged on every clock hour in which this "
                            "version may enter at some moment and grouped by session date; hours it never trades in (the break, the hour after "
                            "a reopening, holiday sessions) are not counted, and none of them is called good",
    "strategy": "the signals, sizing, fills, exits, costs and risk limits of version 3, unchanged, so that the effect of the sessions can be "
                "seen apart",
    "earlier_experiments": f"{EXPERIMENT_V1}, {EXPERIMENT} and {EXPERIMENT_V3} keep their own protocols, positions and results; none is "
                           "pooled with these",
}  # fmt: skip
PROTOCOL_V4_SHA256: Final = cv.sha256(PROTOCOL_V4)

# ---------------------------------------------------------------- version 5: the operator's own risk values (OD-49, 2026-12-23)
EXPERIMENT_V5: Final = "SQ-XAU-SCALP-PAPER-05"
PROTOCOL_V5: Final[dict[str, Any]] = {
    **PROTOCOL_V4, "format": "techi-scalping-paper-protocol/5", "key": EXPERIMENT_V5,
    "question": "How does the unchanged strategy of version 4 behave through a whole session when the operator's own risk values, and not "
                "the approved profile of 2026-12-19, decide when it must pause?",
    "hard_limits": cfg.bounds(),
    "risk_limits": "only the configuration of the activation: risk per position, aggregate stop risk, daily loss, positions, cooldowns, spacing, "
                   "spread and holding time. The global limits of the Intraday engine (risk per trade, daily loss, open risk, positions, maximum "
                   "drawdown and its throttle) do not apply to this virtual account; its margin rule does. The global kill switch, the emergency "
                   "stop, a stop loss on every position and the locks of every broker route apply unchanged",
    "coverage_gate": "none (operator, 2026-12-23): the hours measured before an activation refuse nothing. They are measured and recorded with it. "
                     "Every live condition of version 4 still judges each entry",
    "daily_breaker": f"{PROTOCOL_V4['daily_breaker']}. The limit is the configured share of the session's baseline alone",
    "strategy": "the signals, sizing rule, fills, exits, costs, sessions and live conditions of version 4, unchanged",
    "reading": "a test of operation with virtual money. Results depend on the chosen risk values: they are never pooled with or compared as "
               "equals to those of version 4, and are no evidence for these values with real money",
    "earlier_experiments": f"{EXPERIMENT_V1}, {EXPERIMENT}, {EXPERIMENT_V3} and {EXPERIMENT_V4} keep their own protocols, limits, positions and "
                           "results; none is pooled with these",
}  # fmt: skip
PROTOCOL_V5_SHA256: Final = cv.sha256(PROTOCOL_V5)

# ---------------------------------------------------------------- version 6: a quicker trend and a checked entry (OD-52, 2026-12-24)
EXPERIMENT_V6: Final = "SQ-XAU-SCALP-PAPER-06"
PROTOCOL_V6: Final[dict[str, Any]] = {
    **PROTOCOL_V5, "format": "techi-scalping-paper-protocol/6", "key": EXPERIMENT_V6,
    "question": "Does the engine follow a turn of the market sooner, and refuse an entry whose signal is no longer true at the price of the fill?",
    "signals": SIGNALS_V2,
    "sessions": {**PROTOCOL_V4["sessions"],
                 "holidays": "as in version 5, except a shortened session whose hours the broker published: entries until the listed time, and "
                             "only when the whole holding time plus the close guard ends before the broker's early close. Such a session is not "
                             "counted as a trading day",
                 "shortened_sessions": {d.isoformat(): {"no_entry_from": a.isoformat(), "broker_close": b.isoformat()}
                                        for d, (a, b) in schedule.SHORTENED.items()}},
    "entry_check": {
        "when": "on the pass's own tick (at most 1.5 s old), when the signal is judged and again when its intent would fill; measured from the "
                "close of the signal's bar. A refusal is recorded with its code and the signal is not tried again",
        "level_lost": "the bid is back at the signal's level or beyond it, or has moved against the signal by the whole stop distance",
        "entry_chased": f"the price has run so far that from the real entry to the plan's own stop and target the net reward/risk after costs is "
                        f"below {MIN_PLAN_REWARD_RISK:g}. This only limits the run of the price: a position that opens still gets its stop and target "
                        "at their distances from its own fill",
        "stop_too_tight": "the stop is less than 5 spreads of this tick",
        "unchanged": "the operator's spread limit, the validity of the intent, a move of more than half the stop, spacing, and the day's risk",
    },
    "strategy": "the sizing rule, stop and target distances, fills, exits, costs, live conditions and risk limits of version 5, unchanged; "
                "only the signals, the entry check and the listed shortened sessions differ",
    "reading": "a test of operation with virtual money. The rules were chosen on synthetic prices for their logic, not for a result: no edge is "
               "claimed. Never pooled with an earlier version",
    "earlier_experiments": f"{EXPERIMENT_V1}, {EXPERIMENT}, {EXPERIMENT_V3}, {EXPERIMENT_V4} and {EXPERIMENT_V5} keep their own protocols, "
                           "limits, positions and results; none is pooled with these",
}  # fmt: skip
PROTOCOL_V6_SHA256: Final = cv.sha256(PROTOCOL_V6)

# ---------------------------------------------------------------- version 7: no entry at a price from before the decision (OD-65, 2026-12-30)
EXPERIMENT_V7: Final = "SQ-XAU-SCALP-PAPER-07"
ORDER_SECONDS: Final = 0.25  # from the stored decision to the broker: the assumption of the recorded Raw cost profile, never measured
PROTOCOL_V7: Final[dict[str, Any]] = {
    **PROTOCOL_V6, "format": "techi-scalping-paper-protocol/7", "key": EXPERIMENT_V7,
    "question": "What does the unchanged strategy of version 6 give when an entry can no longer use a price from before its own decision?",
    "fills": {**PROTOCOL_V6["fills"],
              "entry": f"the latest tick when the engine runs after the order would have arrived: the broker's time of the tick and its arrival here "
                       f"are both at least {ORDER_SECONDS:g} s after the decision was stored (the end of the pass that reserved it, never its start), and it is at most {MAX_ENTRY_AGE_SECONDS:g} s old: ask (BUY) or bid (SELL) plus "
                       "slippage. An earlier tick never fills; without a later one the intent expires"},
    "order_time": f"{ORDER_SECONDS:g} s is a modelled assumption. No order of ours was ever sent, so no real order time, rejection or slippage is known",
    "strategy": "the signals, entry check, sizing rule, stop and target distances, exits, costs, sessions, live conditions and risk limits of "
                "version 6, unchanged; only the tick that may fill an entry differs",
    "reading": "a test of operation with virtual money; no edge is claimed. Entries of versions 3 to 6 could use a tick from before the decision, "
               "so their results are never pooled with these",
    "earlier_experiments": f"{EXPERIMENT_V1}, {EXPERIMENT}, {EXPERIMENT_V3}, {EXPERIMENT_V4}, {EXPERIMENT_V5} and {EXPERIMENT_V6} keep their own "
                           "protocols, limits, positions and results; none is pooled with these",
}  # fmt: skip
PROTOCOL_V7_SHA256: Final = cv.sha256(PROTOCOL_V7)
#: Judged on every tick.
TICKED: Final = frozenset({PROTOCOL_V3_SHA256, PROTOCOL_V4_SHA256, PROTOCOL_V5_SHA256, PROTOCOL_V6_SHA256, PROTOCOL_V7_SHA256})
#: The broker's sessions, the live conditions and the loss budget per session.
SESSIONED: Final = frozenset({PROTOCOL_V4_SHA256, PROTOCOL_V5_SHA256, PROTOCOL_V6_SHA256, PROTOCOL_V7_SHA256})
#: Risk limited by the experiment's own configuration only.
OWN_LIMITS: Final = frozenset({PROTOCOL_V5_SHA256, PROTOCOL_V6_SHA256, PROTOCOL_V7_SHA256})
#: Activated whatever the hours before it measured; the measurement is recorded.
UNGATED_COVERAGE: Final = frozenset({PROTOCOL_V5_SHA256, PROTOCOL_V6_SHA256, PROTOCOL_V7_SHA256})
#: The second signals, and the price of every entry checked against its plan.
CHECKED_ENTRY: Final = frozenset({PROTOCOL_V6_SHA256, PROTOCOL_V7_SHA256})
#: An entry only at a tick from after the decision and the modelled time of an order.
AFTER_ORDER: Final = frozenset({PROTOCOL_V7_SHA256})
#: The terminal each known protocol reads. A release that does not know an experiment's protocol ends the experiment.
TERMINALS: Final[dict[str, str]] = {PROTOCOL_V1_SHA256: PRIMARY, PROTOCOL_SHA256: EA_SCALPING, PROTOCOL_V3_SHA256: EA_SCALPING,
                                    PROTOCOL_V4_SHA256: EA_SCALPING, PROTOCOL_V5_SHA256: EA_SCALPING, PROTOCOL_V6_SHA256: EA_SCALPING, PROTOCOL_V7_SHA256: EA_SCALPING}  # fmt: skip


@dataclass(frozen=True)
class Offer:
    """The one protocol an activation would start now."""

    key: str
    sha256: str
    body: dict[str, Any]


def offered(settings: Any) -> Offer:
    """Protocol 2, or when the server allows the tick protocol, version 7 (OD-65). Versions 1 and 3 to 6 can no longer be activated; a running
    experiment of version 3 to 6 goes on to its end with its own rules."""
    if getattr(settings, "scalping_tick_protocol", False):
        return Offer(EXPERIMENT_V7, PROTOCOL_V7_SHA256, PROTOCOL_V7)
    return Offer(EXPERIMENT, PROTOCOL_SHA256, PROTOCOL)


def coverage(db: Session, ctx: Any, config: cfg.ScalpingConfig, now: datetime) -> dict[str, Any]:
    """The recorded hours of THIS protocol's terminal against its limits. Reads only. An hour of another account, or without a
    named source, counts as missing."""
    since = now - timedelta(days=COVERAGE["window_days"])
    current = source_now(db, ctx)
    prefix = f"feed:{EA_SCALPING}:"
    rows = db.scalars(select(Fusion2Event).where(
        Fusion2Event.entity_kind == "measurement", Fusion2Event.event == "feed_hour", Fusion2Event.at >= since,
        Fusion2Event.entity_id.startswith(prefix)))  # fmt: skip
    same = current is not None and current.complete
    hours = {datetime.strptime(r.entity_id.removeprefix(prefix), "%Y%m%dT%H").replace(tzinfo=UTC): r.details or {} for r in rows
             if same and current is not None and (r.details or {}).get("source") == current.as_dict()}  # fmt: skip
    return judge_coverage(hours, now, _window(config), frozenset(h.date() for h in hours) if same else None)


def _window(config: cfg.ScalpingConfig) -> Callable[[datetime], bool]:
    """Versions 1 to 3: the configured UTC hours of a weekday."""
    return lambda h: session.entry_hour(h, config.session_start_hour, config.session_end_hour)


def source_now(db: Session, ctx: Any) -> Source | None:
    """This protocol's source as observed now, with the declared account type. None without its monitor."""
    from maq_api import market_source

    try:
        seen = ctx.markets.source(EA_SCALPING)
    except market_source.SourceUnavailable:
        return None
    kind = market_source.account_type(db, seen.broker_server, seen.account_login_masked, EA_SCALPING)
    return Source(EA_SCALPING, seen.broker_server, kind, seen.account_login_masked)


def good_hour(hour: Mapping[str, Any]) -> bool:
    """One recorded hour inside every limit. A missing value counts as outside."""

    def p95(name: str, limit: str) -> bool:
        value = (hour.get(name) or {}).get("p95")
        return value is not None and float(value) <= COVERAGE[limit]

    polls, intervals = int(hour.get("polls") or 0), int((hour.get("distinct_quote_interval_s") or {}).get("n") or 0)
    spreads = [q.get("p95") for q in (hour.get("spread_bps_by_session") or {}).values()]
    return (complete_hour(hour) and intervals > 0 and bool(spreads)
            and int(hour.get("unavailable") or 0) / polls <= COVERAGE["unavailable_share_max"]
            and int(hour.get("gaps_over_10s") or 0) / intervals <= COVERAGE["gap_share_max"]
            and all(v is not None and float(v) <= COVERAGE["spread_p95_bps"] for v in spreads)
            and p95("poll_interval_s", "sampling_interval_p95_s") and p95("quote_age_s", "quote_age_p95_s")
            and p95("distinct_quote_interval_s", "quote_interval_p95_s"))  # fmt: skip


def complete_hour(hour: Mapping[str, Any]) -> bool:
    return int(hour.get("polls") or 0) >= COVERAGE["polls_per_hour_min"]


def complete_tick_hour(hour: Mapping[str, Any]) -> bool:
    return int(hour.get("open_seconds") or 0) >= COVERAGE_V3["open_seconds_per_hour_min"]


def good_tick_hour(hour: Mapping[str, Any]) -> bool:
    """One recorded hour of the live stream inside every limit. A missing value counts as outside."""
    limit = COVERAGE_V3

    def within(name: str, which: str, bound: str) -> bool:
        value = (hour.get(name) or {}).get(which)
        return value is not None and float(value) <= limit[bound]

    seconds, audit = int(hour.get("open_seconds") or 0), hour.get("audit") or {}
    expected, missing = int(audit.get("expected") or 0), int(audit.get("missing") or 0) + int(audit.get("extra") or 0)
    if not {"missing", "extra"} <= audit.keys() or "longest_outage_s" not in hour:
        return False
    # a tick from the future means a wrong clock, never a fast one. An hour recorded before 2026-12-31 does not count them: then its median tells
    ahead, middle = hour.get("ticks_ahead"), (hour.get("broker_to_api_ms") or {}).get("p50")
    clock_ok = ahead == 0 if ahead is not None else middle is not None and float(middle) >= -MAX_CLOCK_AHEAD_SECONDS * 1000
    if not clock_ok:
        return False
    outage, spreads = hour.get("longest_outage_s"), [q.get("p95") for q in (hour.get("spread_bps_by_session") or {}).values()]
    return (complete_tick_hour(hour) and int(hour.get("ticks") or 0) >= limit["ticks_per_hour_min"] and hour.get("losses") == limit["losses_per_hour_max"]
            and int(hour.get("alive_seconds") or 0) / seconds >= limit["alive_share_min"]
            and (outage is None or float(outage) <= limit["longest_outage_s"])
            and within("gateway_to_decision_ms", "p95", "gateway_to_decision_p95_ms") and within("gateway_to_decision_ms", "p99", "gateway_to_decision_p99_ms")
            and within("broker_to_api_ms", "p95", "broker_to_api_p95_ms") and within("collection_interval_ms", "p95", "collection_interval_p95_ms")
            and int(audit.get("minutes") or 0) >= limit["audited_minutes_min"] and expected > 0 and 1 - missing / expected >= limit["audit_match_min"]
            and bool(spreads) and all(v is not None and float(v) <= limit["spread_p95_bps"] for v in spreads))  # fmt: skip


def tick_coverage(db: Session, ctx: Any, config: cfg.ScalpingConfig, now: datetime, *, v4: bool = False) -> dict[str, Any]:
    """The recorded hours of the live stream against version 3's limits, like ``coverage``. Reads only. ``v4``: the hours and sessions
    of version 4."""
    current, prefix = source_now(db, ctx), f"ticks:{EA_SCALPING}:"
    rows = db.scalars(select(Fusion2Event).where(
        Fusion2Event.entity_kind == "measurement", Fusion2Event.event == "tick_hour", Fusion2Event.entity_id.startswith(prefix),
        Fusion2Event.at >= now - timedelta(days=COVERAGE_V3["window_days"])))  # fmt: skip
    same = current is not None and current.complete
    hours = {datetime.strptime(r.entity_id.removeprefix(prefix), "%Y%m%dT%H").replace(tzinfo=UTC): r.details or {} for r in rows
             if same and current is not None and (r.details or {}).get("source") == current.as_dict()}  # fmt: skip
    tradable = (lambda h: schedule.tradable_hour(h, config.max_holding_seconds)) if v4 else _window(config)
    day: Callable[[datetime], date] = schedule.session_date if v4 else (lambda h: h.date())
    return judge_coverage(hours, now, tradable, frozenset(day(h) for h in hours) if same else None,
                          limits=COVERAGE_V3, complete_hour=complete_tick_hour, good_hour=good_tick_hour, day=day)  # fmt: skip


def judge_coverage(hours: Mapping[datetime, Mapping[str, Any]], now: datetime, tradable: Callable[[datetime], bool],
                   confirmed: frozenset[date] | None, *, limits: Mapping[str, float] = COVERAGE,
                   complete_hour: Callable[[Mapping[str, Any]], bool] = complete_hour,
                   good_hour: Callable[[Mapping[str, Any]], bool] = good_hour,
                   day: Callable[[datetime], date] = lambda h: h.date()) -> dict[str, Any]:  # fmt: skip
    """Only hours in which the engine may trade. An hour without a record counts as missing, from the first record on. ``day``: the
    trading day an hour belongs to (a UTC date, or for version 4 its session)."""
    inside = sorted(h for h in hours if tradable(h))
    expected: list[datetime] = []
    at = inside[0] if inside else now
    while at + timedelta(hours=1, minutes=2) <= now:  # an hour is stored just after it ended
        if tradable(at):
            expected.append(at)
        at += timedelta(hours=1)
    complete = [h for h in expected if complete_hour(hours.get(h) or {})]
    good = [h for h in complete if good_hour(hours[h])]
    proven = [h for h in good if day(h) in (confirmed or ())]  # only these count towards the minimum
    latest = expected[-int(limits["latest_hours"]) :]
    whole = len(complete) / len(expected) if expected else None
    share = len(good) / len(complete) if complete else None
    checks: list[tuple[str, float | None, bool]] = [
        ("good_session_hours", float(len(proven)), len(proven) >= limits["good_session_hours_min"]),
        ("session_days", float(len({day(h) for h in proven})), len({day(h) for h in proven}) >= limits["session_days_min"]),
        ("complete_hours_share", whole, whole is not None and whole >= limits["complete_hours_share"]),
        ("good_hours_share", share, share is not None and share >= limits["good_hours_share"]),
        ("latest_hours_good", float(sum(h in proven for h in latest)),
         len(latest) == limits["latest_hours"] and all(h in proven for h in latest)),
        ("one_source", None, bool(confirmed)),
    ]  # fmt: skip
    return {"ok": all(ok for *_, ok in checks),
            "checks": [{"name": k, "value": None if v is None else round(v, 4), "ok": ok} for k, v, ok in checks]}  # fmt: skip


def gates(db: Session, ctx: Any, now: datetime, *, cached: bool = False) -> list[dict[str, Any]]:
    """``cached``: the panel may show a coverage measured up to 10 minutes ago; an activation always measures again.

    The technical conditions, each from a measured or coded fact. Every one is mandatory; none can be waived here."""
    from maq_api.fusion2 import resources
    from maq_api.services.engine_guard import SCALPING, halted
    from maq_core import safety

    out: list[dict[str, Any]] = []
    ticks = offered(ctx.settings).sha256 in TICKED

    def gate(key: str, label: str, ok: bool, note: str = "") -> None:
        out.append({"key": key, "label": label, "ok": bool(ok), "note": "" if ok else note})

    gate("server", "Allowed by the server configuration", ctx.settings.scalping_paper, "MAQ_API_SCALPING_PAPER is not set")
    gate("no_broker_route", "No broker route", safety.BROKER_WRITES_LOCKED and not safety.MANUAL_DEMO_WRITES_ENABLED
         and not safety.AUTO_DEMO_WRITES_ENABLED, "an execution lock is open")  # fmt: skip
    config = cfg.ScalpingConfig()
    try:
        config = cfg.stored(db)
        costs_known = config.commission_per_lot > 0 and config.slippage_per_side > 0
    except ValueError:
        costs_known = False
    gate("configuration", "Valid configuration with costs", costs_known, "the stored configuration is not valid")
    gate("risk_configuration", "Global risk limits readable", ctx.config() is not None, "the risk configuration is unreadable")
    row = ledger.account(db)
    problem = ""
    try:
        if row is not None:
            ledger.verify(db, row, ledger.active_positions(db))
    except ledger.LedgerError as error:
        problem = str(error)
    gate("ledger", "Virtual ledger consistent", not problem, problem)
    settled = row is None or (not row.flatten_requested and not ledger.active_positions(db))
    # three different states: only the first one closes anything; a running experiment simply holds its positions
    gate("settled", "No position left from an earlier run", settled,
         "positions are still being closed" if row is None or row.flatten_requested
         else "the running experiment holds a position or a waiting entry: stop it first, an open position then runs to its own exit" if row.status == "running"
         else "a position of the stopped run is still open until its stop, target or time limit")  # fmt: skip
    gate("kill_switch", "Global kill switch released", halted(SCALPING) is None, "the global kill switch is engaged")
    kept = ctx.scalping.coverage
    if not cached or kept is None or not timedelta(0) <= now - kept[0] < COVERAGE_CACHE:
        measured_now = tick_coverage(db, ctx, config, now, v4=offered(ctx.settings).sha256 in SESSIONED) if ticks else coverage(db, ctx, config, now)
        kept = ctx.scalping.coverage = (now, measured_now)
    measured = kept[1]
    missing = [c["name"] for c in measured["checks"] if not c["ok"]]
    if offered(ctx.settings).sha256 not in UNGATED_COVERAGE:
        gate("quote_coverage", "Measured quote coverage", measured["ok"],
             f"needs {COVERAGE['good_session_hours_min']:g} good trading-session hours of this terminal in 7 days; open: "
             + ", ".join(missing))  # fmt: skip
    try:
        monitor = ctx.markets.monitor(EA_SCALPING)
    except SourceUnavailable:
        monitor = None
    source = source_now(db, ctx)
    gate("source", "Own terminal on its declared Raw Spread account", source is not None and source.complete
         and source.account_type == RAW_SPREAD and monitor is not None and monitor.verdict(cfg.INSTRUMENT, now=now).state.value
         in ("fresh", "market_closed"),
         "this server does not read prices from the scalping terminal" if monitor is None
         else "the terminal's account is not known" if source is None or source.broker_server is None
         else "the account type is not declared as Raw Spread (Settings, MT5 accounts)" if source.account_type != RAW_SPREAD
         else "no current quote from this terminal")  # fmt: skip
    if ticks:
        feed = ctx.tick_feed
        problem = "this server does not follow the terminal's live ticks" if feed is None else feed.problem() or feed.clock_ahead(MAX_CLOCK_AHEAD_SECONDS)
        if problem is None and source is not None and feed.source() != {k: source.as_dict()[k] for k in feed.source()}:
            problem = "the stream and the price monitor are not on the same account"
        gate("tick_stream", "Live tick stream of its own terminal", problem is None, problem or "")
    gate("instrument", "XAUUSD specification known", monitor is not None and bool(monitor.snapshot.specs.get(cfg.INSTRUMENT)),
         "no symbol specification from the terminal yet")  # fmt: skip
    gate("resources", "Enough server resources", not resources.collection_paused(), "the disk is too full")
    return out
