"""The position-management context ``techi-position-context/1`` of one open baseline PAPER position. Read only.

It is what a management decision needs (``position_advice`` sends a reduced copy) and what the dashboard shows. A
fact the ledger does not hold is ``None`` and listed in ``unavailable``; nothing is estimated. Extremes come from the
shadow ledger's observations only when a pair exists; they are never complete tick extremes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRun, FusionDecision, ShadowPosition, SignalPaperTrade
from maq_api.fusion2 import position_manager as pm
from maq_api.fusion2.contracts import POSITION_CONTEXT, finite
from maq_api.fusion2.plans import representative

MAX_LATER_ANALYSES = 50


def _money_per_price(trade: SignalPaperTrade) -> float | None:
    facts = trade.details or {}
    size, value = finite(facts.get("tick_size")), finite(facts.get("tick_value_used"))
    return value / size * trade.volume if size and value else None


def position_of(trade: SignalPaperTrade) -> pm.Position | None:
    """The baseline position for the management checks (state version 1: its stop never moves). None: not sized facts."""
    per_price, risk = _money_per_price(trade), finite(trade.risk_money)
    if not per_price or not risk:
        return None
    return pm.Position(
        position_id=trade.id, side=trade.side, volume=trade.volume, entry_price=trade.entry_price,  # type: ignore[arg-type]
        initial_stop=trade.stop_loss, stop=trade.stop_loss, take_profit=trade.take_profit, opened_at=trade.opened_at,
        expires_at=trade.expires_at, initial_risk=risk, money_per_price=per_price,
    )  # fmt: skip


def thesis(run: AnalysisRun | None, side: str) -> dict[str, Any] | None:
    """The stored opening argument: the fused decision, the votes and the plan source. Text as recorded."""
    if run is None:
        return None
    source = (run.provenance or {}).get("plan_source") or {}
    if source.get("instead_of"):  # the leading plan was refused: the position trades the plan of this agent
        plan = next((o.payload for o in run.outputs if o.agent_id == source.get("agent") and isinstance(o.payload, dict)), {})
    else:
        plan = representative(run, side) or {}
    analysis = plan.get("analysis") if isinstance(plan.get("analysis"), dict) else {}
    return {
        "run_id": run.id, "analysed_at": run.completed_at.isoformat() if run.completed_at else None,
        "timeframe": run.timeframe, "plan_agent": plan.get("model"), "plan_model": plan.get("model_name"),
        "setup": str((analysis or {}).get("setup") or "")[:1000] or None,
        "invalidation": [str(x)[:300] for x in (plan.get("invalidation") or [])[:10]],
        "votes": [{"agent": o.agent_id, "action": o.action, "score": o.confidence, "status": o.status}
                  for o in run.outputs],
    }  # fmt: skip


def later_analyses(db: Session, trade: SignalPaperTrade, until: datetime) -> list[dict[str, Any]]:
    """Analyses completed while the position was open, and what the entry engine did with each.

    These are ENTRY decisions: a HOLD is not a KEEP recommendation and an opposite vote is not a CLOSE."""
    rows = db.execute(
        select(AnalysisRun.id, AnalysisRun.completed_at, AnalysisRun.provenance, FusionDecision.action)
        .outerjoin(FusionDecision, FusionDecision.run_id == AnalysisRun.id)
        .where(AnalysisRun.instrument == trade.instrument, AnalysisRun.simulated.is_(False),
               AnalysisRun.completed_at > trade.opened_at, AnalysisRun.completed_at <= until,
               AnalysisRun.id != trade.run_id)
        .order_by(AnalysisRun.completed_at.desc()).limit(MAX_LATER_ANALYSES)
    ).all()  # fmt: skip
    return [{"run_id": run_id, "at": at.isoformat(), "entry_decision": action,
             "effect": ((provenance or {}).get("paper_trade") or {}).get("reason"),
             "is_management_advice": False}
            for run_id, at, provenance, action in rows]  # fmt: skip


def build(
    db: Session, trade: SignalPaperTrade, quote: pm.Quote | None, now: datetime
) -> dict[str, Any]:
    from maq_api.fusion2.entry import BASELINE

    facts = trade.details or {}
    per_price, risk = _money_per_price(trade), finite(trade.risk_money)
    per_lot = finite(facts.get("commission_per_lot"))
    price = quote.exit_price(trade.side) if quote is not None else None
    sign = 1.0 if trade.side == "BUY" else -1.0
    gross = (
        sign * (price - trade.entry_price) * per_price if price is not None and per_price else None
    )
    net = gross - (per_lot or 0.0) * trade.volume if gross is not None else None
    run = db.get(AnalysisRun, trade.run_id) if trade.run_id else None
    fusion = (
        db.scalars(select(FusionDecision).where(FusionDecision.run_id == run.id)).first()
        if run
        else None
    )
    pair = db.scalars(select(ShadowPosition).where(ShadowPosition.pair_id == trade.id,
                                                   ShadowPosition.arm == "A0")).first()  # fmt: skip

    def excursion(level: float | None) -> float | None:
        if pair is None or level is None or not risk:
            return None
        return round(pair.money_per_price * sign * (level - pair.entry_price) / risk, 4)

    later = later_analyses(db, trade, now)
    values: dict[str, Any] = {
        "position_id": trade.id, "state_version": 1, "instrument": trade.instrument, "side": trade.side,
        "volume": trade.volume, "entry_price": trade.entry_price, "exit_quote": price,
        "quote_at": quote.quote_time.isoformat() if quote and quote.quote_time else None,
        "initial_stop": trade.stop_loss, "current_stop": trade.stop_loss, "take_profit": trade.take_profit,
        "initial_risk": risk, "unrealized_gross": round(gross, 2) if gross is not None else None,
        "unrealized_net": round(net, 2) if net is not None else None,
        "current_r": round(net / risk, 4) if net is not None and risk else None,
        "opened_at": trade.opened_at.isoformat(), "expires_at": trade.expires_at.isoformat(),
        "age_minutes": round((now - trade.opened_at).total_seconds() / 60, 1),
        "remaining_minutes": round((trade.expires_at - now).total_seconds() / 60, 1),
        "observed_mfe_r": excursion(pair.best_price if pair else None),
        "observed_mae_r": excursion(pair.worst_price if pair else None),
        "thesis": thesis(run, trade.side),
        "fusion": {"action": fusion.action, "score": fusion.directional_score, "regime": fusion.regime,
                   "regime_ok": fusion.regime_ok, "agreement": fusion.agreement_ratio} if fusion else None,
        "management_recommendations": None,
    }  # fmt: skip
    return {
        "contract": POSITION_CONTEXT, "as_of": now.isoformat(), **values,
        "unavailable": sorted(k for k, v in values.items() if v is None),
        "excursion_basis": "observed polls only, not tick extremes",
        "costs": {"spread_at_entry": finite(facts.get("spread_at_entry")), "commission_per_lot": per_lot,
                  "commission_basis": "configured value, not a broker statement", "swap": "not modelled"},
        "protections": {"stop_loss": "active", "take_profit": "active" if trade.take_profit else "none",
                        "time_limit": "active", "breakeven": "not in the baseline", "trailing": "not in the baseline"},
        "entry_semantics": facts.get("entry_semantics") or {"engine": BASELINE, "proposed_type": "not_recorded",
                                                            "executed_as": "market", "matches_proposal": None},
        "timeline": later,
        "latest_entry_decision": later[0] if later else None,
    }  # fmt: skip
