"""The frozen protocol of Scalping Experimental PAPER and the technical conditions of its activation.

It is a protocol of its own: it does not change, replace, pass or wait for S0 (``SQ-XAU-S0-01``) or S1
(``SQ-XAU-SCALP-01``). S0 keeps measuring towards its ten complete days; S1 stays not startable. This protocol only READS the
hourly aggregates S0 records and judges them with limits of its own, fixed here before any result.

Meeting every gate means technical readiness for a virtual experiment. It says nothing about a trading edge.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRun, Fusion2Event, MarketSnapshot
from maq_api.scalping import config as cfg
from maq_api.scalping import ledger, session
from maq_api.scalping.signals import SIGNALS
from maq_api.services import config_versions as cv

EXPERIMENT: Final = "SQ-XAU-SCALP-PAPER-01"
MAX_TRADING_DAYS: Final = 60
MAX_CLOCK_AHEAD_SECONDS: Final = 2.0  # a quote further ahead of the server has no trustworthy age
COVERAGE: Final[dict[str, float]] = {
    "window_days": 7, "good_session_hours_min": 20, "session_days_min": 2, "polls_per_hour_min": 1500,
    "complete_hours_share": 0.90, "good_hours_share": 0.95, "latest_hours": 3, "sampling_interval_p95_s": 5.0,
    "quote_age_p95_s": 5.0, "quote_interval_p95_s": 10.0, "gap_share_max": 0.02, "unavailable_share_max": 0.05,
    "spread_p95_bps": 3.0,
}  # fmt: skip
COVERAGE_CACHE: Final = timedelta(minutes=10)  # for the panel only
PROTOCOL: Final[dict[str, Any]] = {
    "format": "techi-scalping-paper-protocol/1", "key": EXPERIMENT, "instrument": cfg.INSTRUMENT,
    "question": "Does the local engine execute, limit and record short virtual XAUUSD positions as specified?",
    "account": {"initial_balance_usd": cfg.INITIAL_BALANCE, "separate_from": "Intraday PAPER, shadow experiments, DEMO"},
    "hard_limits": cfg.bounds(), "signals": SIGNALS,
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
PROTOCOL_SHA256: Final = cv.sha256(PROTOCOL)


def coverage(db: Session, ctx: Any, config: cfg.ScalpingConfig, now: datetime) -> dict[str, Any]:
    """The recorded S0 hours of the last days against this protocol's own limits. Reads only."""
    since = now - timedelta(days=COVERAGE["window_days"])
    rows = db.scalars(select(Fusion2Event).where(
        Fusion2Event.entity_kind == "measurement", Fusion2Event.event == "s0_hour", Fusion2Event.at >= since))  # fmt: skip
    hours = {datetime.strptime(r.entity_id, "s0:%Y%m%dT%H").replace(tzinfo=UTC): r.details or {} for r in rows}
    days = confirmed_days(db, ctx.scalping.server(), since)
    return judge_coverage(hours, now, config.session_start_hour, config.session_end_hour, days)


def confirmed_days(db: Session, server: str | None, since: datetime) -> frozenset[date] | None:
    """The UTC days on which a recorded quote or analysis proves the current broker server; None when another one was seen.

    S0 does not name the server its quotes came from. The quote history may be kept for hours only, so the recorded Intraday
    analyses count as well. A day without any proof is not confirmed."""
    if server is None:
        return None
    quotes = select(MarketSnapshot.id).where(MarketSnapshot.instrument == cfg.INSTRUMENT).limit(1)
    if db.scalar(quotes.where(MarketSnapshot.observed_at >= since, MarketSnapshot.broker_server.is_not(None),
                              MarketSnapshot.broker_server != server)) is not None:  # fmt: skip
        return None
    found: set[date] = set()
    named = AnalysisRun.provenance["market_data"]["broker_server"].as_string()
    for at, name in db.execute(select(AnalysisRun.started_at, named).where(
            AnalysisRun.instrument == cfg.INSTRUMENT, AnalysisRun.simulated.is_(False), AnalysisRun.started_at >= since)):  # fmt: skip
        if name is not None and name != server:
            return None
        if name is not None:
            found.add(at.astimezone(UTC).date())
    for n in range(int(COVERAGE["window_days"]) + 1):
        start = datetime.combine(since.date() + timedelta(days=n), datetime.min.time(), UTC)
        if db.scalar(quotes.where(MarketSnapshot.broker_server == server, MarketSnapshot.observed_at >= max(start, since),
                                  MarketSnapshot.observed_at < start + timedelta(days=1))) is not None:  # fmt: skip
            found.add(start.date())
    return frozenset(found)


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


