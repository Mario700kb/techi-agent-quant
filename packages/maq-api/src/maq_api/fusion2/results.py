"""Paired results of the shadow experiments. Read only, deterministic; nothing here decides, tunes or promotes.

The frozen protocols blind the comparison: before ``MIN_PAIRS`` evaluable pairs only counts, coverage and the spread of the
paired differences (needed for the sample size) are returned, never their mean or a per-arm result.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    PLAN_ACTIVE,
    AiTradePlan,
    AnalysisRun,
    ShadowPosition,
    SignalPaperTrade,
)
from maq_api.fusion2 import costs

MIN_PAIRS: Final = 50
MAX_PAIR_GAP_SECONDS: Final = 30.0  # the protocols' coverage rule
MIN_FOR_SPREAD: Final = 10
MIN_DAYS: Final = 10
RESAMPLES: Final = 2000
MINIMUM_EFFECT_R: Final = 0.10


def day_bootstrap(values: Sequence[tuple[date, float]]) -> tuple[float, float] | None:
    """A 95 % interval of the mean, resampling whole UTC days (pairs of one day are not independent)."""
    days: dict[date, list[float]] = defaultdict(list)
    for day, value in values:
        days[day].append(value)
    if len(days) < MIN_DAYS:
        return None
    blocks = list(days.values())
    rng = random.Random(20261215)  # noqa: S311 - a fixed seed: the same data give the same interval
    means = []
    for _ in range(RESAMPLES):
        drawn = [v for block in rng.choices(blocks, k=len(blocks)) for v in block]
        means.append(sum(drawn) / len(drawn))
    means.sort()
    return round(means[int(0.025 * RESAMPLES)], 4), round(means[int(0.975 * RESAMPLES) - 1], 4)


def comparison(pairs: Sequence[tuple[datetime, float]]) -> dict[str, Any]:
    """``pairs``: (opening time, difference in R) of every evaluable pair."""
    values = [v for _, v in pairs]
    n = len(values)
    spread = round(statistics.stdev(values), 4) if n >= MIN_FOR_SPREAD else None
    out: dict[str, Any] = {
        "evaluable_pairs": n, "pairs_needed_to_show": MIN_PAIRS, "sd_difference_r": spread,
        "pairs_needed_for_power": math.ceil((2.80 * spread / MINIMUM_EFFECT_R) ** 2) if spread and n >= MIN_PAIRS else None,
        "status": "collecting", "mean_difference_r": None, "interval_95": None,
    }  # fmt: skip
    if n >= MIN_PAIRS:
        out.update(status="shown_not_conclusive", mean_difference_r=round(statistics.fmean(values), 4),
                   interval_95=day_bootstrap([(at.date(), v) for at, v in pairs]))  # fmt: skip
    return out


def arm_result(rows: Sequence[ShadowPosition]) -> dict[str, Any]:
    net = [r.net for r in rows if r.net is not None]
    multiples = [r.realized_r for r in rows if r.realized_r is not None]
    losses = -sum(v for v in net if v < 0)
    total = peak = drawdown = 0.0
    for value in net:
        total += value
        peak = max(peak, total)
        drawdown = max(drawdown, peak - total)
    return {"closed": len(net), "net": round(sum(net), 2), "gross": round(sum(r.gross or 0.0 for r in rows), 2),
            "expectancy_r": round(statistics.fmean(multiples), 4) if multiples else None,
            "profit_factor": round(sum(v for v in net if v > 0) / losses, 4) if losses > 0 else None,
            "win_rate": round(sum(v > 0 for v in net) / len(net), 4) if net else None,
            "realized_drawdown": round(drawdown, 2)}  # fmt: skip


def _closed(db: Session, key: str) -> dict[str, dict[str, ShadowPosition]]:
    pairs: dict[str, dict[str, ShadowPosition]] = defaultdict(dict)
    for row in db.scalars(select(ShadowPosition).where(
            ShadowPosition.experiment_key == key, ShadowPosition.status == "closed").order_by(ShadowPosition.opened_at)):  # fmt: skip
        pairs[row.pair_id][row.arm] = row
    return pairs


def excursions(rows: Sequence[ShadowPosition]) -> dict[str, Any]:
    """Observed best / worst points of baseline copies and what was given back before the exit (polls, not ticks)."""
    best, worst, given_back = [], [], []
    for r in rows:
        if r.best_price is None or r.worst_price is None or r.realized_r is None:
            continue
        sign = 1.0 if r.side == "BUY" else -1.0
        top, bottom = ((sign * (p - r.entry_price) * r.money_per_price / r.initial_risk)
                       for p in (r.best_price, r.worst_price))  # fmt: skip
        best.append(top)
        worst.append(bottom)
        given_back.append(top - r.realized_r)
    if not best:
        return {"trades": 0}
    return {"trades": len(best), "mfe_r_median": round(statistics.median(best), 4),
            "mae_r_median": round(statistics.median(worst), 4),
            "given_back_r_median": round(statistics.median(given_back), 4), "basis": "observed polls only, not tick extremes"}  # fmt: skip


def five_agent_pairs(db: Session, key: str) -> frozenset[str]:
    """The pairs whose entry was decided by five agents (v03.25.0). The experiments started on four-agent entries, so these
    are never pooled with them: they are counted and compared apart, each epoch against its own ``MIN_PAIRS``."""
    epoch = AnalysisRun.provenance["config"]["decision_epoch"].as_string().is_not(None)
    ids = select(ShadowPosition.pair_id).where(ShadowPosition.experiment_key == key)
    trades = select(SignalPaperTrade.id).join(AnalysisRun, AnalysisRun.id == SignalPaperTrade.run_id)
    planned = select(AiTradePlan.id).join(AnalysisRun, AnalysisRun.id == AiTradePlan.run_id)
    return frozenset(db.scalars(trades.where(epoch, SignalPaperTrade.id.in_(ids)))) | frozenset(
        db.scalars(planned.where(epoch, AiTradePlan.experiment_key == key)))  # fmt: skip


def entry_rules_pairs(db: Session, key: str, *, current: bool = False) -> frozenset[str]:
    """The pairs of runs whose request stated the entry rules and defined the regimes (``analysis.ENTRY_RULES_EPOCH``).
    Another request is another entry decision, so they are compared apart, and by four and five agents. ``current``: only
    the request in use now (the one of the latest real gold run, else of this build); pairs of an earlier such request are
    counted (``superseded_request_pairs``), never pooled."""
    from maq_api.services.analysis import ENTRY_RULES_EPOCH

    recorded = AnalysisRun.provenance["request_epoch"].as_string()
    latest = db.scalar(select(recorded).where(recorded.is_not(None), AnalysisRun.simulated.is_(False), AnalysisRun.instrument == "XAUUSD")
                       .order_by(AnalysisRun.started_at.desc()).limit(1)) if current else None  # fmt: skip
    epoch = recorded == (latest or ENTRY_RULES_EPOCH) if current else recorded.is_not(None)
    ids = select(ShadowPosition.pair_id).where(ShadowPosition.experiment_key == key)
    trades = select(SignalPaperTrade.id).join(AnalysisRun, AnalysisRun.id == SignalPaperTrade.run_id)
    planned = select(AiTradePlan.id).join(AnalysisRun, AnalysisRun.id == AiTradePlan.run_id)
    return frozenset(db.scalars(trades.where(epoch, SignalPaperTrade.id.in_(ids)))) | frozenset(
        db.scalars(planned.where(epoch, AiTradePlan.experiment_key == key)))  # fmt: skip


def current_request(db: Session) -> dict[str, Any]:
    """How far the experiments are under the request in use now. Pairs of another request are never added to it. A release or a changed
    configuration does not begin a new count; only a changed request does (``analysis.request_epoch``)."""
    from maq_api.fusion2.shadow import PROTOCOLS

    recorded, r = AnalysisRun.provenance["request_epoch"].as_string(), AnalysisRun
    gold = (recorded.is_not(None), r.simulated.is_(False), r.instrument == "XAUUSD")
    spans = [(str(e), a, b, int(n)) for e, a, b, n in db.execute(
        select(recorded, func.min(r.started_at), func.max(r.started_at), func.count()).where(*gold).group_by(recorded))]  # fmt: skip
    if not spans:
        return {"request": None, "since": None, "runs": 0, "entries": 0, "days_with_runs": 0, "entries_per_day": None, "requests_so_far": 0, "experiments": []}
    epoch, since, _, runs = max(spans, key=lambda s: s[2])
    opened = list(db.scalars(select(SignalPaperTrade.opened_at).join(r, r.id == SignalPaperTrade.run_id).where(*gold, recorded == epoch)))
    days = len({at.date() for at in db.scalars(select(r.started_at).where(*gold, recorded == epoch))})  # UTC, whatever the session's zone
    started = []
    for key in PROTOCOLS:
        pairs, arms = entry_rules_pairs(db, key, current=True), list(PROTOCOLS[key]["arms"])
        usable: int | None = None  # only an exit experiment compares closed pairs; the rule of ``exit_pairs``
        if "A0" in arms and len(arms) > 1:
            ended = _closed(db, key)
            usable = sum("A0" in ended[p] and (ended[p]["A0"].details or {}).get("evaluable") is True and all(a in ended[p] for a in arms)
                         for p in pairs & ended.keys())  # fmt: skip
        started.append({"key": key, "pairs_started": len(pairs), "pairs_evaluable": usable, "pairs_needed": MIN_PAIRS})
    return {"request": epoch, "since": since.isoformat(), "runs": runs, "entries": len(opened), "days_with_runs": days,
            "entries_per_day": round(len(opened) / days, 2) if days else None, "requests_so_far": len(spans), "experiments": started}  # fmt: skip


def _apart(differences: Sequence[tuple[datetime, float]], pairs: int) -> dict[str, Any] | None:
    """A later epoch of an experiment, or None while it has no pair."""
    return {"pairs": pairs, "comparison": comparison(differences)} if pairs else None


def exit_pairs(db: Session, key: str) -> dict[str, Any]:
    from maq_api.fusion2.shadow import PROTOCOLS

    arms = list(PROTOCOLS[key]["arms"])
    pairs = _closed(db, key)
    good = [p for p in pairs.values() if (p.get("A0") and (p["A0"].details or {}).get("evaluable") is True
                                          and all(a in p for a in arms))]  # fmt: skip
    judged = sum(bool(p.get("A0")) for p in pairs.values())
    five, rules = five_agent_pairs(db, key), entry_rules_pairs(db, key)
    later, now = five | rules, entry_rules_pairs(db, key, current=True)
    every, good = good, [p for p in good if p["A0"].pair_id not in later]
    out: dict[str, Any] = {
        "technical": {"judged_pairs": judged, "evaluable_pairs": len(every),
                      "not_evaluable_share": round(1 - len(every) / judged, 4) if judged else None,
                      "mixed_epochs": bool(later), "superseded_request_pairs": len(rules - now),
                      "held_over_rollover": swap_exposure(db, key), "quality_review": judged >= 20 and 1 - len(every) / judged > 0.05},
        "excursions": excursions([p["A0"] for p in good]), "comparison": None, "arms": None, "five_agent_epoch": None,
        "entry_rules_epoch": None, "entry_rules_five_agent_epoch": None,
    }  # fmt: skip
    if len(arms) == 1:
        return out
    policy = arms[1]

    def differences(chosen: Sequence[dict[str, ShadowPosition]]) -> list[tuple[datetime, float]]:
        return [(p["A0"].opened_at, (p[policy].realized_r or 0.0) - (p["A0"].realized_r or 0.0)) for p in chosen]

    out["comparison"] = comparison(differences(good))
    for name, members in (("five_agent_epoch", five - rules), ("entry_rules_epoch", now - five),
                          ("entry_rules_five_agent_epoch", now & five)):  # fmt: skip
        apart = [p for p in every if p["A0"].pair_id in members]
        out[name] = _apart(differences(apart), len(apart))
    out["technical"]["changed_exits"] = sum(
        (p[policy].close_reason, p[policy].exit_price)
        != (p["A0"].close_reason, p["A0"].exit_price)
        for p in every
    )
    if len(good) < MIN_PAIRS:  # what was given back contains the exit result
        out["excursions"].pop("given_back_r_median", None)
    else:
        out["arms"] = {a: arm_result([p[a] for p in good]) for a in arms}
    return out


def entry_pairs(db: Session, key: str) -> dict[str, Any]:
    rows = list(db.scalars(select(AiTradePlan).where(AiTradePlan.experiment_key == key)))
    states = Counter(r.state for r in rows)
    done = sum(states[s] for s in ("EXECUTED", "REJECTED", "EXPIRED", "INVALIDATED", "CANCELLED"))
    limits = [r for r in rows if r.entry_type == "LIMIT" and r.state not in PLAN_ACTIVE]
    waited = [(r.updated_at - r.armed_at).total_seconds() for r in rows if r.state == "EXECUTED" and r.armed_at]
    entered: dict[str, dict[str, ShadowPosition]] = defaultdict(dict)
    for row in db.scalars(select(ShadowPosition).where(ShadowPosition.experiment_key == key)):
        entered[row.pair_id][row.arm] = row
    both = [p for p in entered.values() if "E0" in p and "E1" in p]
    better, risk = [], []
    for pair in both:
        zero, one = pair["E0"], pair["E1"]
        sign = 1.0 if zero.side == "BUY" else -1.0
        better.append(sign * (zero.entry_price - one.entry_price) * zero.money_per_price / zero.initial_risk)
        risk.append(one.initial_risk - zero.initial_risk)
    # a pair is decided when E0 is closed and the plan has ended (filled and closed, or never filled)
    by_plan = {r.id: r for r in rows}
    five, rules = five_agent_pairs(db, key), entry_rules_pairs(db, key)
    later, now = five | rules, entry_rules_pairs(db, key, current=True)
    decided: list[tuple[datetime, float]] = []
    second: list[tuple[datetime, float]] = []  # five agents, the earlier request
    third: list[tuple[datetime, float]] = []  # four agents, the request with the entry rules
    fourth: list[tuple[datetime, float]] = []  # five agents, the request with the entry rules
    superseded: list[tuple[datetime, float]] = []  # an earlier request with entry rules: only counted
    compared: list[ShadowPosition] = []
    missed = uncovered = 0
    for plan_id, pair in entered.items():
        market, source, limit = pair.get("E0"), by_plan.get(plan_id), pair.get("E1")
        if market is None or market.status != "closed" or source is None:
            continue
        finished = (limit is not None and limit.status == "closed") or (
            limit is None and source.state in ("REJECTED", "EXPIRED", "INVALIDATED", "CANCELLED"))  # fmt: skip
        if finished and max(x.max_gap_seconds or 0.0 for x in (market, source, limit) if x) > MAX_PAIR_GAP_SECONDS:
            uncovered += 1  # a fill or an exit may have been missed
            continue
        into = (superseded if plan_id in rules - now else (fourth if plan_id in five else third) if plan_id in now
                else second if plan_id in five else decided)  # fmt: skip
        if finished and plan_id not in later:
            compared += [x for x in (market, limit) if x is not None]
        if limit is not None and limit.status == "closed":
            into.append((market.opened_at, (limit.realized_r or 0.0) - (market.realized_r or 0.0)))
        elif limit is None and source.state in ("REJECTED", "EXPIRED", "INVALIDATED", "CANCELLED"):
            missed += 1
            into.append((market.opened_at, -(market.realized_r or 0.0)))
    out: dict[str, Any] = {
        "technical": {
            "eligible_plans": len(rows), "finished_limit_plans": len(limits), "finished": done,
            "executed": states["EXECUTED"], "fill_rate": round(states["EXECUTED"] / done, 4) if done else None,
            "limit_fill_rate": round(sum(r.state == "EXECUTED" for r in limits) / len(limits), 4) if limits else None,
            "not_comparable": uncovered,
            "seconds_to_fill_median": round(statistics.median(waited), 1) if waited else None,
            "entry_improvement_r_median": round(statistics.median(better), 4) if better else None,
            "initial_risk_difference_median": round(statistics.median(risk), 2) if risk else None,
            "superseded_request_pairs": len(superseded),
            "mixed_epochs": bool(later),  # counts and medians of this block cover both epochs; comparisons never do
            "entered_only_at_market": missed, "held_over_rollover": swap_exposure(db, key),
            "reasons": dict(Counter(r.reason for r in rows if r.reason)),
        },
        "comparison": comparison(decided), "arms": None, "excursions": None,
        "five_agent_epoch": _apart(second, len(second)),
        "entry_rules_epoch": _apart(third, len(third)),
        "entry_rules_five_agent_epoch": _apart(fourth, len(fourth)),
    }  # fmt: skip
    if len(decided) >= MIN_PAIRS:
        out["arms"] = {a: arm_result([r for r in compared if r.arm == a]) for a in ("E0", "E1")}
    return out


def swap_exposure(db: Session, key: str) -> int:
    """Closed virtual positions held over a rollover: their swap is unknown."""
    rows = db.scalars(select(ShadowPosition).where(
        ShadowPosition.experiment_key == key, ShadowPosition.status == "closed"))  # fmt: skip
    return sum(bool(r.closed_at) and costs.crosses_rollover(r.opened_at, r.closed_at) for r in rows)  # type: ignore[arg-type]
