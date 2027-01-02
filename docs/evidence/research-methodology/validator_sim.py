"""Independent check of sim.py (own code, nothing imported from it or from the repository). Invented returns only.
Usage from the repository root: uv run --no-sync python <this file> <part> [worlds]      prints JSON"""
import json, math, sys, time
import numpy as np
from statistics import NormalDist
N = NormalDist(); YEAR = 252; HIST = int(7.7 * YEAR); CONF = int(1.5 * YEAR)
A1 = 0.05 * 6 / math.pi ** 2
q = lambda a: -N.inv_cdf(a)

def t4(rng, shape):
    # chi2(4) = -2 ln(U1 U2); divided by sqrt(2) the variance is 1
    c = -2 * np.log(rng.random(shape, np.float32) * rng.random(shape, np.float32) + 1e-30)
    return rng.standard_normal(shape, np.float32) / np.sqrt(c / 4) / math.sqrt(2)

def clip_mean(cap=25.0):
    # E[min(X^2, cap)] for X = t4/sqrt(2), by integration: no simulated scale is needed
    x = np.linspace(0, 400, 4_000_001); dens = 0.375 * (1 + x * x / 4) ** -2.5
    f = np.minimum(x * x / 2, cap) * dens * 2
    return float(((f[1:] + f[:-1]) / 2).sum() * (x[1] - x[0]) + cap * 4 / x[-1] ** 4)
CM = clip_mean(); EH = 0.03 / (1 - 0.90 - 0.07 * CM)   # stationary variance of the published model

def returns(rng, w, m, days, ar=0.0, garch=False, rho=0.7, warm=250):
    n = days + warm
    f = t4(rng, (w, n)); e = f[:, None] if m == 1 else math.sqrt(rho) * f[:, None] + math.sqrt(1 - rho) * t4(rng, (w, m, n))
    s = np.minimum((f if garch else t4(rng, (w, n))) ** 2, 25)   # garch: yesterday's own move drives volatility
    v = np.empty((w, n), np.float32); h = np.full(w, EH, np.float32)
    for i in range(n):
        v[:, i] = h; h = 0.03 + h * (0.90 + 0.07 * s[:, i])
    x = e * np.sqrt(v / EH)[:, None]
    if ar:
        x *= math.sqrt(1 - ar * ar)
        for i in range(1, n): x[..., i] += ar * x[..., i - 1]
    return x[..., warm:]

T_TAB = {}
def p_t(t, df):
    if df not in T_TAB:                       # upper tail by integrating the density
        g = np.linspace(-12, 60, 720001); lc = math.lgamma((df + 1) / 2) - math.lgamma(df / 2) - 0.5 * math.log(df * math.pi)
        d = np.exp(lc - (df + 1) / 2 * np.log1p(g * g / df)); st = (d[1:] + d[:-1]) / 2 * (g[1] - g[0])
        T_TAB[df] = (g, np.append(np.cumsum(st[::-1])[::-1], 1e-300))
    g, s = T_TAB[df]; return np.clip(np.interp(t, g, s), 1e-15, 1 - 1e-15)
def p_blocks(x, size=10):
    k = x.shape[-1] // size; b = x[..., x.shape[-1] - k * size:].reshape(x.shape[:-1] + (k, size)).mean(-1)
    return p_t(b.mean(-1) / b.std(-1, ddof=1) * math.sqrt(k), k - 1)
ZG = np.linspace(-8.2, 8.2, 20001); PG = np.array([N.cdf(-z) for z in ZG])
def z(p): return np.interp(-np.log(p / (1 - p)), -np.log(PG / (1 - PG)), ZG)

def emax(n): g = 0.5772156649; return (1 - g) * N.inv_cdf(1 - 1 / n) + g * N.inv_cdf(1 - 1 / (n * math.e))
def dsr_pass(x, n):
    d = x.shape[-1]; mu = x.mean(-1, keepdims=True); sd = x.std(-1, keepdims=True); u = (x - mu) / sd; r = (mu / sd)[..., 0]
    den = 1 - (u ** 3).mean(-1) * r + ((u ** 4).mean(-1) - 1) / 4 * r * r
    return (r - emax(n) / math.sqrt(d)) * math.sqrt(d - 1) / np.sqrt(den) >= q(.05)
