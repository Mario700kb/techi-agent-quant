"""The frozen protocol of Scalping Experimental PAPER and the technical conditions of its activation.

It is a protocol of its own: it does not change, replace, pass or wait for S0 (``SQ-XAU-S0-01``) or S1
(``SQ-XAU-SCALP-01``). S0 keeps measuring towards its ten complete days; S1 stays not startable. This protocol only READS the
hourly aggregates S0 records and judges them with limits of its own, fixed here before any result.

Meeting every gate means technical readiness for a virtual experiment. It says nothing about a trading edge.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import Fusion2Event
from maq_api.scalping import config as cfg
from maq_api.scalping import ledger
from maq_api.scalping.signals import SIGNALS
from maq_api.services import config_versions as cv

EXPERIMENT: Final = "SQ-XAU-SCALP-PAPER-01"
COVERAGE: Final[dict[str, float]] = {
    "window_days": 7, "market_hours_min": 20, "hours_within_limits_share": 0.95, "poll_interval_p95_s": 5.0,
    "quote_age_p95_s": 5.0, "gap_share_max": 0.02, "unavailable_share_max": 0.05, "spread_p95_bps": 3.0,
}  # fmt: skip
PROTOCOL: Final[dict[str, Any]] = {
    "format": "techi-scalping-paper-protocol/1", "key": EXPERIMENT, "instrument": cfg.INSTRUMENT,
    "question": "Does the local engine execute, limit and record short virtual XAUUSD positions as specified?",
    "account": {"initial_balance_usd": cfg.INITIAL_BALANCE, "separate_from": "Intraday PAPER, shadow experiments, DEMO"},
    "hard_limits": cfg.bounds(), "signals": SIGNALS,
    "sizing": "planned loss = stop distance + exit slippage + commission, on the lower of balance and equity, rounded down",
    "entry_rules": ["one position per signal", "no opposite position while one is open", "no entry at a worse or near-equal "
                    "price than an open one on the same side (no grid, no averaging)", "all positions count as fully "
                    "correlated"],
    "fills": {"entry": "the first later quote: ask (BUY) or bid (SELL) plus slippage", "stop_loss": "the observed price or "
              "worse, plus slippage", "take_profit": "the level, never better, less slippage",
              "time_limit": "the observed price, less slippage"},
    "protection": "the stop, the target and the time limit never change; no breakeven move, no trailing",
    "ambiguity": f"after more than {ledger.MAX_GAP_SECONDS:g} s without an observation a reached target is booked as the "
                 "stop; every result after such a gap is inconclusive",
    "evidence": f"inconclusive: a gap, a changed quote source or a holding time below {ledger.MIN_RELIABLE_HOLD_SECONDS:g} s; "
                "administrative: daily breaker, emergency stop, kill switch. Both are reported apart, never dropped",
    "daily_breaker": "UTC day; baseline = the higher of balance and equity at its first tick; realized + unrealized + costs; "
                     "at the limit every virtual position is closed and no entry follows until the next day",
    "quotes": "the monitor's poll about every 2 s; not a tick stream. No claim about fills, stops or targets within a poll",
    "costs": "commission and slippage are assumptions, not broker evidence",
    "coverage_gate": COVERAGE,
    "primary_endpoint": "share of positions by close reason and evidence class (technical; no profitability claim)",
    "data_use": "prospective quotes after the activation only; no historical replay, no protected data",
    "stopping": ["any isolation, ledger or limit violation (automatic halt)", "60 trading days"],
    "promotion": "none; a result only supports a separate operator decision",
}  # fmt: skip
PROTOCOL_SHA256: Final = cv.sha256(PROTOCOL)


def coverage(db: Session, now: datetime) -> dict[str, Any]:
    """The recorded S0 hours of the last days against this protocol's own limits. Reads only."""
    rows = db.scalars(select(Fusion2Event).where(
        Fusion2Event.entity_kind == "measurement", Fusion2Event.event == "s0_hour",
        Fusion2Event.at >= now - timedelta(days=COVERAGE["window_days"])))  # fmt: skip
    return judge_coverage([r.details or {} for r in rows])


def judge_coverage(hours: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    market = [h for h in hours if h.get("polls")]
    polls = sum(int(h["polls"]) for h in market)
    intervals = sum(int((h.get("distinct_quote_interval_s") or {}).get("n") or 0) for h in market)

    def share(name: str, limit: float) -> float | None:
        values = [(h.get(name) or {}).get("p95") for h in market]
        known = [float(v) for v in values if v is not None]
        return sum(v <= limit for v in known) / len(market) if known else None  # a missing value counts as outside

    spreads = [float(q["p95"]) for h in market for s, q in (h.get("spread_bps_by_session") or {}).items()
               if s in ("europe", "overlap") and q.get("p95") is not None]  # fmt: skip
    need = COVERAGE["hours_within_limits_share"]
    measured: dict[str, tuple[float | None, bool]] = {"market_hours": (float(len(market)),
                                                                       len(market) >= COVERAGE["market_hours_min"])}  # fmt: skip
    for name, limit in (("poll_interval_s", "poll_interval_p95_s"), ("quote_age_s", "quote_age_p95_s")):
        value = share(name, COVERAGE[limit])
        measured[name] = (value, value is not None and value >= need)
    gaps = sum(int(h.get("gaps_over_10s") or 0) for h in market) / intervals if intervals else None
    measured["gap_share"] = (gaps, gaps is not None and gaps <= COVERAGE["gap_share_max"])
    lost = sum(int(h.get("unavailable") or 0) for h in market) / polls if polls else None
    measured["unavailable_share"] = (lost, lost is not None and lost <= COVERAGE["unavailable_share_max"])
    narrow = sum(v <= COVERAGE["spread_p95_bps"] for v in spreads) / len(spreads) if spreads else None
    measured["spread_bps"] = (narrow, narrow is not None and narrow >= need)
    return {"ok": all(ok for _, ok in measured.values()),
            "checks": [{"name": k, "value": None if v is None else round(v, 4), "ok": ok}
                       for k, (v, ok) in measured.items()]}  # fmt: skip


def gates(db: Session, ctx: Any, now: datetime) -> list[dict[str, Any]]:
    """The technical conditions, each from a measured or coded fact. Every one is mandatory; none can be waived here."""
    from maq_api.fusion2 import resources
    from maq_api.services.engine_guard import halted
    from maq_core import safety

    out: list[dict[str, Any]] = []

    def gate(key: str, label: str, ok: bool, note: str = "") -> None:
        out.append({"key": key, "label": label, "ok": bool(ok), "note": "" if ok else note})

    gate("server", "Allowed by the server configuration", ctx.settings.scalping_paper, "MAQ_API_SCALPING_PAPER is not set")
    gate("no_broker_route", "No broker route", safety.BROKER_WRITES_LOCKED and not safety.MANUAL_DEMO_WRITES_ENABLED
         and not safety.AUTO_DEMO_WRITES_ENABLED, "an execution lock is open")  # fmt: skip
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
    measured = coverage(db, now)
    missing = [c["name"] for c in measured["checks"] if not c["ok"]]
    gate("quote_coverage", "Measured quote coverage", measured["ok"],
         f"needs {COVERAGE['market_hours_min']:g} market hours of S0 records in 7 days within the limits; open: "
         + ", ".join(missing))  # fmt: skip
    gate("instrument", "XAUUSD specification known", bool(ctx.monitor.snapshot.specs.get(cfg.INSTRUMENT)),
         "no symbol specification from the terminal yet")  # fmt: skip
    gate("resources", "Enough server resources", not resources.collection_paused(), "the disk is too full")
    return out
