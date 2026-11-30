"""A7 Adaptive Fusion V3 (EXPERIMENTAL, offline only; never imported by the live path).

Combines the V2 specialist answers of one snapshot by regime and horizon instead of unanimity:

* every answer is put in exactly one category: DIRECTIONAL (BUY/SELL, market entry), CONDITIONAL
  (BUY/SELL with a stop/limit trigger), HOLD (a judgment: no setup, stop too far, ...), ABSTAIN (no
  usable answer: failed, invalid, or "cannot judge the data") or RISK (the risk role);
* a specialist contributes ``fit[regime][role] x confidence`` to its side inside its horizon bucket
  (short 5-15, medium 30-60, long 120-240 min); buckets are never mixed;
* a bucket decides when its side reaches ``MIN_SCORE`` (one well-fitted confident specialist may
  decide alone) and the other side stays below ``DISAGREEMENT_RATIO`` of it; otherwise the bucket is a
  directional disagreement;
* deterministic hard checks run FIRST and are never bypassed: stale quote, bars not current, spread
  too wide against the ATR, a kill switch, and a reward/risk below 1 for the chosen plan. The risk
  role's ``event_risk`` is a hard veto too (it cannot be checked deterministically); its
  ``costs_too_high`` / ``data_quality`` are advisories that become vetoes only when the deterministic
  check confirms them. A dataset limit (no forming bar in replay data) is never a veto.

All constants were declared from the design rationale on 2026-11-30, before any V3 result existed;
EXP1 outcomes were not used to set them (EXP1 is an engineering diagnostic only).
"""

from __future__ import annotations

import itertools
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final

from maq_api.intelligence import prompts_v2

FUSION_VERSION: Final = "techi-fusion-v3-exp.1"
BUCKETS: Final[dict[str, tuple[int, ...]]] = {
    "short": (5, 15),
    "medium": (30, 60),
    "long": (120, 240),
}
# How well each specialist's setups fit a regime (design rationale, not fitted to data).
FIT: Final[dict[str, dict[str, float]]] = {
    "bullish": {"trend": 1.0, "breakout": 0.7, "mean_reversion": 0.3},
    "bearish": {"trend": 1.0, "breakout": 0.7, "mean_reversion": 0.3},
    "ranging": {"trend": 0.3, "breakout": 0.5, "mean_reversion": 1.0},
    "reversal": {"trend": 0.5, "breakout": 0.6, "mean_reversion": 0.8},
    "high_volatility": {"trend": 0.6, "breakout": 1.0, "mean_reversion": 0.3},
    "unclassified": {"trend": 0.6, "breakout": 0.6, "mean_reversion": 0.6},
}
MIN_SCORE: Final = 0.35  # the live fusion's directional threshold, kept on purpose
SOLO_FIT: Final = 0.8
SOLO_CONFIDENCE: Final = 0.5
DISAGREEMENT_RATIO: Final = 0.5
MAX_QUOTE_AGE_S: Final = 120.0
MAX_SPREAD_TO_ATR: Final = 0.25
MIN_REWARD_RISK: Final = 1.0
CONFIRMABLE = {"costs_too_high": "spread_too_wide", "data_quality": "data_not_current"}


@dataclass
class Contribution:
    role: str
    category: str  # DIRECTIONAL | CONDITIONAL | HOLD | ABSTAIN | RISK
    side: str | None = None
    bucket: str | None = None
    confidence: float = 0.0
    weight: float = 0.0
    reason: str | None = None


@dataclass
class Decision:
    action: str  # BUY | SELL | HOLD
    kind: str  # market | conditional | hold | abstain | disagreement | below_threshold | veto
    regime: str
    bucket: str | None = None
    role: str | None = None
    signal: dict[str, Any] | None = None
    vetoes: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    scores: dict[str, dict[str, float]] = field(default_factory=dict)
    contributions: list[Contribution] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "fusion_version": FUSION_VERSION}


