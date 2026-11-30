"""Draw the 20 scenarios (pre-registered, regime-stratified), build identical masked snapshots."""
import hashlib, json, sys
from datetime import timedelta
from maq_api.intelligence import experiment as E, prompts_v2
X = sys.argv[1]
auth = json.load(open(f"{X}/authorization.json"))
data = json.load(open(f"{X}/data/xauusd_m5_2025-01-02_2025-09-25.json"))
base = E.mask(E.load_m1(data["rows"]))
m15 = E.aggregate(base, 15, 5)
picked = E.select_stratified(m15, base, 5)
costs = {k: round(v * E.MASK_SCALE, 6) for k, v in auth["costs_predeclared"].items() if k in ("spread", "slippage", "commission")}
spec = {"digits": 2, "point": 0.01}
scenarios, scoring = [], []
for n, (t0, regime) in enumerate(picked, 1):
    snap = E.build_snapshot("XAUUSD", t0, base, m15, base, costs["spread"], spec, base_minutes=5)
    # no future data: every bar in the snapshot closed at or before t0
    assert max(r["time"] for r in snap["rates"]) < snap["timestamp"]
    assert all(b["time"] < snap["timestamp"] for b in snap.get("recent_m5") or [])
    assert snap["tick"]["time"] <= snap["timestamp"]
    sid = f"S{n:02d}"
    scenarios.append({"id": sid, "regime": regime, "t0": snap["timestamp"], "snapshot": snap,
                      "snapshot_sha256": E.snapshot_sha256(snap)})
    fwd = [b for b in base if t0 <= b.time < t0 + timedelta(minutes=E.FORWARD_MINUTES)]
    scoring.append({"id": sid, "regime": regime, "instrument": "XAUUSD", "t0": snap["timestamp"],
                    "bid0": snap["tick"]["bid"], "spread": costs["spread"], "atr": snap["levels"]["atr14"],
                    "bars": [[b.time.isoformat(), b.open, b.high, b.low, b.close] for b in fwd]})
v2 = {r: {"system_prompt": prompts_v2.system_prompt(r), "schema": prompts_v2.output_schema(r)} for r in prompts_v2.ROLES}
experiment = {"schema": E.EXPERIMENT_SCHEMA, "authorization_ref": auth["ref"], "mask": {"weeks": E.MASK_WEEKS, "scale": E.MASK_SCALE},
              "prompt_set_v2": prompts_v2.PROMPT_SET, "prompt_fingerprint_v2": prompts_v2.fingerprint(),
              "role_models": E.ROLE_MODELS, "v2": v2, "costs": costs, "scenarios": scenarios}
open(f"{X}/experiment_input.json", "w").write(json.dumps(experiment, sort_keys=True))
open(f"{X}/data/scoring.json", "w").write(json.dumps({"scenarios": scoring, "costs": costs}, sort_keys=True))
from collections import Counter
print(json.dumps({"scenarios": len(scenarios), "regimes": Counter(s["regime"] for s in scenarios),
                  "first": scenarios[0]["t0"], "last": scenarios[-1]["t0"], "costs_masked": costs,
                  "input_sha256": hashlib.sha256(open(f"{X}/experiment_input.json","rb").read()).hexdigest(),
                  "snapshot_bytes_avg": sum(len(json.dumps(s["snapshot"])) for s in scenarios) // len(scenarios)}))
