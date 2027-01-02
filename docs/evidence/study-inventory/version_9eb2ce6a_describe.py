"""Describes the recorded trades of version 9eb2ce6a from the saved answer of ``version_9eb2ce6a_read.py`` (local file, not in Git: it holds fills).
Existing diagnostics only (``techi-market-adjusted/1`` and the recorded benchmarks). No bar, no quote, no new random strategy, no gate. Prints aggregates.

usage: python version_9eb2ce6a_describe.py <look.json>"""

import hashlib
import json
import math
import statistics as st
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from maq_api.research import directional, qualification

NAME = {"94e2c74e": "base", "36e58de1": "swap_stress", "08f692a8": "combined_stress"}


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def trade(t):
    def n(k):
        return float(t[k] or 0)

    risk = abs(n("entry_price") - n("stop")) * n("volume") * 100
    return {"side": t["side"], "year": str(when(t["entry_time"]).year), "hours": (when(t["exit_time"]) - when(t["entry_time"])).total_seconds() / 3600,
            "net": n("net"), "r": n("net") / risk, "gross_r": n("gross") / risk, "night": "over a night" if n("swap") else "same day", "exit": t["exit_reason"]}  # fmt: skip


def group(rows):
    r, net = [x["r"] for x in rows], [x["net"] for x in rows]
    won, lost = sum(v for v in net if v > 0), -sum(v for v in net if v < 0)
    return {"trades": len(rows), "net_usd": round(sum(net)), "mean_r": round(st.mean(r), 3), "error_r": round(st.stdev(r) / math.sqrt(len(r)), 3) if len(r) > 1 else None,
            "mean_r_before_commission_and_swap": round(st.mean(x["gross_r"] for x in rows), 3), "profit_factor": round(won / lost, 2) if lost else None,
            "won": round(sum(v > 0 for v in net) / len(net), 3), "median_hours": st.median(x["hours"] for x in rows)}  # fmt: skip


def by(rows, key):
    parts = defaultdict(list)
    for x in rows:
        parts[x[key]].append(x)
    return {k: group(v) for k, v in sorted(parts.items())}


raw = Path(sys.argv[1]).read_bytes()
look, out = json.loads(raw), {}
for run in look["runs"]:
    rows, m = [trade(t) for t in run["trade_list"]], run["metrics"]
    bench, v2, own = m["benchmark"], m["benchmark_v2"], m["development_diagnostics"]["trades"]
    view = directional.from_fills(run["trade_list"], benchmark_median=bench["median"], bar_minutes=60)
    doc = {"window": [run["window_start"][:10], run["window_end"][:10]], "whole": group(rows), "max_drawdown_usd": round(m["max_drawdown"]),
           "gates": qualification.gates({"metrics": m, "trades": run["trades"], "net": run["net"]}), "by_side": by(rows, "side"),
           "random_strategies": {"median": round(bench["median"]), "p95": round(bench["p95"]), "rank": own["benchmark"]["percentile_rank"],
                                 **{k: {"median": round(v2[k]["median"]), "p95": round(v2[k]["p95"]), "above_p95": v2[k]["strategy_above_p95"]}
                                    for k in ("risk_matched", "independent_side_hold", "bracketed")}},
           "chance_spread_of_the_net_usd": round(st.stdev(x["net"] for x in rows) * math.sqrt(len(rows))),
           "market_own_move": {"share_of_gross": view["whole"]["market_share_of_gross"], "net_without_it": round(view["whole"]["net_without_market"]),
                               "by_side": {k: round(v["net_without_market"]) for k, v in view["by_side"].items()}},
           "smallest_visible_r": round(own["power"]["mde_r"]["value"], 2), "sd_r": round(own["power"]["sd_r"], 2),
           "time_in_market": own["exposure"]["time_in_market"]["value"], "net_without_best_5": round(own["concentration"]["sensitivity"]["net_without_best_5_trades"])}  # fmt: skip
    if NAME[run["cost_model_sha256"][:8]] == "base":
        r, h = sorted(x["r"] for x in rows), sorted(x["hours"] for x in rows)
        doc |= {"by_night": by(rows, "night"), "by_exit": by(rows, "exit"), "by_year": by(rows, "year"), "largest_r": [round(v, 1) for v in r[-5:]],
                "r_quantiles": {str(q): round(r[int(q * len(r))], 2) for q in (0.05, 0.25, 0.5, 0.75, 0.9, 0.95)},
                "hours": {"median": st.median(h), "p90": h[int(0.9 * len(h))], "max": h[-1]}}  # fmt: skip
    out.setdefault("2019-2020" if run["window_start"] < "2022" else "2024-2025", {})[NAME[run["cost_model_sha256"][:8]]] = doc
counters = look["campaign"]["population"]["ledger"]["counters"]
print(json.dumps({"format": "techi-version-diagnostic/1", "version": look["version"], "read_at": look["read_at"], "source_sha256": hashlib.sha256(raw).hexdigest(),
                  "campaign": {"key": "rc-0053", **{k: counters[k] for k in ("screened", "finalists", "formally_evaluated")}}, "periods": out}, indent=1))  # fmt: skip
