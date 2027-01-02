"""Synthetic test of research method 3 (SIM_PLAN.md). Invented returns only. Usage: sim_v3.py <part> <out.json>"""
import json, math, os, sys, time
for v in ("OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "OMP_NUM_THREADS"): os.environ.setdefault(v, "1")
import numpy as np
from statistics import NormalDist
from maq_api.research import confirmatory as gc
from maq_markets.backtest.metrics import expected_max_sharpe
ND = NormalDist(); Y = 252; ROOT = math.sqrt(Y); SEED = 20270103; WARM = 60
EXPL = 1444; M = 50; N_SEL = 4681 + M; TAU2 = 0.006485; USEFUL = 0.5; STRESS = 0.25; BETA = 0.05
ROUTES = {"P": (126, 252, 378, 504), "HP": (390, 516, 642, 768, 894)}

def t4(rng, shape):
    return (rng.standard_normal(shape, np.float32) / np.sqrt(rng.chisquare(4, shape) / 2)).astype(np.float32)
def noise(rng, w, days, m=1, ar=0.0, rho=0.7):
    n = days + WARM; e = math.sqrt(rho) * t4(rng, (w, 1, n)) + math.sqrt(1 - rho) * t4(rng, (w, m, n)) if m > 1 else t4(rng, (w, 1, n))
    shock = np.clip(t4(rng, (w, n)) ** 2, 0, 25); h = np.ones(w, np.float32); vol = np.empty((w, n), np.float32)
    for i in range(n):
        vol[:, i] = np.sqrt(h); h = 0.03 + 0.90 * h + 0.07 * h * shock[:, i]
    x = e * vol[:, None, :]
    if ar:
        for i in range(1, n): x[:, :, i] += ar * x[:, :, i - 1]
    return x[:, :, WARM:]
SD = {}
def unit(rng, w, days, m=1, ar=0.0):
    """long-run variance 1 a day, so that a Sharpe ratio has the same meaning with autocorrelation"""
    if ar not in SD: SD[ar] = float(noise(np.random.default_rng(1), 4000, 1260).std()) / (1 - ar)
    return noise(rng, w, days, m, ar) / SD[ar]

GRID = np.linspace(-12, 12, 4801); TAB = {}
def sf(t, df):
    if df not in TAB: TAB[df] = np.log([min(1.0, max(1e-300, gc.student_sf(float(g), df))) for g in GRID])
    return np.exp(np.interp(t, GRID, TAB[df]))
def hac_p(x):
    """confirmatory.hac_t(x)["p_one_sided"] for every row, and the same for -x"""
    x = np.asarray(x, np.float64); w, t = x.shape; mean = x.mean(1); d = x - mean[:, None]; g0 = (d * d).mean(1)
    phi = (d[:, 1:] * d[:, :-1]).sum(1) / (g0 * t); phi = np.clip(phi + (1 + 3 * phi) / t, -gc.PHI_CAP, gc.PHI_CAP)
    e = d[:, 1:] - phi[:, None] * d[:, :-1]; n = t - 1; e -= e.mean(1, keepdims=True); lag = gc.nw_lag(t); l = (e * e).sum(1) / n
    for j in range(1, lag + 1): l += 2 * (1 - j / (lag + 1)) * (e[:, j:] * e[:, :-j]).sum(1) / n
    se = np.sqrt(np.maximum(l / (1 - phi) ** 2, g0) / t); b = max(8, math.isqrt(t)); s = t // b
    bm = x[:, t - b * s:].reshape(w, b, s).mean(2); bs = bm.std(1, ddof=1) / math.sqrt(b); bmean = bm.mean(1)
    def p(shift, sign): return np.maximum(sf(sign * (mean - shift) / se, t - 1), sf(sign * (bmean - shift) / bs, b - 1))
    return mean, p
def shares(K): return [1.0] if K == 1 else [0.3 * 2 * j / (K * (K - 1)) for j in range(1, K)] + [0.7]

def method3(x, k, looks, useful=USEFUL, stress=STRESS):
    """0 inconclusive, 1 GO, -1 NO-GO; and the session of the verdict"""
    a = gc.alpha_for_family(k); out = np.zeros(len(x), int); when = np.full(len(x), looks[-1])
    for s, T in zip(shares(len(looks)), looks):
        mean, p = hac_p(x[:, :T]); open_ = out == 0
        no = open_ & (p(useful / ROOT, -1) <= BETA * s)
        go = open_ & ~no & (p(0.0, 1) <= a * s) & (mean >= useful / ROOT) & (mean > stress / ROOT)
        out[no], out[go] = -1, 1; when[no | go] = T
    return out, when
def g4c(x, k):
    """confirmatory.decide with one variant: n_conf = k"""
    mean, p = hac_p(x); t = x.shape[1]; x = np.asarray(x, np.float64); d = x - mean[:, None]; g0 = (d * d).mean(1)
    return (p(0.0, 1) <= gc.alpha_for_family(k)) & (mean > 0) & dsr_conf(d, mean, g0, k, t)
def dsr_conf(d, mean, g0, n, t):
    phi = (d[:, 1:] * d[:, :-1]).sum(1) / (g0 * t); phi = np.clip(phi + (1 + 3 * phi) / t, -gc.PHI_CAP, gc.PHI_CAP)
    e = d[:, 1:] - phi[:, None] * d[:, :-1]; e -= e.mean(1, keepdims=True); m = t - 1; lag = gc.nw_lag(t); l = (e * e).sum(1) / m
    for j in range(1, lag + 1): l += 2 * (1 - j / (lag + 1)) * (e[:, j:] * e[:, :-j]).sum(1) / m
    te = t * g0 / np.maximum(l / (1 - phi) ** 2, g0); sd = np.sqrt(g0); sr = mean / sd; z = d / sd[:, None]
    den = 1 - (z ** 3).mean(1) * sr + ((z ** 4).mean(1) - 1) / 4 * sr * sr
    return (sr - np.sqrt(1 / te) * gc.expected_max(n)) * np.sqrt(te - 1) >= 1.6448536 * np.sqrt(np.maximum(den, 1e-12))
def dsr(x, tau2):
    t = x.shape[1]; x = np.asarray(x, np.float64); sr = x.mean(1) / x.std(1, ddof=1); z = (x - x.mean(1, keepdims=True)) / x.std(1, keepdims=True)
    den = np.maximum(1e-9, 1 - (z ** 3).mean(1) * sr + ((z ** 4).mean(1) - 1) / 4 * sr * sr)
    return (sr - expected_max_sharpe(N_SEL, tau2 + 1 / t)) * math.sqrt(t - 1) / np.sqrt(den) >= 1.6448536
def rate(k, n): p = float(k) / n; return {"rate": round(p, 5), "se": round(math.sqrt(max(p * (1 - p), 1 / n) / n), 5)}

def family(rng, w, s_expl, ar=0.0, m=M):
    """explore m variants, return the best one's days and index"""
    x = unit(rng, w, EXPL, m, ar) + (np.broadcast_to(np.asarray(s_expl, np.float32), (m,)) / ROOT)[None, :, None].astype(np.float32)
    best = (x.mean(2) / x.std(2)).argmax(1); return x[np.arange(w), best], best
SC = {  # name: exploration Sharpe per variant, confirmation Sharpe (of the pick), ar, variants, worlds
    "1_none": (0, 0, 0, M, 20000), "2_sharpe_0.3": (.3, .3, 0, M, 4000), "3_sharpe_0.5": (.5, .5, 0, M, 4000), "4_sharpe_1.0": (1, 1, 0, M, 4000),
    "5_sharpe_1.5": (1.5, 1.5, 0, M, 4000), "6_sharpe_2.0": (2, 2, 0, M, 4000), "7_one_good_of_50": ("one", "one", 0, M, 4000),
    "8a_edge_gone": (1.5, 0, 0, M, 20000), "8b_volatility_doubles": (0, "vol", 0, M, 20000), "8c_half_years_2_or_0": (1, "on_off", 0, M, 4000),
    "8d_half_years_plus_minus": (0, "plus_minus", 0, M, 20000), "9_ar0.1_none": (0, 0, .1, M, 20000), "9_ar0.3_none": (0, 0, .3, M, 20000),
    "9_ar0.1_sharpe_1.5": (1.5, 1.5, .1, M, 4000), "10_overfit_500": (0, 0, 0, 500, 20000), "14_cost_0": (1, 1, 0, M, 4000), "14_cost_0.5": (.5, .5, 0, M, 4000),
    "14_cost_1.0": (0, 0, 0, M, 20000), "14_cost_1.5": (-.5, -.5, 0, M, 4000)}
def scenario(name, chunk=0, of=1):
    se_, sc, ar, m, W = SC[name]; W //= of; rng = np.random.default_rng([SEED, list(SC).index(name), chunk]); b = 200 if m == M else 50
    c = {"naive": 0, "g4_measured": 0, "g4_chance": 0, "expl_sharpe": 0.0, "true_sharpe": 0.0}; r = {k: [] for k in ROUTES}; g = {k: 0 for k in ROUTES}
    days = ROUTES["HP"][-1]
    for _ in range(W // b):
        s = np.r_[1.5, np.zeros(m - 1)] if se_ == "one" else np.full(m, se_, float); pick, best = family(rng, b, s, ar, m)
        _, p = hac_p(pick); c["naive"] += (p(0, 1) <= .05).sum(); c["g4_measured"] += dsr(pick, TAU2).sum(); c["g4_chance"] += dsr(pick, 0.0).sum()
        c["expl_sharpe"] += float((pick.mean(1) / pick.std(1)).sum()) * ROOT
        x = unit(rng, b, days, 1, ar)[:, 0]; H = math.ceil(days / 126)
        if sc == "vol": x = x * np.where(np.arange(days) < 252, 1, 2).astype(np.float32); mu = np.zeros((b, days))
        elif sc in ("on_off", "plus_minus"): u = rng.integers(0, 2, (b, H)); mu = np.repeat(u * 2.0 if sc == "on_off" else u * 3.0 - 1.5, 126, 1)[:, :days]
        else: mu = np.repeat((s[best] if sc == "one" else np.full(b, float(sc)))[:, None], days, 1)
        c["true_sharpe"] += float(mu.mean(1).sum()); x = x + mu / ROOT
        for k, L in ROUTES.items():
            o, when = method3(x, 2, L); r[k].append(np.stack([o, when])); g[k] += g4c(x[:, :L[-1]], 2).sum()
    out = {"worlds": W, **{k: rate(c[k], W) for k in ("naive", "g4_measured", "g4_chance")}, "explored_sharpe": round(c["expl_sharpe"] / W, 3), "true_sharpe_confirmation": round(c["true_sharpe"] / W, 3)}
    for k in ROUTES:
        a = np.concatenate(r[k], 1); out[k] = {"GO": rate((a[0] == 1).sum(), W), "NO_GO": rate((a[0] == -1).sum(), W), "INCONCLUSIVE": rate((a[0] == 0).sum(), W), "g4c_same_last_day": rate(g[k], W), "mean_sessions": round(float(a[1].mean()), 1)}
    return out

def programme(ar, W, seed):
    """scenario 11: 12 adaptive claims; the next family starts from the best looking mix of what has been read"""
    rng = np.random.default_rng([SEED, 11, seed, int(ar * 10)]); b = 100; false = np.zeros(12); any_ = 0; L = ROUTES["P"]; T = L[-1]; n = 0
    for _ in range(W // b):
        hit = np.zeros(b, bool); pool = unit(rng, b, EXPL, 20, ar); rows = np.arange(b)
        for c in range(12):  # 20 series keep their identity over all periods; a family = the best on everything read so far
            pick = (pool.mean(2) / pool.std(2)).argmax(1); new = unit(rng, b, T, 20, ar)
            o, _w = method3(new[rows, pick], c + 2, L); false[c] += (o == 1).sum(); hit |= o == 1; pool = np.concatenate([pool, new], 2)
        any_ += hit.sum(); n += b
    return {"worlds": n, "any_false": int(any_), "false_by_claim": false.astype(int).tolist()}
def misuse(W, chunk=0):
    rng = np.random.default_rng([SEED, 12, chunk]); L = ROUTES["P"]; T = L[-1]; b = 100; re_ = any_re = peek = 0; n = 0; a2 = gc.alpha_for_family(2)
    for _ in range(W // b):
        hit = np.zeros(b, bool)
        for c in range(12):
            x = unit(rng, b, T, 11); o = method3(x[:, 0], c + 2, L)[0] == 1
            best = (x[:, 1:].mean(2) / x[:, 1:].std(2)).argmax(1) + 1; o |= method3(x[np.arange(b), best], c + 2, L)[0] == 1
            re_ += o.sum() if c == 0 else 0; hit |= o
        any_re += hit.sum()
        x = unit(rng, b, T)[:, 0]; h = np.zeros(b, bool)
        for t in range(100, T + 1, 5): m_, p = hac_p(x[:, :t]); h |= p(0.0, 1) <= a2
        peek += h.sum(); n += b
    return {"worlds": n, "12_reuse_first_claim": rate(re_, n), "12_reuse_programme": rate(any_re, n), "13_look_every_5_sessions": rate(peek, n)}
def selfcheck():
    rng = np.random.default_rng(3); worst = 0.0; same = 0
    for ar in (0, .3):
        x = unit(rng, 30, 400, 1, ar)[:, 0] + .1; m_, p = hac_p(x); a, b_ = p(0, 1), p(.03, -1); g = g4c(x, 2)
        for i in range(30):
            r = [float(v) for v in x[i]]; worst = max(worst, abs(a[i] - gc.hac_t(r)["p_one_sided"]), abs(b_[i] - gc.hac_t([.03 - v for v in r])["p_one_sided"]))
            same += bool(g[i]) == (gc.decide(r, n_conf=2, family_index=2, family_size=1)["decision"] == "pass")
    assert worst < 1e-5 and same == 60, (worst, same); return {"max_difference_to_repository": worst, "same_decisions_of_60": same}
if __name__ == "__main__":
    part, path = sys.argv[1:3]; t0 = time.time(); scale = float(os.environ.get("SCALE", 1))
    for k, v in list(SC.items()): SC[k] = (*v[:4], max(200, int(v[4] * scale)))
    if part.split('@')[0] in SC: r = scenario(part.split('@')[0], *(int(v) for v in part.split('@')[1].split('_')))
    elif part.startswith("prog"): _, ar, seed = part.split("_"); r = programme(float(ar), max(100, int(2500 * scale)), int(seed))
    elif part.startswith("misuse"): r = misuse(max(100, int(1000 * scale)), int(part[7:]))
    else: r = selfcheck()
    json.dump({"part": part, "result": r, "seconds": round(time.time() - t0, 1)}, open(path, "w"), indent=1); print(part, round(time.time() - t0, 1), "s", json.dumps(r)[:150])
