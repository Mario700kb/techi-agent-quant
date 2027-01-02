"""Part 1a. Random-walk gold: 'abnormal' days chosen by the WHOLE day's return (Caporale-Plastun eq. 2-3, k=2), entry at 19:00 (up) / 17:00 (down), exit at the day's end.
Synthetic numbers only. Worlds: constant volatility; persistent stochastic volatility; the same with heavy-tailed hours. Daily sd 100 bp, 2,850 days (11.2 years)."""
import json, sys, numpy as np
rng = np.random.default_rng(81)
DAYS, WORLDS, WARM = 2850, 300, 250
def world(kind, shape):
    n = DAYS + WARM
    if kind == "const": v = np.ones(n)
    else:
        h = np.zeros(n); e = rng.normal(size=n)
        for i in range(1, n): h[i] = 0.97 * h[i-1] + 0.12 * e[i]
        v = np.exp(h); v /= np.sqrt(np.mean(v**2))
    z = rng.standard_t(4, size=(n, 24)) / np.sqrt(2) if kind == "sv_heavy" else rng.normal(size=(n, 24))
    return z * shape * v[:, None] * 100.0
flat = np.full(24, 1/np.sqrt(24))
# hour weights with a London / New York afternoon peak (hour index = broker hour)
w = np.array([.5,.6,.6,.6,.6,.6,.6,.7,1.,1.1,1.1,1.,1.,1.1,1.5,1.7,1.7,1.5,1.2,1.,.8,.7,.6,.5]); peak = w/np.sqrt((w**2).sum())
def rolling(x, n):
    c = np.cumsum(np.insert(x, 0, 0.)); c2 = np.cumsum(np.insert(x*x, 0, 0.))
    m = (c[n:]-c[:-n])/n; s = np.sqrt(np.maximum((c2[n:]-c2[:-n])/n - m*m, 0))
    return m[:-1], s[:-1]          # statistics of the n days BEFORE day i, for i = n..
out = {}
for kind in ("const", "sv", "sv_heavy"):
    for sn, shape in (("flat", flat), ("peak", peak)):
        for win in (50, 250):
            R = {k: [] for k in ("up","dn","rt_up","rt_dn","thr_up")}
            for _ in range(WORLDS // (1 if win == 50 else 3)):
                r = world(kind, shape); d = r.sum(1); m, s = rolling(d, win)
                idx = np.arange(win, len(d)); idx = idx[idx >= WARM]; mm, ss = m[idx-win], s[idx-win]
                up, dn = idx[d[idx] > mm+2*ss], idx[d[idx] < mm-2*ss]
                R["up"].append(r[up, 19:].sum(1)); R["dn"].append(-r[dn, 17:].sum(1))
                su, sd = r[idx, :19].sum(1), r[idx, :17].sum(1)     # known at the hour of entry
                R["rt_up"].append(r[idx[su > mm+2*ss], 19:].sum(1)); R["rt_dn"].append(-r[idx[sd < mm-2*ss], 17:].sum(1))
            f = lambda k: (lambda a: {"mean_bp": round(float(a.mean()),1), "win_pct": round(100*float((a>0).mean()),1), "trades_per_world": round(len(a)/len(R[k]),1), "se": round(float(a.std()/np.sqrt(len(a))),2)})(np.concatenate(R[k]))
            out[f"{kind}/{sn}/window{win}"] = {k: f(k) for k in ("up","dn","rt_up","rt_dn")}
json.dump(out, open(sys.argv[1], "w"), indent=1)
for k, v in out.items(): print(k, *[f"{a}: {b['mean_bp']}bp {b['win_pct']}% n={b['trades_per_world']} se={b['se']};" for a, b in v.items()])
