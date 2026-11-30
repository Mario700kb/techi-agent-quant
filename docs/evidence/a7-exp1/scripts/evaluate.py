"""A7 EXP1 evaluation: fusion arms + per-agent/per-role scoring with the same counterfactual engine."""

import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from maq_api.intelligence import counterfactual as cf
from maq_api.intelligence import prompts_v2, shadow

X = Path(sys.argv[1])
ROOT = sys.argv[2]
inp = json.loads((X / "experiment_input.json").read_text())
out = json.loads((X / "results" / "runner_output.json").read_text())
scoring = {s["id"]: s for s in json.loads((X / "data" / "scoring.json").read_text())["scenarios"]}
snaps = {s["id"]: s["snapshot"] for s in inp["scenarios"]}
costs = cf.Costs(**inp["costs"])
H = cf.HORIZONS
BM = 5

cases = []
for r in out["results"]:
    sc = scoring[r["id"]]
    v1 = [a["signal"] for a in r["answers"] if a["kind"] == "v1" and a["status"] == "ok"]
    v2 = []
    for a in r["answers"]:
        if a["kind"] == "v2" and a["status"] == "ok":
            sig = dict(a["signal"])
            sig["role"] = a["key"]  # the role we asked, whatever the model echoed
            v2.append(sig)
    cases.append({**sc, "current": v1, "v2": v2, "answers": r["answers"]})

pip = float(next(iter(snaps.values()))["stop_units"]["pip_size"])
fuse, fusion_sha = shadow.live_fusion(ROOT, f"{ROOT}/config/fusion_config.yaml")
dataset = {"source": "authorized_dev", "authorization": json.loads((X / "authorization.json").read_text()),
           "pip_size": pip, "bar_minutes": BM, "costs": {"slippage": costs.slippage, "commission": costs.commission},
           "cases": [{k: v for k, v in c.items() if k != "answers"} for c in cases]}
# the gate checks the REAL (unmasked) span against the manifest; scoring bars are masked (+104 weeks)
real = json.loads(json.dumps(dataset))
from datetime import datetime, timedelta  # noqa: E402

shift = timedelta(weeks=inp["mask"]["weeks"])
for c in real["cases"]:
    c["t0"] = (datetime.fromisoformat(c["t0"].replace("Z", "+00:00")) - shift).isoformat()
    c["bars"] = [[(datetime.fromisoformat(b[0]) - shift).isoformat(), *b[1:]] for b in c["bars"]]
shadow._gate(real, real["cases"])  # raises if any real span leaves the authorized window
fusion_report = shadow.shadow_compare({**dataset, "source": "synthetic"}, fuse, fusion_sha256=fusion_sha)


def bars_of(c):
    return shadow._bars(c["bars"])


def score_call(c, side, plan, t0=None, bid0=None):
    t0 = t0 or shadow._time(c["t0"])
    bid0 = bid0 if bid0 is not None else float(c["bid0"])
    ev = cf.evaluate(side, t0, bid0, bars_of(c), costs, plan, bar_minutes=BM)
    moves = {h: cf.directional_move(side, t0, bid0, bars_of(c), costs, h, BM) for h in H}
    return ev, moves


per_agent = defaultdict(lambda: {"decisions": Counter(), "invalid": 0, "errors": 0, "trades": [],
                                 "direction": [], "holds": [], "calibration": [], "regimes": defaultdict(list)})
