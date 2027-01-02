"""Counts which gates failed in the first 270 factory runs, from the recorded results (read only, no price, no new run).

usage: python gates_first_270.py <folder with the campaign reports>   (the reports are an archive outside Git, docs/evidence/EVIDENCE_REGISTER.md)
"""

import collections
import hashlib
import json
import sys
from pathlib import Path

FILES = [f"campaign_{i}_results/campaign_results.json" for i in (1, 2, 4, 5)] + ["trial_v031_IC_001.json"]


def runs(node):
    if isinstance(node, dict):
        if isinstance(node.get("gates"), dict) and "G4_dsr" in node["gates"]:
            yield node["gates"]
        for value in node.values():
            yield from runs(value)
    elif isinstance(node, list):
        for value in node:
            yield from runs(value)


root, together, single, sources = Path(sys.argv[1]), collections.Counter(), collections.Counter(), {}
for name in FILES:
    raw = (root / name).read_bytes()
    found = list(runs(json.loads(raw)))
    sources[name] = {"sha256": hashlib.sha256(raw).hexdigest(), "runs": len(found)}
    for gates in found:
        failed = sorted(k[:2] for k, ok in gates.items() if ok is False)
        together["+".join(failed) or "none"] += 1
        single.update(failed)
print(json.dumps({"runs": sum(together.values()), "failed_gate": dict(sorted(single.items())),
                  "failed_together": dict(together.most_common()), "only_g4": together["G4"], "sources": sources}, indent=1))  # fmt: skip
