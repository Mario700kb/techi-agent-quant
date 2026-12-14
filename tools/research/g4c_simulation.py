"""MCI: bounded deterministic Monte Carlo of the G4-C rule (techi-g4c/1). Synthetic returns only.

Vectorized re-implementation of ``maq_api.research.confirmatory.decide`` (checked against it on sample paths at the
start: identical decisions and statistics to 1e-9). Seeds are fixed; every number in the output is reproducible.

    uv run python tools/research/g4c_simulation.py --out <file.json> [--reps 4000]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np

from maq_api.research import confirmatory as g4c

GAMMA = 0.5772156649015329
_N = NormalDist()
_ERFC = np.vectorize(math.erfc, otypes=[float])
_SF = np.vectorize(g4c.student_sf, otypes=[float])


def ncdf(x: np.ndarray) -> np.ndarray:
    return 0.5 * _ERFC(-np.asarray(x, dtype=float) / math.sqrt(2.0))


def expected_max(n: int) -> float:
    if n == 1:
        return 0.0
    return (1 - GAMMA) * _N.inv_cdf(1 - 1 / n) + GAMMA * _N.inv_cdf(1 - 1 / (n * math.e))


def decide_batch(x: np.ndarray, *, n_conf: int, alpha: float) -> dict[str, np.ndarray]:
    """x: (reps, T). Returns boolean arrays (pass, dsr_ok, hac_ok, direction)."""
    reps, t = x.shape
    mean = x.mean(axis=1, keepdims=True)
    d = x - mean
    g0 = (d * d).mean(axis=1)
    phi = np.where(g0 > 0, (d[:, 1:] * d[:, :-1]).sum(axis=1) / (np.where(g0 > 0, g0, 1) * t), 0.0)
    phi = np.clip(phi + (1 + 3 * phi) / t, -g4c.PHI_CAP, g4c.PHI_CAP)
    e = d[:, 1:] - phi[:, None] * d[:, :-1]
    n = e.shape[1]
    e = e - e.mean(axis=1, keepdims=True)
    lag = g4c.nw_lag(t)
    lrv_e = (e * e).sum(axis=1) / n
    for j in range(1, lag + 1):
        lrv_e += 2 * (1 - j / (lag + 1)) * (e[:, j:] * e[:, :-j]).sum(axis=1) / n
    lrv = np.maximum(np.maximum(lrv_e / (1 - phi) ** 2, g0), 1e-300)
    m = mean[:, 0]
    tstat = m / np.sqrt(lrv / t)
    b = max(8, math.isqrt(t))
    size = t // b
    bm = x[:, t - b * size:].reshape(reps, b, size).mean(axis=2)
    bm_t = bm.mean(axis=1) / (bm.std(axis=1, ddof=1) / math.sqrt(b))
    p = np.maximum(_SF(tstat, t - 1), _SF(bm_t, b - 1))
    t_eff = t * g0 / lrv
    sd = np.sqrt(g0)
    sr = m / sd
    z = d / sd[:, None]
    skew = (z**3).mean(axis=1)
    kurt = (z**4).mean(axis=1)
    sr0 = np.sqrt(1.0 / t_eff) * expected_max(n_conf)
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    dsr = np.where((denom > 0) & (t_eff >= 2),
                   ncdf((sr - sr0) * np.sqrt(np.maximum(t_eff - 1, 0)) / np.sqrt(np.where(denom > 0, denom, 1))),
                   0.0)  # fmt: skip
    dsr_ok = dsr >= g4c.DSR_THRESHOLD
    hac_ok = p <= alpha
    direction = m > 0
    return {"pass": dsr_ok & hac_ok & direction & (t >= g4c.MIN_T), "dsr": dsr_ok & direction, "hac": hac_ok & direction,
            "dsr_value": dsr, "p": p}  # fmt: skip


# ------------------------------------------------------------------ return generators (unit variance noise)
def noise(rng: np.random.Generator, reps: int, t: int, kind: str) -> np.ndarray:
    if kind == "iid_normal":
        return rng.standard_normal((reps, t))
    if kind == "t3":
        return rng.standard_t(3, (reps, t)) / math.sqrt(3.0)
    if kind == "t4":
        return rng.standard_t(4, (reps, t)) / math.sqrt(2.0)
    if kind.startswith("ar"):
        phi = float(kind[2:])
        e = rng.standard_normal((reps, t)) * math.sqrt(1 - phi * phi)
        out = np.empty_like(e)
        out[:, 0] = rng.standard_normal(reps)
        for i in range(1, t):
            out[:, i] = phi * out[:, i - 1] + e[:, i]
        return out
    if kind == "garch":  # volatility clustering (GARCH(1,1) 0.05/0.90, unit unconditional variance), t(5) shocks
        w, a, b = 0.05, 0.05, 0.90
        h = np.full(reps, w / (1 - a - b))
        out = np.empty((reps, t))
        shocks = rng.standard_t(5, (reps, t)) / math.sqrt(5 / 3)
        for i in range(t):
            out[:, i] = np.sqrt(h) * shocks[:, i]
            h = w + a * out[:, i] ** 2 + b * h
        return out
    raise ValueError(kind)


def crosscheck(rng: np.random.Generator) -> dict[str, Any]:
    """The vectorized rule equals the module's ``decide`` on sample paths."""
    worst = 0.0
    same = 0
    for kind in ("iid_normal", "ar0.3", "t3"):
        x = noise(rng, 20, 300, kind) + 0.12
        got = decide_batch(x, n_conf=3, alpha=g4c.alpha_for_family(2) / 2)
        for i in range(20):
            ref = g4c.decide(x[i].tolist(), n_conf=3, family_index=2, family_size=2)
            same += int(bool(got["pass"][i]) == (ref["decision"] == "pass"))
            worst = max(worst, abs(got["dsr_value"][i] - ref["dsr"]), abs(got["p"][i] - ref["hac_p"]))
    return {"paths": 60, "same_decision": same, "max_abs_difference": worst}


