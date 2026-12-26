"""R4 statistics of the preregistered scalping study (``techi-scalp-study-report/1``). Pure, read only, deterministic.

Input: the research engine results (``techi-research-result/2`` with the ``scalping`` block of
``research_engine.scalp_replay``) of one stage, ``{variant id: {cost scenario id: result}}``. Output: one report with
every variant, failed ones included (a variant is never dropped), and the frozen acceptance rules of
``docs/phase-3/STRATEGY_RESEARCH_PREREG_2026_12_21.json`` evaluated exactly:

1. >= 100 trades (G5) and the existing development gates (``research.qualification.gates``, as the development screen
   ``qualification._screen`` applies them: the base run AND every stress run pass G1, G2, G3 and G5);
2. net expectancy > 0 R (mean money R) after the combined stress scenario;
3. mean R minus B0's mean R >= +0.10 R with the 95 % block-bootstrap lower bound > 0 (blocks of one trading session,
   ``scalping.schedule.session_date``: positions of a session are dependent, sessions are resampled whole);
4. G2 (``benchmark``, techi-random-benchmark/1) as today (part of 1);
5. every variant counted: the evidence is registered as ``variant`` trials (``scalp_study.experiment_trials``); G4 (DSR
   at the binding N_sel) is reported as a diagnostic when the caller hands in the trial ledger.

Added by the operator's D3 (in addition to DSR / N_sel, never instead of them): the one-sided bootstrap p-values of
criterion 3 are Holm-corrected over the WHOLE preregistered variant family (a missing variant counts with p = 1) and a
candidate needs an adjusted p <= 0.025 (the one-sided level of the 95 % two-sided interval).

Robustness (2020-2021) is evaluated only for development candidates, with the same variant documents (no re-tuning):
the same signs (base mean R > 0, combined stress mean R > 0, delta vs B0 > 0). A qualification is never forced: a
variant that misses any rule is NO-GO with its reasons; GO means only "a P5 protocol may be drafted", which still needs
its own forward shadow observation and the existing activation gates.
"""

from __future__ import annotations

import random
import statistics
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from maq_api.research import evidence, qualification
from maq_api.research import scalp_study as study

FORMAT: Final = "techi-scalp-study-report/1"
RESAMPLES: Final = 10_000
SEED: Final = 20261221
CI: Final = 0.95
HOLM_ALPHA_ONE_SIDED: Final = 0.025
MIN_TRADES: Final = qualification.G5_MIN_TRADES
DELTA_MIN_R: Final = 0.10
STRESS_GATES: Final = ("G1", "G2", "G3", "G5")  # the development screen: every gate on every record
BASE_GATES: Final = ("G1", "G2", "G3", "G5")
EPS: Final = 1e-9

Rows = list[tuple[str, float]]  # (session date, money R)


# ---------------------------------------------------------------------------- primitives
def rows_of(result: Mapping[str, Any], *, reliable_only: bool = False,
            keep: Callable[[Mapping[str, Any]], bool] | None = None) -> Rows:  # fmt: skip
    """(session date, money R) of every trade; ``reliable_only`` leaves out inconclusive trades (gap_unresolved,
    data_end, a gap while open), ``keep`` any other trade."""
    trades = (result.get("scalping") or {}).get("trades") or []
    return [(str(t["session_date"]), float(t["money_r"])) for t in trades
            if (not reliable_only or t.get("evidence") == "reliable") and (keep is None or keep(t))]  # fmt: skip


