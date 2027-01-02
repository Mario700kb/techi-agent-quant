"""PLAN_3.md. Invented returns. plan3.py <c> <worlds> <seed>"""
import json, os, sys
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
import numpy as np, sim_v3 as s, plan2
c, W, seed = float(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]); rng = np.random.default_rng([20270106, int(c * 10), seed]); r = {}
for act in (1.0, 0.25):
    # all sessions together: spread 1, mean 0, loss c; among the active ones the gain balances the loss
    n = {k: 0 for k in s.ROUTES}
    for _ in range(W // 10000):
        q = 1 / (1 + c * c / act) if act < 1 else 1 / (1 + c * c)  # frequency among active sessions, see the check below
        # loss frequency p (of all) and gain g on the other active ones: p c = (act - p) g ; p c^2 + (act - p) g^2 = 1
        lo, hi = 1e-9, act - 1e-9
        for _i in range(80):
            p = (lo + hi) / 2; g = p * c / (act - p); lo, hi = (p, hi) if p * c * c + (act - p) * g * g < 1 else (lo, p)
        u = rng.random((10000, 894)); x = np.where(u < p, -c, np.where(u < act, g, 0.0))
        for k, L in s.ROUTES.items(): n[k] += round(plan2.rule(x[:, :L[-1]], L, .01, 0)["GO"]["rate"] * 10000)
    for k in n: r[f"{k}_active_{act}"] = s.rate(n[k], W) | {"loss_frequency": round(p, 4)}
lim = s.gc.alpha_for_family(2); lim += 2 * (lim * (1 - lim) / W) ** .5
r["limit"] = lim; r["ok"] = all(v["rate"] <= lim for k, v in r.items() if k[0] in "PH"); json.dump(r, open(f"{D}/plan3_{c:g}_{seed}.json", "w"), indent=1); print(c, seed, json.dumps(r))