# ------------------------------------------------------------------ scenarios
def size_single(rng: np.random.Generator, reps: int) -> list[dict[str, Any]]:
    rows = []
    for t in (256, 1500):
        for kind in ("iid_normal", "ar0.3", "ar0.6", "t3", "garch"):
            x = noise(rng, reps, t, kind)
            for k, m in ((1, 1), (1, 3), (5, 1)):
                alpha = g4c.alpha_for_family(k) / m
                got = decide_batch(x, n_conf=m if k == 1 else 5 * m, alpha=alpha)
                rows.append({"t": t, "returns": kind, "family_index": k, "family_size": m,
                             "alpha_per_test": round(alpha, 6), "rejection_rate": float(got["pass"].mean()),
                             "dsr_only_rate": float(got["dsr"].mean()), "hac_only_rate": float(got["hac"].mean()),
                             "mc_se": round(math.sqrt(max(alpha, 1e-6) * (1 - alpha) / reps), 5)})  # fmt: skip
    return rows


def correlated_family(rng: np.random.Generator, reps: int) -> list[dict[str, Any]]:
    """m hypotheses on the same data with pairwise correlation rho; FWER of the family under the null."""
    rows = []
    for t, m, rho in ((256, 5, 0.7), (256, 5, 0.0), (1500, 3, 0.9)):
        common = rng.standard_normal((reps, t))
        any_pass = np.zeros(reps, dtype=bool)
        for _ in range(m):
            x = math.sqrt(rho) * common + math.sqrt(1 - rho) * rng.standard_normal((reps, t))
            any_pass |= decide_batch(x, n_conf=m, alpha=g4c.alpha_for_family(1) / m)["pass"]
        rows.append({"t": t, "hypotheses": m, "correlation": rho, "family_alpha": round(g4c.alpha_for_family(1), 6),
                     "fwer": float(any_pass.mean())})  # fmt: skip
    return rows


def lifetime(rng: np.random.Generator, lifetimes: int, families: int, kind: str, t: int) -> dict[str, Any]:
    """A whole program: ``families`` sequential families of 1-3 null hypotheses, N_conf cumulative, alpha_k spent."""
    sizes = rng.integers(1, 4, size=families)
    any_pass = np.zeros(lifetimes, dtype=bool)
    first_k = []
    n_conf = 0
    per_family = []
    for k, m in enumerate(sizes, start=1):
        n_conf += int(m)
        fam = np.zeros(lifetimes, dtype=bool)
        for _ in range(int(m)):
            fam |= decide_batch(noise(rng, lifetimes, t, kind), n_conf=n_conf,
                                alpha=g4c.alpha_for_family(k) / int(m))["pass"]  # fmt: skip
        newly = fam & ~any_pass
        first_k.append(int(newly.sum()))
        any_pass |= fam
        per_family.append(float(fam.mean()))
    return {"returns": kind, "t": t, "families": families, "hypotheses": int(sizes.sum()), "lifetimes": lifetimes,
            "lifetime_fwer": float(any_pass.mean()), "bound": g4c.LIFETIME_ALPHA,
            "spent": round(sum(g4c.alpha_for_family(k) for k in range(1, families + 1)), 6),
            "per_family_rate_first5": per_family[:5]}  # fmt: skip


