"""The read model of the Scalping Experimental PAPER panel. Reads only; an unknown value is None, never zero."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import ScalpDay, ScalpEvent, ScalpExperiment, ScalpPosition
from maq_api.scalping import config as cfg
from maq_api.scalping import ledger, protocol, risk
from maq_api.scalping.config import ScalpingConfig
from maq_api.scalping.risk import Limits, Market
from maq_api.services import config_versions as cv
from maq_api.services import market_status

RECENT: Final = 30
TICK_NOTICE: Final = (
    "Virtual positions on a separate USD 10,000 account. Nothing is ever sent to a broker. Every tick of the scalping terminal is judged "
    "in order. Commission and slippage are assumptions, and a result is no performance claim."
)  # fmt: skip
NOTICE: Final = (
    "Virtual positions on a separate USD 10,000 account. Nothing is ever sent to a broker. Quotes are read about every 2 "
    "seconds, not as a tick stream: results of positions held for seconds are not reliable evidence."
)  # fmt: skip


def notice(engine: Any) -> str:
    """The limits of what is shown, by the protocol that is followed."""
    return TICK_NOTICE if getattr(engine, "ticking", False) else NOTICE


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _money(value: float | None) -> float | None:
    return None if value is None or not math.isfinite(value) else round(value, 2)


def position(p: ScalpPosition, market: Market | None, config: ScalpingConfig, now: datetime) -> dict[str, Any]:
    facts = p.details or {}
    end = p.closed_at or now
    current = p.status == "open" and market is not None
    return {
        "id": p.id, "experiment_id": p.experiment_id, "strategy": p.strategy, "side": p.side, "status": p.status,
        "slot": p.slot, "volume": p.volume, "risk_money": _money(p.risk_money), "reward_risk": round(p.reward_risk, 2),
        "reserved_at": _iso(p.reserved_at), "opened_at": _iso(p.opened_at), "expires_at": _iso(p.expires_at),
        "closed_at": _iso(p.closed_at), "entry_price": p.entry_price, "stop_loss": p.stop_loss,
        "take_profit": p.take_profit, "exit_price": p.exit_price, "close_reason": p.close_reason,
        "entry_quote_age": p.entry_quote_age, "max_gap_seconds": p.max_gap_seconds, "observations": p.observations,
        "held_seconds": round((end - p.opened_at).total_seconds()) if p.opened_at else None,
        "net": _money(p.net) if p.status == "closed" else _money(ledger.net_at(p, market, config))
        if current and market is not None else None,
        "evidence": p.evidence, "source": facts.get("source") or {"terminal_id": None, "broker_server": facts.get("broker_server")}, "notes": facts.get("notes") or facts.get("taints") or [],
        "modelled_costs": facts.get("modelled_costs"),
    }  # fmt: skip


def _used_by(db: Session) -> list[tuple[str, datetime, str]]:
    """The account's experiments (id, activated at, configuration sha256), oldest first (shadow experiments live elsewhere)."""
    return [(str(eid), at, str(sha)) for eid, at, sha in db.execute(
        select(ScalpExperiment.id, ScalpExperiment.activated_at, ScalpExperiment.config_sha256)
        .order_by(ScalpExperiment.activated_at, ScalpExperiment.id))]  # fmt: skip


