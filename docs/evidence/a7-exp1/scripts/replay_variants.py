"""Zero-call replay of EXP1 cached answers through deterministic fusion variants (diagnostic only)."""
import json, sys
from pathlib import Path
from maq_api.intelligence import shadow
X, ROOT = Path(sys.argv[1]), sys.argv[2]
inp = json.loads((X / "experiment_input.json").read_text()); out = json.loads((X / "results/runner_output.json").read_text())
scoring = {s["id"]: s for s in json.loads((X / "data/scoring.json").read_text())["scenarios"]}
snaps = {s["id"]: s["snapshot"] for s in inp["scenarios"]}
cases = []
for r in out["results"]:
    v1 = [a["signal"] for a in r["answers"] if a["kind"] == "v1" and a["status"] == "ok"]
    v2 = [{**a["signal"], "role": a["key"]} for a in r["answers"] if a["kind"] == "v2" and a["status"] == "ok"]
    cases.append({**scoring[r["id"]], "current": v1, "v2": v2, "snapshot": snaps[r["id"]]})
pip = float(next(iter(snaps.values()))["stop_units"]["pip_size"])
ds = {"source": "synthetic", "pip_size": pip, "bar_minutes": 5, "costs": inp["costs"], "cases": cases}
rep = shadow.replay_variants(ds, ROOT, f"{ROOT}/config/fusion_config.yaml")
rep["label"] = "EXP1 cached answers, ENGINEERING DIAGNOSTIC: not validation, not tuning evidence, n=20"
keep = {}
for name, v in rep["variants"].items():
    keep[name] = {"decisions": v["decisions"], "trade_rate": v["trade_rate"], "hold_reasons": v["hold_reasons"],
                  "outside_live_bounds": v.get("outside_live_bounds", False),
                  "by_horizon": {h: {"trades": v["trades"][h]["evaluated"], "avg_net_r": v["trades"][h]["avg_net_r"],
                                     "win_rate": v["trades"][h]["win_rate"], "missed": v["holds"][h]["missed"],
                                     "direction_rate": v["directional_accuracy"][h]["rate"]} for h in ("15", "60", "240")}}
rep["variants"] = keep
(X / "results/fusion_variants.json").write_text(json.dumps(rep, indent=2, sort_keys=True))
for name, v in keep.items():
    print(f"{name:28s} dec={v['decisions']} 60m={v['by_horizon']['60']} kinds={v['hold_reasons']}")