def judge_coverage(hours: Mapping[datetime, Mapping[str, Any]], now: datetime, start: int, end: int,
                   confirmed: frozenset[date] | None) -> dict[str, Any]:  # fmt: skip
    """Only hours in which the engine may trade. An hour without a record counts as missing, from the first record on."""
    inside = sorted(h for h in hours if session.entry_hour(h, start, end))
    expected: list[datetime] = []
    at = inside[0] if inside else now
    while at + timedelta(hours=1, minutes=2) <= now:  # S0 stores an hour just after it ended
        if session.entry_hour(at, start, end):
            expected.append(at)
        at += timedelta(hours=1)
    complete = [h for h in expected if complete_hour(hours.get(h) or {})]
    good = [h for h in complete if good_hour(hours[h])]
    proven = [h for h in good if h.date() in (confirmed or ())]  # only these count towards the minimum
    latest = expected[-int(COVERAGE["latest_hours"]) :]
    whole = len(complete) / len(expected) if expected else None
    share = len(good) / len(complete) if complete else None
    checks: list[tuple[str, float | None, bool]] = [
        ("good_session_hours", float(len(proven)), len(proven) >= COVERAGE["good_session_hours_min"]),
        ("session_days", float(len({h.date() for h in proven})), len({h.date() for h in proven}) >= COVERAGE["session_days_min"]),
        ("complete_hours_share", whole, whole is not None and whole >= COVERAGE["complete_hours_share"]),
        ("good_hours_share", share, share is not None and share >= COVERAGE["good_hours_share"]),
        ("latest_hours_good", float(sum(h in proven for h in latest)),
         len(latest) == COVERAGE["latest_hours"] and all(h in proven for h in latest)),
        ("one_broker_server", None, bool(confirmed)),
    ]  # fmt: skip
    return {"ok": all(ok for *_, ok in checks),
            "checks": [{"name": k, "value": None if v is None else round(v, 4), "ok": ok} for k, v, ok in checks]}  # fmt: skip


def gates(db: Session, ctx: Any, now: datetime, *, cached: bool = False) -> list[dict[str, Any]]:
    """``cached``: the panel may show a coverage measured up to 10 minutes ago; an activation always measures again.

    The technical conditions, each from a measured or coded fact. Every one is mandatory; none can be waived here."""
    from maq_api.fusion2 import resources
    from maq_api.services.engine_guard import halted
    from maq_core import safety

    out: list[dict[str, Any]] = []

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
    gate("settled", "No position left from an earlier run", settled, "positions are still being closed")
    gate("kill_switch", "Global kill switch released", halted("mt5") is None, "the global kill switch is engaged")
    kept = ctx.scalping.coverage
    if not cached or kept is None or not timedelta(0) <= now - kept[0] < COVERAGE_CACHE:
        kept = ctx.scalping.coverage = (now, coverage(db, ctx, config, now))
    measured = kept[1]
    missing = [c["name"] for c in measured["checks"] if not c["ok"]]
    gate("quote_coverage", "Measured quote coverage", measured["ok"],
         f"needs {COVERAGE['good_session_hours_min']:g} good trading-session hours of S0 records in 7 days; open: "
         + ", ".join(missing))  # fmt: skip
    gate("instrument", "XAUUSD specification known", bool(ctx.monitor.snapshot.specs.get(cfg.INSTRUMENT)),
         "no symbol specification from the terminal yet")  # fmt: skip
    gate("resources", "Enough server resources", not resources.collection_paused(), "the disk is too full")
    return out
