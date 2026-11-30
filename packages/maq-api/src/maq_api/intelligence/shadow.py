"""A7 offline batches: counterfactual outcomes of recorded-style signals, and the shadow A/B of
current prompts + current fusion (arm A) against V2 specialist roles + role fusion (arm B).

Isolation: this module takes a dataset (a dict, usually read from a file the operator supplied),
never a database session; it calls no provider (both arms' answers are part of the dataset), writes
nothing and changes no live prompt, fusion, parameter or lock. Every dataset passes
``counterfactual.check_data_access`` first (synthetic, or authorized development data before the
protected boundary; the protected window needs OD-07).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from maq_api.intelligence import prompts_v2
from maq_api.intelligence.counterfactual import (
    HORIZONS,
    Bar,
    Costs,
    HorizonResult,
    Plan,
    check_data_access,
    evaluate,
    missed_opportunities,
    summarize,
)

REPORT_SCHEMA = "techi-a7-shadow/1"
COUNTERFACTUAL_SCHEMA = "techi-a7-counterfactual/1"
Fuse = Callable[[list[dict[str, Any]]], dict[str, Any]]


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _bars(rows: Sequence[Sequence[Any]]) -> list[Bar]:
    return [Bar(_time(str(r[0])), float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]


def _gate(dataset: dict[str, Any], items: Sequence[dict[str, Any]]) -> None:
    """Every case's whole time span (signal time and every bar) passes the data gate."""
    for item in items:
        times = [_time(item["t0"]), *(_time(str(b[0])) for b in item.get("bars") or [])]
        check_data_access(source=str(dataset.get("source")), instrument=str(item["instrument"]),
                          start=min(times), end=max(times) + timedelta(minutes=1),
                          authorization_ref=dataset.get("authorization_ref"))  # fmt: skip


def _costs(dataset: dict[str, Any], item: dict[str, Any]) -> Costs:
    base = dataset.get("costs") or {}
    return Costs(spread=float(item.get("spread", base.get("spread", 0.0))),
                 slippage=float(base.get("slippage", 0.0)),
                 commission=float(base.get("commission", 0.0)))  # fmt: skip


def _by_horizon(results: Sequence[Sequence[HorizonResult]]) -> dict[str, Any]:
    return {
        str(h): summarize([r for rs in results for r in rs if r.horizon == h]) for h in HORIZONS
    }


def _hold_summary(missed: Sequence[Sequence[Any]]) -> dict[str, Any]:
    out = {}
    for h in HORIZONS:
        rows = [m for ms in missed for m in ms if m.horizon == h]
        measurable = [m for m in rows if m.buy.status == "ok" and m.sell.status == "ok"]
        hits = [m for m in measurable if m.missed]
        out[str(h)] = {"holds": len(rows), "measurable": len(measurable), "missed": len(hits),
                       "missed_rate": round(len(hits) / len(measurable), 4) if measurable else None,
                       "missed_buy": sum(1 for m in hits if m.side == "BUY"),
                       "missed_sell": sum(1 for m in hits if m.side == "SELL")}  # fmt: skip
    return out


def counterfactual_batch(dataset: dict[str, Any]) -> dict[str, Any]:
    """Every signal of the dataset over every horizon; HOLDs measured both ways (reference plan)."""
    signals = list(dataset.get("signals") or [])
    _gate(dataset, signals)
    trades: list[list[HorizonResult]] = []
    holds: list[list[Any]] = []
    actions: Counter[str] = Counter()
    rows = []
    for s in signals:
        action = str(s["action"])
        actions[action] += 1
        bars, costs, t0 = _bars(s.get("bars") or []), _costs(dataset, s), _time(s["t0"])
        if action in ("BUY", "SELL"):
            plan = Plan(stop=float(s["stop_distance"]), target=s.get("target_distance"))
            ev = evaluate(action, t0, float(s["bid0"]), bars, costs, plan)  # type: ignore[arg-type]
            trades.append(ev.horizons)
            rows.append({"id": s.get("id"), "action": action, "evaluation": ev.as_dict()})
        else:
            ms = missed_opportunities(t0, float(s["bid0"]), bars, costs, float(s["atr"]))
            holds.append(ms)
            rows.append({"id": s.get("id"), "action": action,
                         "missed": [{"horizon": m.horizon, "missed": m.missed, "side": m.side,
                                     "net_r": m.net_r} for m in ms]})  # fmt: skip
    total = sum(actions.values())
    return {
        "schema": COUNTERFACTUAL_SCHEMA,
        "source": dataset.get("source"),
        "frequency": {
            a: {
                "count": actions.get(a, 0),
                "share": round(actions.get(a, 0) / total, 4) if total else None,
            }
            for a in ("BUY", "SELL", "HOLD")
        },
        "signals": _by_horizon(trades),
        "holds": _hold_summary(holds),
        "reference_plan": "HOLD measured both ways: stop 1.5 x ATR, target 1.5 x stop, net of costs",
        "cases": rows,
    }