def _bucket(horizon: Any) -> str | None:
    return next((name for name, hs in BUCKETS.items() if horizon in hs), None)


def regime_of(snapshot: Mapping[str, Any]) -> str:
    """Deterministic, from the snapshot's completed bars only (same rule family as the scenario
    draw; high volatility = ATR(14) >= 1.5 x the median true range of the window)."""
    rates = [r for r in snapshot.get("rates") or [] if isinstance(r, dict)]
    if len(rates) < 36:
        return "unclassified"
    trs = [max(b["high"] - b["low"], abs(b["high"] - a["close"]), abs(b["low"] - a["close"]))
           for a, b in itertools.pairwise(rates)]  # fmt: skip
    atr = sum(trs[-14:]) / 14 or 1e-9
    c = [r["close"] for r in rates]
    slope, recent, prior = (c[-1] - c[0]) / atr, (c[-1] - c[-12]) / atr, (c[-12] - c[-36]) / atr
    if atr >= 1.5 * statistics.median(trs):
        return "high_volatility"
    if prior * recent < 0 and abs(prior) >= 2.0 and abs(recent) >= 1.5:
        return "reversal"
    if slope >= 4.0:
        return "bullish"
    if slope <= -4.0:
        return "bearish"
    if abs(slope) <= 1.5 and abs(recent) <= 1.0:
        return "ranging"
    return "unclassified"


def hard_checks(
    snapshot: Mapping[str, Any], *, kill_switch: bool = False
) -> tuple[list[str], dict[str, bool]]:
    """Deterministic risk controls (independent of every model). Returns vetoes and the facts."""
    vetoes: list[str] = []
    quote = snapshot.get("quote") or {}
    units = snapshot.get("stop_units") or {}
    age = quote.get("age_seconds")
    data_ok = age is not None and float(age) <= MAX_QUOTE_AGE_S
    notes = " ".join(snapshot.get("context_notes") or [])
    if "not current" in notes:
        data_ok = False
    spread, atr = units.get("spread_pips"), units.get("atr14_pips")
    costs_ok = bool(spread is not None and atr and float(spread) / float(atr) <= MAX_SPREAD_TO_ATR)
    if not data_ok:
        vetoes.append("data_not_current")
    if not costs_ok:
        vetoes.append("spread_too_wide")
    if kill_switch:
        vetoes.append("kill_switch")
    return vetoes, {"data_ok": data_ok, "costs_ok": costs_ok}


def _entry_price(signal: Mapping[str, Any], bid: float, spread: float) -> float:
    entry = signal.get("entry") or {}
    if entry.get("type") == "market":
        return bid + spread if signal["action"] == "BUY" else bid
    return float(entry["trigger"])


def categorize(signal: Mapping[str, Any] | None, role: str, regime: str, *, bid: float,
               spread: float) -> Contribution:  # fmt: skip
    if not signal:
        return Contribution(role, "ABSTAIN", reason="no answer")
    sig = {**signal, "role": role}
    problems = prompts_v2.validate(sig, reference_bid=bid, spread=spread)
    if problems:
        return Contribution(role, "ABSTAIN", reason=f"invalid: {problems[0]}")
    if role == "risk":
        return Contribution(role, "RISK", reason=str(sig.get("hold_reason")))
    if sig["action"] == "HOLD":
        reason = str(sig.get("hold_reason"))
        return Contribution(role, "ABSTAIN" if reason == "data_quality" else "HOLD", reason=reason)
    fit = FIT.get(regime, FIT["unclassified"]).get(role, 0.0)
    conf = float(sig["confidence"])
    kind = "DIRECTIONAL" if (sig.get("entry") or {}).get("type") == "market" else "CONDITIONAL"
    return Contribution(role, kind, sig["action"], _bucket(sig.get("horizon_minutes")), conf,
                        round(fit * conf, 4), str(sig.get("setup_type")))  # fmt: skip


