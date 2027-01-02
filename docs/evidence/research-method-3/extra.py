"""After the plan (not frozen beforehand, found by the code review): few trades, hidden losses, PAPER check, one-sided cut. Invented returns. extra.py <part>"""
import json, math, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, sim_v3 as s
from maq_api.research import confirmatory as gc
L, LH, R = s.ROUTES["P"], s.ROUTES["HP"], s.ROOT
def rule(x, looks, useful, k=2, need=100, stress=0.0):
    a = gc.alpha_for_family(k); out = np.zeros(len(x), int)
    for sh, T in zip(s.shares(len(looks)), looks):
        mean, p = s.hac_p(x[:, :T]); op = (out == 0) & ((x[:, :T] != 0).sum(1) >= need)
        no = op & (p(useful, -1) <= .05 * sh); go = op & ~no & (p(0., 1) <= a * sh) & (mean >= useful) & (mean > stress); out[no], out[go] = -1, 1
    return {"GO": s.rate((out == 1).sum(), len(x)), "NO_GO": s.rate((out == -1).sum(), len(x))}
def sparse(rng, W, T, active, sharpe):
    x = s.unit(rng, W, T)[:, 0] * (rng.random((W, T)) < active) / math.sqrt(active); return x + (x != 0) * sharpe / R / active
part = sys.argv[1]; rng = np.random.default_rng([20270104, sum(map(ord, part))]); out = {}; W = 20000
if part == "sparse":
    for act in (.25, .5):
        for S in (0., .5, 2.): x = sparse(rng, W if S < 1 else 4000, 894, act, S); out[f"active_{act}_sharpe_{S}"] = {"new_days": rule(x[:, :504], L, .5 / R), "with_history": rule(x, LH, .5 / R)}
elif part == "skew":
    for name, pr, big in (("rare_winner_1_in_200", 1 / 200, 10.), ("rare_winner_1_in_50_daily_small_loss", 1 / 50, 10.), ("rare_loss_1_in_100", 1 / 100, -12.), ("rare_loss_1_in_20", 1 / 20, -3.)):
        hit = rng.random((W, 894)) < pr
        if name == "rare_winner_1_in_200": x = hit * big; true = pr * big; useful = true * .6
        else:
            small = .1 * rng.standard_normal((W, 894)) + (-pr * big) / (1 - pr); x = np.where(hit, big, small); true = 0.; useful = .01
        out[name] = {"true_mean": true, "useful": useful, "new_days": rule(x[:, :504], L, useful), "with_history": rule(x, LH, useful), "new_days_without_minimum": rule(x[:, :504], L, useful, need=0)}
elif part == "paper":
    for T in (40, 126):
        for S in (0., 1., 1.5, 2.):
            x = s.unit(rng, W, T)[:, 0] + S / R; mean, p = s.hac_p(x); out[f"{T}_sessions_sharpe_{S}"] = s.rate(((mean > 0) & (p(.5 / R, -1) > .05)).sum(), W)
elif part == "cut":
    n = 4490; t = 252; se = 1 / math.sqrt(t); bar = lambda tau2: (s.expected_max_sharpe(4681, tau2 + 1 / 1444) + 1.6448536 / math.sqrt(1443)) * R
    r = []
    for _ in range(200): x = rng.standard_normal(n) * math.sqrt(1.2784 ** 2 / 252 + 1 / t); y = x[x / se >= -2]; r.append([bar(max(0, v.var(ddof=1) - 1 / t)) for v in (x, y)] + [(x / se < -2).mean(), (x / se > 2).mean()])
    out["symmetric_spread_of_1.28"] = dict(zip(("bar_all", "bar_without_low_tail", "share_low", "share_high"), np.round(np.mean(r, 0), 3).tolist()))
json.dump(out, open(f"{W_ if (W_ := os.path.dirname(os.path.abspath(__file__))) else '.'}/extra_{part}.json", "w"), indent=1); print(part, json.dumps(out))
