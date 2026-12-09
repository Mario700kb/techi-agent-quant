"""Compile EA control **bodies** (v03.5.0; TECHI_EA_PROTOCOL_V1 §3, §4, §8).

Pure functions: no database, no gateway. A body leaves without ``seq``, ``issued_at``, ``digest`` and
``hmac`` (the gateway adds them) and is checked with the shared protocol validators before it leaves,
so the api never sends what the gateway or the EA would refuse.

Risk, sessions and costs: the strategy version's own risk section is the ceiling. An assignment may
only TIGHTEN it (a smaller risk, fewer positions or trades, a smaller loss or drawdown limit, a longer
cooldown or session buffer); a looser value is refused with every reason.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from maq_core import ea_protocol as protocol
from maq_core.ea_protocol import ProtocolError

#: Defaults for what ``techi-strategy/1`` does not fix (operator may tighten them).
RISK_DEFAULTS: Final = {"max_trades_per_day": 10, "max_daily_loss": 0.02, "max_drawdown": 0.10,
                        "max_margin_usage": 0.5, "leverage_cap": 200}  # fmt: skip
#: "at most" limits: an assignment may lower them only.
RISK_CEILINGS: Final = ("risk_per_trade", "max_positions", "max_trades_per_day", "max_daily_loss",
                        "max_drawdown", "max_margin_usage", "leverage_cap")  # fmt: skip
RISK_FLOORS: Final = ("cooldown_bars",)  # "at least": may be raised only
#: v03.5.0 operator brief (overnight 2026-11-26): an EXPERIMENTAL PAPER portfolio may size a trade at up
#: to 1 % of its virtual balance even when the researched version uses less. Only ``risk_per_trade`` and
#: only for ``experimental_paper`` (never qualification evidence); qualified PAPER and DEMO stay
#: tighten-only. Every other risk key stays tighten-only for every mode.
EXPERIMENTAL_MAX_RISK_PER_TRADE: Final = 0.01
#: Operator decision 2026-11-26 (V0350_GATEWAY_AND_EA_ACCEPTANCE): an experimental_paper assignment without a
#: risk_per_trade uses min(version, 0.25 %); a risk_per_trade ABOVE 0.25 % (up to the 1 % ceiling) needs the
#: explicit ``confirm_risk_increase`` (plus the reauth every assignment already needs) and is audited.
EXPERIMENTAL_DEFAULT_RISK_PER_TRADE: Final = 0.0025
SESSION_KEYS: Final = ("before_break_minutes", "after_open_minutes", "weekend_close_buffer_minutes")
DEFAULT_COSTS: Final = {"profile_id": None, "commission_per_lot_round_turn": 0.0, "slippage_points": 10,
                        "spread_gate": {"rule": "max_points", "max_points": 60}}  # fmt: skip
MAX_MANIFEST_HOURS: Final = 168
CLOCK_SKEW: Final = timedelta(minutes=1)  # valid_from lies a minute back (EA clock tolerance)


class CompileError(ValueError):
    def __init__(self, code: str, message: str, reasons: list[str] | None = None) -> None:
        super().__init__(message)
        self.code, self.reasons = code, reasons or []


def base_risk(spec: Mapping[str, Any]) -> dict[str, Any]:
    risk = spec.get("risk") or {}
    return {
        "policy_version": protocol.RISK_POLICY_VERSION,
        "risk_per_trade": float(risk["risk_per_trade"]),
        "max_positions": int(risk["max_positions"]),
        "max_trades_per_day": int(
            risk.get("max_trades_per_day") or RISK_DEFAULTS["max_trades_per_day"]
        ),
        "max_daily_loss": float(risk.get("max_daily_loss") or RISK_DEFAULTS["max_daily_loss"]),
        "max_drawdown": float(RISK_DEFAULTS["max_drawdown"]),
        "cooldown_bars": int(risk.get("cooldown_bars") or 0),
        "max_margin_usage": float(RISK_DEFAULTS["max_margin_usage"]),
        "leverage_cap": int(RISK_DEFAULTS["leverage_cap"]),
    }


def risk_policy(
    spec: Mapping[str, Any],
    override: Mapping[str, Any] | None,
    *,
    experimental: bool = False,
    confirm_risk_increase: bool = False,
) -> dict[str, Any]:
    """The version's risk, tightened by ``override`` (never loosened). ``experimental`` (an
    experimental_paper portfolio) defaults ``risk_per_trade`` to min(version,
    ``EXPERIMENTAL_DEFAULT_RISK_PER_TRADE``) and allows it up to ``EXPERIMENTAL_MAX_RISK_PER_TRADE``
    (see ``loosened_keys``); a value above the default needs ``confirm_risk_increase``."""
    base = base_risk(spec)
    out = dict(base)
    reasons: list[str] = []
    if experimental:
        out["risk_per_trade"] = min(base["risk_per_trade"], EXPERIMENTAL_DEFAULT_RISK_PER_TRADE)
    for key, value in (override or {}).items():
        if key not in base or key == "policy_version":
            reasons.append(f"unknown risk key {key}")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            reasons.append(f"{key} must be a number")
            continue
        whole = isinstance(base[key], int)
        if whole and not float(value).is_integer():
            reasons.append(f"{key} must be a whole number")
        elif (
            experimental
            and key == "risk_per_trade"
            and base[key] < value <= EXPERIMENTAL_MAX_RISK_PER_TRADE
        ):
            out[key] = float(value)  # experimental only; recorded by loosened_keys()
        elif key in RISK_CEILINGS and value > base[key]:
            extra = (
                f" (experimental PAPER allows up to {EXPERIMENTAL_MAX_RISK_PER_TRADE:g})"
                if experimental and key == "risk_per_trade"
                else ""
            )
            reasons.append(f"{key} {value:g} is looser than the version's {base[key]:g}{extra}")
        elif key in RISK_FLOORS and value < base[key]:
            reasons.append(f"{key} {value:g} is shorter than the version's {base[key]:g}")
        else:
            out[key] = int(value) if whole else float(value)
    if reasons:
        raise CompileError("risk_loosened", "the risk policy may only tighten the version", reasons)
    if (
        experimental
        and out["risk_per_trade"] > EXPERIMENTAL_DEFAULT_RISK_PER_TRADE
        and not confirm_risk_increase
    ):
        raise CompileError(
            "risk_increase_unconfirmed",
            "a risk_per_trade above the experimental default needs confirm_risk_increase",
            [f"risk_per_trade {out['risk_per_trade']:g} is above the experimental default "
             f"{EXPERIMENTAL_DEFAULT_RISK_PER_TRADE:g}; confirm the increase explicitly"],
        )  # fmt: skip
    try:
        protocol.validate_risk(out)
    except ProtocolError as error:
        raise CompileError("risk_invalid", str(error), [str(error)]) from None
    return out


def risk_increase(policy: Mapping[str, Any]) -> dict[str, float] | None:
    """The experimental risk above the default (the audited, confirmed increase), else None."""
    value = float(policy["risk_per_trade"])
    if value <= EXPERIMENTAL_DEFAULT_RISK_PER_TRADE:
        return None
    return {"default": EXPERIMENTAL_DEFAULT_RISK_PER_TRADE, "assigned": value}


def loosened_keys(
    spec: Mapping[str, Any], policy: Mapping[str, Any]
) -> dict[str, dict[str, float]]:
    """Risk keys of ``policy`` that are looser than the version (experimental PAPER only)."""
    base = base_risk(spec)
    return {
        key: {"version": float(base[key]), "assigned": float(policy[key])}
        for key in RISK_CEILINGS
        if key in policy and policy[key] > base[key]
    }


def base_sessions(spec: Mapping[str, Any]) -> dict[str, Any]:
    filters = spec.get("filters") or {}
    rollover = filters.get("rollover") or {}
    window = rollover.get("rule") == "server_session_window"
    return {
        "rule": "server_session_window" if window else "none",
        "before_break_minutes": int(rollover.get("before_break_minutes") or 0) if window else 0,
        "after_open_minutes": int(rollover.get("after_open_minutes") or 0) if window else 0,
        "weekend_close_buffer_minutes": int(filters.get("weekend_close_buffer_minutes") or 0),
    }


def sessions(spec: Mapping[str, Any], override: Mapping[str, Any] | None) -> dict[str, Any]:
    """The version's session filters; an override may only lengthen a buffer."""
    base = base_sessions(spec)
    out = dict(base)
    reasons: list[str] = []
    for key, value in (override or {}).items():
        if key == "rule":
            if value != base["rule"] and not (
                base["rule"] == "none" and value == "server_session_window"
            ):
                reasons.append(
                    f"the session rule {value!r} would replace the version's {base['rule']!r}"
                )
            else:
                out["rule"] = value
            continue
        if key not in SESSION_KEYS:
            reasons.append(f"unknown session key {key}")
        elif isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1440:
            reasons.append(f"{key} must be minutes (0..1440)")
        elif value < base[key]:
            reasons.append(f"{key} {value} is shorter than the version's {base[key]}")
        else:
            out[key] = value
    if reasons:
        raise CompileError(
            "sessions_loosened", "the sessions may only tighten the version", reasons
        )
    return out


