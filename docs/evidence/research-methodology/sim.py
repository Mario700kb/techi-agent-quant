"""Synthetic test of research rules (SIM_PLAN.md). Invented returns only. Usage: sim.py <part> <out.json>"""
import json, math, sys, time
import numpy as np
from statistics import NormalDist
from maq_api.research import confirmatory as gc
from maq_markets.backtest.metrics import expected_max_sharpe
ND = NormalDist(); Y = 252; N_TR = 4814; WARM = 60
SEED = 20270102
_ppf = np.vectorize(ND.inv_cdf)
def zcrit(a): return ND.inv_cdf(1 - a)

def noise(rng, worlds, days, m=1, rho=0.7, ar=0.0):
    """unit-variance daily returns (worlds, m, days): t4, GARCH-like volatility shared by the variants"""
    def t4(shape):
        return (rng.standard_normal(shape) / np.sqrt(rng.chisquare(4, shape) / 4) / math.sqrt(2)).astype(np.float32)
    n = days + WARM
    e = math.sqrt(rho) * t4((worlds, 1, n)) + math.sqrt(1 - rho) * t4((worlds, m, n)) if m > 1 else t4((worlds, 1, n))
    shock = np.clip(t4((worlds, n)) ** 2, 0, 25)
    h = np.ones(worlds, np.float32); vol = np.empty((worlds, n), np.float32)
    for i in range(n):
        vol[:, i] = np.sqrt(h); h = 0.03 + 0.90 * h + 0.07 * h * shock[:, i]
    x = e * vol[:, None, :]
    if ar:
        for i in range(1, n): x[:, :, i] += ar * x[:, :, i - 1]
    return x[:, :, WARM:]

SD = {}
def scaled(rng, worlds, days, m, s, ar=0.0, rho=0.7):
    """s = true yearly Sharpe (scalar or per variant); the scale is the population's standard deviation"""
    if ar not in SD:
        SD[ar] = float(noise(np.random.default_rng(1), 4000, 1260, 1, ar=ar).std())
    x = noise(rng, worlds, days, m, rho, ar) / SD[ar]
    return x + np.asarray(s, np.float32).reshape(-1)[None, :, None] / math.sqrt(Y)

GRID = np.linspace(-9, 9, 3601); TAB = {}
def t_to_z(t, df):
    if df not in TAB:
        TAB[df] = np.array([min(1 - 1e-15, max(1e-300, gc.student_sf(float(g), df))) for g in GRID])
    p = np.exp(np.interp(t, GRID, np.log(TAB[df])))
    return p
def block_p(x, size=10):
    """one-sided p of mean > 0 from t of 10-day block means"""
    n = x.shape[-1] // size; b = x[..., -n * size:].reshape(*x.shape[:-1], n, size).mean(-1)
    return t_to_z(b.mean(-1) / (b.std(-1, ddof=1) / math.sqrt(n)), n - 1)
def z_of(p): return -_ppf(np.clip(p, 1e-15, 1 - 1e-15))
def dsr(x, n, tau2=0.0):
    """G4 as in trial_ledger._dsr; tau2 = true spread of DAILY Sharpe ratios"""
    d = x.shape[-1]; m = x.mean(-1); sd = x.std(-1, ddof=1); sr = m / sd; c = (x - m[..., None]) / sd[..., None]
    sk = (c ** 3).mean(-1); ku = (c ** 4).mean(-1); bar = expected_max_sharpe(n, tau2 + 1 / d)
    den = np.maximum(1e-9, 1 - sk * sr + (ku - 1) / 4 * sr * sr)
    return (sr - bar) * math.sqrt(d - 1) / np.sqrt(den) >= 1.6448536
def rate(k, n): p = k / n; return {"rate": round(p, 5), "se": round(math.sqrt(max(p * (1 - p), 1 / n) / n), 5), "worlds": int(n)}