for c in cases:
    missed = cf.missed_opportunities(shadow._time(c["t0"]), float(c["bid0"]), bars_of(c), costs,
                                     float(c["atr"]), bar_minutes=BM)
    for a in c["answers"]:
        key = f"V1:{a['key']}" if a["kind"] == "v1" else f"V2:{a['key']}({a['provider']})"
        agg = per_agent[key]
        if a["status"] != "ok":
            agg["errors"] += 1
            agg["decisions"]["FAILED"] += 1
            continue
        s = a["signal"]
        action = s.get("action")
        if a["kind"] == "v2":
            sig = {**s, "role": a["key"]}
            problems = prompts_v2.validate(sig, reference_bid=float(c["bid0"]), spread=costs.spread)
            if problems:
                agg["invalid"] += 1
                agg["decisions"]["INVALID"] += 1
                continue
            if action == "HOLD":
                agg["decisions"]["HOLD"] += 1
                agg["holds"].append(missed)
                continue
            filled = shadow._fill(sig, shadow._time(c["t0"]), float(c["bid0"]), bars_of(c), costs.spread)
            if filled is None:
                agg["decisions"]["NOT_TRIGGERED"] += 1
                agg["holds"].append(missed)
                continue
            t1, b1 = filled
            price = b1 + costs.spread if action == "BUY" else b1
            plan = cf.Plan(stop=abs(price - float(sig["invalidation"])), target=abs(float(sig["target"]) - price))
            ev, moves = score_call(c, action, plan, t1, b1)
        else:
            if action not in ("BUY", "SELL"):
                agg["decisions"]["HOLD"] += 1
                agg["holds"].append(missed)
                continue
            risk = s.get("risk") or {}
            sl, tp = float(risk.get("stop_loss_pips") or 0), float(risk.get("take_profit_pips") or 0)
            if sl <= 0:
                agg["invalid"] += 1
                agg["decisions"]["INVALID"] += 1
                continue
            ev, moves = score_call(c, action, cf.Plan(stop=sl * pip, target=tp * pip if tp > 0 else None))
        agg["decisions"][action] += 1
        agg["trades"].append(ev.horizons)
        agg["direction"].append(moves)
        agg["regimes"][c["regime"]].append(ev.at(60).net_r)
        nets = {h.horizon: h.net_r for h in ev.horizons}
        if s.get("confidence") is not None:
            agg["calibration"].append((float(s["confidence"]), nets))

agents = {}
for key, agg in sorted(per_agent.items()):
    total = sum(agg["decisions"].values())
    agents[key] = {
        "decisions": dict(agg["decisions"]),
        "hold_rate": round((agg["decisions"]["HOLD"] + agg["decisions"]["NOT_TRIGGERED"]) / total, 4) if total else None,
        "invalid": agg["invalid"], "errors": agg["errors"],
        "trades_by_horizon": shadow._by_horizon(agg["trades"]),
        "directional_accuracy": shadow._accuracy(agg["direction"]),
        "holds": shadow._hold_summary(agg["holds"]),
        "calibration": shadow._calibration(agg["calibration"]),
        "net_r_60_by_regime": {r: round(sum(v for v in vs if v is not None) / len(vs), 4)
                               for r, vs in agg["regimes"].items() if vs},
    }

answers = [a for r in out["results"] for a in r["answers"]]
report = {
    "schema": "techi-a7-exp1-results/1",
    "authorization_ref": inp["authorization_ref"],
    "input_sha256": hashlib.sha256((X / "experiment_input.json").read_bytes()).hexdigest(),
    "mask": inp["mask"], "prompt_set_v2": inp["prompt_set_v2"], "prompt_fingerprint_v2": inp["prompt_fingerprint_v2"],
    "v1_prompt_versions": out.get("v1_prompt_versions"), "v1_models": out.get("v1_models"),
    "fusion_config_sha256": fusion_sha,
    "calls": out["calls"], "spent_usd": out["spent_usd"], "stopped": out.get("stopped"),
    "cost_by_arm": {k: round(sum(a["cost_usd"] for a in answers if a["kind"] == k), 4) for k in ("v1", "v2")},
    "errors": Counter(f"{a['kind']}:{a['key']}" for a in answers if a["status"] != "ok"),
    "fusion": {k: fusion_report["summary"][k] for k in ("A", "B")},
    "fusion_delta_avg_net_r_b_minus_a": fusion_report["delta_avg_net_r_b_minus_a"],
    "fusion_per_case": fusion_report["per_case"],
    "agents": agents,
    "restrictions": {"independent_validation": False, "prompt_tuning": False, "learning": False},
    "caveats": ["20 scenarios: directional, not statistically significant",
                "seen in-sample data (factory span); never independent validation",
                "M5 bars: no forming bar in snapshots; coarser stop/target ordering (stop-first)",
                "masked calendar and price level; R is scale-invariant"],
}
(X / "results" / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True, default=str))
print(hashlib.sha256((X / "results" / "results.json").read_bytes()).hexdigest())
