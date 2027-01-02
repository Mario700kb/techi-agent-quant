"""ONE read-only look at the statistical spread of the recorded trials (operator approval 2027-01-02, section B).
Prints aggregates only: counts, spreads, quantiles of groups with 20 units or more. No quote, no trade, no strategy name, no single
result, no hold-out figure, nothing of OD-07. Runs in its own process, never in the api."""
import hashlib, json, math, os, resource, sys, time
from collections import Counter, defaultdict
from datetime import date
from statistics import NormalDist

import numpy as np
from sqlalchemy import select, text

ND = NormalDist(); Y = 252; SPANS = {"validation_390": 390, "registered_gold_1444": 1444, "lab_7_7_years_1940": 1940}


def group(sr, t):
    """aggregates of one group; sr daily, t lengths (None = not recorded)"""
    x = np.array(sr, float); n = len(x); out = {"units": n, "without_length": sum(1 for v in t if not v or v < 3)}
    if n < 20:
        return out
    noise = np.array([(1 + s * s / 2) / v if v and v >= 3 else 0.0 for s, v in zip(x, t)])
    z = np.array([s * math.sqrt(v) for s, v in zip(x, t) if v and v >= 3]); yr = x * math.sqrt(Y); L = [v for v in t if v and v >= 3]
    naive = float(x.var(ddof=1)); tau2 = max(0.0, naive - float(noise.mean()))
    out |= {"yearly_sharpe": {"mean": yr.mean(), "sd": yr.std(ddof=1), **{f"p{q}": np.percentile(yr, q) for q in (5, 25, 50, 75, 95)}},
            "naive_variance": naive, "sampling_term": float(noise.mean()), "tau2": tau2, "true_spread_yearly": math.sqrt(tau2 * Y),
            "share_below_minus_2_se": float((z < -2).mean()) if len(z) else None, "share_above_2_se": float((z > 2).mean()) if len(z) else None,
            "length": {f"p{q}": float(np.percentile(L, q)) for q in (5, 50, 95)} if L else None}
    return out


def bars(n, tau2, ems):
    """observed yearly Sharpe ratio G4 asks for, normal returns"""
    return {k: round((ems(max(2, int(n)), tau2 + 1 / T) + 1.6448536 / math.sqrt(T - 1)) * math.sqrt(Y), 3) for k, T in SPANS.items()}