def decide(answers: Mapping[str, Mapping[str, Any] | None], snapshot: Mapping[str, Any], *,
           kill_switch: bool = False) -> Decision:  # fmt: skip
    """``answers`` = {role: V2 answer or None}. Hard checks first; then regime/horizon fusion."""
    bid = float((snapshot.get("tick") or {}).get("bid") or 0.0)
    ask = float((snapshot.get("tick") or {}).get("ask") or bid)
    spread = max(ask - bid, 0.0)
    regime = regime_of(snapshot)
    vetoes, _facts = hard_checks(snapshot, kill_switch=kill_switch)
    contributions = [categorize(answers.get(role), role, regime, bid=bid, spread=spread)
                     for role in prompts_v2.ROLES]  # fmt: skip
    advisories = []
    for c in contributions:
        if c.category != "RISK" or c.reason in (None, "no_setup", "low_volatility"):
            continue
        if c.reason == "event_risk":
            vetoes.append("risk_role_event_risk")
        elif c.reason in CONFIRMABLE:
            confirmed = CONFIRMABLE[c.reason] in vetoes
            advisories.append(f"risk_role_{c.reason}_{'confirmed' if confirmed else 'unconfirmed'}")
        else:
            advisories.append(f"risk_role_{c.reason}")
    decision = Decision("HOLD", "veto", regime, vetoes=vetoes, advisories=advisories,
                        contributions=contributions)  # fmt: skip
    if vetoes:
        return decision
    scores: dict[str, dict[str, float]] = {}
    candidates = []
    for bucket in BUCKETS:
        mine = [c for c in contributions if c.bucket == bucket and c.side]
        buy = round(sum(c.weight for c in mine if c.side == "BUY"), 4)
        sell = round(sum(c.weight for c in mine if c.side == "SELL"), 4)
        scores[bucket] = {"BUY": buy, "SELL": sell}
        if not mine:
            continue
        side = "BUY" if buy >= sell else "SELL"
        top, other = max(buy, sell), min(buy, sell)
        lead = max((c for c in mine if c.side == side), key=lambda c: c.weight)
        fit = FIT.get(regime, FIT["unclassified"]).get(lead.role, 0.0)
        solo = fit >= SOLO_FIT and lead.confidence >= SOLO_CONFIDENCE
        if top < MIN_SCORE and not solo:
            candidates.append((0.0, bucket, side, lead, "below_threshold"))
        elif other > DISAGREEMENT_RATIO * top:
            candidates.append((0.0, bucket, side, lead, "disagreement"))
        else:
            candidates.append((top - other, bucket, side, lead, "decided"))
    decision.scores = scores
    decided = sorted((c for c in candidates if c[4] == "decided"), key=lambda c: -c[0])
    if not decided:
        kinds = {c[4] for c in candidates}
        cats = {c.category for c in contributions if c.role != "risk"}
        decision.kind = ("disagreement" if "disagreement" in kinds else "below_threshold" if kinds
                         else "abstain" if cats <= {"ABSTAIN"} else "hold")  # fmt: skip
        return decision
    _, bucket, side, lead, _ = decided[0]
    signal = {**dict(answers[lead.role] or {}), "role": lead.role}
    price = _entry_price(signal, bid, spread)
    risk = abs(price - float(signal["invalidation"]))
    reward = abs(float(signal["target"]) - price)
    if risk <= 0 or reward / risk < MIN_REWARD_RISK:
        decision.vetoes = ["reward_risk_below_1"]
        return decision
    decision.action, decision.bucket, decision.role, decision.signal = (
        side,
        bucket,
        lead.role,
        signal,
    )
    decision.kind = "market" if lead.category == "DIRECTIONAL" else "conditional"
    return decision


def decide_many(cases: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [decide(c["answers"], c["snapshot"]).as_dict() for c in cases]