# --------------------------------------------------------------------------- arm B: role fusion
@dataclass(frozen=True)
class RoleFusion:
    """Pre-declared arm-B rule: the most confident valid specialist call, if nothing contradicts it.

    A trade needs ``min_agreeing`` valid calls on one side, none on the other, the chosen call's
    confidence >= ``min_confidence``, and no risk-role veto (costs_too_high / event_risk /
    data_quality).
    """

    min_agreeing: int = 1
    min_confidence: float = 0.6


@dataclass
class ArmDecision:
    action: str  # BUY | SELL | HOLD
    reason: str | None = None
    plan: Plan | None = None
    fill_time: datetime | None = None
    fill_bid: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def fuse_roles(signals: Sequence[dict[str, Any]], *, bid0: float, spread: float,
               rule: RoleFusion) -> tuple[dict[str, Any] | None, str | None, list[str]]:  # fmt: skip
    invalid = []
    valid = []
    for s in signals:
        problems = prompts_v2.validate(s, reference_bid=bid0, spread=spread)
        if problems:
            invalid.append(f"{s.get('role')}: {problems[0]}")
        else:
            valid.append(s)
    risk = next((s for s in valid if s["role"] == "risk"), None)
    if risk is not None and risk.get("hold_reason") in prompts_v2.VETO_REASONS:
        return None, f"risk_veto:{risk['hold_reason']}", invalid
    calls = [s for s in valid if s["action"] in ("BUY", "SELL")]
    sides = Counter(s["action"] for s in calls)
    if not calls:
        reasons = Counter(s.get("hold_reason") for s in valid if s["role"] != "risk")
        return (
            None,
            f"all_hold:{reasons.most_common(1)[0][0]}" if reasons else "no_valid_call",
            invalid,
        )
    if len(sides) > 1:
        return None, "conflicting_calls", invalid
    _side, count = sides.most_common(1)[0]
    chosen = max(calls, key=lambda s: float(s["confidence"]))
    if count < rule.min_agreeing or float(chosen["confidence"]) < rule.min_confidence:
        return None, "below_rule", invalid
    return chosen, None, invalid


def _fill(signal: dict[str, Any], t0: datetime, bid0: float, bars: Sequence[Bar],
          spread: float) -> tuple[datetime, float] | None:  # fmt: skip
    """When and at which bid a V2 entry fills (market: now; stop/limit: first touch within validity)."""
    entry = signal["entry"]
    if entry["type"] == "market":
        return t0, bid0
    trigger, buy = float(entry["trigger"]), signal["action"] == "BUY"
    until = t0 + timedelta(minutes=int(entry["valid_minutes"]))
    for bar in sorted(bars, key=lambda b: b.time):
        if not t0 <= bar.time < until:
            continue
        ask_high, ask_low = bar.high + spread, bar.low + spread
        touched = ((ask_high >= trigger if entry["type"] == "stop" else ask_low <= trigger) if buy
                   else (bar.low <= trigger if entry["type"] == "stop" else bar.high >= trigger))  # fmt: skip
        if touched:
            return bar.time, trigger - spread if buy else trigger
    return None


def arm_b(
    case: dict[str, Any], bars: Sequence[Bar], spread: float, rule: RoleFusion
) -> ArmDecision:
    t0, bid0 = _time(case["t0"]), float(case["bid0"])
    chosen, reason, invalid = fuse_roles(case.get("v2") or [], bid0=bid0, spread=spread, rule=rule)
    if chosen is None:
        return ArmDecision("HOLD", reason, detail={"invalid": invalid})
    filled = _fill(chosen, t0, bid0, bars, spread)
    if filled is None:
        return ArmDecision("HOLD", "not_triggered", detail={"role": chosen["role"]})
    fill_time, fill_bid = filled
    price = fill_bid + spread if chosen["action"] == "BUY" else fill_bid
    plan = Plan(stop=abs(price - float(chosen["invalidation"])),
                target=abs(float(chosen["target"]) - price))  # fmt: skip
    return ArmDecision(chosen["action"], None, plan, fill_time, fill_bid,
                       {"role": chosen["role"], "setup_type": chosen.get("setup_type"),
                        "horizon_minutes": chosen.get("horizon_minutes"), "invalid": invalid})  # fmt: skip