def se(p, n): return math.sqrt(max(p * (1 - p), 1 / n) / n)

def key(seed, sh, ar, W, garch=False, fresh=None, M=10, fwd=1.0):
    """sh: yearly Sharpe of the variants; fresh: factor on the Sharpe after the history (fading edge)"""
    rng = np.random.default_rng(seed); sh = np.asarray(sh, np.float32); c = {}; b = 250
    w1, w2, w3 = (math.sqrt(v / (9.2 + fwd)) for v in (7.7, 1.5, fwd))
    for _ in range(W // b):
        x = returns(rng, b, M, HIST, ar, garch) + sh[None, :, None] / math.sqrt(YEAR)
        p = p_blocks(x); i = p.argmin(1); p1 = p.min(1); own = sh[i]; r = np.arange(b)
        y = returns(rng, b, 1, CONF + int(fwd * YEAR), ar, garch)[:, 0] + (own * (1 if fresh is None else fresh))[:, None] / math.sqrt(YEAR)
        p2, p3, pf = p_blocks(y[:, :CONF]), p_blocks(y[:, CONF:]), p_blocks(y)
        L = lambda mult: w1 * z(np.clip(p1 * mult, 1e-15, 1 - 1e-15)) + w2 * z(p2) + w3 * z(p3)
        l10 = L(M); bar = dsr_pass(x[r, i], 4814 + M); Z = z(pf)
        hit = {"A_current_bar": bar & (p2 <= .05), "A_history_part_alone": bar, "fresh_first": Z >= q(A1), "fresh_5pct": Z >= q(.05), "fresh_one_of_ten": Z >= q(.005),
               "ladder_first": l10 >= q(A1), "ladder_5pct": l10 >= q(.05), "ladder_one_of_ten": l10 >= q(.005),
               "ladder_guard_first": (l10 >= q(A1)) & (Z >= q(.10)), "ladder_first_wrong_variant": (l10 >= q(A1)) & (own < sh.max()),
               "ladder_at_level_1.2e-5": l10 >= q(1.2e-5), "ladder_first_multiplier_4824": L(4824) >= q(A1)}
        for k, v in hit.items(): c[k] = c.get(k, 0) + int(v.sum())
    return {k: [round(v / W, 5), round(se(v / W, W), 5)] for k, v in c.items()}

def null(W=20000, **k): return {"no_skill": key(11, [0] * 10, 0, W, **k)}
def nullar(W=20000, **k): return {"no_skill_ar0.1": key(12, [0] * 10, .1, W, **k)}
def power(W=4000, **k):
    return {n: key(13 + j, s, 0, W, **k) for j, (n, s) in enumerate({"one_good_1.0": [1] + [0] * 9, "one_good_1.5": [1.5] + [0] * 9,
            "family_1.0": [1] * 10, "family_1.5": [1.5] * 10}.items())}
def garch(W=4000): return {"own_move_garch": {**null(2 * W, garch=True), **power(W, garch=True)}}
def nullgarch(W=20000): return {"own_move_garch_ar0.1": key(41, [0] * 10, .1, W, garch=True)}
def fade(W=4000):
    return {f"one_good_{s}_then_x{f}": key(50 + int(10 * s + 4 * f), [s] + [0] * 9, 0, W, fresh=f) for s in (1.0, 1.5) for f in (0.0, 0.5)}

def hidden(W=100000):
    """history already searched: z of the best of H independent looks, then treated as a family of 10 (normal scores)"""
    rng = np.random.default_rng(21); out = {}; w1, w2, w3 = (math.sqrt(v / 10.2) for v in (7.7, 1.5, 1))
    for H in (10, 50, 500, 4814):
        u = rng.random(W); p1 = -np.expm1(np.log(u) / H)            # exact law of the smallest of H uniform p-values
        a, b = rng.standard_normal((2, W)); fr = (math.sqrt(1.5) * a + b) / math.sqrt(2.5)
        L = lambda m: w1 * z(np.clip(p1 * m, 1e-15, 1 - 1e-15)) + w2 * a + w3 * b
        out[H] = {"ladder_x10": round((L(10) >= q(A1)).mean(), 4), "ladder_x10_guard": round(((L(10) >= q(A1)) & (fr >= q(.1))).mean(), 4),
                  "ladder_x_true_count": round((L(max(H, 10)) >= q(A1)).mean(), 4), "fresh_only": round((fr >= q(A1)).mean(), 4)}
    return out

def obf(W=100000, ar=0.0):
    """six half-yearly looks; the O'Brien-Fleming constant by own simulation of a random walk"""
    rng = np.random.default_rng(31 + int(100 * ar)); K = 6; H = YEAR // 2; k = np.arange(1, K + 1); m = []
    for _ in range(20): m.append((np.cumsum(rng.standard_normal((100000, K)), 1) / math.sqrt(K)).max(1))
    m = np.concatenate(m); lev = {"5pct": .05, "first": A1, "one_of_ten": .005}; C = {n: np.quantile(m, 1 - a) for n, a in lev.items()}
    c = dict.fromkeys(lev, 0); g = 0
    for _ in range(W // 1000):
        x = returns(rng, 1000, 1, K * H, ar)[:, 0]; Z = np.stack([z(p_blocks(x[:, :j * H])) for j in k], 1)
        for n in lev: c[n] += int((Z >= C[n] * np.sqrt(K / k)).any(1).sum())
    return {f"ar{ar}": {n: [round(v / W, 5), round(se(v / W, W), 5)] for n, v in c.items()}, "constants": {n: round(float(v), 4) for n, v in C.items()}}
def obfar(W=100000): return obf(W, .1)
def obfcause(W=200000):
    """same looks: (a) plain normal returns, block t; (b) the exact random walk, as the control"""
    rng = np.random.default_rng(71); K = 6; H = YEAR // 2; k = np.arange(1, K + 1); c = 1.7634; C = c * np.sqrt(K / k); a = b = 0; marg = np.zeros(K)
    for _ in range(W // 1000):
        x = rng.standard_normal((1000, K * H), np.float32); Z = np.stack([z(p_blocks(x[:, :j * H])) for j in k], 1)
        S = np.cumsum(x, 1)[:, H - 1::H] / np.sqrt(k * H); a += int((Z >= C).any(1).sum()); b += int((S >= C).any(1).sum()); marg += (Z >= C).sum(0)
    return {"normal_returns_block_t": [a / W, round(se(a / W, W), 5)], "known_variance": [b / W, round(se(b / W, W), 5)], "crossed_at_each_look": (marg / W).round(5).tolist(), "nominal_at_each_look": [round(1 - N.cdf(float(v)), 5) for v in C]}
def g4c(seed=81, S=0.0, W=5000, ar=0.0):
    """Reference C of the plan on 2.5 fresh years: the repository's own decide(), family 1, N_conf 1"""
    from maq_api.research import confirmatory as gc
    x = returns(np.random.default_rng(int(seed)), int(W), 1, CONF + YEAR, ar)[:, 0] + S / math.sqrt(YEAR); W = int(W)
    k = sum(gc.decide(r.tolist(), n_conf=1, family_index=1, family_size=1)["decision"] == "pass" for r in x); f = int((z(p_blocks(x)) >= q(A1)).sum())
    return {"sharpe": S, "ar": ar, "worlds": W, "g4c": [k / W, round(se(k / W, W), 5)], "fresh_first_same_worlds": [f / W, round(se(f / W, W), 5)]}
def scale(W=4000):
    rng = np.random.default_rng(61); x = returns(rng, W, 1, 1260); return {"clip_mean": CM, "persistence": .9 + .07 * CM, "analytic_sd_of_published_model": math.sqrt(EH),
        "analytic_sd_ar0.1": math.sqrt(EH / .99), "sd_of_my_returns": float(x.std())}
if __name__ == "__main__":
    t = time.time(); r = globals()[sys.argv[1]](*(float(a) if "." in a else int(a) for a in sys.argv[2:])); r["seconds"] = round(time.time() - t, 1); print(json.dumps(r, indent=1, default=float))
