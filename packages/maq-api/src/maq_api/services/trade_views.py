"""What the two trading chart pages show (CH-2): one portfolio each, never mixed. Reads only.

* ``intraday``: the Intraday PAPER ledger, priced by primary.
* ``scalping``: Scalping Experimental PAPER, priced by the terminal of its experiment.

Every position and every scalping signal names the terminal that priced it, as recorded: a page draws it on that terminal's candles
only. Both give the same shape, so one page draws either. An unknown value is ``None``, never zero. The Fusion 2 copies are in neither:
their results stay hidden before 50 pairs, and an entry or exit on a chart would show them.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import market_source
from maq_api.db.models import ScalpEvent, ScalpExperiment, ScalpPosition, SignalPaperTrade
from maq_api.market_source import PRIMARY

PORTFOLIOS: Final = ("intraday", "scalping")
CLOSED: Final = 200  # closed positions listed and drawn
SIGNALS: Final = 200


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else _aware(value).isoformat()


def _held(opened: datetime | None, until: datetime | None, now: datetime) -> int | None:
    if opened is None:
        return None
    start, end = (t if t.tzinfo else t.replace(tzinfo=UTC) for t in (opened, until or now))
    return max(0, round((end - start).total_seconds()))


def drawdown(values: Sequence[float]) -> dict[str, float | None]:
    """The fall from the highest value so far: now and at its worst, in money and as a share of that highest value."""
    peak, worst, worst_share = -math.inf, 0.0, 0.0
    for value in values:
        peak = max(peak, value)
        if peak - value > worst:
            worst = peak - value
        if peak > 0:
            worst_share = max(worst_share, (peak - value) / peak)
    if not values:
        return {"current": None, "current_share": None, "max": None, "max_share": None}
    now = peak - values[-1]
    return {"current": round(now, 2), "current_share": round(now / peak, 6) if peak > 0 else None,
            "max": round(worst, 2), "max_share": round(worst_share, 6)}  # fmt: skip


def source_of(db: Session, ctx: Any, terminal_id: str) -> dict[str, str | None]:
    """The terminal's source now, with its declared account type. Unknown parts are None."""
    try:
        seen = ctx.markets.source(terminal_id)
    except market_source.SourceUnavailable:
        return market_source.Source(terminal_id).as_dict()
    kind = market_source.account_type(db, seen.broker_server, seen.account_login_masked, terminal_id)
    return {**seen.as_dict(), "account_type": kind}


