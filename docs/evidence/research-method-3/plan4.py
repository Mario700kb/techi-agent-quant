"""PLAN_4.md. Invented returns. plan4.py A <strategy> <ratio> | B <c> <worlds> <seed> | start"""
import json, math, os, sys
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
import numpy as np, sim_v3 as s
from maq_api.research import confirmatory as gc
U, ST = s.USEFUL / s.ROOT, s.STRESS / s.ROOT
def rule(x, active, looks, sd=None, worst=None):
    a = gc.alpha_for_family(2); out = np.zeros(len(x), int)
    for sh, T in zip(s.shares(len(looks)), looks):
        v = x[:, :T]; mean, p = s.hac_p(v); op = (out == 0) & (active[:, :T].sum(1) >= 100)
        k = 1 if sd is None else sd[:, 0]  # useful effect and stress in spreads of the strategy
        no = op & (p(U * k, -1) <= .05 * sh); go = op & ~no & (p(0., 1) <= a * sh) & (mean >= U * k) & (mean > ST * k)
        if worst is not None: go &= v.min(1) >= -worst
        out[no], out[go] = -1, 1
    return (out == 1).sum(), (out == -1).sum()
EL, EL2 = .95 + .05 * 1.25, .95 + .05 * (1.5 ** 3 - 1) / 1.5
KIND = {"daily": (1.0, 1.5, 1), "sparse": (.4, 2.0, 1), "three": (1.0, 1.0, 3)}
def moments(kind, p):
    act, b, n = KIND[kind]; m = m2 = 0.0
    for w in range(n): q = p ** w * (1 - p); m += q * (w * b - EL); m2 += q * (w * w * b * b - 2 * w * b * EL + EL2)
    m += p ** n * n * b; m2 += p ** n * (n * b) ** 2; return act * m, math.sqrt(act * m2 - (act * m) ** 2)
def win(kind, ratio):
    lo, hi = .05, .95
    for _ in range(80):
        p = (lo + hi) / 2; m, sd = moments(kind, p); lo, hi = (p, hi) if m / sd * s.ROOT < ratio else (lo, p)
    return p
def draw(rng, kind, p, w, t):
    act, b, n = KIND[kind]; on = rng.random((w, t)) < act; x = np.zeros((w, t)); alive = on.copy()
    for _ in range(n):
        won = rng.random((w, t)) < p; loss = np.where(rng.random((w, t)) < .05, 1 + .5 * rng.random((w, t)), 1.0)
        x += alive * np.where(won, b, -loss); alive &= won
    return x, on
if __name__ == "__main__":
    part = sys.argv[1]; r = {}; b = 2000
    if part == "A":
        kind, ratio = sys.argv[2], float(sys.argv[3]); rng = np.random.default_rng([20270107, list(KIND).index(kind), int(ratio * 10)]); W = 40000 if ratio == 0 else 4000
        p = win(kind, ratio); n = {k: [0, 0] for k in s.ROUTES}; ref = 0; sd = moments(kind, p)[1]
        for _ in range(W // b):
            e, _on = draw(rng, kind, p, b, s.EXPL); ref += (1.5 > 2 * e.std(1, ddof=1)).sum(); x, on = draw(rng, kind, p, b, 894); k = np.full((b, 1), sd)
            for route, L in s.ROUTES.items(): g, no = rule(x[:, :L[-1]], on[:, :L[-1]], L, k, 1.5); n[route][0] += int(g); n[route][1] += int(no)
        r = {"win_rate": round(p, 4), "worst_session_in_spreads": round(1.5 / sd, 3), "refused_at_start": s.rate(ref, W), **{k: {"GO": s.rate(v[0], W), "NO_GO": s.rate(v[1], W)} for k, v in n.items()}}; name = f"A_{kind}_{ratio:g}"
    elif part == "B":
        c, W, seed = float(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]); rng = np.random.default_rng([20270108, int(c * 10), seed]); name = f"B_{c:g}_{seed}"
        for act in (1.0, .25):
            lo, hi = 1e-9, act - 1e-9  # gain c at frequency p, loss g on the other active sessions: mean U, spread 1
            for _ in range(80):
                p = (lo + hi) / 2; g = (p * c - U) / (act - p); lo, hi = (p, hi) if p * c * c + (act - p) * g * g < 1 + U * U or g < 0 else (lo, p)
            n = {k: 0 for k in s.ROUTES}
            for _ in range(W // b):
                u = rng.random((b, 894)); x = np.where(u < p, c, np.where(u < act, -g, 0.0))
                for k, L in s.ROUTES.items(): n[k] += int(rule(x[:, :L[-1]], u[:, :L[-1]] < act, L)[1])
            for k in n: r[f"{k}_active_{act}"] = s.rate(n[k], W) | {"gain_frequency": round(p, 4), "loss": round(g, 4)}
        r["limit"] = .05 + 2 * (.05 * .95 / W) ** .5; r["ok"] = all(v["rate"] <= r["limit"] for v in r.values() if isinstance(v, dict))
    else:
        rng = np.random.default_rng(20270109); x = np.concatenate([s.unit(rng, 500, s.EXPL)[:, 0] + 1.5 / s.ROOT for _ in range(8)]); name = "start"
        r = {"plan_1_returns_with_an_explored_loss_beyond_2_spreads": s.rate((x.min(1) < -2 * x.std(1, ddof=1)).sum(), len(x))}
    json.dump(r, open(f"{D}/plan4_{name}.json", "w"), indent=1); print(name, json.dumps(r))
