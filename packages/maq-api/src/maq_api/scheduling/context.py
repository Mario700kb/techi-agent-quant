"""The structured AI market context ``techi-ai-context/1`` (TECHI EA protocol v1, section 8).

``build(facts, ttl_minutes)`` turns ONE finished analysis run (its Fusion decision, the risk layer's
outcome, the agents' outputs and the run's market-data provenance) into the context body. It is pure:
no clock is read (``facts["analysed_at"]`` is the run's completion time), no provider, no broker.

* **Body** (sent through ``ContextSender``) holds exactly the section 8 fields minus what the gateway
  adds when it signs (``issued_at``, ``seq``, ``digest``, ``hmac``). A new field is a new format
  version (``/2``), never a silent addition: ``validate`` refuses any other key.
* **Details** (stored next to it, never sent): the standardized HOLD reasons, the risk status, the
  conditional setup (the agents' own invalidation / wait-for texts, verbatim), the provenance and
  candle-completion checks, the feature basis and the units check.

States (``state``):

* ``ACTIONABLE``: the ensemble's final signal is BUY or SELL **and** the risk layer passed it
  (``risk_passed``) **and** the market data are live DEMO, fresh, current, closed-candle and of a
  known broker account. ``allowed_directions`` = that one side.
* ``WATCH``: no trade, but a directional lean (one directional vote, a failed regime gate, a failed
  quorum, a net lean in conflicting votes, or a BUY/SELL the risk layer rejected).
  ``preferred_direction`` = the lean, ``allowed_directions`` = [] (WATCH never authorizes a trade).
* ``HOLD``: no lean (unanimous HOLD, balanced votes) or the analysis / its data cannot be trusted.
  ``allowed_directions`` = [].

The EA (HYBRID) accepts an entry only with ``state == "ACTIONABLE"`` and the side in
``allowed_directions``; WATCH and HOLD never authorize a trade (``trading_modes.hybrid_entry_check``
is the same rule on the backend).
"""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from maq_api.scheduling.scanner import TIMEFRAME_MINUTES
from maq_api.scheduling.units import Units, plausible_stop

FORMAT = "techi-ai-context/1"
STATES = ("ACTIONABLE", "WATCH", "HOLD")
REGIMES = ("trending_up", "trending_down", "ranging", "volatile")
DIRECTIONS3 = ("up", "down", "flat")
VOLATILITY = ("low", "normal", "high")
PREFERRED = ("buy", "sell", "none")
BODY_KEYS = frozenset({
    "format", "context_id", "symbol", "analysis_id", "regime", "trend", "momentum", "volatility",
    "preferred_direction", "allowed_directions", "state", "confidence", "market_data_at",
    "analysed_at", "expires_at", "invalidation",
})  # fmt: skip
SIGNED_KEYS = frozenset({"issued_at", "seq", "digest", "hmac"})  # added by the gateway

# Standardized HOLD / WATCH reasons (stable codes; the dashboard translates them).
HOLD_REASONS = {
    "analysis_failed": "the analysis produced no Fusion decision",
    "data_not_live": "the market data were not live DEMO data",
    "data_not_fresh": "the quote was not fresh at analysis time",
    "bars_not_current": "the bars were not current at analysis time",
    "candle_incomplete": "the last bar was not a closed candle of the analysed timeframe",
    "provenance_unverified": "the broker account of the data is unknown",
    "fusion_unanimous_hold": "every responding agent said HOLD",
    "fusion_single_vote": "only one agent voted for a direction (below the 0.35 threshold)",
    "fusion_below_threshold": "the weighted score stayed inside the +-0.35 thresholds",
    "fusion_conflicting_votes": "agents voted BUY and SELL",
    "fusion_regime_disagreement": "the agents' regimes did not reach the agreement ratio",
    "fusion_quorum_not_met": "fewer agreeing agents than the quorum",
    "risk_rejected": "the risk layer turned the BUY/SELL into HOLD",
}

RISK_STATUSES = ("risk_not_evaluated", "risk_passed", "risk_rejected")

# The agents' free reason codes, grouped into themes (also used by hold_analytics). Order matters:
# the first matching pattern wins.
REASON_THEMES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern))
    for name, pattern in (
        ("forming_candle", r"forming|incomplete|unclosed|unconfirmed_bar|bar_not_closed|open_bar|current_bar"),
        ("poor_risk_reward", r"risk_reward|reward_risk|poor_rr|rr_|_rr|stop_too|stop_dist|wide_.*stop|"
                             r"stop_.*wide|swing.*stop|excessive_stop|r_r"),
        ("spread", r"spread"),
        ("session_liquidity", r"liquid|asian|session|thin|holiday|weekend|rollover|daily_break|"
                              r"pre_break|low_volume"),
        ("existing_position", r"position|exposure|existing|already"),
        ("volatility_news", r"volatil|whipsaw|spike|news|event|erratic"),
        ("overextended", r"overbought|oversold|exhaust|extended|stretch"),
        ("price_at_level", r"support|resistance|level|swing"),
        ("no_edge", r"range|consolid|chop|sideways|indecis|no_clear|no_edge|mixed|neutral|conflict|"
                    r"confirm|breakout|await|wait|unclear|edge|mid_range|no_setup|no_signal"),
        ("counter_trend", r"counter|against|trend|bounce|pullback|retrace|correction"),
        ("momentum_fading", r"momentum|divergen|fading|weak|stall"),
    )
)  # fmt: skip