def e1():
    rng = np.random.default_rng(SEED + 1); out = {}
    bar = expected_max_sharpe(N_TR, 1.0); need = bar + 1.6448536; bon = zcrit(0.05 / N_TR)
    out["standard_errors"] = {"expected_max": round(bar, 3), "dsr_pass": round(need, 3), "bonferroni_5pct": round(bon, 3)}
    for r in (0.0, 0.5, 0.9):
        W = 20000; k = kb = 0
        for _ in range(W // 500):
            z = math.sqrt(1 - r) * rng.standard_normal((500, N_TR), np.float32).max(1) + math.sqrt(r) * rng.standard_normal(500)
            k += (z >= need).sum(); kb += (z >= bon).sum()
        out[f"programme_false_positive_corr_{r}"] = {"dsr": rate(k, W), "bonferroni": rate(kb, W)}
    out["exact_dsr_independent"] = 1 - (1 - (1 - ND.cdf(need))) ** N_TR
    out["sharpe_needed"] = {n: {p: round((c + ND.inv_cdf(p)) / math.sqrt(7.7), 2) for p in (0.5, 0.8)} for n, c in
                            (("dsr", need), ("bonferroni", bon), ("single_5pct", 1.6449))}
    # simulated pass rate on heavy tails with the real DSR formula
    out["dsr_pass_rate"] = {s: rate(int(sum(dsr(scaled(rng, 500, int(7.7 * Y), 1, s), N_TR).sum() for _ in range(8))), 4000)
                            for s in (1.0, 1.5, 2.0, 2.2, 2.5)}
    return out
def e2():
    out = {}; T = int(7.7 * Y)
    for tau in (0, 0.25, 0.5, 1.0):
        v = tau ** 2 / Y + 1 / T; b = expected_max_sharpe(N_TR, v)
        out[f"true_spread_{tau}"] = {"bar_yearly": round(b * math.sqrt(Y), 2), "observed_needed": round((b + 1.645 / math.sqrt(T)) * math.sqrt(Y), 2)}
    rng = np.random.default_rng(SEED + 2); base = rng.standard_normal(N_TR) / math.sqrt(T)
    for share in (0, .1, .3):  # losers only: the best of the pool is unchanged, the bar is not
        sr = base.copy(); k = int(share * N_TR); sr[:k] -= 2.0 / math.sqrt(Y)
        tau2 = max(0, sr.var(ddof=1) - 1 / T); b = expected_max_sharpe(N_TR, tau2 + 1 / T)
        out[f"losers_{share}_at_minus_2"] = {"observed_needed": round((b + 1.645 / math.sqrt(T)) * math.sqrt(Y), 2)}
    return out
def e3():
    return {y: round((1.6449 + .8416) / math.sqrt(y), 2) for y in (1.5, 3, 7.7, 20, 37.6)}

def ladder_batch(rng, w, s, ar, fwd, M=10):
    """s: list of M true Sharpe ratios"""
    d1 = scaled(rng, w, int(7.7 * Y), M, s, ar); p1 = block_p(d1); best = p1.argmin(1)
    A1 = dsr(np.take_along_axis(d1, best[:, None, None], 1)[:, 0], N_TR + M); naive1 = p1.min(1)
    sb = np.asarray(s)[best]
    d2 = scaled(rng, w, int((1.5 + fwd) * Y), 1, 0.0, ar)[:, 0] + (sb / math.sqrt(Y))[:, None].astype(np.float32)
    c = int(1.5 * Y); p2 = block_p(d2[:, :c]); p3 = block_p(d2[:, c:]); p23 = block_p(d2)
    z1 = z_of(np.minimum(1, naive1 * M)); z2, z3 = z_of(p2), z_of(p3)
    we = np.sqrt(np.array([7.7, 1.5, fwd]) / (9.2 + fwd)); zl = we[0] * z1 + we[1] * z2 + we[2] * z3
    return {"A": A1 & (p2 <= .05), "L": zl, "B": z_of(p23), "naive": naive1 <= .05, "d2": d2, "z2": z2}
LEV = {"first_family": gc.alpha_for_family(1), "third_family": gc.alpha_for_family(3), "one_of_ten": 0.005, "single_5pct": 0.05}
def e4(worlds0=20000, worldsp=4000):
    rng = np.random.default_rng(SEED + 4); out = {}
    cases = [("no_skill", [0.0] * 10, 0.0, worlds0), ("no_skill_ar0.1", [0.0] * 10, 0.1, worlds0)]
    for s in (0.5, 0.8, 1.0, 1.5, 2.0):
        cases.append((f"one_good_{s}", [s] + [0.0] * 9, 0.0, worldsp)); cases.append((f"family_{s}", [s] * 10, 0.0, worldsp))
    for fwd in (1.0, 2.0):
        for name, s, ar, W in cases:
            acc = {"A_current_bar_plus_confirmation": 0, "naive_best_of_10": 0}; b = 200
            for _ in range(W // b):
                r = ladder_batch(rng, b, s, ar, fwd)
                acc["A_current_bar_plus_confirmation"] += int(r["A"].sum()); acc["naive_best_of_10"] += int(r["naive"].sum())
                for l, a in LEV.items():
                    acc[f"ladder_{l}"] = acc.get(f"ladder_{l}", 0) + int((r["L"] >= zcrit(a)).sum())
                    # a guard: the untouched part alone must point the right way
                    acc[f"ladder_guard_{l}"] = acc.get(f"ladder_guard_{l}", 0) + int(((r["L"] >= zcrit(a)) & (r["B"] >= zcrit(.10))).sum())
                    acc[f"split_{l}"] = acc.get(f"split_{l}", 0) + int((r["B"] >= zcrit(a)).sum())
                if _ < 5 and W == worldsp:
                    g = sum(gc.decide(list(map(float, q)), n_conf=1, family_index=1, family_size=1)["decision"] == "pass" for q in r["d2"][:40])
                    acc["g4c_repo_n200"] = acc.get("g4c_repo_n200", 0) + g
            out[f"{name}|forward_{fwd}y"] = {k: rate(v, 200 if k.startswith("g4c") else W) for k, v in acc.items()}
    return out
def e5():
    rng = np.random.default_rng(SEED + 5); W = 20000; out = {}
    w = np.sqrt(np.array([7.7, 1.5, 1.0]) / 10.2); a = gc.alpha_for_family(1)
    z2, z3 = rng.standard_normal((2, W))
    hid = np.concatenate([rng.standard_normal((W // 20, 500)).max(1) for _ in range(20)])
    z1 = z_of(np.minimum(1, (1 - np.vectorize(ND.cdf)(hid)) * 10)); L = w[0] * z1 + w[1] * z2 + w[2] * z3
    out["b_500_hidden_looks_ladder"] = rate((L >= zcrit(a)).sum(), W); out["b_stated_level"] = a
    fresh = (z2 * math.sqrt(1.5) + z3) / math.sqrt(2.5)
    out["b_with_guard_fresh_10pct"] = rate(((L >= zcrit(a)) & (fresh >= zcrit(.1))).sum(), W)
    out["b_fresh_only"] = rate((fresh >= zcrit(a)).sum(), W)
    out["c_reuse_20_tries_at_5pct"] = rate((rng.standard_normal((W, 20)).max(1) >= 1.645).sum(), W)
    return out
def e6():
    rng = np.random.default_rng(SEED + 6); K = 6; half = Y // 2; out = {}
    def paths(w, s, ar=0.0):
        x = scaled(rng, w, K * half, 1, s, ar)[:, 0]
        return np.stack([z_of(block_p(x[:, :(k + 1) * half])) for k in range(K)], 1)
    B = np.cumsum(np.random.default_rng(7).standard_normal((400000, K)), 1) / np.sqrt(np.arange(1, K + 1))
    shape = np.sqrt(K / np.arange(1, K + 1)); alpha = {"5pct": .05, "first_family": gc.alpha_for_family(1), "one_of_ten": .005}
    lim = {k: float(np.quantile((B / shape).max(1), 1 - a)) * shape for k, a in alpha.items()}
    out["limits_first_family"] = [round(float(v), 2) for v in lim["first_family"]]
    for s, ar, W in [(0., 0., 20000), (0., .1, 20000)] + [(s, 0., 4000) for s in (.5, 1., 1.5, 2., 3.)]:
        z = np.concatenate([paths(1000, s, ar) for _ in range(W // 1000)])
        r = {k: rate((z >= l).any(1).sum(), W) for k, l in lim.items()}
        hit = z >= lim["first_family"]; any_ = hit.any(1)
        r["median_years_when_found"] = float(np.median((hit.argmax(1)[any_] + 1) / 2)) if any_.sum() > 20 else None
        r["five_percent_at_every_look"] = rate((z >= 1.645).any(1).sum(), W); out[f"S{s}_ar{ar}"] = r
    return out
if __name__ == "__main__":
    t = time.time(); part = sys.argv[1]; r = globals()[part](*map(int, sys.argv[3:])); r["seconds"] = round(time.time() - t, 1)
    json.dump(r, open(sys.argv[2], "w"), indent=1, default=float); print(part, r["seconds"], "s")
