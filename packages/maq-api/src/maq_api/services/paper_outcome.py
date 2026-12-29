"""What happened to a decision in the baseline PAPER ledger (AF21-08, v03.24.1). Read only.

The risk layer's "approved" is a preliminary check of the limits. The entry is checked again at the live quote (stop,
target, reward/risk, size, margin) and can still be refused there. This module tells the four steps apart:

``fusion`` the agents' decision -> ``risk`` preliminary approval -> ``entry`` final entry check -> ``paper`` the result

The status comes from recorded evidence only: the result the analysis stored, or the trade that names its run. Nothing
recorded is ``UNKNOWN``; it is never derived from prices or from the approval. The shadow ledger and local plans are
other tables and never appear here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRequest, Signal, SignalPaperTrade

EXECUTED: Final = "EXECUTED"
REJECTED: Final = "REJECTED"
NOT_EXECUTED: Final = "NOT_EXECUTED"
PENDING: Final = "PENDING"
UNKNOWN: Final = "UNKNOWN"

#: nothing was refused: there was nothing (more) to open
_NOTHING_TO_OPEN: Final = frozenset({"final_hold", "veto_run", "spot_no_short", "spot_closed_long"})
_NUMBER: Final = r"([0-9][0-9.e+-]*)"
#: the texts recorded before v03.24.1 without a code -> (code, the names of the numbers they carry)
_TEXTS: Final[tuple[tuple[re.Pattern[str], str, tuple[str, ...]], ...]] = tuple(
    (re.compile(pattern), code, names) for pattern, code, names in (
        (rf"^reward/risk {_NUMBER} below the minimum {_NUMBER}: take profit {_NUMBER} and stop {_NUMBER} from the entry",
         "reward_risk_below_minimum", ("reward_risk", "min_reward_risk", "target_distance", "effective_stop_distance")),
        (rf"^stop too tight: {_NUMBER} from the entry, minimum {_NUMBER} ", "stop_too_tight",
         ("proposed_stop_distance", "min_stop_distance")),
        (rf"^stop too far: {_NUMBER} from the entry", "stop_too_far", ("proposed_stop_distance",)),
        (rf"^structure stop too far: the swing at \S+ needs {_NUMBER} from the entry", "structure_stop_too_far",
         ("effective_stop_distance",)),
        (r"^the signal has no valid stop loss$", "no_stop_loss", ()),
        (r"^the signal has no valid take profit$", "no_take_profit", ()),
        (r"^no fresh live quote$", "no_fresh_quote", ()),
        (r"^no symbol specification$", "no_symbol_spec", ()),
        (r"^no ATR\(14\)", "atr_unavailable", ()),
        (r"^bars are not current at opening", "bars_not_current", ()),
        (r"^a PAPER (?:BUY|SELL) \S+ position is already open$", "position_already_open", ()),
        (r"^the final signal is HOLD$", "final_hold", ()),
        (r"^veto run: ", "veto_run", ()),
        (r"^spot: the SELL closed the open BUY", "spot_closed_long", ()),
        (r"^spot: a SELL opens nothing", "spot_no_short", ()),
        (r"^sizing check failed: ", "sizing_check_failed", ()),
        (r"^error: ", "entry_error", ()),
    )
)  # fmt: skip


def classify(reason: str | None) -> tuple[str | None, dict[str, float]]:
    """(code, distances) of a recorded refusal text; (None, {}) when the text is not a known one."""
    for pattern, code, names in _TEXTS:
        found = pattern.match(reason or "")
        if found:
            try:
                return code, {n: float(v) for n, v in zip(names, found.groups(), strict=True)}
            except ValueError:
                return code, {}
    return None, {}


def refusal_code(recorded: object) -> str:
    """Why a decision to trade opened nothing, from what the analysis stored (``provenance.paper_trade``). The one rule of every
    count: the recorded code, else the code of a text recorded before v03.24.1, else ``entry_refused``. ``not_recorded``: the run
    stored nothing (before 2026-11-18 19:00 UTC); it is never derived from anything else."""
    if not isinstance(recorded, Mapping) or recorded.get("opened") is not False:
        return "not_recorded"
    return str(recorded.get("reason_code") or classify(str(recorded.get("reason") or ""))[0] or "entry_refused")


def why_not_opened(recorded: object, risk_outcome: str | None) -> str:
    """One word for a decision to trade without a position: stopped by the risk layer before any entry, else ``refusal_code``."""
    return refusal_code(recorded) if risk_outcome in (None, "approved") else "risk_rejected"


def _trade_facts(trade: SignalPaperTrade) -> dict[str, float]:
    """Distances from the entry and the planned reward/risk, as the trade recorded them."""
    d = trade.details or {}
    target = abs(trade.take_profit - trade.entry_price) if trade.take_profit is not None else None
    found = {"proposed_stop_distance": d.get("proposed_sl_distance"), "effective_stop_distance": d.get("used_sl_distance"),
             "target_distance": round(target, 10) if target is not None else None, "reward_risk": d.get("reward_risk")}  # fmt: skip
    return {k: float(v) for k, v in found.items() if isinstance(v, int | float) and not isinstance(v, bool)}


def outcome(signal: Signal, trade: SignalPaperTrade | None, request_state: str | None) -> dict[str, Any]:
    """The four steps and the result of one decision."""
    from maq_api.services.ai_diagnostics import fused_hold_reason

    run = signal.run
    found = (run.provenance or {}).get("paper_trade") if run is not None else None
    recorded: Mapping[str, Any] = found if isinstance(found, dict) else {}

    def result(status: str, code: str, steps: tuple[str, str, str, str], **extra: Any) -> dict[str, Any]:
        return {"status": status, "code": code, "reason": None, "facts": {}, "trade_id": None, "trade_status": None,
                "ledger": "baseline_paper",
                "steps": [{"key": k, "state": s} for k, s in zip(("fusion", "risk", "entry", "paper"), steps, strict=True)],
                **extra}  # fmt: skip

    if signal.research_action not in ("BUY", "SELL"):
        why = fused_hold_reason(run.fusion) if run is not None and run.fusion is not None else "hold"
        return result(NOT_EXECUTED, why, ("stopped", "not_reached", "not_reached", "not_reached"))
    if signal.risk_outcome != "approved":
        notes = ", ".join(str(i) for i in (signal.warnings or {}).get("items") or [])
        return result(REJECTED, "risk_rejected", ("passed", "stopped", "not_reached", "not_reached"), reason=notes[:500] or None)
    if trade is not None:
        return result(EXECUTED, "opened", ("passed",) * 4, facts=_trade_facts(trade), trade_id=trade.id,
                      trade_status=trade.status)  # fmt: skip
    if run is not None and run.simulated:
        return result(NOT_EXECUTED, "simulated", ("passed", "passed", "not_reached", "not_reached"))
    if recorded.get("opened") is True:  # the record says so even if the trade row cannot be read here
        return result(EXECUTED, "opened", ("passed",) * 4, trade_id=recorded.get("trade_id"))
    if recorded.get("opened") is False:
        reason = str(recorded.get("reason") or "") or None
        code, distances = refusal_code(recorded), classify(reason)[1]
        facts = recorded.get("facts") if isinstance(recorded.get("facts"), dict) else distances
        if code == "position_already_open":  # every entry check passed; a second position is never opened
            return result(NOT_EXECUTED, code, ("passed", "passed", "passed", "stopped"), reason=reason)
        if code in _NOTHING_TO_OPEN:
            return result(NOT_EXECUTED, code, ("passed", "passed", "not_reached", "not_reached"), reason=reason)
        return result(REJECTED, code, ("passed", "passed", "stopped", "not_reached"), reason=reason, facts=facts)
    if request_state in ("queued", "running"):
        return result(PENDING, "pending", ("passed", "passed", "waiting", "waiting"))
    return result(UNKNOWN, "not_recorded", ("passed", "passed", "unknown", "unknown"))


def outcomes(session: Session, signals: Iterable[Signal]) -> dict[str, dict[str, Any]]:
    """Signal id -> ``outcome``; two reads for a whole page."""
    rows = list(signals)
    directional = [s for s in rows if s.research_action in ("BUY", "SELL")]
    trades: dict[str, SignalPaperTrade] = {}
    states: dict[str, str] = {}
    if directional:
        for trade in session.scalars(select(SignalPaperTrade).where(
                SignalPaperTrade.run_id.in_([s.run_id for s in directional]),
                SignalPaperTrade.engine.in_(("mt5", "binance_spot"))).order_by(SignalPaperTrade.opened_at)):  # fmt: skip
            trades.setdefault(str(trade.run_id), trade)
        requests = {s.run.request_id for s in directional if s.run is not None and s.run.request_id}
        if requests:
            states = {str(i): str(state) for i, state in session.execute(
                select(AnalysisRequest.id, AnalysisRequest.state).where(AnalysisRequest.id.in_(requests)))}  # fmt: skip
    return {s.id: outcome(s, trades.get(s.run_id), states.get(str(s.run.request_id)) if s.run is not None else None)
            for s in rows}  # fmt: skip