def reason_theme(code: str) -> str:
    text = str(code).lower()
    for name, pattern in REASON_THEMES:
        if pattern.search(text):
            return name
    return "other"


def _iso(when: datetime | None) -> str | None:
    if when is None:
        return None
    return when.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- classification
def risk_status(signal: Mapping[str, Any] | None) -> str:
    """``risk_not_evaluated`` (no decision, or Fusion said HOLD: the guards had nothing to check),
    ``risk_passed`` (the fused BUY/SELL came through unchanged), ``risk_rejected`` (it became HOLD).
    The stored ``risk_outcome`` (approved / rejected / not_applicable) maps one to one."""
    if not signal:
        return "risk_not_evaluated"
    outcome = str(signal.get("risk_outcome") or "")
    research = str(signal.get("research_action") or "HOLD").upper()
    final = str(signal.get("final_action") or research).upper()
    if outcome == "not_applicable" or research == "HOLD":
        return "risk_not_evaluated"
    if outcome == "approved" and final == research:
        return "risk_passed"
    return "risk_rejected"


def fusion_reason(fusion: Mapping[str, Any]) -> tuple[str | None, str]:
    """(HOLD reason or None for a directional decision, lean) of a Fusion decision row."""
    details = fusion.get("details") or {}
    counts = details.get("counts") or {}
    buy, sell = int(counts.get("BUY") or 0), int(counts.get("SELL") or 0)
    score = float(fusion.get("directional_score") or 0.0)
    lean = "buy" if score > 0 else "sell" if score < 0 else "none"
    if str(fusion.get("action") or "HOLD").upper() != "HOLD":
        return None, str(fusion["action"]).lower()
    quorum = details.get("quorum") or {}
    thresholds = details.get("thresholds") or {}
    buy_t, sell_t = float(thresholds.get("buy", 0.35)), float(thresholds.get("sell", -0.35))
    if quorum.get("ok") is False:
        return "fusion_quorum_not_met", lean
    if (score >= buy_t or score <= sell_t) and fusion.get("regime_ok") is False:
        return "fusion_regime_disagreement", lean
    if buy > 0 and sell > 0:
        return "fusion_conflicting_votes", lean
    if buy + sell == 0:
        return "fusion_unanimous_hold", "none"
    if buy + sell == 1:
        return "fusion_single_vote", lean
    return "fusion_below_threshold", lean


def provenance_problems(market: Mapping[str, Any], timeframe: str) -> list[str]:
    """Reasons the run's market data cannot back an ACTIONABLE context (empty = verified)."""
    out: list[str] = []
    if market.get("kind") != "live_demo" or market.get("account_kind") != "demo":
        out.append("data_not_live")
    if market.get("freshness") != "fresh":
        out.append("data_not_fresh")
    if market.get("bars_current") is not True:
        out.append("bars_not_current")
    if not market.get("broker_server"):
        out.append("provenance_unverified")
    last = _parse(market.get("last_bar_time"))
    taken = _parse(market.get("snapshot_taken_at"))
    step = timedelta(minutes=TIMEFRAME_MINUTES.get(timeframe, 0))
    # closed: the bar ended before the snapshot; the latest one: the next bar has not ended yet
    if last is None or taken is None or not step or not (last + step <= taken < last + 2 * step):
        out.append("candle_incomplete")
    return out


def _regime(fusion: Mapping[str, Any] | None, feat: Mapping[str, Any]) -> tuple[str, str]:
    value = (fusion or {}).get("regime")
    if value in REGIMES:
        return str(value), "fusion_majority"
    if feat.get("volatility") == "high":
        return "volatile", "features"
    trend = feat.get("trend")
    return ({"up": "trending_up", "down": "trending_down"}.get(str(trend), "ranging"), "features")


def _representative(outputs: Sequence[Mapping[str, Any]], action: str) -> Mapping[str, Any] | None:
    """The agent Fusion would pick for SL/TP: the most confident one voting the fused action."""
    agreeing = [o for o in outputs if o.get("status") == "ok" and o.get("action") == action]
    return max(agreeing, key=lambda o: float(o.get("confidence") or 0.0), default=None)


