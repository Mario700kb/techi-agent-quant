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
from pathlib import Path
from typing import Any

from maq_api.intelligence import fusion_v3, prompts_v2
from maq_api.intelligence.counterfactual import (
    HORIZONS,
    Bar,
    Costs,
    HorizonResult,
    Plan,
    Side,
    check_data_access,
    directional_move,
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
    """Every case's whole time span (signal time and every bar) passes the data gate; authorized
    development data also need the recorded authorization manifest covering that span."""
    from maq_api.intelligence.experiment import check_authorization

    for item in items:
        times = [_time(item["t0"]), *(_time(str(b[0])) for b in item.get("bars") or [])]
        start, end = min(times), max(times) + timedelta(minutes=1)
        if dataset.get("source") == "authorized_dev":
            check_authorization(
                dataset.get("authorization") or {}, str(item["instrument"]), start, end
            )
        else:
            check_data_access(source=str(dataset.get("source")), instrument=str(item["instrument"]),
                              start=start, end=end)  # fmt: skip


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
    confidence: float | None = None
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
    return ArmDecision(chosen["action"], None, plan, fill_time, fill_bid, float(chosen["confidence"]),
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
    confidence = fused.get("average_confidence", rep.get("confidence"))
    return ArmDecision(
        action,
        None,
        plan,
        _time(case["t0"]),
        float(case["bid0"]),
        float(confidence) if confidence is not None else None,
    )


def arm_c(case: dict[str, Any], bars: Sequence[Bar], spread: float) -> ArmDecision:
    """V2 answers through the experimental Adaptive Fusion V3 (needs the case's snapshot)."""
    answers = {str(s.get("role")): s for s in case.get("v2") or []}
    d = fusion_v3.decide(answers, case["snapshot"])
    detail = {"regime": d.regime, "kind": d.kind, "bucket": d.bucket, "vetoes": d.vetoes,
              "advisories": d.advisories}  # fmt: skip
    if d.action == "HOLD" or d.signal is None:
        return ArmDecision("HOLD", d.kind, detail=detail)
    t0, bid0 = _time(case["t0"]), float(case["bid0"])
    filled = _fill(d.signal, t0, bid0, bars, spread)
    if filled is None:
        return ArmDecision("HOLD", "not_triggered", detail=detail)
    fill_time, fill_bid = filled
    price = fill_bid + spread if d.action == "BUY" else fill_bid
    plan = Plan(stop=abs(price - float(d.signal["invalidation"])),
                target=abs(float(d.signal["target"]) - price))  # fmt: skip
    return ArmDecision(d.action, None, plan, fill_time, fill_bid, float(d.signal["confidence"]),
                       {**detail, "role": d.role, "setup_type": d.signal.get("setup_type")})  # fmt: skip


def shadow_compare(dataset: dict[str, Any], fuse: Fuse, *, rule: RoleFusion | None = None,
                   fusion_sha256: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Both arms on every case, each scored by the same counterfactual engine and costs."""
    rule = rule or RoleFusion()
    cases = list(dataset.get("cases") or [])
    _gate(dataset, cases)
    bm = int(dataset.get("bar_minutes") or 1)
    pip = float(dataset.get("pip_size") or 0.0)
    if pip <= 0:
        raise ValueError("the dataset needs a positive pip_size")
    keys = ("A", "B", "C") if cases and all(c.get("snapshot") for c in cases) else ("A", "B")
    arms: dict[str, dict[str, Any]] = {k: {"decisions": Counter(), "reasons": Counter(),
                                           "trades": [], "holds": [], "direction": [],
                                           "calibration": []} for k in keys}  # fmt: skip
    outcomes: list[dict[str, Any]] = []  # per case: each arm's action and net R by horizon
    rows = []
    for case in cases:
        bars, costs = _bars(case.get("bars") or []), _costs(dataset, case)
        decisions = {"A": arm_a(case, fuse, pip), "B": arm_b(case, bars, costs.spread, rule)}
        if "C" in arms:
            decisions["C"] = arm_c(case, bars, costs.spread)
        row: dict[str, Any] = {"id": case.get("id")}
        outcome: dict[str, Any] = {}
        for key, d in decisions.items():
            arm = arms[key]
            arm["decisions"][d.action] += 1
            if d.action == "HOLD":
                arm["reasons"][d.reason or "unknown"] += 1
                arm["holds"].append(missed_opportunities(_time(case["t0"]), float(case["bid0"]),
                                                         bars, costs, float(case["atr"]),
                                                         bar_minutes=bm))  # fmt: skip
                row[key] = {"action": "HOLD", "reason": d.reason}
                outcome[key] = None
                continue
            assert d.plan is not None and d.fill_time is not None and d.fill_bid is not None
            side: Side = "BUY" if d.action == "BUY" else "SELL"
            ev = evaluate(side, d.fill_time, d.fill_bid, bars, costs, d.plan, bar_minutes=bm)
            arm["trades"].append(ev.horizons)
            moves = {h: directional_move(side, d.fill_time, d.fill_bid, bars, costs, h, bm)
                     for h in HORIZONS}  # fmt: skip
            arm["direction"].append(moves)
            nets = {h.horizon: h.net_r for h in ev.horizons}
            if d.confidence is not None:
                arm["calibration"].append((d.confidence, nets))
            outcome[key] = nets
            row[key] = {"action": d.action, **d.detail, "confidence": d.confidence,
                        "net_r": {str(h): v for h, v in nets.items()}}  # fmt: skip
        rows.append(row)
        outcomes.append(outcome)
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
            "directional_accuracy": _accuracy(arm["direction"]),
            "avoided_losses": _avoided(outcomes, key, "B" if key == "A" else "A"),
            "avoided_losses_vs_a": _avoided(outcomes, key, "A") if key != "A" else None,
            "calibration": _calibration(arm["calibration"]),
        }
    delta: dict[str, float | None] = {}
    delta_c: dict[str, float | None] = {}
    for h in map(str, HORIZONS):
        a = summary["A"]["trades"][h]["avg_net_r"]
        for arm_key, target in (("B", delta), ("C", delta_c)):
            other = summary.get(arm_key, {}).get("trades", {}).get(h, {}).get("avg_net_r")
            target[h] = round(other - a, 4) if a is not None and other is not None else None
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
            "C": {
                "label": "V2 specialist roles + Adaptive Fusion V3",
                "fusion_version": fusion_v3.FUSION_VERSION,
            }
            if "C" in arms
            else None,
        },
        "summary": summary,
        "delta_avg_net_r_b_minus_a": delta,
        "delta_avg_net_r_c_minus_a": delta_c if "C" in arms else None,
        "isolation": "offline: no provider call, no database, no live prompt/fusion/parameter change",
        "per_case": rows,
    }


def _accuracy(moves: Sequence[dict[int, float | None]]) -> dict[str, Any]:
    out = {}
    for h in HORIZONS:
        known = [m[h] for m in moves if m[h] is not None]
        right = sum(1 for v in known if v is not None and v > 0)
        out[str(h)] = {"calls": len(known), "right": right,
                       "rate": round(right / len(known), 4) if known else None}  # fmt: skip
    return out


def _avoided(outcomes: Sequence[dict[str, Any]], arm: str, other: str) -> dict[str, Any]:
    """Cases where this arm held and the other arm's trade lost (net R < 0) at the horizon."""
    out = {}
    for h in HORIZONS:
        losses = [o[other][h] for o in outcomes
                  if o.get(arm) is None and o.get(other) and o[other].get(h) is not None
                  and o[other][h] < 0]  # fmt: skip
        out[str(h)] = {"count": len(losses), "r_avoided": round(-sum(losses), 4)}
    return out


def _calibration(rows: Sequence[tuple[float, dict[int, float | None]]]) -> dict[str, Any]:
    """Brier score of the stated confidence against a win (net R > 0) at each horizon."""
    out = {}
    for h in HORIZONS:
        pairs = [(c, 1.0 if (n.get(h) or 0) > 0 else 0.0) for c, n in rows if n.get(h) is not None]
        out[str(h)] = {
            "n": len(pairs),
            "brier": round(sum((c - w) ** 2 for c, w in pairs) / len(pairs), 4) if pairs else None,
            "mean_confidence": round(sum(c for c, _ in pairs) / len(pairs), 4) if pairs else None,
            "win_rate": round(sum(w for _, w in pairs) / len(pairs), 4) if pairs else None,
        }
    return out


def live_fusion(project_root: str, config_path: str) -> tuple[Fuse, str]:
    """The live fusion function and its configuration (read only), for arm A."""
    from maq_api.services.analysis import legacy

    config = legacy("tools.config_loader", project_root).load_yaml(Path(config_path))
    engine = legacy("fusion.fusion_engine", project_root)
    sha = hashlib.sha256(Path(config_path).read_bytes()).hexdigest()
    return (lambda signals: engine.fuse_signals(signals, config)), sha


def canonical_sha(report: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()


# --------------------------------------------------------------------------- cached-answer replay
# Deterministic fusion variants evaluated on answers already paid for (no provider call). The V1
# variants change only the live fusion configuration copy given to the live fusion function; the
# ones outside the live safety bounds (quorum >= 2, regime ratio >= 0.66) are diagnostics only.
V1_VARIANTS: dict[str, dict[str, Any]] = {
    "V1-live": {},
    "V1-quorum1": {"quorum": {"min_agreeing_agents": 1}},
    "V1-no-regime-gate": {"regime_agreement": {"required": False}},
    "V1-quorum1-no-regime-gate": {"quorum": {"min_agreeing_agents": 1},
                                  "regime_agreement": {"required": False}},
}  # fmt: skip
OUTSIDE_LIVE_BOUNDS = frozenset({"V1-quorum1", "V1-no-regime-gate", "V1-quorum1-no-regime-gate"})


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in patch.items():
        out[key] = _merge(out.get(key) or {}, value) if isinstance(value, dict) else value
    return out


def replay_variants(dataset: dict[str, Any], project_root: str, config_path: str,
                    variants: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    """Every V1 fusion variant on the cached V1 answers, plus V2 role fusion and V3 on the cached
    V2 answers: all scored by the same counterfactual engine. Zero AI calls."""
    from maq_api.services.analysis import legacy

    config = legacy("tools.config_loader", project_root).load_yaml(Path(config_path))
    engine = legacy("fusion.fusion_engine", project_root)
    out: dict[str, Any] = {}
    base_report: dict[str, Any] | None = None
    for name, patch in (variants or V1_VARIANTS).items():
        cfg = _merge(config, patch)

        def fuse(signals: list[dict[str, Any]], cfg: dict[str, Any] = cfg) -> dict[str, Any]:
            result: dict[str, Any] = engine.fuse_signals(signals, cfg)
            return result

        report = shadow_compare(dataset, fuse)
        out[name] = {**report["summary"]["A"], "config_patch": patch,
                     "outside_live_bounds": name in OUTSIDE_LIVE_BOUNDS}  # fmt: skip
        base_report = base_report or report
    assert base_report is not None
    out["V2-role-fusion"] = base_report["summary"]["B"]
    if "C" in base_report["summary"]:
        out["V3-adaptive"] = base_report["summary"]["C"]
    return {
        "schema": "techi-a7-fusion-replay/1",
        "ai_calls": 0,
        "fusion_config_sha256": hashlib.sha256(Path(config_path).read_bytes()).hexdigest(),
        "variants": out,
        "note": "cached answers only; variants outside the live bounds are diagnostics, never proposals",
    }