def adaptive(rng: np.random.Generator, reps: int) -> list[dict[str, Any]]:
    """Selection of the best of 50 null strategies, then confirmation. Valid: selected on independent data (D),
    confirmed on unseen E. Invalid (what one-look and burned windows prevent): selected on E and confirmed on E."""
    t, k = 256, 50
    alpha = g4c.alpha_for_family(1)
    d_scores = rng.standard_normal((reps, k))  # selection statistic on D: independent of E under the null
    best = d_scores.argmax(axis=1)
    e = rng.standard_normal((reps, k, t))
    valid = decide_batch(e[np.arange(reps), best], n_conf=1, alpha=alpha)["pass"].mean()
    e_means = e.mean(axis=2)
    best_e = e_means.argmax(axis=1)
    invalid = decide_batch(e[np.arange(reps), best_e], n_conf=1, alpha=alpha)["pass"].mean()
    return [{"selection": "best of 50 on independent D, one look on E", "false_positive_rate": float(valid),
             "alpha": round(alpha, 6)},
            {"selection": "best of 50 on E itself, then tested on E (refused by one-look / burned windows)",
             "false_positive_rate": float(invalid), "alpha": round(alpha, 6)}]  # fmt: skip


def power(rng: np.random.Generator, reps: int) -> list[dict[str, Any]]:
    rows = []
    cases = [("event", 256, sr, None) for sr in (0.10, 0.15, 0.20, 0.25, 0.30)]
    cases += [("daily", 1500, sr_a / math.sqrt(252), sr_a) for sr_a in (0.5, 1.0, 1.5, 2.0, 3.0)]
    cases += [("daily", 2000, sr_a / math.sqrt(252), sr_a) for sr_a in (1.0, 1.5, 2.0)]
    for unit, t, sr, sr_a in cases:
        for kind in ("iid_normal", "t4", "ar0.2"):
            x = noise(rng, reps, t, kind) + sr
            for k, m in ((1, 1), (1, 3), (3, 3), (10, 1)):
                n_conf = m if k == 1 else (k - 1) * 2 + m
                got = decide_batch(x, n_conf=n_conf, alpha=g4c.alpha_for_family(k) / m)
                rows.append({"unit": unit, "t": t, "sr_per_obs": round(sr, 5), "sr_annual": sr_a, "returns": kind,
                             "family_index": k, "family_size": m, "n_conf": n_conf,
                             "power": float(got["pass"].mean()), "power_dsr_only": float(got["dsr"].mean()),
                             "power_hac_only": float(got["hac"].mean())})  # fmt: skip
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--reps", type=int, default=4000)
    ap.add_argument("--lifetimes", type=int, default=4000)
    args = ap.parse_args(argv)
    started = time.time()
    rng = np.random.default_rng(20261214)
    out: dict[str, Any] = {"format": "techi-g4c-simulation/1", "rule": g4c.FORMAT, "seed": 20261214,
                           "reps": args.reps, "dsr_threshold": g4c.DSR_THRESHOLD, "min_t": g4c.MIN_T,
                           "lifetime_alpha": g4c.LIFETIME_ALPHA}  # fmt: skip
    out["crosscheck"] = crosscheck(rng)
    out["size_single_test"] = size_single(rng, args.reps)
    out["correlated_family"] = correlated_family(rng, args.reps)
    out["lifetime"] = [lifetime(rng, args.lifetimes, 30, kind, 256) for kind in ("iid_normal", "ar0.3", "t3")]
    out["lifetime"].append(lifetime(rng, args.lifetimes // 2, 10, "garch", 1500))
    out["adaptive_selection"] = adaptive(rng, args.reps)
    out["power"] = power(rng, args.reps)
    out["seconds"] = round(time.time() - started, 1)
    Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps({"crosscheck": out["crosscheck"], "lifetime": out["lifetime"], "seconds": out["seconds"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