@dataclass
class Built:
    body: dict[str, Any]
    details: dict[str, Any] = field(default_factory=dict)


def build(facts: Mapping[str, Any], *, ttl_minutes: int, context_id: str | None = None) -> Built:
    """The context of one analysis run (see the module docstring)."""
    symbol = str(facts["symbol"])
    timeframe = str(facts.get("timeframe") or "M15")
    fusion = facts.get("fusion")
    signal = facts.get("signal")
    outputs: Sequence[Mapping[str, Any]] = facts.get("outputs") or []
    market: Mapping[str, Any] = facts.get("market_data") or {}
    feat: Mapping[str, Any] = facts.get("features") or {}
    analysed = _parse(facts.get("analysed_at"))
    if analysed is None:
        raise ValueError("analysed_at is required")
    reasons: list[str] = []
    lean = "none"
    final_side: str | None = None
    if not fusion:
        reasons.append("analysis_failed")
    else:
        code, lean = fusion_reason(fusion)
        if code is not None:
            reasons.append(code)
    status = risk_status(signal)
    if fusion and not reasons:  # Fusion said BUY/SELL
        if status == "risk_passed":
            final_side = lean
        else:
            reasons.append("risk_rejected")
    data_problems = provenance_problems(market, timeframe)
    if final_side is not None and data_problems:
        reasons.extend(data_problems)
        final_side = None
    elif data_problems:
        reasons.extend(p for p in data_problems if p not in reasons)
    if final_side is not None:
        state = "ACTIONABLE"
    elif fusion and lean != "none" and not data_problems and "analysis_failed" not in reasons:
        state = "WATCH"
    else:
        state = "HOLD"
        lean = "none" if data_problems or not fusion else lean
    preferred = final_side or (lean if state == "WATCH" else "none")
    regime, regime_source = _regime(fusion, feat)
    # Expiry: the operator's TTL, never longer than the representative agent's own ttl_minutes.
    rep = _representative(outputs, str((fusion or {}).get("action") or "HOLD").upper())
    traded = ((facts.get("paper") or {}).get("plan_fallback") or {}).get("agent")
    if traded:  # the leading plan was refused at entry: the position trades this agent's stop and time limit
        rep = next((o for o in outputs if o.get("agent") == traded and o.get("status") == "ok"), rep)
    agent_ttl = rep.get("ttl_minutes") if rep else None
    ttl = min(int(ttl_minutes), int(agent_ttl)) if isinstance(agent_ttl, int | float) and agent_ttl > 0 \
        else int(ttl_minutes)  # fmt: skip
    expires = analysed + timedelta(minutes=ttl)
    invalidation: dict[str, float | None] = {"price_above": None, "price_below": None}
    units_note: str | None = None
    if state == "ACTIONABLE" and rep is not None:
        units = _units(feat)
        stop = rep.get("stop_loss_pips")
        reference = feat.get("reference_price")
        if (
            units is not None
            and isinstance(stop, int | float)
            and isinstance(reference, int | float)
        ):
            units_note = plausible_stop(float(stop), units, feat.get("atr14_price"))
            if units_note is None:
                distance = units.pips_to_price(float(stop))
                key = "price_below" if final_side == "buy" else "price_above"
                level = reference - distance if final_side == "buy" else reference + distance
                invalidation[key] = units.round_price(level)
    confidence = float((fusion or {}).get("average_confidence") or 0.0)
    confidence = round(min(max(confidence, 0.0), 1.0), 4) if math.isfinite(confidence) else 0.0
    body = {
        "format": FORMAT,
        "context_id": context_id or uuid.uuid4().hex,
        "symbol": symbol,
        "analysis_id": str(facts["analysis_id"]),
        "regime": regime,
        "trend": feat.get("trend") if feat.get("trend") in DIRECTIONS3 else "flat",
        "momentum": feat.get("momentum") if feat.get("momentum") in DIRECTIONS3 else "flat",
        "volatility": feat.get("volatility") if feat.get("volatility") in VOLATILITY else "normal",
        "preferred_direction": preferred,
        "allowed_directions": [final_side] if state == "ACTIONABLE" and final_side else [],
        "state": state,
        "confidence": confidence,
        "market_data_at": _iso(_parse(market.get("quote_time")) or _parse(market.get("snapshot_taken_at"))),
        "analysed_at": _iso(analysed),
        "expires_at": _iso(expires),
        "invalidation": invalidation,
    }  # fmt: skip
    setup = [str(text)[:300] for o in outputs if o.get("status") == "ok"
             for text in (o.get("invalidation") or [])][:8]  # fmt: skip
    themes: dict[str, int] = {}
    for o in outputs:
        if o.get("action") == "HOLD":
            for code in o.get("reason_codes") or []:
                theme = reason_theme(code)
                themes[theme] = themes.get(theme, 0) + 1
    details = {
        "hold_reasons": reasons,
        "risk_status": status,
        "conditional_setup": setup,
        "agent_hold_themes": dict(sorted(themes.items(), key=lambda kv: (-kv[1], kv[0]))),
        "provenance": {"verified": not data_problems, "problems": data_problems,
                       "broker_server": market.get("broker_server"),
                       "last_bar_time": market.get("last_bar_time"),
                       "snapshot_taken_at": market.get("snapshot_taken_at"),
                       "freshness": market.get("freshness")},
        "regime_source": regime_source,
        "feature_basis": feat.get("basis"),
        "ttl_minutes": ttl,
        "units_check": units_note,
        "run_id": facts.get("run_id"),
        "timeframe": timeframe,
        "paper": facts.get("paper"),
        "executable": False if state != "ACTIONABLE" else None,
    }  # fmt: skip
    problems = validate(body)
    if problems:  # never persist or send an invalid context
        raise ValueError("; ".join(problems))
    return Built(body, details)


