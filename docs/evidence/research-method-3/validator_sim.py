"""Independent validator program for SIM_PLAN.md (method 3). Invented returns only.
usage: validator_sim.py check | all | run <task prefix> ... | criteria
Results are merged into VALIDATOR_RESULTS.json next to this file."""
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")
import functools, json, math, sys, time
from multiprocessing import Pool
from pathlib import Path
from statistics import NormalDist
import numpy as np
from maq_api.research import confirmatory as cf            # reference, read only
from maq_markets.backtest.metrics import expected_max_sharpe

HERE = Path(__file__).resolve().parent
OUT = HERE / "VALIDATOR_RESULTS.json"
SEED, YEAR = 20270102, 252
TE, TH, TN = 1444, 390, 504            # exploration, unused history, new sessions
USEFUL, STRESS = 0.5, 0.25
CORR, GA, GB = 0.7, 0.05, 0.92         # family correlation; GARCH(1,1) parameters (my choice)
N_G4, TAU = 4731, 1.278 / math.sqrt(YEAR)
PHI = NormalDist()
ROUTES = {"P": [126, 252, 378, 504], "HP": [390, 516, 642, 768, 894]}


def shares(K):
    return [0.3 * 2 * j / (K * (K - 1)) for j in range(1, K)] + [0.7]


@functools.lru_cache(None)
def tcrit(a, df):
    """smallest t with student_sf(t, df) <= a, by bisection on the repository's own function"""
    lo, hi = 0.0, 1.0
    while cf.student_sf(hi, df) > a:
        hi *= 2
    for _ in range(80):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if cf.student_sf(m, df) > a else (lo, m)
    return hi


# ------------------------------------------------------------------ statistic (vectorised hac_t / batch_means_t)
def stats(x):
    """x (M, T) -> dict of mean, se (pre-whitened NW), batch mean, batch se, g0, lrv"""
    M, t = x.shape
    mean = x.mean(1)
    d = x - mean[:, None]
    g0 = np.einsum("ij,ij->i", d, d) / t
    with np.errstate(all="ignore"):
        phi = np.where(g0 > 0, np.einsum("ij,ij->i", d[:, 1:], d[:, :-1]) / (g0 * t), 0.0)
    phi = np.clip(phi + (1 + 3 * phi) / t, -cf.PHI_CAP, cf.PHI_CAP)
    e = d[:, 1:] - phi[:, None] * d[:, :-1]
    e -= e.mean(1)[:, None]
    n, lag = t - 1, cf.nw_lag(t)
    l = np.einsum("ij,ij->i", e, e) / n
    for j in range(1, lag + 1):
        l += 2 * (1 - j / (lag + 1)) * np.einsum("ij,ij->i", e[:, j:], e[:, :-j]) / n
    lrv = np.maximum(np.maximum(l / (1 - phi) ** 2, g0), 1e-300)
    B = max(8, math.isqrt(t))
    size = t // B
    bm = x[:, t - B * size:].reshape(M, B, size).mean(2)
    return dict(t=t, mean=mean, se=np.sqrt(lrv / t), g0=g0, lrv=lrv, B=B, bmean=bm.mean(1),
                bse=bm.std(1, ddof=1) / math.sqrt(B))


def rejects(s, a, shift=None):
    """p_one_sided <= a for the mean of x (shift None) or of (shift - x)"""
    m, b = (s["mean"], s["bmean"]) if shift is None else (shift - s["mean"], shift - s["bmean"])
    with np.errstate(all="ignore"):
        tb = np.where(s["bse"] > 0, b / s["bse"], np.where(b > 0, np.inf, -np.inf))
        return (m / s["se"] >= tcrit(a, s["t"] - 1)) & (tb >= tcrit(a, s["B"] - 1))


def method3(x, looks, a_k, u, st, sh=None, nogo=True, S=None):
    """go / nogo = number of the look (1-based) at which it was decided, 0 = never"""
    sh = sh or shares(len(looks))
    S = S or [stats(x[:, :t]) for t in looks]
    M = len(x)
    go, no = np.zeros(M, int), np.zeros(M, int)
    est = np.full(M, np.nan)
    for j, (s, w) in enumerate(zip(S, sh), 1):
        live = (go == 0) & (no == 0)
        if nogo:
            r = live & rejects(s, 0.05 * w, u)
            no[r] = j
            live &= ~r
        g = live & rejects(s, a_k * w) & (s["mean"] >= u) & (s["mean"] - st > 0)
        go[g] = j
        est[g] = s["mean"][g]
    return go, no, est