def describe(session):
    from maq_api.db.models import EvolutionMember
    from maq_api.research import trial_ledger as tl
    from maq_api.routes.research_learning import _all_returns
    from maq_api.services import research_experiments as exps
    from maq_markets.backtest.metrics import expected_max_sharpe as ems

    series, grids, made = [], {}, tl.canonical_series
    unit = tl._screening_unit

    def keep(daily, days, **kw):
        found = made(daily, days, **kw); keep.last = found; return found

    def each(status, metrics, window):
        keep.last = None; answer = unit(status, metrics, window)
        if answer[0] is None:
            series.append(None)
        else:
            d = tuple(sorted(keep.last[0])); series.append((grids.setdefault(d, d), np.array([keep.last[0][v] for v in d], np.float32)))
        return answer

    tl.canonical_series, tl._screening_unit = keep, each
    try:
        led = tl.accounting(session, _all_returns(session), exps.reruns(session), exps.stress_scenarios(session), exps.reevaluations(session))
    finally:
        tl.canonical_series, tl._screening_unit = made, unit
    units = led["selection"]["units"]; out = {"format": "techi-ledger-spread/1", "ledger": led["format"], "status": led["status"],
        "n_sel": led["n_sel"], "n_raw": led["n_raw"], "components": led["components"], "selection": {k: v for k, v in led["selection"].items() if isinstance(v, int)}}
    who = defaultdict(lambda: ([], []))
    for u in units:
        if u["sharpe"] is not None:
            who[u["kind"]][0].append(float(u["sharpe"])); who[u["kind"]][1].append(u.get("t"))
    k = sum(len(v[0]) for v in who.values()); S, L = led["_sel_sharpes"], led["_sel_lengths"]
    who["evolution"] = (list(S[k:]), list(L[k:]))
    out["groups"] = {g: group(*v) for g, v in who.items()}
    whole = group(S, L); out["all"] = whole; n = led["n_sel"]; t2 = whole["tau2"]
    x, t = np.array(S), np.array([v or 0 for v in L]); z = x * np.sqrt(t)
    out["bar_today"] = bars(n, t2, ems)
    what = {"chance_spread_only": (n, 0.0)}
    for name, mask in {"without_clear_losers_in_the_spread": ~(z < -2), "without_units_without_length": t >= 3,
                       **{f"spread_without_{g}": np.array([True] * len(x)) for g in who}}.items():
        if name.startswith("spread_without_"):
            g = name[15:]; order = [u["kind"] for u in units if u["sharpe"] is not None] + ["evolution"] * len(who["evolution"][0])
            mask = np.array([o != g for o in order])
        if mask.sum() >= 20:
            what[name] = (n, group(x[mask], [int(v) or None for v in t[mask]])["tau2"])
    what["count_without_evolution"] = (n - led["selection"]["evolution_screened_hypotheses"], t2)
    what["count_without_evolution_chance_spread"] = (n - led["selection"]["evolution_screened_hypotheses"], 0.0)
    out["what_if_diagnosis_only"] = {k: {"n": int(a), "true_spread_yearly": round(math.sqrt(b * Y), 3), "bar": bars(a, b, ems)} for k, (a, b) in what.items()}
    out["sharpe_lengths_of_evolution_basis"] = led["evolution_series"]["bases"]
    # how many different things the evolution really tried: correlation and repeated series, by common window
    rows, seen = [], set()
    for key, camp, origin in session.execute(select(EvolutionMember.member_key, EvolutionMember.campaign_key, EvolutionMember.origin).order_by(EvolutionMember.id)):
        if key not in seen:
            seen.add(key); rows.append((camp, origin))
    assert len(rows) == len(series)
    out["evolution_origin"] = dict(Counter(o for _, o in rows)); sizes = Counter(c for c, _ in rows)
    out["evolution_campaigns"] = {"number": len(sizes), "median_size": float(np.median(list(sizes.values()))) if sizes else 0, "largest": max(sizes.values(), default=0)}
    lo, hi = date(2022, 1, 1), date(2023, 12, 31); by = defaultdict(list); edge = {"series_touching_2022_2023": 0, "series_touching_2026_08_10": 0}
    for s in series:
        if s:
            d, v_ = s; edge["series_touching_2022_2023"] += any(lo <= v <= hi for v in d); edge["series_touching_2026_08_10"] += d[-1] >= date(2026, 8, 10)
            by[d].append(v_)
    out["periods"] = edge; reps, blocks = Counter(), []
    for d, m in by.items():
        a = np.array(m, float); reps.update(hashlib.sha256((str(len(d)) + str(d[0])).encode() + np.round(r, 6).tobytes()).hexdigest() for r in a)
        if len(a) >= 20 and len(d) >= 30:
            a = a - a.mean(1, keepdims=True); sd = a.std(1); a = a[sd > 0] / sd[sd > 0][:, None]; n_, T = a.shape
            total = float((a.sum(0) ** 2).sum() / T); mean_r = (total - n_) / (n_ * (n_ - 1)); C = (a.T @ a) if T < n_ else (a @ a.T); w = np.clip(np.linalg.eigvalsh(C), 0, None)
            blocks.append({"units": n_, "sessions": T, "mean_correlation": round(mean_r, 4), "participation": round(float(w.sum() ** 2 / (w ** 2).sum()), 1)})
    out["evolution_similarity"] = {"series": sum(reps.values()), "different_series": len(reps), "blocks_by_common_window": sorted(blocks, key=lambda b: -b["units"])[:12]}
    out["factory_runs_by_program"] = sorted(led["reported"]["factory_by_family"].values(), reverse=True)
    vers = Counter(u["strategy_version"] for u in units); out["tested_versions"] = {"versions": len(vers), "units_per_version_max": max(vers.values(), default=0)}
    return json.loads(json.dumps(out, default=lambda v: float(v)))


def main():
    from maq_api.db.session import Database
    from maq_api.settings import ApiSettings
    resource.setrlimit(resource.RLIMIT_DATA, (750 << 20, 750 << 20)); os.nice(19); start = time.time()
    with Database(ApiSettings.from_env().database_url).session() as s:
        s.execute(text("SET TRANSACTION READ ONLY")); assert s.execute(text("SHOW transaction_read_only")).scalar() == "on"
        s.execute(text("SET LOCAL statement_timeout = '240s'"))
        out = describe(s); assert not s.new and not s.dirty and not s.deleted; s.rollback()
    out["seconds"] = round(time.time() - start, 1)

    def r(v):
        return float(f"{v:.5g}") if isinstance(v, float) else {k: r(x) for k, x in v.items()} if isinstance(v, dict) else [r(x) for x in v] if isinstance(v, list) else v
    print(json.dumps(r(out), indent=1))


if __name__ == "__main__":
    main()
