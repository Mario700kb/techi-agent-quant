"""OD-17 (operator decision 2026-12-02, option A): trial accounting for G4. Read only; never resets, never reduces N.

Binding basis ``N_raw`` = every selection-relevant evaluation of the program, never reset:
* every recorded factory backtest RUN (``factory_trials`` kind ``backtest``, all programs, failures included);
* every accepted research evidence record on market data (synthetic data say nothing about a market and are not
  counted), except a registered ``technical_rerun`` of an already counted record;
* every hold-out evaluation claim (its count only; nothing protected is read).

Reported beside it (never binding): N per family, and ``N_eff`` = N / (1 + (N - 1) * mean pairwise correlation) of the
research trials' daily returns (at least 10 shared days per pair; otherwise unavailable). DSR uses the existing
``maq_markets.backtest.metrics.deflated_sharpe`` (the factory G4 implementation); the G4 threshold (0.95) is unchanged.
A claim that passes only at N_eff is CONDITIONAL, never a pass. Limitations are listed in every answer.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryStrategyVersion, FactoryTrial, ResearchEvidence
from maq_markets.backtest.metrics import expected_max_sharpe

FORMAT: Final = "techi-trial-accounting/1"
G4_MIN_DSR: Final = 0.95  # research_engine.protocol.GATES["min_dsr"], unchanged
MIN_SHARED_DAYS: Final = 10
LIMITATIONS: Final = (
    "hold-out looks are counted in N but their Sharpe ratios are not read (protected): the selection bar uses N_raw "
    "with the variance of the trial Sharpe ratios that are recorded",
    "research trials' daily returns come from closed trades over a 10,000 balance basis (no intrabar equity)",
    "N_eff assumes a homogeneous mean correlation; it is reported, never binding",
    "the factory's own G4 keeps its recorded basis per trial; N_raw binds every new research qualification claim",
)


def daily_returns(
    trades: Iterable[Mapping[str, Any]], balance: float = 10_000.0
) -> dict[date, float]:
    out: dict[date, float] = defaultdict(float)
    for t in trades:
        when = (
            t["exit"] if isinstance(t["exit"], datetime) else datetime.fromisoformat(str(t["exit"]))
        )
        out[when.date()] += float(t["net"]) / balance
    return dict(sorted(out.items()))


def sharpe_stats(returns: Mapping[date, float]) -> dict[str, float] | None:
    values = list(returns.values())
    if len(values) < 3:
        return None
    sd = statistics.stdev(values)
    if sd == 0:
        return None
    mean = statistics.fmean(values)
    n = len(values)
    skew = sum((v - mean) ** 3 for v in values) / n / sd**3
    kurt = sum((v - mean) ** 4 for v in values) / n / sd**4
    return {"daily_sharpe": mean / sd, "days": n, "skew": skew, "kurtosis": kurt}


def _correlation(a: Mapping[date, float], b: Mapping[date, float]) -> float | None:
    days = sorted(set(a) & set(b))
    if len(days) < MIN_SHARED_DAYS:
        return None
    xa, xb = [a[d] for d in days], [b[d] for d in days]
    try:
        return statistics.correlation(xa, xb)
    except statistics.StatisticsError:
        return None


def n_eff(series: Sequence[Mapping[date, float]]) -> dict[str, Any]:
    n = len(series)
    pairs = [
        c
        for i in range(n)
        for j in range(i + 1, n)
        if (c := _correlation(series[i], series[j])) is not None
    ]
    if n < 2 or not pairs:
        return {"n": n, "mean_correlation": None, "n_eff": None, "pairs": len(pairs),
                "unavailable": "fewer than two trials with 10 shared days"}  # fmt: skip
    rho = max(0.0, statistics.fmean(pairs))
    return {
        "n": n,
        "mean_correlation": round(rho, 6),
        "n_eff": round(n / (1 + (n - 1) * rho), 3),
        "pairs": len(pairs),
    }


def _factory(session: Session) -> tuple[list[float], dict[str, int]]:
    from maq_api.factory.campaign import program_family

    programs = dict(
        session.execute(select(FactoryStrategyVersion.id, FactoryStrategyVersion.strategy_id)).all()
    )
    sharpes: list[float] = []
    families: dict[str, int] = defaultdict(int)
    for trial in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == "backtest")):
        runs = (trial.result or {}).get("runs", [])
        family = program_family(str(programs.get(trial.strategy_version_id, "unknown")))[0]
        families[family] += len(runs)
        for run in runs:
            try:
                sharpes.append(float(run["out_of_sample"]["daily_sharpe"]))
            except (KeyError, TypeError, ValueError):
                continue
    return sharpes, dict(families)


def _holdout_looks(session: Session) -> int | None:
    try:
        with session.begin_nested():
            return int(
                session.execute(
                    text("SELECT count(*) FROM strategy_holdout_evaluations")
                ).scalar_one()
            )
    except SQLAlchemyError:
        return None  # the table is not on this release line


def accounting(
    session: Session, research: Mapping[str, Mapping[date, float]], reruns: set[str]
) -> dict[str, Any]:
    """``research``: evidence id -> daily returns of every accepted, non-synthetic record; ``reruns``: registered
    technical reruns (not counted again)."""
    factory_sharpes, families = _factory(session)
    counted = {k: v for k, v in research.items() if k not in reruns}
    looks = _holdout_looks(session)
    research_sharpes = [
        s["daily_sharpe"] for v in counted.values() if (s := sharpe_stats(v)) is not None
    ]
    by_strategy: dict[str, int] = defaultdict(int)
    for row in session.execute(
        select(ResearchEvidence.evidence_id, ResearchEvidence.strategy_version)
    ):
        if row.evidence_id in counted:
            by_strategy[row.strategy_version] += 1
    n_raw = len(factory_sharpes) + len(counted) + (looks or 0)
    return {
        "format": FORMAT, "binding": "N_raw",
        "n_raw": n_raw, "components": {"factory_runs": len(factory_sharpes), "research_trials": len(counted),
                                       "technical_reruns_not_counted": len(reruns & set(research)),
                                       "holdout_looks": looks},
        "reported": {"factory_by_family": families, "research_by_strategy": dict(by_strategy),
                     "research_n_eff": n_eff(list(counted.values()))},
        "sharpe_list_size": len(factory_sharpes) + len(research_sharpes),
        "g4_min_dsr": G4_MIN_DSR, "limitations": list(LIMITATIONS),
        "_sharpes": factory_sharpes + research_sharpes,
    }  # fmt: skip


def _dsr(sr: float, n: int, variance: float, days: int, skew: float, kurt: float) -> float:
    """The deflated Sharpe of ``maq_markets.backtest.metrics.deflated_sharpe`` with an explicit N and variance."""
    from statistics import NormalDist

    bar = expected_max_sharpe(n, variance)
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0 or days < 2:
        return 0.0
    return NormalDist().cdf((sr - bar) * math.sqrt(days - 1) / math.sqrt(denom))


def dsr_at_bases(candidate: Mapping[date, float], ledger: Mapping[str, Any]) -> dict[str, Any]:
    """DSR of one candidate at the binding N_raw and at the reported N_eff; a pass only at N_eff is CONDITIONAL."""
    stats = sharpe_stats(candidate)
    if stats is None:
        return {"available": False, "reason": "fewer than three daily returns or no variance"}
    pool = list(ledger.get("_sharpes") or [])
    if len(pool) < 2:
        return {"available": False, "reason": "fewer than two trial Sharpe ratios recorded"}
    variance = statistics.variance(pool)
    sr, days, skew, kurt = (
        stats["daily_sharpe"],
        int(stats["days"]),
        stats["skew"],
        stats["kurtosis"],
    )
    binding = _dsr(sr, max(int(ledger["n_raw"]), 2), variance, days, skew, kurt)
    eff = ledger["reported"]["research_n_eff"].get("n_eff")
    reported = (
        None if eff is None or eff < 2 else _dsr(sr, math.ceil(eff), variance, days, skew, kurt)
    )
    status = "pass" if binding >= G4_MIN_DSR else ("conditional" if reported is not None and reported >= G4_MIN_DSR
                                                  else "fail")  # fmt: skip
    return {"available": True, "daily_sharpe": round(sr, 6), "days": days, "dsr_n_raw": round(binding, 6),
            "n_raw": ledger["n_raw"], "dsr_n_eff": None if reported is None else round(reported, 6),
            "n_eff": eff, "g4_status": status, "binding_basis": "N_raw", "sharpe_variance": round(variance, 8),
            "notice": "a report: qualification still needs every gate, validation and factory/promotion"}  # fmt: skip


def public(ledger: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ledger.items() if not k.startswith("_")}


def research_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(ResearchEvidence)) or 0)
