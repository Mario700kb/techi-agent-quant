"""A7 experimental V2 prompts and specialized agent roles (NOT LIVE).

Nothing on the live analysis path imports this module: the live agents keep the shipped prompt
(``agents/prompts/system_prompt.md``) or the stored prompt version of the live AI profile, and the
live fusion keeps ``config/fusion_config.yaml``. V2 is used only by the offline shadow comparison
(``intelligence.shadow``) on synthetic or explicitly authorized data.

Why V2 (causes of excessive HOLD found in the current prompt, 2026-11-30):
  H1  "If uncertain, return HOLD" is the only default and "uncertain" is undefined: HOLD costs the
      model nothing, a wrong trade does.
  H2  No evaluation horizon: ``horizon`` is intra|swing and ``ttl_minutes`` an example (60), so the
      model cannot tell over which period a call is judged.
  H3  No setup vocabulary: every call needs an invented justification; ambiguous cases fall to HOLD.
  H4  No conditional entry: "the setup is forming but has not triggered" can only be HOLD
      (entry is market|limit with one price).
  H5  The stop rules (minimum stop, swing-level widening, refusal when too far) are presented as
      hazards without a way to express "valid setup, stop too far": the model avoids them by HOLD.
  H6  Sizing fields the system ignores (``volume``, ``risk_fraction_of_initial``) frame every call
      as a money decision and push confidence down; confidence < 0.5 is tied to HOLD.
  H7  HOLD carries no reason, so nobody can tell "no setup" from "conflict" from "costs too high".
  (Fusion, unchanged: a BUY/SELL also needs >= 2 agreeing agents and regime agreement >= 0.66, so a
  single directional agent among HOLDs always fuses to HOLD.)

V2 answers each one: a fixed horizon set, a setup taxonomy per role, conditional (stop/limit) entries
with a validity, an explicit invalidation price and expiry, a mandatory ``hold_reason`` and no sizing
fields. It never asks for more trades: a HOLD with a valid reason is a correct answer.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Final

PROMPT_SET: Final = "techi-prompt-v2-exp.1"
HORIZONS: Final = (5, 15, 30, 60, 120, 240)
HOLD_REASONS: Final = (
    "no_setup", "conflicting_signals", "setup_not_triggered_and_too_far", "stop_too_far",
    "costs_too_high", "low_volatility", "event_risk", "data_quality",
)  # fmt: skip
SETUPS: Final[dict[str, tuple[str, ...]]] = {
    "trend": ("pullback_continuation", "trend_resumption", "higher_timeframe_alignment"),
    "breakout": ("range_breakout", "volatility_expansion", "level_retest"),
    "mean_reversion": ("range_fade", "overextension_reversal", "failed_breakout"),
    "risk": (),  # the risk role judges conditions; it never proposes a setup of its own
}
ROLES: Final = tuple(SETUPS)
VETO_REASONS: Final = frozenset({"costs_too_high", "event_risk", "data_quality"})

_BASE = """You are one specialist in a panel analysing ONE instrument from the market snapshot. You
give a call for a fixed evaluation horizon; the system sizes positions, applies risk limits and
decides whether anything is traded. You never decide size or money.

OUTPUT: only one JSON object matching the schema. No prose outside JSON.

HOW YOU ARE JUDGED: each call is scored after `horizon_minutes` (one of 5, 15, 30, 60, 120, 240)
on whether price reached `target` before `invalidation`, net of the spread in the snapshot. A HOLD
is scored too: it is correct when no setup of your role would have worked. Neither BUY/SELL nor HOLD
is the safe answer.

RULES:
- action BUY or SELL needs: `setup_type` from your role's list, `entry` (`market`, or `stop` /
  `limit` with `trigger` price and `valid_minutes` <= horizon), `invalidation` (the price that proves
  the idea wrong; it is the stop), `target`, `horizon_minutes`, `expiry_minutes` (<= horizon).
- If your setup is forming but has not triggered, give a `stop` or `limit` entry with its trigger
  instead of HOLD. Use HOLD only with a `hold_reason` from the list.
- If the setup is valid but its invalidation is too far for the horizon, say HOLD with
  `stop_too_far`; do not move the invalidation closer than the structure allows.
- `confidence` is your probability (0..1) that target comes before invalidation within the horizon.
  Calibrate it; it is not a measure of how much to risk.
