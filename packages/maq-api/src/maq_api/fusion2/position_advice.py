"""Position intelligence: the management question inside the SAME scheduled analysis request (v03.24.0).

No second request, no extra cycle. When the capability is active and a baseline XAUUSD position is open, one section is
appended AFTER the unchanged baseline prompt; the answer carries one extra top-level key which is removed before the
entry answer is used. Without a position, outside the added-cost limit, or with the capability off, the request is the
baseline request byte for byte.

What an answer can do: it is judged (``management.aggregate``), recorded, and may act on the ``P-AI`` arm of the shadow
ledger. It never reaches the baseline position, the entry vote, the risk engine or a broker.

Limit of the evidence: the added section is part of what the model reads, so an entry answer given in the same request
cannot be proven identical to one given without it. Runs that carried it are marked in their provenance.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRun, Fusion2Event, ShadowPosition, SignalPaperTrade
from maq_api.fusion2 import flags, management, plans
from maq_api.fusion2 import position_manager as pm
from maq_api.fusion2.contracts import INSTRUMENT
from maq_api.fusion2.position_context import build, position_of

log = logging.getLogger(__name__)

KEY: Final = "position_management"
REQUEST: Final = "techi-combined-request/1"
MAX_SECTION_CHARS: Final = 5500
MAX_ADDED_USD_PER_DAY: Final = 0.15  # estimated, all providers together; above it the baseline request is sent
CHARS_PER_TOKEN: Final = 3.2  # JSON-heavy text; rounds the estimate up
ANSWER_TOKENS: Final = 300  # allowance per provider for the extra answer
MANAGED_EXPERIMENT: Final = "SQ-XAU-EXIT-03"  # the experiment whose P-AI arm follows the recommendations

INSTRUCTION: Final = """

=== SECOND, SEPARATE QUESTION ===
First decide the trading recommendation exactly as specified above, as if this section did not exist.
Then add ONE extra top-level key "position_management" to the same JSON object. It is about the open PAPER position
below and nothing else. Every field of the recommendation above stays required and unchanged.
"position_management" must be an object with exactly these keys:
- "position_id": copy it from the position below
- "expected_state_version": copy "state_version" from the position below (integer)
- "action": "KEEP" | "CLOSE" | "PROTECT" | "INVALIDATE"
  KEEP = leave it as it is. CLOSE = close it now. INVALIDATE = the reason for the trade no longer holds, close it.
  PROTECT = tighten the stop.
- "reason": one sentence, at most 200 characters
- "confidence": 0.0 to 1.0
- "protection": null, except for PROTECT: {"kind": "breakeven"} or {"kind": "trail", "distance": <price distance>}
  or {"kind": "stop", "price": <new stop, tighter than current_stop>}