def dsr(x, N, var):
    """deflated Sharpe with a given spread per observation (var array or number); effective length t"""
    t = x.shape[1]
    m, sd = x.mean(1), x.std(1)
    z = (x - m[:, None]) / sd[:, None]
    z2 = z * z
    sr, sk, ku = m / sd, (z2 * z).mean(1), (z2 * z2).mean(1)
    den = 1 - sk * sr + (ku - 1) / 4 * sr * sr
    return sr, den, t


def g4(x, measured):
    sr, den, t = dsr(x, None, None)
    bar = expected_max_sharpe(N_G4, (TAU ** 2 if measured else 0.0) + 1 / t)
    with np.errstate(all="ignore"):
        return (den > 0) & ((sr - bar) * math.sqrt(t - 1) / np.sqrt(den) >= PHI.inv_cdf(0.95))


def g4c(x, s, a_k, n_conf):
    sr, den, t = dsr(x, None, None)
    te = np.minimum(t * s["g0"] / s["lrv"], t)
    with np.errstate(all="ignore"):
        ok = (den > 0) & (te >= 2) & ((sr - cf.expected_max(n_conf) / np.sqrt(te)) * np.sqrt(te - 1) / np.sqrt(den)
                                      >= PHI.inv_cdf(0.95))
    return ok & (s["mean"] > 0) & rejects(s, a_k)


# ------------------------------------------------------------------ generator
def vol(rng, M, T, nu=4.0, garch=True, burn=250):
    """(M,T) scale: GARCH sigma times the common Student-t mixing factor; E[scale^2] = 1. Also the market shock f."""
    f = rng.standard_normal((M, T))
    mix = np.ones((M, T)) if nu is None else np.sqrt((nu - 2) / rng.chisquare(nu, (M, T)))
    if not garch:
        return mix, f
    fb = rng.standard_normal((burn, M)) * (1 if nu is None else np.sqrt((nu - 2) / rng.chisquare(nu, (burn, M))))
    h = np.ones(M)
    for i in range(burn):
        h = (1 - GA - GB) + h * (GA * fb[i] ** 2 + GB)
    shock2 = ((mix * f) ** 2).T.copy()
    sig = np.empty((T, M))
    for i in range(T):
        sig[i] = h
        h = (1 - GA - GB) + h * (GA * shock2[i] + GB)
    return np.sqrt(sig).T * mix, f


def ar(e, rho, x0=None):
    """AR(1) with unit variance; x0 = value before the first day (None: stationary start)"""
    if rho == 0:
        return e
    c, y = math.sqrt(1 - rho * rho), e.T.copy()
    y[0] = y[0] if x0 is None else rho * x0 + c * y[0]
    for i in range(1, len(y)):
        y[i] = rho * y[i - 1] + c * y[i]
    return y.T


def arw(T, rho):
    """weight of each innovation in the sum of an AR path of length T (stationary start)"""
    k = np.arange(T, 0, -1)
    if rho == 0:
        return np.ones(T)
    w = (1 - rho ** k) / (1 - rho) * math.sqrt(1 - rho * rho)
    w[0] /= math.sqrt(1 - rho * rho)
    return w


def family(rng, M, n=50, mu=0.0, rho=0.0, reg=None, volmul=None, nu=4.0, mu_conf=None):
    """Best of n variants on TE days plus its TH + TN later days; returns x (M, TE+TH+TN) and its true mean.
    The own noise of the variants enters the choice only through its weighted sum; those sums are drawn first
    and the winner's noise path is then drawn given its sum (exact for choice by the mean)."""
    T = TE + TH + TN
    v, f = vol(rng, M, T, nu)
    if volmul is not None:
        v = v * volmul
    mu = np.broadcast_to(np.asarray(mu, float), (n,))
    c = math.sqrt(1 - CORR) * v[:, :TE] * arw(TE, rho)
    cc = (c * c).sum(1)
    S = rng.standard_normal((M, n)) * np.sqrt(cc)[:, None]
    win = (S + mu * TE).argmax(1)
    u = rng.standard_normal((M, T))
    target = S[np.arange(M), win]
    u[:, :TE] += c * ((target - (c * u[:, :TE]).sum(1)) / cc)[:, None]
    x = ar(v * (math.sqrt(CORR) * f + math.sqrt(1 - CORR) * u), rho)
    m = mu[win]
    mm = np.repeat(m[:, None], T, 1)
    if mu_conf is not None:
        mm[:, TE:] = mu_conf
    if reg is not None:
        mm = mm + reg(rng, M, T)
    return x + mm, win