- Prices in the snapshot are BID; a BUY pays the ask (bid + spread).
"""

_ROLE_TEXT: Final[dict[str, str]] = {
    "trend": "ROLE: trend specialist. Look for continuation in the direction of the prevailing trend "
             "(completed bars and higher-timeframe context). Setups: {setups}. In a range, HOLD with "
             "no_setup.",
    "breakout": "ROLE: breakout specialist. Look for a range or level break with volatility "
                "expansion, or a retest of the broken level. Setups: {setups}. Prefer stop entries "
                "beyond the level with a validity.",
    "mean_reversion": "ROLE: mean-reversion specialist. Look for fades at range edges, "
                      "overextension back to the mean, or failed breakouts. Setups: {setups}. In a "
                      "strong trend, HOLD with no_setup.",
    "risk": "ROLE: risk specialist. You do not propose trades: return HOLD and set `hold_reason` to "
            "the most binding condition (costs_too_high when the spread is large against the ATR, "
            "event_risk, data_quality when bars or quotes are stale or missing, low_volatility), or "
            "no_setup when conditions are normal. The panel treats costs_too_high, event_risk and "
            "data_quality from you as a veto.",
}  # fmt: skip


def system_prompt(role: str) -> str:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    role_text = _ROLE_TEXT[role].format(setups=", ".join(SETUPS[role]) or "none")
    return f"{_BASE}\n{role_text}\nhold_reason values: {', '.join(HOLD_REASONS)}.\n"


def output_schema(role: str) -> dict[str, Any]:
    setups = list(SETUPS[role])
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "title": f"{PROMPT_SET} {role}",
        "type": "object",
        "additionalProperties": False,
        "required": ["role", "action", "confidence", "horizon_minutes", "rationale"],
        "properties": {
            "role": {"const": role},
            "action": {"enum": ["BUY", "SELL", "HOLD"]},
            "setup_type": {"enum": [*setups, None]},
            "hold_reason": {"enum": [*HOLD_REASONS, None]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "horizon_minutes": {"enum": list(HORIZONS)},
            "expiry_minutes": {"type": ["integer", "null"], "minimum": 1},
            "entry": {
                "type": ["object", "null"],
                "properties": {"type": {"enum": ["market", "stop", "limit"]},
                               "trigger": {"type": ["number", "null"]},
                               "valid_minutes": {"type": ["integer", "null"], "minimum": 1}},
            },
            "invalidation": {"type": ["number", "null"]},
            "target": {"type": ["number", "null"]},
            "rationale": {"type": "string", "maxLength": 600},
        },
    }  # fmt: skip


def validate(signal: dict[str, Any], *, reference_bid: float, spread: float) -> list[str]:
    """Every problem with one V2 answer (empty = valid). Geometry is checked from the entry price."""
    problems: list[str] = []
    role, action = signal.get("role"), signal.get("action")
    if role not in ROLES:
        return [f"unknown role {role!r}"]
    if action not in ("BUY", "SELL", "HOLD"):
        return [f"unknown action {action!r}"]
    if signal.get("horizon_minutes") not in HORIZONS:
        problems.append("horizon_minutes must be one of 5, 15, 30, 60, 120, 240")
    confidence = signal.get("confidence")
    if not isinstance(confidence, int | float) or not 0 <= confidence <= 1:
        problems.append("confidence must be within 0..1")
    if action == "HOLD":
        if signal.get("hold_reason") not in HOLD_REASONS:
            problems.append("a HOLD needs a hold_reason from the list")
        return problems
    if role == "risk":
        return [*problems, "the risk role never proposes a trade"]
    if signal.get("setup_type") not in SETUPS[role]:
        problems.append(f"setup_type must be one of {', '.join(SETUPS[role])}")
    entry = signal.get("entry") or {}
    kind = entry.get("type")
    horizon = signal.get("horizon_minutes") or 0
    if kind == "market":
        price = reference_bid + spread if action == "BUY" else reference_bid
    elif kind in ("stop", "limit") and isinstance(entry.get("trigger"), int | float):
        price = float(entry["trigger"])
        valid = entry.get("valid_minutes")
        if not isinstance(valid, int) or valid < 1 or valid > horizon:
            problems.append("a stop/limit entry needs valid_minutes within the horizon")
        above = price > reference_bid
        if (kind == "stop") != (above if action == "BUY" else not above):
            problems.append(f"a {action} {kind} trigger is on the wrong side of the price")
    else:
        return [*problems, "entry must be market, or stop/limit with a trigger"]
    stop, target = signal.get("invalidation"), signal.get("target")
    if not isinstance(stop, int | float) or not isinstance(target, int | float):
        return [*problems, "invalidation and target prices are required"]
    direction = 1 if action == "BUY" else -1
    if (price - stop) * direction <= 0:
        problems.append("invalidation must be beyond the entry on the losing side")
    if (target - price) * direction <= 0:
        problems.append("target must be beyond the entry on the winning side")
    expiry = signal.get("expiry_minutes")
    if not isinstance(expiry, int) or expiry < 1 or expiry > horizon:
        problems.append("expiry_minutes must be within the horizon")
    return problems


def fingerprint() -> str:
    """sha256 of every V2 prompt and schema: recorded with each shadow report."""
    body = {r: {"prompt": system_prompt(r), "schema": output_schema(r)} for r in ROLES}
    canonical = json.dumps({"set": PROMPT_SET, "roles": body}, sort_keys=True).encode()
    return hashlib.sha256(canonical).hexdigest()
