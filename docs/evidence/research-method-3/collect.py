import json, glob, math, collections, os
W = os.path.dirname(os.path.abspath(__file__)); A = {k: 0.05 * 6 / math.pi ** 2 / k ** 2 for k in range(1, 14)}
se = lambda p, n: math.sqrt(max(p * (1 - p), 1 / n) / n); R = collections.defaultdict(list)
for f in glob.glob(W + "/out/*.json"):
    d = json.load(open(f)); R[d["part"].split("@")[0]].append(d["result"])
def merge(v):
    n = sum(x["worlds"] for x in v); f = lambda g: sum(g(x) * x["worlds"] for x in v) / n
    r = {"worlds": n} | {k: round(f(lambda x: x[k]["rate"]), 5) for k in ("naive", "g4_measured", "g4_chance")} | {k: round(f(lambda x: x[k]), 3) for k in ("explored_sharpe", "true_sharpe_confirmation")}
    for route in ("P", "HP"):
        r[route] = {k: round(f(lambda x: x[route][k]["rate"]), 5) for k in ("GO", "NO_GO", "INCONCLUSIVE", "g4c_same_last_day")} | {"mean_sessions": round(f(lambda x: x[route]["mean_sessions"]), 1)}
    return r
S = {k: merge(v) for k, v in sorted(R.items()) if k[0].isdigit()}; out = {"scenarios": S, "levels": {"a2": A[2], "programme_2_to_13": sum(A[k] for k in range(2, 14))}}
P = {}
for ar in ("0.0", "0.1"):
    v = [x for k, r in R.items() if k.startswith(f"prog_{ar}_") for x in r]; n = sum(x["worlds"] for x in v); P[ar] = {"worlds": n, "any_false": sum(x["any_false"] for x in v) / n, "se": se(sum(x["any_false"] for x in v) / n, n), "by_claim": [sum(x["false_by_claim"][i] for x in v) for i in range(12)]}
M = [x for k, r in R.items() if k.startswith("misuse") for x in r]; n = sum(x["worlds"] for x in M); mis = {k: round(sum(x[k]["rate"] * x["worlds"] for x in M) / n, 5) for k in M[0] if k != "worlds"}
out |= {"programme": P, "misuse": {"worlds": n, **mis}}
B = out["levels"]["programme_2_to_13"]; c = {}
c["C1"] = {ar: {"rate": p["any_false"], "limit": B + 2 * se(B, p["worlds"]), "ok": p["any_false"] <= B + 2 * se(B, p["worlds"])} for ar, p in P.items()}
nul = ["1_none", "8a_edge_gone", "8b_volatility_doubles", "9_ar0.1_none", "9_ar0.3_none", "10_overfit_500", "14_cost_1.0"]
c["C2"] = {f"{s} {r}": {"rate": S[s][r]["GO"], "ok": S[s][r]["GO"] <= A[2] + 2 * se(A[2], S[s]["worlds"])} for s in nul for r in ("P", "HP")}; c["C2_limit"] = A[2] + 2 * se(A[2], 20000)
c["C3"] = {f"{s} {r}": {"rate": S[s][r]["NO_GO"], "ok": S[s][r]["NO_GO"] <= .05 + 2 * se(.05, S[s]["worlds"])} for s in ("3_sharpe_0.5", "4_sharpe_1.0", "5_sharpe_1.5", "6_sharpe_2.0", "9_ar0.1_sharpe_1.5", "14_cost_0", "14_cost_0.5") for r in ("P", "HP")}
c["C4"] = {f"{s} {r}": {"loss": round(S[s][r]["g4c_same_last_day"] - S[s][r]["GO"], 4), "ok": S[s][r]["g4c_same_last_day"] - S[s][r]["GO"] <= .07} for s in ("5_sharpe_1.5", "6_sharpe_2.0") for r in ("P", "HP")}
c["C5"] = {"reuse_programme": mis["12_reuse_programme"], "peek": mis["13_look_every_5_sessions"], "ok": mis["12_reuse_programme"] > B + 2 * se(B, n) and mis["13_look_every_5_sessions"] > A[2] + 2 * se(A[2], n)}
out["criteria"] = c; json.dump(out, open(W + "/RESULTS.json", "w"), indent=1)
print(f"{'':27s} naive g4meas g4chan expl true |  P: GO  NOGO  INC  g4c  days | HP: GO NOGO INC g4c days")
for k, s in S.items(): print(f"{k:27s} {s['naive']:.3f} {s['g4_measured']:.4f} {s['g4_chance']:.4f} {s['explored_sharpe']:5.2f} {s['true_sharpe_confirmation']:5.2f} | " + " | ".join(f"{s[r]['GO']:.4f} {s[r]['NO_GO']:.3f} {s[r]['INCONCLUSIVE']:.3f} {s[r]['g4c_same_last_day']:.4f} {s[r]['mean_sessions']:.0f}" for r in ("P", "HP")))
print(json.dumps({k: out[k] for k in ("levels", "programme", "misuse")})); print(json.dumps(c, indent=0)[:6000])