Rules: a stop can only be tightened. Never propose more volume, a longer time limit or a position in the other
direction. A field listed in "unavailable" is unknown: do not guess it. If there is no clear reason to act, use KEEP.
Open position (JSON): """


#: who is asked: the approved plan and the frozen SQ-XAU-EXIT-03 count "all four agents" (3 to close, 2 equal to protect)
AGENTS: Final = ("gpt", "claude", "gemini", "deepseek")


@dataclass(frozen=True)
class Ask:
    """One management question: the same text for every provider of one analysis."""

    trade_id: str
    managed_id: str  # the row the recommendation addresses: the shadow P-AI copy, else the baseline trade
    ledger: str  # "shadow" | "baseline"
    state_version: int
    section: str
    context: dict[str, Any]
    added_usd: float

    def record(self) -> dict[str, Any]:
        return {"contract": REQUEST, "requested": True, "trade_id": self.trade_id, "managed_id": self.managed_id,
                "ledger": self.ledger, "state_version": self.state_version, "added_chars": len(self.section),
                "context_sha256": plans.sha256_json(self.context),
                "estimated_added_usd": round(self.added_usd, 6)}  # fmt: skip


def skipped(reason: str) -> dict[str, Any]:
    return {"contract": REQUEST, "requested": False, "reason": reason}


def open_trade(db: Session) -> SignalPaperTrade | None:
    return db.scalars(select(SignalPaperTrade).where(
        SignalPaperTrade.engine == "mt5", SignalPaperTrade.instrument == INSTRUMENT, SignalPaperTrade.status == "open")
        .order_by(SignalPaperTrade.opened_at.desc()).limit(1)).first()  # fmt: skip


def managed_row(db: Session, trade_id: str) -> ShadowPosition | None:
    return db.scalars(select(ShadowPosition).where(
        ShadowPosition.experiment_key == MANAGED_EXPERIMENT, ShadowPosition.arm == "P-AI",
        ShadowPosition.pair_id == trade_id, ShadowPosition.status == "open")).first()  # fmt: skip


def history(db: Session, trade_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """Recorded management rounds of one baseline position, newest first."""
    rows = db.scalars(select(Fusion2Event).where(
        Fusion2Event.entity_kind == "position", Fusion2Event.entity_id == trade_id,
        Fusion2Event.event == "management_advice").order_by(Fusion2Event.seq.desc()).limit(limit))  # fmt: skip
    return [{"at": e.at.isoformat(), **{k: v for k, v in (e.details or {}).items() if k != "context"}} for e in rows]


def context(db: Session, trade: SignalPaperTrade, managed: ShadowPosition | None, quote: pm.Quote | None,
            now: datetime) -> dict[str, Any]:  # fmt: skip
    """``techi-position-context/1`` reduced to what a management decision needs. Missing facts are named, never filled."""
    full = build(db, trade, quote, now)
    thesis = full["thesis"] or {}

    def short(value: Any, size: int) -> str | None:
        return str(value)[:size] if value else None

    body: dict[str, Any] = {
        "contract": full["contract"], "position_id": managed.id if managed else trade.id,
        "state_version": managed.state_version if managed else full["state_version"], "instrument": trade.instrument,
        **{k: full[k] for k in ("side", "entry_price", "exit_quote", "quote_at", "initial_stop", "take_profit",
                                "initial_risk", "unrealized_net", "current_r", "age_minutes", "remaining_minutes",
                                "observed_mfe_r", "observed_mae_r")},
        "current_stop": managed.stop if managed else full["current_stop"],
        "entry_thesis": {"setup": short(thesis.get("setup"), 400),
                         "invalidation": [str(x)[:160] for x in (thesis.get("invalidation") or [])[:3]]} if thesis else None,
        "previous_recommendations": [{"at": h["at"], "action": h.get("action"), "code": h.get("code")}
                                     for h in history(db, trade.id, 3)],
        "costs": {"spread_at_entry": full["costs"]["spread_at_entry"],
                  "commission_per_lot_configured": full["costs"]["commission_per_lot"]},
        "excursion_basis": full["excursion_basis"],
    }  # fmt: skip
    body["unavailable"] = sorted(k for k, v in body.items() if v is None)
    return body


def estimated_added_usd(section: str, models: Sequence[str | None], prices: Mapping[str, Any]) -> float | None:
    """The estimated extra cost of one cycle, or None when one model has no price (then it cannot be bounded)."""
    total = 0.0
    for model in models:
        price = prices.get(model) if model else None
        if price is None:
            return None
        total += price.cost(round(len(section) / CHARS_PER_TOKEN), ANSWER_TOKENS)
    return total


def added_today(db: Session, now: datetime) -> float:
    day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    value = AnalysisRun.provenance[KEY]["estimated_added_usd"].as_float()
    return float(db.scalar(select(func.sum(value)).where(
        AnalysisRun.simulated.is_(False), AnalysisRun.started_at >= day)) or 0.0)  # fmt: skip


def prepare(db: Session, monitor: Any, instrument: str, models: Sequence[str | None],
            now: datetime | None = None) -> Ask | dict[str, Any] | None:  # fmt: skip
    """The question for this cycle; a dict says why an eligible cycle goes without it; None: nothing to record."""
    from maq_api.fusion2.overview import quote_of
    from maq_api.services import ai_costs

    ceiling: frozenset[str] = getattr(monitor.settings, "fusion2_capabilities", frozenset())
    if instrument != INSTRUMENT or flags.POSITION_INTELLIGENCE not in ceiling:
        return None
    if flags.POSITION_INTELLIGENCE not in flags.active(ceiling, db):
        return None
    trade = open_trade(db)
    if trade is None:
        return None
    now = now or datetime.now(UTC)
    managed = managed_row(db, trade.id)
    facts = context(db, trade, managed, quote_of(monitor, now), now)
    section = INSTRUCTION + json.dumps(facts, separators=(",", ":"), sort_keys=True) + "\n"
    if len(section) > MAX_SECTION_CHARS:
        return skipped("context_too_large")
    added = estimated_added_usd(section, models, ai_costs.prices(db))
    if added is None:
        return skipped("price_unknown")
    if added_today(db, now) + added > MAX_ADDED_USD_PER_DAY:
        return skipped("added_cost_limit")
    return Ask(trade.id, managed.id if managed else trade.id, "shadow" if managed else "baseline",
               facts["state_version"], section, facts, added)  # fmt: skip


def record(db: Session, ask: Ask, run_id: str, answers: Mapping[str, Any], expected: Sequence[str],
           now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """Judge one round against the position as it is NOW and store it. Advice only: no position changes here."""
    now = now or datetime.now(UTC)
    candidates = {a: management.from_answer(a, raw, now) for a, raw in answers.items()}
    position: pm.Position | None = None
    if ask.ledger == "shadow":
        from maq_api.fusion2.shadow import position_from

        row = db.get(ShadowPosition, ask.managed_id)
        position = position_from(row) if row is not None and row.status == "open" else None
    else:
        trade = db.get(SignalPaperTrade, ask.trade_id)
        position = position_of(trade) if trade is not None and trade.status == "open" else None
    outcome = management.aggregate(candidates, expected, position, now)
    given: dict[str, dict[str, Any]] = {}
    for agent in expected:
        if position is None:
            given[agent] = {"status": "position_not_open"}
            continue
        parsed = management.parse(agent, candidates.get(agent))
        given[agent] = (
            {"status": parsed} if isinstance(parsed, str)
            else {"status": outcome.refused.get(agent, "ok"), "action": parsed.action, "score": parsed.model_score,
                  "reason": parsed.reason[:300], "invalidation": list(parsed.invalidation),
                  "protection": parsed.protection.model_dump(exclude_none=True) if parsed.protection else None}
        )  # fmt: skip
    facts = {"run_id": run_id, "ledger": ask.ledger, "managed_id": ask.managed_id, "state_version": ask.state_version,
             **outcome.record(), "answers": given, "context": ask.context}  # fmt: skip
    plans.add_event(db, "position", ask.trade_id, "management_advice", now, facts)
    if ask.ledger == "shadow" and outcome.recommendation is not None:
        plans.add_event(db, "position", ask.managed_id, "management_outcome", now,
                        {"run_id": run_id, "recommendation": outcome.recommendation.model_dump(mode="json")})  # fmt: skip
    return {"action": outcome.action, "code": outcome.code,
            "usable": sum(a["status"] == "ok" for a in given.values()),
            "answers": {a: v["status"] for a, v in given.items()}}  # fmt: skip


def rounds(db: Session, since: datetime, limit: int = 200) -> list[dict[str, Any]]:
    """Per analysis that carried the question: who answered usably (operational acceptance)."""
    rows = db.scalars(select(AnalysisRun.provenance[KEY]).where(
        AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT, AnalysisRun.started_at >= since,
        AnalysisRun.provenance[KEY]["requested"].as_boolean().is_(True))
        .order_by(AnalysisRun.started_at.desc()).limit(limit))  # fmt: skip
    return [dict(r) for r in rows if isinstance(r, dict)]

