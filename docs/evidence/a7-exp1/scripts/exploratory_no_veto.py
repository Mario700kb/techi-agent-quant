"""EXPLORATORY ONLY (not evidence, not for tuning): arm B with the risk-role veto removed."""
import json, sys
from pathlib import Path
from maq_api.intelligence import shadow
X, ROOT = Path(sys.argv[1]), sys.argv[2]
inp = json.loads((X / "experiment_input.json").read_text()); out = json.loads((X / "results/runner_output.json").read_text())
scoring = {s["id"]: s for s in json.loads((X / "data/scoring.json").read_text())["scenarios"]}
pip = float(inp["scenarios"][0]["snapshot"]["stop_units"]["pip_size"])
cases = []
for r in out["results"]:
    v1 = [a["signal"] for a in r["answers"] if a["kind"] == "v1" and a["status"] == "ok"]
    v2 = [{**a["signal"], "role": a["key"]} for a in r["answers"] if a["kind"] == "v2" and a["status"] == "ok" and a["key"] != "risk"]
    cases.append({**scoring[r["id"]], "current": v1, "v2": v2})
fuse, sha = shadow.live_fusion(ROOT, f"{ROOT}/config/fusion_config.yaml")
rep = shadow.shadow_compare({"source": "synthetic", "pip_size": pip, "bar_minutes": 5, "costs": inp["costs"], "cases": cases}, fuse, fusion_sha256=sha)
b = rep["summary"]["B"]
res = {"label": "EXPLORATORY: risk veto removed after seeing results; not evidence, not for tuning",
       "decisions": b["decisions"], "hold_reasons": b["hold_reasons"],
       "by_horizon": {h: {"n": b["trades"][h]["evaluated"], "win": b["trades"][h]["win_rate"], "avg_net_r": b["trades"][h]["avg_net_r"],
                          "dir": f'{b["directional_accuracy"][h]["right"]}/{b["directional_accuracy"][h]["calls"]}',
                          "missed": f'{b["holds"][h]["missed"]}/{b["holds"][h]["measurable"]}'} for h in ("5","15","30","60","120","240")}}
(X / "results/exploratory_no_veto.json").write_text(json.dumps(res, indent=2))
print(json.dumps(res, indent=1))