def arm_a(case: dict[str, Any], fuse: Fuse, pip_size: float) -> ArmDecision:
    """Current prompts' answers through the current fusion (``fuse`` = the live fusion function)."""
    fused = fuse(list(case.get("current") or []))
    action = fused.get("action", "HOLD")
    if action not in ("BUY", "SELL"):
        quorum = (fused.get("quorum") or {}).get("ok", True)
        reason = ("regime_disagreement" if fused.get("regime_ok") is False
                  else "quorum_not_met" if not quorum else "below_threshold")  # fmt: skip
        return ArmDecision("HOLD", reason)
    rep = fused.get("representative_signal") or {}
    risk = rep.get("risk") or {}
    sl, tp = float(risk.get("stop_loss_pips") or 0), float(risk.get("take_profit_pips") or 0)
    if sl <= 0:
        return ArmDecision("HOLD", "no_stop")
    plan = Plan(stop=sl * pip_size, target=tp * pip_size if tp > 0 else None)
    return ArmDecision(action, None, plan, _time(case["t0"]), float(case["bid0"]))


def shadow_compare(dataset: dict[str, Any], fuse: Fuse, *, rule: RoleFusion | None = None,
                   fusion_sha256: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Both arms on every case, each scored by the same counterfactual engine and costs."""
    rule = rule or RoleFusion()
    cases = list(dataset.get("cases") or [])
    _gate(dataset, cases)
    pip = float(dataset.get("pip_size") or 0.0)
    if pip <= 0:
        raise ValueError("the dataset needs a positive pip_size")
    arms: dict[str, dict[str, Any]] = {k: {"decisions": Counter(), "reasons": Counter(),
                                           "trades": [], "holds": []} for k in ("A", "B")}  # fmt: skip
    rows = []
    for case in cases:
        bars, costs = _bars(case.get("bars") or []), _costs(dataset, case)
        decisions = {"A": arm_a(case, fuse, pip), "B": arm_b(case, bars, costs.spread, rule)}
        row: dict[str, Any] = {"id": case.get("id")}
        for key, d in decisions.items():
            arm = arms[key]
            arm["decisions"][d.action] += 1
            if d.action == "HOLD":
                arm["reasons"][d.reason or "unknown"] += 1
                arm["holds"].append(missed_opportunities(_time(case["t0"]), float(case["bid0"]),
                                                         bars, costs, float(case["atr"])))  # fmt: skip
                row[key] = {"action": "HOLD", "reason": d.reason}
                continue
            assert d.plan is not None and d.fill_time is not None and d.fill_bid is not None
            ev = evaluate(d.action, d.fill_time, d.fill_bid, bars, costs, d.plan)  # type: ignore[arg-type]
            arm["trades"].append(ev.horizons)
            row[key] = {"action": d.action, **d.detail,
                        "net_r": {str(h.horizon): h.net_r for h in ev.horizons}}  # fmt: skip
        rows.append(row)
    summary: dict[str, dict[str, Any]] = {}
    for key, arm in arms.items():
        total = sum(arm["decisions"].values())
        summary[key] = {
            "decisions": dict(arm["decisions"]),
            "trade_rate": round((total - arm["decisions"].get("HOLD", 0)) / total, 4)
            if total
            else None,
            "hold_reasons": dict(arm["reasons"]),
            "trades": _by_horizon(arm["trades"]),
            "holds": _hold_summary(arm["holds"]),
        }
    delta = {}
    for h in map(str, HORIZONS):
        a, b = summary["A"]["trades"][h]["avg_net_r"], summary["B"]["trades"][h]["avg_net_r"]
        delta[h] = round(b - a, 4) if a is not None and b is not None else None
    return {
        "schema": REPORT_SCHEMA,
        "source": dataset.get("source"),
        "cases": len(cases),
        "arms": {
            "A": {
                "label": "current prompts + current fusion",
                "fusion_config_sha256": fusion_sha256,
            },
            "B": {
                "label": "V2 specialist roles + role fusion",
                "prompt_set": prompts_v2.PROMPT_SET,
                "prompt_fingerprint": prompts_v2.fingerprint(),
                "rule": rule.__dict__,
            },
        },
        "summary": summary,
        "delta_avg_net_r_b_minus_a": delta,
        "isolation": "offline: no provider call, no database, no live prompt/fusion/parameter change",
        "per_case": rows,
    }


def live_fusion(project_root: str, config_path: str) -> tuple[Fuse, str]:
    """The live fusion function and its configuration (read only), for arm A."""
    from pathlib import Path

    from maq_api.services.analysis import legacy

    config = legacy("tools.config_loader", project_root).load_yaml(Path(config_path))
    engine = legacy("fusion.fusion_engine", project_root)
    sha = hashlib.sha256(Path(config_path).read_bytes()).hexdigest()
    return (lambda signals: engine.fuse_signals(signals, config)), sha


def canonical_sha(report: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()