def _sensitivity(vid: str, stage: str, runs: Mapping[str, Mapping[str, Any]], b0: Mapping[str, Any] | None,
                 resamples: int) -> dict[str, Any]:  # fmt: skip
    """Reported only (the frozen acceptance keeps the preregistered definition): the acceptance numbers without the
    inconclusive trades, and for S9 the paired delta on the sessions where B0 could also have passed S9's 20-day
    ATR(M5) warm-up (B0 trades with a known ATR(M5) percentile, from its first such session on)."""
    base = runs.get("base") or {}
    rows = rows_of(base, reliable_only=True)
    combined = rows_of(runs.get("combined_stress") or {}, reliable_only=True)
    out: dict[str, Any] = {"reliable_only": {
        "trades": len(rows), "mean_r": _mean([r for _, r in rows]),
        "combined_stress_mean_r": _mean([r for _, r in combined]) if "combined_stress" in runs else None,
        "delta_vs_b0": (block_bootstrap(rows, rows_of(b0, reliable_only=True), resamples=resamples,
                                        seed=f"{stage}:{vid}:delta:reliable")
                        if b0 is not None and vid != study.BASELINE_ID else None)}}  # fmt: skip
    if b0 is not None and study.BY_ID[vid]["hypothesis"] == "S9":
        eligible = [str(t["session_date"]) for t in (b0.get("scalping") or {}).get("trades") or []
                    if (t.get("regime") or {}).get("atr_m5_percentile") is not None]  # fmt: skip
        first = min(eligible) if eligible else None
        if first is None:
            out["s9_eligible_sessions"] = {"available": False, "reason": "no B0 trade after the warm-up"}
        else:
            after = lambda t: str(t["session_date"]) >= first  # noqa: E731
            out["s9_eligible_sessions"] = {"from_session": first, **block_bootstrap(
                rows_of(base, keep=after), rows_of(b0, keep=after), resamples=resamples,
                seed=f"{stage}:{vid}:delta:s9_eligible")}  # fmt: skip
    return out


def _days(*sets: Rows) -> list[str]:
    return sorted({d for rows in sets for d, _ in rows})


def _per_day(rows: Rows, days: Sequence[str]) -> list[tuple[float, int]]:
    acc: dict[str, list[float]] = defaultdict(list)
    for d, r in rows:
        acc[d].append(r)
    return [(sum(acc[d]), len(acc[d])) for d in days]


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    k = (len(sorted_values) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def block_bootstrap(rows: Rows, baseline: Rows | None = None, *, resamples: int = RESAMPLES, seed: str = "",
                    ci: float = CI) -> dict[str, Any]:  # fmt: skip
    """Mean money R (or, with ``baseline``, the difference of the two means) and its percentile interval from
    ``resamples`` draws of whole sessions with replacement (both series on the SAME drawn sessions). ``p_le_zero`` =
    the one-sided bootstrap p of "the statistic <= 0": (1 + #draws <= 0) / (1 + draws)."""
    if not rows or (baseline is not None and not baseline):
        return {"available": False, "reason": "no trades"}
    days = _days(rows, *([baseline] if baseline is not None else []))
    own = _per_day(rows, days)
    other = _per_day(baseline, days) if baseline is not None else None

    def stat(index: Sequence[int]) -> float | None:
        s, n = sum(own[k][0] for k in index), sum(own[k][1] for k in index)
        if n == 0:
            return None
        if other is None:
            return s / n
        s2, n2 = sum(other[k][0] for k in index), sum(other[k][1] for k in index)
        return None if n2 == 0 else s / n - s2 / n2

    point = stat(range(len(days)))
    assert point is not None
    rng = random.Random(f"{SEED}:{seed}")  # noqa: S311 - a seeded, reproducible bootstrap, not a secret
    k = len(days)
    draws = [v for _ in range(resamples) if (v := stat(rng.choices(range(k), k=k))) is not None]
    draws.sort()
    tail = (1 - ci) / 2
    return {"available": True, "estimate": round(point, 6), "ci_low": round(_percentile(draws, tail), 6),
            "ci_high": round(_percentile(draws, 1 - tail), 6),
            "p_le_zero": round((1 + sum(1 for v in draws if v <= 0)) / (1 + len(draws)), 6),
            "sessions": k, "resamples": len(draws), "block": "1 trading session (New York close, scalping.schedule)",
            "ci": ci}  # fmt: skip


def session_interval(rows: Rows, *, min_sessions: int = 5) -> dict[str, Any]:
    """The mean and its 95 % interval without resampling, for pages: whole sessions are the independent units (cluster-robust,
    Student's t of the sessions). ``ci_low`` is None below ``min_sessions``: a mean of so few sessions has no honest interval. Equal
    values in every session (a share of 0 or 1) get the Wilson interval of the sessions, never an interval of width 0."""
    days = _days(rows)
    n, k = len(rows), len(days)
    if not n:
        return {"estimate": None, "ci_low": None, "ci_high": None, "n": 0, "sessions": 0}
    mean = sum(v for _, v in rows) / n
    out = {"estimate": round(mean, 6), "ci_low": None, "ci_high": None, "n": n, "sessions": k}
    if k < min_sessions:
        return out
    spread = sum((total - mean * m) ** 2 for total, m in _per_day(rows, days))
    free, z = k - 1, 1.959964
    t = z + (z**3 + z) / (4 * free) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * free**2)  # Cornish-Fisher, enough from 4 on
    if spread > 1e-18:
        half = t * (spread * k / free) ** 0.5 / n
        return {**out, "ci_low": round(mean - half, 6), "ci_high": round(mean + half, 6)}
    if mean in (0.0, 1.0):
        edge = z * z / (k + z * z)
        return {**out, "ci_low": round(mean * (1 - edge), 6), "ci_high": round(mean + (1 - mean) * edge, 6)}
    return out


