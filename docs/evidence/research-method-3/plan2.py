"""PLAN_2.md. Invented returns. plan2.py <case>"""
import json, os, sys
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
import numpy as np, sim_v3 as s
from maq_api.research import confirmatory as gc
def rule(x, looks, useful, guard):
    a = gc.alpha_for_family(2); out = np.zeros(len(x), int)
    for sh, T in zip(s.shares(len(looks)), looks):
        v = x[:, :T].astype(float); mean, p = s.hac_p(v); op = (out == 0) & ((v != 0).sum(1) >= 100); d = v - mean[:, None]; sk = (d ** 3).mean(1) / (d * d).mean(1) ** 1.5
        no = op & (p(useful, -1) <= .05 * sh); go = op & (p(0., 1) <= a * sh) & (mean >= useful)
        if guard: no &= sk <= 2; go &= sk >= -2
        go &= ~no; out[no], out[go] = -1, 1
    return {"GO": s.rate((out == 1).sum(), len(x)), "NO_GO": s.rate((out == -1).sum(), len(x))}
CASES = {"loss_12_in_100": (1 / 100, -12., 0., .01), "loss_3_in_20": (1 / 20, -3., 0., .01), "loss_24_in_200": (1 / 200, -24., 0., .01), "win_10_in_50": (1 / 50, 10., .05, .05)}
if __name__ == "__main__":
    c = sys.argv[1]; rng = np.random.default_rng([20270105, sum(map(ord, c))]); W = 20000
    if c in CASES:
        pr, big, mean, useful = CASES[c]; hit = rng.random((W, 894)) < pr; x = np.where(hit, big, .1 * rng.standard_normal((W, 894)) + (mean - pr * big) / (1 - pr))
    else: x = s.unit(rng, W, 894)[:, 0] + float(c) / s.ROOT; useful = s.USEFUL / s.ROOT
    r = {f"{route}_{'guard' if g else 'plan1'}": rule(x[:, :L[-1]], L, useful, g) for route, L in s.ROUTES.items() for g in (0, 1)}
    json.dump(r, open(f"{D}/plan2_{c}.json", "w"), indent=1); print(c, {k: (v["GO"]["rate"], v["NO_GO"]["rate"]) for k, v in r.items()})
