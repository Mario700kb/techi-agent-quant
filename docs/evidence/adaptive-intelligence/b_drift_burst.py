"""Part 1b. Drift-burst t statistic (left exponential kernel, 5 min drift, 25 min variance, 5-second grid, 14-hour day) on prices WITHOUT any predictability.
Event dated at the peak (hindsight) against first crossing. Two definitions of the peak. Synthetic only."""
import json, sys, numpy as np
rng = np.random.default_rng(82)
N = 14*720; H, HV = 60, 300; F = 60; T0 = 4.0
ad, av = np.exp(-1/H), np.exp(-1/HV)
def ema(x, a):
    y = np.empty_like(x); s = np.zeros(x.shape[0])
    for t in range(x.shape[1]): s = a*s + x[:, t]; y[:, t] = s
    return y
def prices(kind, days):
    e = rng.normal(size=(days, N))
    if kind == "const": v = np.ones((days, N))
    elif kind == "sv":                                     # smooth stochastic volatility, half-life ~30 min
        h = np.zeros(days); v = np.empty((days, N)); a = np.exp(-np.log(2)/360)
        for t in range(N): h = a*h + np.sqrt(1-a*a)*0.5*rng.normal(size=days); v[:, t] = np.exp(h)
    else:                                                  # volatility bursts: sudden x3-x6, decaying over ~5-10 min
        b = np.zeros(days); v = np.empty((days, N)); g = np.exp(-1/90)
        for t in range(N):
            hit = rng.random(days) < 6/N; b = np.maximum(b*g, hit*rng.uniform(2, 5, days)); v[:, t] = 1+b
    return e*v*0.45                                        # about 3.5 bp per 5 minutes in calm times
def drifting(days, rev):
    """Real drift episodes (directional flow for 5-10 min); afterwards a share `rev` of the move is given back over 5 minutes."""
    r = rng.normal(size=(days, N))*0.45
    for d in range(days):
        for s in rng.integers(400, N-400, size=2):
            L = rng.integers(40, 120); sg = rng.choice([-1, 1]); m = rng.uniform(.25, .7)*0.45*sg*1.6
            r[d, s:s+L] += m
            if rev: r[d, s+L:s+L+60] -= rev*m*L/60
    return r
def events(r):
    mu = ema(r, ad); q = ema(r*r, av)
    T = mu*np.sqrt((1-ad**2)) / np.sqrt(q*(1-av) + 1e-12)          # unit variance under constant volatility
    P = np.cumsum(r, 1); res = {"peak_block": [], "peak_run": [], "first": []}
    for d in range(r.shape[0]):
        a = np.abs(T[d]); a[:600] = 0; a[N-F-1:] = 0; hot = np.flatnonzero(a > T0)
        if not len(hot): continue
        groups = np.split(hot, np.flatnonzero(np.diff(hot) > 60)+1)
        for g in groups:
            k = g[np.argmax(a[g])]; res["peak_run"].append((P[d,k]-P[d,k-F], P[d,k+F]-P[d,k]))
            k = g[0]; res["first"].append((P[d,k]-P[d,k-F], P[d,k+F]-P[d,k]))
        # local extremum within +/- 5 minutes ("at most one over any five-minute window")
        left = np.sort(hot)[::-1]; cand = hot[np.argsort(-a[hot])]; taken = []
        for k in cand:
            if all(abs(k-j) > 60 for j in taken): taken.append(k); res["peak_block"].append((P[d,k]-P[d,k-F], P[d,k+F]-P[d,k]))
    return res
def summ(x, days):
    x = np.array(x)
    if len(x) < 50: return {"n": len(x)}
    pre, post = x.T; b = (pre*post).sum()/(pre**2).sum(); g = -np.sign(pre)*post
    return {"n": len(x), "per_day": round(len(x)/days, 3), "reversed_pct": round(100*float((g>0).mean()),1), "slope": round(float(b),3), "R2": round(float(np.corrcoef(pre,post)[0,1]**2),3),
            "gain_bp": round(float(g.mean()),2), "se": round(float(g.std()/np.sqrt(len(g))),2), "mean_abs_pre_bp": round(float(np.abs(pre).mean()),1)}
out = {}
for kind, days in (("const", 6000), ("sv", 3000), ("volburst", 4000), ("drift_no_reversal", 1500), ("drift_reversal_0.3", 1500)):
    tot = {"peak_block": [], "peak_run": [], "first": []}
    for c in range(0, days, 250):
        r = drifting(250, 0.3 if "0.3" in kind else 0) if kind.startswith("drift") else prices(kind, 250)
        for k, v in events(r).items(): tot[k] += v
    out[kind] = {k: summ(v, days) for k, v in tot.items()}
    print(kind, json.dumps(out[kind]), flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