def holm(pvalues: Mapping[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p-values (step-down, monotone, capped at 1)."""
    ordered = sorted(pvalues.items(), key=lambda kv: (kv[1], kv[0]))
    m, running, out = len(ordered), 0.0, {}
    for rank, (name, p) in enumerate(ordered):
        running = max(running, min(1.0, (m - rank) * p))
        out[name] = round(running, 6)
    return out


def _mean(values: Sequence[float]) -> float | None:
    return round(statistics.fmean(values), 6) if values else None


def _median(values: Sequence[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def group(trades: Sequence[Mapping[str, Any]], key: Callable[[Mapping[str, Any]], Any]) -> dict[str, Any]:
    out: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for t in trades:
        out[str(key(t))].append(t)
    return {k: {"trades": len(v), "mean_r": _mean([float(t["money_r"]) for t in v]),
                "win_rate": round(sum(1 for t in v if float(t["net"]) > 0) / len(v), 4),
                "net": round(sum(float(t["net"]) for t in v), 2)} for k, v in sorted(out.items())}  # fmt: skip


def _band(pct: Any) -> str:
    if pct is None:
        return "unavailable"
    return "below_0.2" if pct < 0.2 else "above_0.8" if pct > 0.8 else "0.2-0.8"


def diagnostics(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """S1, S10, S11, S12, regimes and excursions of one run (descriptive; never a gate)."""

    def loc(t: Mapping[str, Any]) -> str:
        v = t["s1"]["close_location"]
        return "unavailable" if v is None else ("[0,0.25)" if v < 0.25 else "[0.25,0.5)" if v < 0.5
                                                else "[0.5,0.75)" if v < 0.75 else "[0.75,1]")  # fmt: skip

    stops = [t for t in trades if t["exit_reason"] == "stop_loss"]
    s1 = {"by_close_location": group(trades, loc),
          "stop_over_bar_range_median": _median([t["s1"]["stop_over_bar_range"] for t in trades
                                                 if t["s1"]["stop_over_bar_range"] is not None]),
          "seconds_to_stop_median": _median([t["s1"]["seconds_to_exit"] for t in stops]),
          "stopped_within_120s": sum(1 for t in stops if t["s1"]["seconds_to_exit"] <= 120), "stops": len(stops)}  # fmt: skip
    s11: dict[str, dict[str, Any]] = {}
    for t in trades:
        bucket = s11.setdefault(study.stop_width_bucket(float(t["stop_distance"])), {})
        for h, outcome in t["excursions"]["s11"].items():
            cell = bucket.setdefault(f"{h}m", {"n": 0, "target_first": 0, "stop_first": 0, "neither": 0,
                                               "insufficient_data": 0})  # fmt: skip
            if outcome == "insufficient_data":
                cell["insufficient_data"] += 1
                continue
            cell["n"] += 1
            cell[{"target": "target_first", "stop": "stop_first"}.get(outcome, "neither")] += 1
    for bucket in s11.values():
        for cell in bucket.values():
            n = cell["n"]
            cell["p_target_first"] = round(cell["target_first"] / n, 4) if n else None
    exc = [t["excursions"] for t in trades]
    h15 = [e["horizon_15"] for e in exc if e["horizon_15"].get("status") == "ok"]
    excursions = {
        "until_exit": {k: _median([e["until_exit"][k] for e in exc]) for k in ("mfe", "mae", "mfe_r", "mae_r")},
        "horizon_15": {k: _median([e[k] for e in h15]) for k in ("mfe", "mae", "mfe_r", "mae_r")},
        "horizon_15_insufficient": len(exc) - len(h15),
        "money_r_median": _median([float(t["money_r"]) for t in trades]),
        "units": "price (USD per ounce) and price R = excursion / stop distance; money R = net / planned loss, apart",
    }  # fmt: skip
    return {"S1": s1, "S10_by_side": group(trades, lambda t: t["side"]),
            "S11_by_stop_width": dict(sorted(s11.items())), "S12_by_session": group(trades, lambda t: t["session"]),
            "by_strategy": group(trades, lambda t: t["strategy"]),
            "by_regime_atr_m5_percentile": group(trades, lambda t: _band(t["regime"]["atr_m5_percentile"])),
            "by_regime_h1_trend": group(trades, lambda t: t["regime"]["h1_trend"]),
            "by_exit": group(trades, lambda t: t["exit_reason"]),
            "inconclusive_trades": sum(1 for t in trades if t["evidence"] != "reliable"),
            "excursions": excursions}  # fmt: skip


def record(result: Mapping[str, Any]) -> dict[str, Any]:
    """The evidence metrics the importer would compute (``evidence.compute_metrics`` on the same trades.csv) and the
    existing gates (``qualification.gates``) of one run."""
    rows = evidence.read_trades(evidence.trades_csv(list(result.get("trade_list") or [])))
    metrics = evidence.compute_metrics(rows).model_dump(mode="json")
    trades = list((result.get("scalping") or {}).get("trades") or [])
    gates = qualification.gates({"trades": len(rows), "net": metrics["net"],
                                 "metrics": {**metrics, "benchmark": result.get("benchmark")}})  # fmt: skip
    return {"trades": len(rows), "net": metrics["net"], "expectancy": metrics["expectancy"],
            "max_drawdown": metrics["max_drawdown"], "win_rate": metrics["win_rate"],
            "mean_r": _mean([float(t["money_r"]) for t in trades]), "gates": gates,
            "g2": {k: (result.get("benchmark") or {}).get(k) for k in ("p95", "median", "strategy_net", "g2_pass")}}  # fmt: skip


def scenario_problems(runs: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Each run must be its preregistered scenario of ONE profile, strategy, dataset and window (a stress never
    lowers a cost); a missing scenario is a problem."""
    problems = [f"missing scenario {s}" for s in study.SCENARIOS.values() if s not in runs]
    base = runs.get("base")
    if base is None:
        return problems
    ex = (base.get("scalping") or {}).get("execution") or {}
    slip, com = float(ex.get("slippage") or 0), float(ex.get("commission_per_lot") or 0)
    same = ("strategy_version", "dataset", "window")
    for sid, run in runs.items():
        if any(run.get(k) != base.get(k) for k in same):
            problems.append(f"{sid}: another strategy, dataset or window than the base run")
        if (run.get("costs") or {}).get("cost_profile") != (base.get("costs") or {}).get("cost_profile"):
            problems.append(f"{sid}: another cost profile than the base run")
        e = (run.get("scalping") or {}).get("execution") or {}
        spread, s, c = float(e.get("spread_multiplier") or 0), float(e.get("slippage") or 0), float(
            e.get("commission_per_lot") or 0)
        expected = {"base": spread == 1 and abs(s - slip) < EPS and abs(c - com) < EPS,
                    "spread_x1_5": abs(spread - 1.5) < EPS and abs(s - slip) < EPS and abs(c - com) < EPS,
                    "spread_x2": abs(spread - 2.0) < EPS and abs(s - slip) < EPS and abs(c - com) < EPS,
                    "slippage_x2": spread == 1 and abs(s - 2 * slip) < 1e-6 and abs(c - com) < EPS,
                    "combined_stress": abs(spread - 2.0) < EPS and abs(s - 2 * slip) < 1e-6 and abs(c - com) < EPS}.get(sid)  # fmt: skip
        if expected is False:
            problems.append(f"{sid}: its cost scenario is not the preregistered definition (spread x{spread:g}, "
                            f"slippage {s:g}, commission {c:g})")  # fmt: skip
        if expected is None:
            problems.append(f"{sid}: not a preregistered scenario")
    return problems


# ---------------------------------------------------------------------------- the report
def evaluate(stage: str, results: Mapping[str, Mapping[str, Mapping[str, Any]]], *,
             ledger: Mapping[str, Any] | None = None, resamples: int = RESAMPLES) -> dict[str, Any]:  # fmt: skip
    """The development report of every preregistered variant (``stage`` ``development``) with the frozen
    acceptance rules, or the descriptive report of another stage (robustness: see ``evaluate_robustness``)."""
    from maq_api.research import trial_ledger

    b0 = (results.get(study.BASELINE_ID) or {}).get("base")
    b0_rows = rows_of(b0) if b0 is not None else []
    variants: dict[str, dict[str, Any]] = {}
    pvalues: dict[str, float] = {}
    for doc in study.GRID:
        vid = doc["id"]
        runs = results.get(vid) or {}
        entry: dict[str, Any] = {"id": vid, "hypothesis": doc["hypothesis"], "version": study.VERSION_IDS[vid],
                                 "params": doc["params"], "scenarios_present": sorted(runs)}  # fmt: skip
        base = runs.get("base")
        if base is None:
            entry["status"] = "missing"
            variants[vid] = entry
            if vid != study.BASELINE_ID:
                pvalues[vid] = 1.0  # a missing member of the family is never a free pass for the others
            continue
        rows = rows_of(base)
        entry["base"] = record(base)
        entry["mean_r_ci"] = block_bootstrap(rows, resamples=resamples, seed=f"{stage}:{vid}:mean")
        entry["stress"] = {sid: record(run) for sid, run in sorted(runs.items()) if sid != "base"}
        entry["scenario_problems"] = scenario_problems(runs)
        entry["diagnostics"] = diagnostics(list((base.get("scalping") or {}).get("trades") or []))
        entry["sensitivity"] = _sensitivity(vid, stage, runs, b0, resamples)
        if ledger is not None and base.get("trade_list"):
            daily = trial_ledger.daily_returns([{"exit": t["exit_time"], "net": t["net"]} for t in base["trade_list"]])
            entry["g4_diagnostic"] = trial_ledger.dsr_at_bases(daily, ledger)
        else:
            entry["g4_diagnostic"] = {"available": False, "reason": "no trial ledger handed in (diagnostic only)"}
        if vid != study.BASELINE_ID:
            if b0 is None:
                entry["delta_vs_b0"] = {"available": False, "reason": "B0 base run missing"}
                pvalues[vid] = 1.0
            else:
                found = block_bootstrap(rows, b0_rows, resamples=resamples, seed=f"{stage}:{vid}:delta")
                entry["delta_vs_b0"] = found
                pvalues[vid] = float(found["p_le_zero"]) if found.get("available") else 1.0
        variants[vid] = entry
    adjusted = holm(pvalues)
    for vid, entry in variants.items():
        if vid in adjusted:
            entry["holm_p"] = adjusted[vid]
        if stage == "development" and vid != study.BASELINE_ID:
            entry["acceptance"] = acceptance(entry)
    report: dict[str, Any] = {
        "format": FORMAT, "stage": stage, "prereg_sha256": study.PREREG_SHA256,
        "family": {"variants": list(study.VARIANT_IDS), "size": len(study.VARIANT_IDS),
                   "multiple_testing": f"Holm over the whole family, adjusted one-sided p <= {HOLM_ALPHA_ONE_SIDED}, "
                                       "in addition to DSR at the binding N_sel (G4 diagnostic at this stage)",
                   "n_sel": "every variant's base evidence is a 'variant' trial (scalp_study.experiment_trials)"},
        "baseline": study.BASELINE_ID, "variants": variants, "blocked": dict(study.BLOCKED),
        "checks": {"s2_m1_1_5_reproduces_b0": _same_trades(results, "S2-m1-1.5", study.BASELINE_ID)},
        "limitations": list(((b0 or {}).get("scalping") or {}).get("limitations") or []),
        "sensitivity_note": "the 'sensitivity' lines of every variant are reported only; acceptance keeps the "
                            "preregistered definition (every trade, every session)",
        "bootstrap": {"resamples": resamples, "seed": SEED, "ci": CI},
    }  # fmt: skip
    if stage == "development":
        report["development_candidates"] = sorted(v for v, e in variants.items()
                                                  if (e.get("acceptance") or {}).get("development_candidate"))  # fmt: skip
    return report


def _same_trades(results: Mapping[str, Mapping[str, Mapping[str, Any]]], a: str, b: str) -> bool | None:
    ra, rb = (results.get(a) or {}).get("base"), (results.get(b) or {}).get("base")
    if ra is None or rb is None:
        return None
    return ra.get("trades_sha256") == rb.get("trades_sha256")


def acceptance(entry: Mapping[str, Any]) -> dict[str, Any]:
    """The frozen development rules for one variant entry of ``evaluate`` (every criterion listed, pass or fail)."""
    base, stress = entry.get("base") or {}, entry.get("stress") or {}
    delta = entry.get("delta_vs_b0") or {}
    combined = stress.get("combined_stress") or {}
    checks = {
        "scenarios_preregistered": not entry.get("scenario_problems"),
        "min_trades": int(base.get("trades") or 0) >= MIN_TRADES,
        "base_gates": all((base.get("gates") or {}).get(g) == "pass" for g in BASE_GATES),
        "stress_gates": bool(stress) and all(all((r.get("gates") or {}).get(g) == "pass" for g in STRESS_GATES)
                                             for r in stress.values()),
        "combined_stress_mean_r_positive": combined.get("mean_r") is not None and float(combined["mean_r"]) > 0,
        "delta_vs_b0_min": bool(delta.get("available")) and float(delta["estimate"]) >= DELTA_MIN_R - EPS,
        "delta_ci_low_positive": bool(delta.get("available")) and float(delta["ci_low"]) > 0,
        "holm": entry.get("holm_p") is not None and float(entry["holm_p"]) <= HOLM_ALPHA_ONE_SIDED,
        "g2_random_benchmark": (base.get("gates") or {}).get("G2") == "pass",
    }
    failed = sorted(k for k, ok in checks.items() if not ok)
    return {"checks": checks, "failed": failed, "development_candidate": not failed,
            "g4": "diagnostic at this stage (OD-40); see g4_diagnostic"}


def evaluate_robustness(development: Mapping[str, Any], results: Mapping[str, Mapping[str, Mapping[str, Any]]], *,
                        resamples: int = RESAMPLES) -> dict[str, Any]:  # fmt: skip
    """2020-2021, the same documents, no re-tuning: a development candidate passes robustness with the same signs
    (base mean R > 0, combined stress mean R > 0, delta vs B0 > 0). A run of a variant that was not a development
    candidate is a protocol violation (listed, never counted as support)."""
    candidates = set(development.get("development_candidates") or [])
    report = evaluate("robustness", results, resamples=resamples)
    violations = sorted(v for v in results if v not in candidates and v != study.BASELINE_ID)
    out: dict[str, Any] = {}
    for vid in sorted(candidates):
        entry = report["variants"].get(vid) or {}
        base, delta = entry.get("base") or {}, entry.get("delta_vs_b0") or {}
        combined = (entry.get("stress") or {}).get("combined_stress") or {}
        checks = {"base_mean_r_positive": base.get("mean_r") is not None and float(base["mean_r"]) > 0,
                  "combined_stress_mean_r_positive": combined.get("mean_r") is not None and float(combined["mean_r"]) > 0,
                  "delta_vs_b0_positive": bool(delta.get("available")) and float(delta["estimate"]) > 0,
                  "scenarios_preregistered": not entry.get("scenario_problems")}  # fmt: skip
        out[vid] = {"checks": checks, "robustness_pass": all(checks.values()),
                    "failed": sorted(k for k, ok in checks.items() if not ok)}  # fmt: skip
    return {"format": FORMAT, "stage": "robustness", "candidates": out, "protocol_violations": violations,
            "report": report}


def recommendation(development: Mapping[str, Any], robustness: Mapping[str, Any] | None) -> dict[str, Any]:
    """GO / NO-GO per preregistered variant. GO = development candidate AND robustness pass: a P5 protocol may be
    drafted (research only; forward shadow and the activation gates still apply). Everything else is NO-GO."""
    out: dict[str, Any] = {}
    robust = (robustness or {}).get("candidates") or {}
    for vid in study.VARIANT_IDS:
        entry = (development.get("variants") or {}).get(vid) or {}
        acc = entry.get("acceptance") or {}
        if entry.get("status") == "missing":
            out[vid] = {"decision": "NO-GO", "reason": "not evaluated (missing runs)"}
        elif not acc.get("development_candidate"):
            out[vid] = {"decision": "NO-GO", "reason": "development rules failed", "failed": acc.get("failed")}
        elif vid not in robust:
            out[vid] = {"decision": "NO-GO", "reason": "robustness not evaluated yet (pending)"}
        elif not robust[vid]["robustness_pass"]:
            out[vid] = {"decision": "NO-GO", "reason": "robustness failed", "failed": robust[vid]["failed"]}
        else:
            out[vid] = {"decision": "GO", "reason": "development and robustness passed: a P5 protocol may be drafted; "
                                                    "forward shadow and activation gates still apply"}  # fmt: skip
    out.update({k: {"decision": "NO-GO", "reason": v} for k, v in study.BLOCKED.items()})
    return out