def _units(feat: Mapping[str, Any]) -> Units | None:
    try:
        return Units(int(feat["digits"]), float(feat["point"]))
    except (KeyError, TypeError, ValueError):
        return None


def validate(body: Mapping[str, Any], *, signed: bool = False) -> list[str]:
    """Problems of a context body (empty = valid). ``signed`` also allows the gateway's fields."""
    out: list[str] = []
    allowed = BODY_KEYS | (SIGNED_KEYS if signed else frozenset())
    extra = sorted(set(body) - allowed)
    missing = sorted(BODY_KEYS - set(body))
    if extra:
        out.append(f"unknown keys: {', '.join(extra)}")
    if missing:
        out.append(f"missing keys: {', '.join(missing)}")
        return out
    if body["format"] != FORMAT:
        out.append("format")
    for key, choices in (("regime", REGIMES), ("trend", DIRECTIONS3), ("momentum", DIRECTIONS3),
                         ("volatility", VOLATILITY), ("preferred_direction", PREFERRED),
                         ("state", STATES)):  # fmt: skip
        if body[key] not in choices:
            out.append(f"{key}: {body[key]!r}")
    allowed_dirs = body["allowed_directions"]
    if not isinstance(allowed_dirs, list) or any(d not in ("buy", "sell") for d in allowed_dirs):
        out.append("allowed_directions")
    elif body["state"] == "ACTIONABLE":
        if len(allowed_dirs) != 1 or body["preferred_direction"] != allowed_dirs[0]:
            out.append("ACTIONABLE needs exactly its preferred side in allowed_directions")
    elif allowed_dirs:
        out.append(f"{body['state']} never authorizes a trade: allowed_directions must be empty")
    conf = body["confidence"]
    if isinstance(conf, bool) or not isinstance(conf, int | float) or not math.isfinite(conf) \
            or not 0.0 <= conf <= 1.0:  # fmt: skip
        out.append("confidence")
    times = {k: _parse(body[k]) for k in ("market_data_at", "analysed_at", "expires_at")}
    for key, value in times.items():
        if value is None or not str(body[key]).endswith("Z"):
            out.append(f"{key}: not a UTC timestamp")
    if all(times.values()):
        if not times["expires_at"] > times["analysed_at"]:  # type: ignore[operator]
            out.append("expires_at must be after analysed_at")
        if times["market_data_at"] > times["analysed_at"]:  # type: ignore[operator]
            out.append("market_data_at after analysed_at")
    inv = body["invalidation"]
    if not isinstance(inv, dict) or set(inv) != {"price_above", "price_below"} or any(
        v is not None and (isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v))
        for v in inv.values()
    ):  # fmt: skip
        out.append("invalidation")
    for key in ("context_id", "symbol", "analysis_id"):
        if not isinstance(body[key], str) or not body[key]:
            out.append(key)
    return out


def is_live(body: Mapping[str, Any], now: datetime) -> bool:
    expires = _parse(body.get("expires_at"))
    return expires is not None and now < expires


# --------------------------------------------------------------------------- transport (bridge)
@dataclass(frozen=True)
class ContextDelivery:
    sent: bool
    detail: str
    seq: int | None = None
    digest: str | None = None


class ContextSender(Protocol):
    """The EA bridge's transport (``POST /admin/ea/context`` on the gateway; branch
    techi/v0350-ea-bridge). The gateway signs (seq, issued_at, digest, hmac) and writes
    ``techi/context/<symbol>.json``. This package only produces the body."""

    @property
    def configured(self) -> bool: ...

    async def send_context(self, body: Mapping[str, Any]) -> ContextDelivery: ...


class NoopContextSender:
    """Default: no transport. Nothing leaves the API."""

    configured = False

    async def send_context(self, body: Mapping[str, Any]) -> ContextDelivery:
        return ContextDelivery(False, "no EA context transport configured")