def view(db: Session, ctx: Any, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    engine = ctx.scalping
    row = ledger.account(db)
    exp = ledger.experiment(db, row) if row is not None else None
    problem: str | None = None
    try:
        saved = cfg.stored(db)
    except ValueError:
        saved, problem = ScalpingConfig(), "the stored configuration is not valid"
    try:
        config = ScalpingConfig.model_validate(exp.config) if exp is not None else saved
    except ValueError:
        config, problem = saved, "the experiment's configuration is not valid"
    feed = engine.reader(db, row)
    market = feed.market(now)
    active = ledger.active_positions(db)
    state = ledger.portfolio(db, row, active, market, config, now, day=feed.day(now)) if row is not None else None
    limits = feed.limits() or Limits()  # those of the experiment's own protocol
    day = db.get(ScalpDay, feed.day(now))
    loss = risk.daily_loss(state) if state is not None else None
    limit = risk.daily_limit(config, limits, day.baseline_equity) if day is not None else None
    start = feed.day_began(now)
    today = db.execute(select(
        func.count().filter(ScalpPosition.opened_at >= start), func.count().filter(ScalpPosition.closed_at >= start, ScalpPosition.status == "closed"),
        func.sum(ScalpPosition.net).filter(ScalpPosition.closed_at >= start))).one()  # fmt: skip
    closed = db.execute(select(ScalpPosition.experiment_id, ScalpPosition.evidence, ScalpPosition.close_reason, func.count(),
                               func.sum(ScalpPosition.net), func.sum(ScalpPosition.commission))
                        .where(ScalpPosition.status == "closed")
                        .group_by(ScalpPosition.experiment_id, ScalpPosition.evidence, ScalpPosition.close_reason)).all()  # fmt: skip
    recent = db.scalars(select(ScalpPosition).where(ScalpPosition.status == "closed")
                        .order_by(ScalpPosition.closed_at.desc()).limit(RECENT))  # fmt: skip
    refusals = dict(db.execute(select(ScalpEvent.code, func.count()).where(
        ScalpEvent.kind == "decision", ScalpEvent.event == "refused", ScalpEvent.at > now - timedelta(days=1))
        .group_by(ScalpEvent.code)).all())  # fmt: skip
    decisions = db.scalars(select(ScalpEvent).where(ScalpEvent.kind == "decision")
                           .order_by(ScalpEvent.id.desc()).limit(RECENT))  # fmt: skip
    duplicate = db.scalar(select(func.max(ScalpEvent.at)).where(
        ScalpEvent.kind == "decision", ScalpEvent.code.in_(("duplicate_signal", "same_price_entry"))))  # fmt: skip
    monitor = feed.monitor
    verdict = monitor.verdict(cfg.INSTRUMENT, now=now) if monitor is not None else None
    quote = monitor.snapshot.quotes.get(cfg.INSTRUMENT) if monitor is not None else None
    tick = ctx.tick_feed.latest() if ctx.tick_feed is not None and getattr(feed, "ticking", False) else None  # what the engine judges
    shown, age = (tick, round((now - tick.at).total_seconds(), 1)) if tick is not None else (quote, verdict.age_seconds if verdict else None)
    gates = protocol.gates(db, ctx, now, cached=True)
    stored, offer = cv.active(db, cfg.KIND, cfg.KEY), protocol.offered(ctx.settings)
    open_risk = sum(p.risk_money for p in active)
    found = feed.market_status(now, config)
    return {
        "market": found.view() if found is not None else None,
        "market_policy": {**market_status.policy_mark(), "body": market_status.POLICY} if getattr(feed, "v4", False) else None,
        "data_origin": "paper", "notice": notice(feed), "transport": "ticks" if getattr(feed, "ticking", False) else "polled",
        "tick_stream": ctx.tick_feed.view() if ctx.tick_feed is not None else None, "server_allowed": ctx.settings.scalping_paper,
        "status": row.status if row is not None else "off", "status_reason": row.status_reason if row else None,
        "status_at": _iso(row.status_at) if row else None, "closing_all": bool(row and row.flatten_requested),
        "problem": problem, "blockers": list(engine.blockers), "last_tick_at": _iso(engine.last_tick),
        "eligible": all(g["ok"] for g in gates), "gates": gates,
        "quote": {"bid": shown.bid if shown else None, "ask": shown.ask if shown else None,
                  "spread": round(market.spread, 3) if market else None, "age_seconds": age,
                  "freshness": verdict.state.value if verdict else "unavailable", "source": feed.source(), "usable": market is not None,
                  "max_age_seconds": config.max_quote_age_seconds},
        "account": {"initial_balance": cfg.INITIAL_BALANCE, "balance": _money(row.balance) if row else None,
                    "equity": _money(state.equity + state.unproven_gain) if state else None,
                    "unproven_gain": _money(state.unproven_gain) if state else None,
                    "margin_used": _money(sum(p.margin for p in active)) if row else None},
        "risk": {"positions": len(active), "max_positions": min(config.max_positions, limits.positions),
                 "open_risk": _money(open_risk), "reserved_risk": _money(sum(p.risk_money for p in active if p.status == "reserved")),
                 "aggregate_limit": _money(state.eligible_equity * min(config.max_aggregate_risk, limits.open_risk)) if state else None,
                 "day": feed.day(now), "day_baseline": _money(day.baseline_equity) if day else None,
                 "day_loss": _money(loss), "day_limit": _money(limit),
                 "day_remaining": _money(max(limit - loss, 0.0)) if limit is not None and loss is not None else None,
                 "breaker_at": _iso(day.breaker_at) if day else None},
        "today": {"opened": int(today[0] or 0), "closed": int(today[1] or 0), "net": _money(float(today[2] or 0.0))},
        "active": [position(p, market, config, now) for p in active],
        "recent": [position(p, market, config, now) for p in recent],
        "results": [{"experiment_id": e, "evidence": q, "reason": r, "n": int(n), "net": _money(float(net or 0.0)),
                     "commission": _money(float(paid or 0.0))} for e, q, r, n, net, paid in closed],
        "refusals_24h": {str(k): int(v) for k, v in refusals.items()},
        "last_duplicate_at": _iso(duplicate),
        "decisions": [{"at": _iso(d.at), "event": d.event, "code": d.code, **{k: (d.details or {}).get(k) for k in ("strategy", "side")}}
                      for d in decisions],
        "config": {"values": cfg.content(saved), "sha256": cfg.sha256(saved), "bounds": offer.body["hard_limits"],
                   "version": cv.latest_version(db, cfg.KIND, cfg.KEY), "stored": stored is not None,
                   # operator 2026-12-21: the saved values are those of the NEXT activation; while an experiment runs (or
                   # still closes positions) it keeps its own configuration, shown here apart
                   "active": None if exp is None or row is None or not (row.status == "running" or active) else {
                       "experiment": exp.id, "values": exp.config, "sha256": exp.config_sha256},
                   "history": cfg.history(db, _used_by(db))},
        "experiment": None if exp is None else {"id": exp.id, "activated_at": _iso(exp.activated_at), "config": exp.config,
                                                "config_sha256": exp.config_sha256, "protocol_sha256": exp.protocol_sha256,
                                                "trading_days": ledger.trading_days(db, exp.id, sessions=exp.protocol_sha256 in protocol.SESSIONED)},
        "protocol": {"key": offer.key, "sha256": offer.sha256, "body": offer.body},
    }  # fmt: skip