def daily(sr, rho=0.0):
    """yearly long-run Sharpe ratio -> daily mean for unit daily variance: uses the long-run sd"""
    return sr / math.sqrt(YEAR) * math.sqrt((1 + rho) / (1 - rho))


def blocks(hi, lo, L=126, phase=False, first=None):
    """independent coin per block of L days; blocks start on the first new session unless phase"""
    def f(rng, M, T):
        off = TE + TH
        ph = rng.integers(0, L, M)[:, None] if phase else np.zeros((M, 1), int)
        idx = (np.arange(T)[None, :] - off + ph) // L
        idx0 = (0 - off) // L
        coin = rng.random((M, T // L + 4)) < 0.5
        if first:
            coin[:, -idx0] = True          # the block that contains the first new session is a good one
        return daily(1) * np.where(np.take_along_axis(coin, idx - idx0, 1), hi, lo)
    return f


# ------------------------------------------------------------------ bookkeeping
def rate(h, n):
    p = h / n
    return [round(p, 5), round(math.sqrt(max(p * (1 - p), 1e-12) / n), 5)]


def merge(acc, new):
    for k, v in new.items():
        acc[k] = acc.get(k, 0) + v
    return acc


def judge(x, u, st, a_k):
    """counts for both routes on x whose last TH+TN columns are the confirmation days"""
    r = {"n": len(x)}
    conf = x[:, -(TH + TN):]
    for name, looks in ROUTES.items():
        y = conf if name == "HP" else conf[:, TH:]
        S = [stats(y[:, :t]) for t in looks]
        go, no, est = method3(y, looks, a_k, u, st, S=S)
        r[f"{name}.go"], r[f"{name}.nogo"] = int((go > 0).sum()), int((no > 0).sum())
        for j in range(1, len(looks) + 1):
            r[f"{name}.go_look{j}"] = int((go == j).sum())
            r[f"{name}.nogo_look{j}"] = int((no == j).sum())
        r[f"{name}.sum_est"] = float(np.nansum(est))
        last = S[-1]
        r[f"{name}.g4c"] = int(g4c(y, last, a_k, 2).sum())
        r[f"{name}.single_look"] = int(rejects(last, a_k).sum())
        r[f"{name}.go_nogo_same_look"] = sum(int((rejects(s, 0.05 * w, u) & (s["mean"] >= u)).sum())
                                             for s, w in zip(S, shares(len(looks))))
        for k in (3, 5, 8, 13):
            r[f"{name}.go_k{k}"] = int((method3(y, looks, cf.alpha_for_family(k), u, st, S=S)[0] > 0).sum())
    return r


A2 = cf.alpha_for_family(2)
ISQ = 1 / math.sqrt(YEAR)


def scen(sid, rng, M):
    """one chunk of a scenario of the plan"""

    rho, kw, good = 0.0, {}, None
    if sid in ("1", "10"):
        kw = dict(n=500 if sid == "10" else 50)
    elif sid.startswith("sr"):
        kw = dict(mu=daily(float(sid[2:])))
    elif sid == "7":
        mu = np.zeros(50); mu[0] = daily(1.5)
        kw = dict(mu=mu)
    elif sid == "8a":
        kw = dict(mu=daily(1.5), mu_conf=0.0)
    elif sid == "8b":
        vm = np.ones(TE + TH + TN); vm[TE + TH + TN // 2:] = 2      # half way through the new sessions
        kw = dict(volmul=vm)
    elif sid == "8c":
        kw = dict(reg=blocks(2.0, 0.0))
    elif sid == "8d":
        kw = dict(reg=blocks(1.5, -1.5))
    elif sid.startswith("9"):
        _, r, s = sid.split("_")
        rho = float(r)
        kw = dict(rho=rho, mu=daily(float(s), rho))
    elif sid.startswith("14_"):
        kw = dict(mu=daily(1.0 - float(sid[3:])))
    x, win = family(rng, M, **kw)
    k = math.sqrt((1 + rho) / (1 - rho)) * ISQ
    r = judge(x, USEFUL * k, STRESS * k, A2)
    ex = x[:, :TE]
    r["g4_measured"], r["g4_chance"] = int(g4(ex, True).sum()), int(g4(ex, False).sum())
    r["naive"] = int(rejects(stats(ex), 0.05).sum())
    if sid == "7":
        g = win == 0
        r["good_chosen"] = int(g.sum())
        conf = x[:, -(TH + TN):]
        for name, looks in ROUTES.items():
            go, no, _ = method3(conf if name == "HP" else conf[:, TH:], looks, A2, USEFUL * k, STRESS * k)
            r[f"{name}.go_good"], r[f"{name}.go_bad"] = int(((go > 0) & g).sum()), int(((go > 0) & ~g).sum())
            r[f"{name}.nogo_good"] = int(((no > 0) & g).sum())
    return r


def programme(rng, M, rho, route="P", misuse=False, claims=12):
    """scenarios 11 and 12: 12 claims one after another, families built on what looked best on all days read so far"""
    looks = ROUTES[route]
    L = looks[-1]
    T = TE + claims * L
    v, f = vol(rng, M, T)
    w = math.sqrt((1 + rho) / (1 - rho)) * ISQ
    hist = ar(v[:, :TE] * f[:, :TE], rho)
    read = np.ones((M, TE))
    r = {"n": M}
    anygo, anymis = np.zeros(M, bool), np.zeros(M, bool)
    for c in range(claims):
        k, H = c + 2, hist.shape[1]
        # 50 children of the best strategy so far, corr(child, parent) = sqrt(.7), children 0.7 among each other
        cw = math.sqrt(1 - CORR) * v[:, :H] * read * arw(H, rho)
        cc = (cw * cw).sum(1)
        S = (rng.standard_normal((M, 50)) * np.sqrt(cc)[:, None]).max(1)
        u = rng.standard_normal((M, H))
        u += cw * ((S - (cw * u).sum(1)) / cc)[:, None]
        hist = math.sqrt(CORR) * hist + math.sqrt(1 - CORR) * ar(v[:, :H] * u, rho)
        z = math.sqrt(CORR) * f[:, H:H + L] + math.sqrt(1 - CORR) * rng.standard_normal((M, L))
        y = ar(v[:, H:H + L] * z, rho, hist[:, -1])
        go, no, _ = method3(y, looks, cf.alpha_for_family(k), USEFUL * w, STRESS * w)
        r[f"claim{k}"] = int((go > 0).sum())
        anygo |= go > 0
        if misuse:
            bad = np.zeros(M, bool)
            for _ in range(10):        # ten changed variants, corr 0.7 with the failed candidate, on the same days
                q = CORR * y + math.sqrt(1 - CORR ** 2) * ar(v[:, H:H + L] * rng.standard_normal((M, L)), rho)
                bad |= method3(q, looks, cf.alpha_for_family(k), USEFUL * w, STRESS * w)[0] > 0
            r[f"misuse_claim{k}"] = int((bad | (go > 0)).sum())
            anymis |= bad | (go > 0)
        end = np.array(looks + [L])[np.where(go > 0, go - 1, np.where(no > 0, no - 1, len(looks) - 1))]
        rd = (np.arange(L)[None, :] < end[:, None]).astype(float)
        read = np.concatenate([read, rd], 1)
        hist = np.concatenate([hist, y], 1)
    r["any_go"] = int(anygo.sum())
    if misuse:
        r["any_go_misuse"] = int(anymis.sum())
    return r


def peeking(rng, M):
    """scenario 13: a_2 in full at every 5th session; with and without the NO-GO question (0.05 in full each time)"""
    v, f = vol(rng, M, TN)
    x = v * f
    r = {"n": M}
    st = {t: stats(x[:, :t]) for t in range(20, TN + 1, 5)}
    for start in (20, 100):
        for nogo in (True, False):
            looks = [t for t in st if t >= start]
            go, _, _ = method3(x, looks, A2, USEFUL * ISQ, STRESS * ISQ, sh=[1.0] * len(looks), nogo=nogo,
                               S=[st[t] for t in looks])
            r[f"from{start}.{'with' if nogo else 'without'}_nogo"] = int((go > 0).sum())
    return r


# ------------------------------------------------------------------ attacks, all OUTSIDE THE PLAN
def noise(kind, rng, M, T):
    """(M,T) mean 0, unit variance (unconditional); returns x and the long-run sd factor"""
    if kind == "normal":
        return rng.standard_normal((M, T)), 1
    if kind in ("t4", "t3"):
        v, f = vol(rng, M, T, nu=float(kind[1]))
        return v * f, 1
    if kind.startswith("option"):              # option_<p>_<s>: small steady gain, loss of size L with chance p a day
        _, p, s = kind.split("_")
        p, s = 1 / float(p), float(s)
        big = math.sqrt((1 - s * s) / (p * (1 - p)))
        hit = rng.random((M, T)) < p
        return s * rng.standard_normal((M, T)) + p * big - big * hit, 1
    if kind.startswith("sparse"):              # sparse_<share of days>_<sym|skew>
        _, q, sh = kind.split("_")
        q = float(q)
        on = rng.random((M, T)) < q
        if sh == "sym":
            z = rng.standard_normal((M, T)) * np.sqrt(2 / rng.chisquare(4, (M, T)))
        else:                                  # trades win 1 with 95 %, lose 19 with 5 %
            z = np.where(rng.random((M, T)) < 0.95, 1.0, -19.0) / math.sqrt(19)
        return on * z / math.sqrt(q), 1
    if kind.startswith("ar"):
        rho = float(kind[2:])
        v, f = vol(rng, M, T)
        return ar(v * f, rho), math.sqrt((1 + rho) / (1 - rho))
    if kind == "drift":                        # slowly moving mean: AR(0.99) part with 1 % of the variance
        v, f = vol(rng, M, T)
        return math.sqrt(0.99) * v * f + 0.1 * ar(rng.standard_normal((M, T)), 0.99), math.sqrt(0.99 + 0.01 * 199)
    if kind.startswith("volx"):                # volatility times c after the first 126 new sessions
        v, f = vol(rng, M, T)
        v[:, TH + 126:] *= float(kind[4:])
        return v * f, 1
    raise ValueError(kind)


def attack(name, rng, M):
    T = TH + TN
    bits = name.split("|")
    kind, sr = bits[0], float(bits[1])
    q = float(bits[2]) if len(bits) > 2 else 1.0        # true sd / planned sd
    if kind.startswith("regime"):
        _, L, mode = kind.split("_")
        v, f = vol(rng, M, TE + T)
        reg = blocks(1.5, -1.5, int(L), phase=mode != "aligned", first=mode == "good")(rng, M, TE + T)
        x, k = (v * f + reg)[:, TE:], 1
    else:
        x, k = noise(kind, rng, M, T)
    x = x + sr * ISQ * k
    return judge(x, USEFUL * ISQ * k / q, STRESS * ISQ * k / q, A2)


def sixlooks(name, rng, M):
    """six looks, every 84 or every 126 new sessions; same days also judged with one look at the end"""
    _, step, sr = name.split("|")
    step = int(step)
    v, f = vol(rng, M, 6 * step)
    x = v * f + float(sr) * ISQ
    r = {"n": M}
    for K, looks in (("6", [step * j for j in range(1, 7)]), ("3", [2 * step * j for j in range(1, 4)]), ("1", [6 * step])):
        go, no, _ = method3(x, looks, A2, USEFUL * ISQ, STRESS * ISQ, sh=[1.0] if K == "1" else None)
        r[f"go_K{K}"], r[f"nogo_K{K}"] = int((go > 0).sum()), int((no > 0).sum())
    return r


def programme_attack(name, rng, M):
    """12 independent claims (k = 2..13), route P, true mean zero, one kind of noise for all: at least one false GO"""
    kind = name.split("|")[1]
    r, anygo = {"n": M}, np.zeros(M, bool)
    for k in range(2, 14):
        if kind.startswith("regime"):
            v, f = vol(rng, M, TE + TH + TN)
            x = (v * f + blocks(1.5, -1.5, int(kind.split("_")[1]), phase=True)(rng, M, TE + TH + TN))[:, TE + TH:]
            w = 1
        else:
            x, w = noise(kind, rng, M, TN)
        anygo |= method3(x, ROUTES["P"], cf.alpha_for_family(k), USEFUL * ISQ * w, STRESS * ISQ * w)[0] > 0
    r["any_go"] = int(anygo.sum())
    return r


def readings(name, rng, M):
    """sensitivity to open wording: route HP when the 390 old sessions are not a look of their own (4 looks);
    the NO-GO question left out; no useful-effect and no stressed-cost condition"""
    sr = float(name.split("|")[1])
    v, f = vol(rng, M, TH + TN)
    x = v * f + sr * ISQ
    r, u, st = {"n": M}, USEFUL * ISQ, STRESS * ISQ
    for lab, y, looks in (("HP 5 looks", x, ROUTES["HP"]), ("HP 4 looks", x, ROUTES["HP"][1:]), ("P", x[:, TH:], ROUTES["P"])):
        S = [stats(y[:, :t]) for t in looks]
        go, no, _ = method3(y, looks, A2, u, st, S=S)
        r[lab + " go"], r[lab + " nogo"] = int((go > 0).sum()), int((no > 0).sum())
        g2 = method3(y, looks, A2, u, st, nogo=False, S=S)[0] > 0
        r[lab + " go, NO-GO never asked"] = int(g2.sum())
        bare = np.zeros(M, bool)
        for s, w in zip(S, shares(len(looks))):
            bare |= rejects(s, A2 * w)
        r[lab + " go, p value only"] = int(bare.sum())
    return r


def looksize(name, rng, M):
    """size of the bare p value at one look, for the levels method 3 really uses"""
    _, kind, T = name.split("|")
    T = int(T)
    x, _ = noise(kind, rng, M, T)
    s = stats(x)
    r = {"n": M}
    for lab, a in (("a2*0.05", A2 * .05), ("a2*0.10", A2 * .1), ("a2*0.15", A2 * .15), ("a2*0.7", A2 * .7), ("0.05", .05)):
        r["size " + lab] = int(rejects(s, a).sum())
        r["hac only " + lab] = int((s["mean"] / s["se"] >= tcrit(a, T - 1)).sum())
        r["nogo side " + lab] = int(rejects(s, a, 0.0).sum())
    return r


def brute(name, rng, M):
    """check of the shortcut in family(): 50 explicit variants, choice by t statistic"""
    v, f = vol(rng, M, TE)
    x = v[:, None, :] * (math.sqrt(CORR) * f[:, None, :] + math.sqrt(1 - CORR) * rng.standard_normal((M, 50, TE)))
    t = x.mean(2) / x.std(2)
    b = x[np.arange(M), t.argmax(1)]
    y, _ = family(rng, M)
    r = {"n": M}
    for lab, z in (("explicit", b), ("shortcut", y[:, :TE])):
        sr = z.mean(1) / z.std(1) * math.sqrt(YEAR)
        r[f"{lab}.sum_sr"], r[f"{lab}.sum_sr2"] = float(sr.sum()), float((sr ** 2).sum())
        r[f"{lab}.naive"] = int(rejects(stats(z), 0.05).sum())
    return r


# ------------------------------------------------------------------ tasks
NULLP = ["1", "8a", "8b", "9_0.1_0", "9_0.3_0", "10", "14_1.0", "14_1.5"]
ALT = ["sr0.3", "sr0.5", "sr1.0", "sr1.5", "sr2.0", "7", "8c", "9_0.1_1.5", "14_0", "14_0.5"]
TASKS = {}
for s in NULLP + ["8d"]:
    TASKS["S" + s] = ("scen", s, 20000, 250)
for s in ALT:
    TASKS["S" + s] = ("scen", s, 20000 if s in ("sr0.5", "14_0.5") else 4000, 250)
for rho in (0.0, 0.1):
    TASKS[f"S11_P_ar{rho}"] = ("prog", (rho, "P", False), 20000, 250)
    TASKS[f"S11_HP_ar{rho}"] = ("prog", (rho, "HP", False), 20000, 200)
TASKS["S12"] = ("prog", (0.0, "P", True), 20000, 250)
TASKS["S13"] = ("peek", None, 20000, 500)
TASKS["X_brute"] = ("brute", "", 4000, 50)
ATT = ["normal", "t4", "t3", "option_100_0.5", "option_250_0.5", "option_250_0.2", "option_1000_0.2",
       "sparse_0.05_sym", "sparse_0.02_sym", "sparse_0.05_skew", "sparse_0.02_skew", "ar0.5", "drift",
       "volx4", "volx0.25", "regime_126_aligned", "regime_126_random", "regime_252_random", "regime_504_random",
       "regime_252_good"]
for a in ATT:
    TASKS[f"A_{a}|0"] = ("attack", f"{a}|0", 40000, 500)
    if not a.startswith("regime"):
        TASKS[f"A_{a}|0.5"] = ("attack", f"{a}|0.5", 20000, 500)
        TASKS[f"A_{a}|1.5"] = ("attack", f"{a}|1.5", 10000, 500)
for q in (0.5, 2.0):
    for sr in (0, 0.5, 1.0, 1.5, 2.0):
        TASKS[f"A_sd{q}|{sr}"] = ("attack", f"t4|{sr}|{q}", 20000, 500)
for step in (84, 126):
    for sr in (0, 0.5, 1.5, 2.0):
        TASKS[f"K6|{step}|{sr}"] = ("six", f"K6|{step}|{sr}", 20000, 500)
for kind in ("normal", "t4", "t3", "ar0.3", "ar0.5", "option_250_0.2", "sparse_0.02_sym", "sparse_0.05_skew", "drift"):
    for T in (126, 504):
        TASKS[f"L|{kind}|{T}"] = ("look", f"L|{kind}|{T}", 200000, 2000)


for kind in ("t4", "option_100_0.5", "option_250_0.5", "option_250_0.2", "sparse_0.05_skew", "drift", "regime_126", "regime_252"):
    TASKS[f"B|{kind}"] = ("progatt", f"B|{kind}", 20000, 500)
for sr in (0, 0.5, 1.5, 2.0):
    TASKS[f"R|{sr}"] = ("read", f"R|{sr}", 20000, 500)


def chunk(a):
    name, i, m = a
    kind, arg, _, _ = TASKS[name]
    rng = np.random.default_rng(np.random.SeedSequence([SEED, int.from_bytes(name.encode(), "little") % (2 ** 61), i]))
    fn = {"scen": lambda: scen(arg, rng, m), "prog": lambda: programme(rng, m, *arg), "peek": lambda: peeking(rng, m),
          "attack": lambda: attack(arg, rng, m), "six": lambda: sixlooks(arg, rng, m),
          "look": lambda: looksize(arg, rng, m), "brute": lambda: brute(arg, rng, m),
          "progatt": lambda: programme_attack(arg, rng, m), "read": lambda: readings(arg, rng, m)}[kind]
    return name, fn()


def run(names):
    res = json.loads(OUT.read_text()) if OUT.exists() else {}
    with Pool(4) as p:
        for name in names:
            t0 = time.time()
            _, _, n, m = TASKS[name]
            acc = {}
            for _, r in p.imap_unordered(chunk, [(name, i, m) for i in range(n // m)]):
                merge(acc, r)
            N = acc["n"]
            o = {"n": N}
            for k, v in acc.items():
                if k == "n":
                    continue
                if k.endswith("sum_est"):
                    g = acc[k.replace("sum_est", "go")]
                    o[k.replace("sum_est", "mean_yearly_effect_seen_at_GO")] = round(v / g * math.sqrt(YEAR), 3) if g else None
                elif "sum_sr" in k:
                    o[k.replace("sum_", "mean_")] = round(v / N, 4)
                else:
                    o[k] = rate(v, N)
            o["seconds"] = round(time.time() - t0, 1)
            res[name] = o
            OUT.write_text(json.dumps(res, indent=1))
            print(name, o["seconds"], flush=True)


def check():
    """vectorised statistic and decisions against the repository functions, on sample paths of many kinds"""
    rng = np.random.default_rng(5)
    worst, n, dec = 0.0, 0, 0
    for kind in ("normal", "t4", "t3", "ar0.3", "ar0.5", "sparse_0.05_sym", "sparse_0.02_skew", "option_250_0.2"):
        for T in (20, 100, 126, 252, 390, 504, 894, 1444):
            x = noise(kind, rng, 6, T)[0] + 1.5 * ISQ
            s = stats(x)
            for i in range(6):
                if np.ptp(x[i]) == 0:
                    continue
                for shift in (None, 0.05):
                    y = x[i] if shift is None else shift - x[i]
                    ref = cf.hac_t(list(y))
                    m, b = (s["mean"][i], s["bmean"][i]) if shift is None else (shift - s["mean"][i], shift - s["bmean"][i])
                    p = max(cf.student_sf(m / s["se"][i], T - 1), cf.student_sf(b / s["bse"][i], s["B"] - 1)) if s["bse"][i] > 0 else ref["p_one_sided"]
                    worst = max(worst, abs(p - ref["p_one_sided"]) / max(ref["p_one_sided"], 1e-12))
                    for a in (0.3, 0.05, 0.0053):
                        assert bool(rejects({k: (v[i:i+1] if isinstance(v, np.ndarray) else v) for k, v in s.items()}, a, shift)[0]) == (ref["p_one_sided"] <= a)
                        n += 1
                if T >= 100:
                    mine = bool(g4c(x, s, A2, 2)[i])
                    assert mine == (cf.decide(list(x[i]), n_conf=2, family_index=2, family_size=1)["decision"] == "pass"); dec += 1
    print("p value: largest relative difference", worst, "| decisions compared", n, "| G4-C decide() compared", dec)
    print("shares", shares(4), sum(shares(4)), shares(5), sum(shares(5)), "a2", A2, "sum a2..a13", sum(cf.alpha_for_family(k) for k in range(2, 14)),
          "sum a2..inf", 0.05 - cf.alpha_for_family(1))
    sd = []
    for kind in ("t4", "t3", "option_250_0.2", "sparse_0.05_skew", "ar0.3", "drift"):
        x, k = noise(kind, rng, 2000, 2000)
        sd.append((kind, round(float(x.std()), 3), "long-run sd of the mean", round(float(x.mean(1).std() * math.sqrt(2000)), 3), "used", round(k, 3)))
    print(*sd, sep="\n")


def criteria():
    """C1 to C5 from the stored results, in the plan's wording; written back under _criteria"""
    res = json.loads(OUT.read_text())
    bud, out = sum(cf.alpha_for_family(k) for k in range(2, 14)), {}
    out["C1"] = [[t, res[t]["any_go"], bud, res[t]["any_go"][0] <= bud + 2 * res[t]["any_go"][1]]
                 for t in res if t.startswith("S11_")]
    out["C2"] = [[t, r, res[t][r + ".go"], A2, res[t][r + ".go"][0] <= A2 + 2 * res[t][r + ".go"][1]]
                 for t in ("S1", "S8a", "S8b", "S9_0.1_0", "S9_0.3_0", "S10", "S14_1.0") for r in ROUTES]
    out["C3"] = [[t, r, res[t][r + ".nogo"], 0.05, res[t][r + ".nogo"][0] <= 0.05 + 2 * res[t][r + ".nogo"][1]]
                 for t in ("Ssr0.5", "S14_0.5", "Ssr1.0", "S14_0", "Ssr1.5", "S9_0.1_1.5", "Ssr2.0") for r in ROUTES]
    out["C4"] = [[t, r, round(res[t][r + ".g4c"][0] - res[t][r + ".go"][0], 5), 0.07,
                  res[t][r + ".g4c"][0] - res[t][r + ".go"][0] <= 0.07] for t in ("Ssr1.5", "Ssr2.0") for r in ROUTES]
    out["C5"] = [["S12 programme", res["S12"]["any_go_misuse"], bud, res["S12"]["any_go_misuse"][0] > bud + 2 * res["S12"]["any_go_misuse"][1]]]
    out["C5"] += [["S13 " + k, v, A2, v[0] > A2 + 2 * v[1]] for k, v in res["S13"].items() if k.startswith("from")]
    out["passed"] = {c: all(bool(row[-1]) for row in rows) for c, rows in out.items()}
    res["_criteria"] = out
    res["_note"] = "rates are [value, standard error]; tasks S* = plan; A_, B|, K6|, L|, R| = outside the plan; X_ = program check"
    OUT.write_text(json.dumps(res, indent=1))
    print(json.dumps(out, indent=None).replace("]], ", "]],\n"))


if __name__ == "__main__":
    if sys.argv[1] == "check":
        check()
    elif sys.argv[1] == "criteria":
        criteria()
    elif sys.argv[1] == "all":
        run([t for t in TASKS])
    else:
        run([t for t in TASKS if any(t.startswith(p) for p in sys.argv[2:])])