def view(db: Session, ctx: Any, portfolio: str, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    body = _intraday(db, ctx, now) if portfolio == "intraday" else _scalping(db, ctx, now)
    return {"portfolio": portfolio, "data_origin": "paper", "instrument": "XAUUSD", "as_of": now.isoformat(), **body}


# ---------------------------------------------------------------- Intraday PAPER
def intraday_evidence(trade: SignalPaperTrade) -> tuple[str | None, list[str]]:
    """How well the exit is recorded: ``recorded``, ``inconclusive`` (another broker priced it) or ``unknown`` (no record)."""
    if trade.status == "open":
        return None, []
    facts = trade.details or {}
    exit_ = facts.get("exit_evidence") or {}
    if exit_.get("server_changed"):
        return "inconclusive", ["quote_source_changed"]
    return ("recorded", []) if exit_ and (facts.get("quote_provenance") or {}).get("broker_server") else ("unknown", [])


def _intraday(db: Session, ctx: Any, now: datetime) -> dict[str, Any]:
    from maq_api.services import signal_paper
    from maq_api.services.engine_guard import intraday_halt

    whole = signal_paper.view(db, ctx.monitor, recent=CLOSED)
    rows = [*whole["open"], *(r for r in whole["recent_closed"] if r["instrument"] == "XAUUSD")]
    rows = [r for r in rows if r["instrument"] == "XAUUSD"]
    trades = {t.id: t for t in db.scalars(select(SignalPaperTrade).where(SignalPaperTrade.id.in_([r["id"] for r in rows])))}
    positions = []
    for r in rows:
        t = trades[r["id"]]
        evidence, notes = intraday_evidence(t)
        priced = (t.details or {}).get("quote_provenance") or {}
        risk = t.risk_money or 0.0
        net = None if r["profit"] is None else round(float(r["profit"]), 2)
        positions.append({
            "id": t.id, "experiment_id": None, "strategy": "AI Fusion", "side": t.side, "status": t.status, "volume": t.volume,
            "opened_at": _iso(t.opened_at), "closed_at": _iso(t.closed_at), "expires_at": _iso(t.expires_at),
            "held_seconds": _held(t.opened_at, t.closed_at, now), "entry_price": t.entry_price, "exit_price": t.exit_price,
            "stop_loss": t.stop_loss, "take_profit": t.take_profit, "close_reason": t.close_reason, "net": net,
            "net_r": round(net / risk, 2) if net is not None and risk > 0 else None, "evidence": evidence, "notes": notes,
            "source": {"terminal_id": PRIMARY, "broker_server": priced.get("broker_server"), "account_type": None,  # no other terminal ever priced it
                       "account_login_masked": priced.get("account_login_masked")}})  # fmt: skip
    equity = [float(p["equity"]) for p in whole["equity_curve"]]
    halt = intraday_halt()
    return {"notice": whole["notice"], "status": "halted" if halt["halted"] else "running", "halt": halt,
            "status_reason": "the kill switch is engaged" if halt["global"] else "Intraday PAPER is stopped by the operator" if halt["own"] else None,
            "source": source_of(db, ctx, PRIMARY), "positions": positions,
            "signals": [],  # the AI signals come from /signals, as on every Intraday chart
            "blockers": [], "currency": "USD",
            "account": {"initial_balance": whole["initial_balance"], "balance": whole["balance"],
                        "equity": equity[-1] if equity else whole["balance"], "realized": whole["realized_pnl"],
                        "closed": whole["closed_trades"], "experiment_id": None, "results": [], "drawdown": drawdown(equity)}}  # fmt: skip


# ---------------------------------------------------------------- Scalping Experimental PAPER
def _scalping(db: Session, ctx: Any, now: datetime) -> dict[str, Any]:
    from maq_api.scalping import ledger
    from maq_api.scalping import view as panel
    from maq_api.scalping.config import INITIAL_BALANCE, ScalpingConfig
    from maq_api.scalping.protocol import TERMINALS

    engine = ctx.scalping
    row = ledger.account(db)
    feed = engine.reader(db, row)
    market = feed.market(now)
    config, _ = engine._config(db, row) if row is not None else (ScalpingConfig(), None)
    active = ledger.active_positions(db)
    closed = list(db.scalars(select(ScalpPosition).where(ScalpPosition.status == "closed")
                             .order_by(ScalpPosition.closed_at.desc()).limit(CLOSED)))  # fmt: skip
    # positions of v03.26.x recorded no terminal: the frozen protocol of their experiment names it. Unknown stays None.
    nowhere = market_source.Source("").as_dict()
    runs = [(e.id, _aware(e.activated_at), {**nowhere, **((e.eligibility or {}).get("source") or {}), "terminal_id": TERMINALS.get(e.protocol_sha256)})
            for e in db.scalars(select(ScalpExperiment).order_by(ScalpExperiment.activated_at, ScalpExperiment.id))]  # fmt: skip
    bound = {key: source for key, _, source in runs}

    def recorded(source: dict[str, Any], experiment_id: str) -> dict[str, Any]:
        """The stored source; only a missing terminal is taken from the protocol."""
        return {**nowhere, **source, "terminal_id": source.get("terminal_id") or bound.get(experiment_id, nowhere)["terminal_id"] or None}

    positions = []
    for p in [*active, *closed]:
        shown = panel.position(p, market, config, now)
        net = shown["net"]
        positions.append({
            **{k: shown[k] for k in ("id", "experiment_id", "strategy", "side", "status", "volume", "opened_at", "closed_at", "expires_at", "held_seconds",
                                     "entry_price", "exit_price", "stop_loss", "take_profit", "close_reason", "evidence", "notes")},
            "net": net, "net_r": round(net / p.risk_money, 2) if net is not None and p.risk_money > 0 else None,
            "source": recorded(shown["source"], p.experiment_id)})  # fmt: skip
    experiment = row.experiment_id if row is not None else None  # results of two experiments or evidence classes are never added up
    results = [(float(net or 0.0), evidence) for net, evidence in db.execute(
        select(ScalpPosition.net, ScalpPosition.evidence).where(ScalpPosition.status == "closed", ScalpPosition.experiment_id == experiment)
        .order_by(ScalpPosition.closed_at, ScalpPosition.id))]  # fmt: skip
    steps = [(row.balance if row is not None else INITIAL_BALANCE) - sum(net for net, _ in results)]  # the balance this experiment began with
    for net, _ in results:
        steps.append(steps[-1] + net)
    classes = [{"evidence": kind, "closed": sum(e == kind for _, e in results), "net": round(sum(n for n, e in results if e == kind), 2)}
               for kind in sorted({str(e) for _, e in results})]  # fmt: skip
    state = ledger.portfolio(db, row, active, market, config, now) if row is not None else None
    equity = None if state is None else round(state.equity + state.unproven_gain, 2)
    decisions = list(db.scalars(select(ScalpEvent).where(ScalpEvent.kind == "decision").order_by(ScalpEvent.id.desc()).limit(SIGNALS)))
    # an accepted signal names its position, and that its experiment; a refused one belongs to the experiment of its moment
    opened = {p.id: p for p in db.scalars(select(ScalpPosition).where(
        ScalpPosition.id.in_([(d.details or {}).get("position") or "" for d in decisions])))}  # fmt: skip

    def origin(d: ScalpEvent) -> dict[str, Any]:
        p = opened.get((d.details or {}).get("position") or "")
        if p is not None:
            facts = p.details or {}
            return recorded(facts.get("source") or {"broker_server": facts.get("broker_server")}, p.experiment_id)
        return next((source for _, at, source in reversed(runs) if at <= _aware(d.at)), {**nowhere, "terminal_id": None})

    signals = [{"at": _iso(d.at), "source": origin(d), "side": (d.details or {}).get("side"), "strategy": (d.details or {}).get("strategy"),
                "accepted": d.event == "accepted", "code": d.code} for d in decisions if (d.details or {}).get("side")]  # fmt: skip
    return {"notice": panel.notice(feed), "status": row.status if row is not None else "off", "status_reason": row.status_reason if row else None,
            "source": source_of(db, ctx, feed.terminal), "positions": positions, "signals": signals, "blockers": list(engine.blockers),
            "currency": "USD",
            "account": {"initial_balance": INITIAL_BALANCE, "balance": round(row.balance, 2) if row is not None else None,
                        "equity": equity, "realized": None, "closed": len(results) if row is not None else None,
                        "experiment_id": experiment, "results": classes,
                        "drawdown": drawdown([*steps, *([equity] if equity is not None else [])] if row is not None else [])}}  # fmt: skip
