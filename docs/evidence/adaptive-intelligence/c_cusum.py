"""Part 1c. Delay of a CUSUM for a yearly Sharpe ratio S falling to 0, 250 trades a year, unit spread, reference value S/2, change after one year, false alarm 1 in 2 / 5 years.
Own design: threshold solved with a Markov chain (Brook-Evans), delay by simulation. Synthetic only."""
import json, sys, math, numpy as np
from statistics import NormalDist
rng = np.random.default_rng(83); ND = NormalDist(); TY = 250
Phi = np.vectorize(ND.cdf)
def arl(h, k, mu, m=300):
    """Mean trades to the alarm of s = max(0, s + k - x), x ~ N(mu, 1), started at 0."""
    w = h/(m-0.5); c = np.arange(m)*w
    up = (c[None, :]+w/2 - c[:, None] - (k-mu)); lo = up - w
    P = Phi(up) - Phi(lo); P[:, 0] = Phi(up[:, 0])
    return float(np.linalg.solve(np.eye(m)-P, np.ones(m))[0])
def threshold(k, mu, target):
    a, b = 0.5, 60.
    for _ in range(28):
        c = (a+b)/2; a, b = (c, b) if arl(c, k, mu, 160) < target else (a, c)
    return (a+b)/2
def delay(S0, S1, years, paths=40000, tmax=25):
    d = S0/math.sqrt(TY); k = (S0/2)/math.sqrt(TY); h = threshold(k, d, years*TY)
    s = np.zeros(paths); alive = np.ones(paths, bool); first_year = 0
    for _ in range(TY):
        s = np.maximum(0, s + k - (d + rng.normal(size=paths))); alive &= s < h
    fa = 1-alive.mean(); s = s[alive]; n = len(s); t = np.full(n, np.nan); on = np.arange(n); mu = S1/math.sqrt(TY)
    for i in range(1, tmax*TY):
        s = np.maximum(0, s + k - (mu + rng.normal(size=len(s)))); hit = s >= h
        t[on[hit]] = i; on, s = on[~hit], s[~hit]
        if not len(s): break
    t = np.where(np.isnan(t), tmax*TY, t)*12/TY
    return {"h": round(h,2), "ARL_check_years": round(arl(h,k,d)/TY,2), "false_alarm_first_year_pct": round(100*fa,1), "mean_months": round(float(t.mean()),1), "median": round(float(np.median(t)),1), "p90": round(float(np.quantile(t,.9)),1),
            "found_3m_6m_12m_pct": [round(100*float((t<=x).mean())) for x in (3,6,12)], "from_standing_start_months": round(arl(h,k,mu)*12/TY,1)}
def true_first(S0, years, life, paths=40000, tmax=60):
    d = S0/math.sqrt(TY); k = d/2; h = threshold(k, d, years*TY); change = rng.exponential(life*TY, paths); s = np.zeros(paths); ok = np.full(paths, np.nan); on = np.arange(paths)
    for i in range(1, tmax*TY):
        mu = np.where(i > change[on], 0., d); s = np.maximum(0, s + k - (mu + rng.normal(size=len(s)))); hit = s >= h
        ok[on[hit]] = i > change[on[hit]]; on, s = on[~hit], s[~hit]
        if not len(s): break
    return round(100*float(np.nanmean(ok)),1)
out = {f"{S0}->{S1}, 1 in {y}": delay(S0, S1, y) for S0, S1 in ((1.5,0),(1.0,0)) for y in (2,5)}
out["first_alarm_true_pct"] = {f"S={S}, 1 in {y}, edge lives {L} y": true_first(S, y, L) for S in (1.5,1.0) for y, L in ((2,3),(5,3),(2,1),(2,6))}
out["no-delay formula (1/3)/(1/3+1/2)"] = 40.0
json.dump(out, open(sys.argv[1],"w"), indent=1); print(json.dumps(out, indent=1))
