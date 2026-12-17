"""Plain-language explanations of a run: agent votes, the fusion decision and risk outcomes.

Only recorded facts are used. When a number was not recorded (older cycle
files lack the thresholds) the explanation says so instead of guessing.
Simulated runs say, every time, that agreement between simulated agents is
not independent model consensus and that their confidence is a heuristic.
"""

from __future__ import annotations

from typing import Any

from maq_api.db.models import AgentOutput, FusionDecision

RISK_REASONS: dict[str, tuple[str, str]] = {
    "missing_stop_loss": ("No stop loss", "Every trade needs a stop loss; the signal had none."),
    "missing_risk_block": ("No risk parameters", "The signal carried no stop/target block."),
    "risk_fraction_clamped": (
        "Risk reduced",
        "The proposed risk exceeded the per-trade limit and was reduced (not a rejection).",
    ),
    "daily_loss_limit_reached": (
        "Daily loss limit reached",
        "Today's closed losses reached the daily loss limit; no new position is allowed.",
    ),
    "daily_loss_limit_unchecked:no_balance": (
        "Daily loss not checkable",
        "The account balance was unknown, so the daily loss limit could not be checked "
        "(fails closed).",
    ),
    "daily_profit_target_reached": (
        "Daily profit target reached",
        "Today's profit reached the daily target; trading pauses for the day.",
    ),
    "max_daily_trades_reached": (
        "Daily trade count reached",
        "The maximum trades per day was reached.",
    ),
    "max_daily_volume_reached": (
        "Daily volume reached",
        "The maximum traded volume per day was reached.",
    ),
    "max_positions_reached": (
        "Too many open positions",
        "The account-wide position limit was reached.",
    ),
    "max_same_direction_reached": (
        "Direction limit reached",
        "Too many open positions in the same direction.",
    ),
    "max_symbol_positions_reached": (
        "Symbol limit reached",
        "The maximum positions for this instrument are already open.",
    ),
    "exposure_unchecked:positions_unknown": (
        "Exposure not checkable",
        "Open positions could not be read, so exposure limits could not be checked (fails closed).",
    ),
}


def risk_explanations(notes: list[str]) -> list[dict[str, str]]:
    out = []
    for note in notes:
        title, detail = RISK_REASONS.get(
            note, (note.replace("_", " ").capitalize(), "Recorded by the risk layer.")
        )
        out.append({"code": note, "title": title, "detail": detail})
    return out


def votes(
    outputs: list[AgentOutput], weights: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """One entry per agent: its vote (or failure), confidence and fusion weight if recorded."""
    out = []
    for output in outputs:
        weight = (weights or {}).get(output.agent_id)
        out.append(
            {
                "agent_id": output.agent_id,
                "status": output.status,
                "action": output.action,
                "confidence": output.confidence,
                "weight": float(weight) if isinstance(weight, int | float) else None,
                "error": output.error,
            }
        )
    return out


def fusion_explanation(
    fusion: FusionDecision | None, outputs: list[AgentOutput], *, simulated: bool
) -> list[str]:
    lines: list[str] = []
    voted = [o for o in outputs if o.action]
    failed = [o for o in outputs if not o.action]
    if fusion is None:
        lines.append(
            "No fusion decision: no agent produced a usable signal."
            if not voted
            else "No fusion decision was recorded for this run."
        )
        return lines
    counts: dict[str, int] = {}
    for o in voted:
        counts[str(o.action)] = counts.get(str(o.action), 0) + 1
    tally = ", ".join(f"{n} {a}" for a, n in sorted(counts.items(), key=lambda kv: -kv[1]))
    lines.append(
        f"{len(voted)} of {len(outputs)} agent(s) voted ({tally or 'none'})"
        + (f"; {len(failed)} failed and did not vote" if failed else "")
        + "."
    )
    details = fusion.details or {}
    thresholds = details.get("thresholds") or {}
    score = fusion.directional_score
    if score is not None:
        if thresholds:
            lines.append(
                f"Weighted directional score {score:+.2f} (BUY at ≥ {float(thresholds.get('buy', 0)):+.2f}, "
                f"SELL at ≤ {float(thresholds.get('sell', 0)):+.2f}) → {fusion.action}."
            )
        else:
            lines.append(
                f"Weighted directional score {score:+.2f} → {fusion.action} "
                "(thresholds were not recorded with this run)."
            )
    quorum = details.get("quorum") if isinstance(details.get("quorum"), dict) else None
    if (
        quorum
        and quorum.get("normalized_by") == "configured_models"
        and quorum.get("configured_weight")
    ):
        lines.append(
            "Agents that were not selected or failed count as abstaining "
            "(the score is divided by the weight of all configured models)."
        )
    if quorum and quorum.get("ok") is False:
        lines.append(
            f"Quorum not met: a BUY or SELL needs at least "
            f"{quorum.get('min_agreeing_agents')} agents voting for it, so the ensemble "
            "says HOLD."
        )
    if fusion.agreement_ratio is not None:
        lines.append(f"{fusion.agreement_ratio:.0%} of the voting weight supports {fusion.action}.")
    if fusion.regime_ok is False:
        min_ratio = details.get("regime_min_agreement_ratio")
        needed = details.get("regime_min_agreeing")  # an explicit head count (five-agent decisions)
        share = f" (needed {float(min_ratio):.0%})" if isinstance(min_ratio, int | float) else ""
        lines.append(
            "The agents did not agree on the market regime"
            + (f" (needed {needed} agents)" if isinstance(needed, int) else share)
            + ", so the ensemble falls back to HOLD."
        )
    elif fusion.regime:
        lines.append(f"Regime: {fusion.regime.replace('_', ' ')} (agreement requirement met).")
    if simulated:
        lines.append(
            "SIMULATED: these agents are deterministic stand-ins reading the same bars with the "
            "same rule. Their agreement is not independent model consensus, and their confidence "
            "is a heuristic, not a calibrated model estimate."
        )
    else:
        lines.append(
            "Confidence values are self-reported by each model; they are not calibrated "
            "probabilities."
        )
    return lines