def costs(override: Mapping[str, Any] | None) -> dict[str, Any]:
    out = {**DEFAULT_COSTS, **dict(override or {})}
    unknown = sorted(set(out) - set(DEFAULT_COSTS))
    if unknown:
        raise CompileError("costs_invalid", f"unknown cost keys: {', '.join(unknown)}", unknown)
    return out


def symbol_block(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The manifest's ``symbol`` from the monitor's live symbol spec (``SymbolSpec`` dump)."""
    block: dict[str, Any]
    try:
        block = {"name": str(spec["symbol"]), "contract_size": float(spec["contract_size"]),
                 "tick_size": float(spec["tick_size"]), "tick_value": float(spec["tick_value"]),
                 "volume_min": float(spec["volume_min"]), "volume_step": float(spec["volume_step"]),
                 "volume_max": float(spec["volume_max"]), "digits": int(spec["digits"])}  # fmt: skip
    except (KeyError, TypeError, ValueError):
        raise CompileError("symbol_spec_invalid", "the live symbol spec is incomplete") from None
    if any(float(block[k]) <= 0 for k in ("contract_size", "tick_size", "tick_value", "volume_min",
                                    "volume_step", "volume_max")):  # fmt: skip
        raise CompileError(
            "symbol_spec_invalid", "the live symbol spec has a zero or negative field"
        )
    return block


def manifest_body(
    *,
    portfolio_id: str,
    assignment_id: int,
    environment: str,
    mode: str,
    trading_mode: str,
    account: Mapping[str, Any],
    symbol: Mapping[str, Any],
    version_id: str,
    spec: Mapping[str, Any],
    risk: Mapping[str, Any],
    initial_capital: float,
    currency: str,
    cost_block: Mapping[str, Any],
    session_block: Mapping[str, Any],
    config_version: int,
    now: datetime,
    hours: int,
    valid_until: datetime | None = None,
    new_entries: bool = True,
) -> dict[str, Any]:
    """A ``techi-ea-manifest/1`` body, validated with the shared protocol rules."""
    if not 1 <= hours <= MAX_MANIFEST_HOURS:
        raise CompileError("validity_invalid", f"a manifest is valid 1..{MAX_MANIFEST_HOURS} hours")
    start = now - CLOCK_SKEW
    until = now + timedelta(hours=hours)
    if valid_until is not None:
        until = min(until, valid_until)
    if until <= now:
        raise CompileError("assignment_expired", "the assignment's validity has ended")
    if protocol.strategy_digest(dict(spec)) != version_id:  # a registered version never changes
        raise CompileError("strategy_digest", "the stored spec does not hash to its version id")
    body = {
        "format": protocol.MANIFEST_FORMAT,
        "manifest_id": uuid.uuid4().hex,
        "portfolio_id": portfolio_id,
        "assignment_id": str(assignment_id),
        "environment": environment,
        "mode": mode,
        "trading_mode": trading_mode,
        "authorization": {"new_entries": bool(new_entries), "manage_positions": True},
        "account": {
            "server": account.get("server"),
            "login_masked": account.get("login_masked"),
            "company": account.get("company"),
            "kind": account.get("kind"),
        },
        "symbol": dict(symbol),
        "strategy": {
            "version_id": version_id,
            "strategy_id": spec.get("strategy_id"),
            "grammar": protocol.STRATEGY_GRAMMAR,
            "spec": dict(spec),
        },
        "risk": dict(risk),
        "portfolio": {"initial_capital": float(initial_capital), "currency": currency},
        "costs": dict(cost_block),
        "sessions": dict(session_block),
        "config_version": int(config_version),
        "valid_from": protocol.stamp(start),
        "valid_until": protocol.stamp(until),
    }
    try:
        return protocol.validate_manifest_body(body, now=now)
    except ProtocolError as error:
        raise CompileError(f"manifest_{error.code}", str(error), [str(error)]) from None


def command_body(portfolio_id: str, action: str, reason: str) -> dict[str, Any]:
    body = {"format": protocol.COMMAND_FORMAT, "command_id": uuid.uuid4().hex,
            "portfolio_id": portfolio_id, "action": action, "reason": reason.strip()[:200] or action}  # fmt: skip
    try:
        return protocol.validate_command_body(body)
    except ProtocolError as error:
        raise CompileError(f"command_{error.code}", str(error), [str(error)]) from None


def restore_command_body(portfolio_id: str, prev_sha256: str, reason: str) -> dict[str, Any]:
    """A ``techi-ea-command/2`` restore_prev_state body (D-DUR-1): bound to ``prev_sha256``, which the signed reason
    also names (``prev_sha256=<hex>``); the EA's result is always PAUSED."""
    text = f"{reason.strip()[:120]} {protocol.PREV_SHA256_TAG}{prev_sha256}".strip()
    body = {"format": protocol.COMMAND_FORMAT_V2, "command_id": uuid.uuid4().hex, "portfolio_id": portfolio_id,
            "action": "restore_prev_state", "prev_sha256": prev_sha256, "reason": text}  # fmt: skip
    try:
        return protocol.validate_command_body(body)
    except ProtocolError as error:
        raise CompileError(f"command_{error.code}", str(error), [str(error)]) from None


def context_body(body: Mapping[str, Any]) -> dict[str, Any]:
    """A ``techi-ai-context/1`` body produced by the analysis scheduler, checked unchanged."""
    try:
        return protocol.validate_context_body(dict(body))
    except ProtocolError as error:
        raise CompileError(f"context_{error.code}", str(error), [str(error)]) from None
