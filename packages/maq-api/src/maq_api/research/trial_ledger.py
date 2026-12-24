"""Trial accounting for G4, ``techi-trial-accounting/2`` (OD-39, operator decision 2026-12-04, superseding OD-17 A).
Read only; never resets, never removes a trial; every methodology version is named in the answer.

Binding basis ``N_sel`` = statistical selection trials (OD-39):
* every factory backtest TRIAL (one strategy version evaluation; its runs are the protocol's conjunctive cost-stress
  grid, PASS only if all pass): one unit, representative Sharpe = the pre-registered base run (cost profile
  ``profile_base``, slippage 0.0), never the best scenario;
* every accepted, non-synthetic research evidence record, except a registered ``technical_rerun`` and a registered
  ``stress_scenario`` (conjunctive cost stress of a gating record: same strategy, dataset and window, another cost
  model); an unregistered record is always its own unit (no grouping without a declaration);
* a registered ``methodology_reevaluation`` (WA-1 design R, AQ #29, operator decision 2026-12-08: the same evaluation
  re-run under an explicitly recorded methodology change, e.g. the gap policy ``source_minutes/1``) is NEVER a new
  unit when its strategy version already has a gating unit (a factory trial or a research unit): the version was
  already selected for the test. A version without one gets exactly one unit (its first re-evaluation, by evidence
  id); the existing unit keeps its recorded representative Sharpe (history is never rewritten);
* every hold-out evaluation claim;
* every independent-validation claim (G11, ``services.validation_evaluations``: one look per strategy version,
  recorded before any window runs); absent records change nothing.
The selection bar uses the variance of the units' representative Sharpe ratios.

Reported, immutable and never reset (the execution history, formerly binding under OD-17 A): ``N_raw`` =
* every recorded factory backtest RUN (``factory_trials`` kind ``backtest``, all programs, failures included);
* every accepted research evidence record on market data (synthetic data say nothing about a market and are not
  counted), except a registered ``technical_rerun`` of an already counted record; every ``methodology_reevaluation``
  counts (an execution under another methodology is a new execution);
* every hold-out evaluation claim (its count only; nothing protected is read);
* every independent-validation window run (G11), at least one execution per claim (conservative).

Reported beside it (never binding): N per family, and ``N_eff`` = N / (1 + (N - 1) * mean pairwise correlation) of the
research trials' daily returns (at least 10 shared days per pair; otherwise unavailable). DSR uses the existing
``maq_markets.backtest.metrics.deflated_sharpe`` (the factory G4 implementation); the G4 threshold (0.95) is unchanged.
A claim that passes only at N_eff is CONDITIONAL, never a pass. Limitations are listed in every answer.
"""

from __future__ import annotations

import functools
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryStrategyVersion, FactoryTrial, ResearchEvidence
from maq_markets import sessions
from maq_markets.backtest.metrics import expected_max_sharpe

FORMAT: Final = "techi-trial-accounting/3"
#: the counting rules of /2 (OD-39) are unchanged in /3; /3 (AD-02, 2026-12-14) corrects two G4 INPUT defects:
#: (1) evolution Sharpe ratios on the canonical window series (zero sessions included), (2) the selection variance at
#: the candidate's own sample length (``selection_variance``). The /2 values stay reported beside the binding /3 ones.
PREVIOUS_FORMAT: Final = "techi-trial-accounting/2"
EVOLUTION_CANONICAL: Final = "techi-evolution-daily/1 (every session of the screened window; no exit = 0)"
SELECTION_VARIANCE: Final = "techi-selection-variance/1 (tau2 = max(0, Var(SR_i) - mean((1 + SR_i^2/2) / T_i)); V = tau2 + 1/T)"
#: F09 (SF2.2): the completeness contract of the BINDING computation. Every input read either succeeds completely or the
#: ledger is ``status: incomplete`` with its reasons; an incomplete ledger is never a binding basis (``dsr_at_bases``
#: answers unavailable, ``binding_n_sel`` raises). Complete data give exactly the counts of techi-trial-accounting/2.
COMPLETENESS: Final = "techi-trial-accounting-completeness/1"
SUPERSEDED: Final = ("techi-trial-accounting/1 (OD-17 A, 2026-12-02: N_raw binding; superseded by OD-39 on 2026-12-04); "
                     "techi-trial-accounting/2 (same counts; G4 inputs corrected by /3 on 2026-12-14, AD-02)")
#: the pre-registered representative run of a factory trial (base cost profile, no added slippage)
FACTORY_REPRESENTATIVE: Final = ("profile_base", 0.0)
#: AF21-05: how many stored records (trials, screenings) are in memory at once while the ledger reads them
READ_PORTION: Final = 100
G4_MIN_DSR: Final = 0.95  # research_engine.protocol.GATES["min_dsr"], unchanged
MIN_SHARED_DAYS: Final = 10
#: AD-02: the date keys of evolution screenings recorded before techi-trial-accounting/3 (the UTC date of each exit)
EVOLUTION_LEGACY_CALENDAR: Final = "utc-exit-date/1"
LIMITATIONS: Final = (
    "hold-out looks are counted in N_sel and N_raw but their Sharpe ratios are not read (protected): the selection "
    "bar uses N_sel with the variance of the recorded representative Sharpe ratios",
    "research trials' daily returns come from closed trades on a 10,000 balance basis (realized equity, no intrabar)",
    "recorded factory runs keep their UTC-date daily returns (utc-date-marks/1: a Sunday open was its own day, which "
    "lowers |SR| by about sqrt(5/6)); runs recorded from 2026-12-04 use xau-session-17ny/1; not recomputed (their "
    "out-of-sample data are C)",
    "the selection variance is normalized to the candidate's T (techi-selection-variance/1): the sampling term uses the "
    "normal-theory variance (1 + SR^2/2)/T_i, which understates heavy-tailed sampling noise and so can only raise the bar; "
    "a unit without a recorded T contributes no correction (conservative)",
    "evolution screenings recorded before /3 carry UTC exit-date keys: weekend dates fold into Monday and the window's "
    "Monday-to-Friday UTC dates form the grid (utc-exit-date/1); later screenings carry session-calendar keys",
    "N_eff assumes a homogeneous mean correlation; it is reported, never binding",
    "the factory's own recorded G4 keeps its basis per trial (history is never rewritten)",
)


def daily_returns(trades: Iterable[Mapping[str, Any]], balance: float = 10_000.0,
                  window: tuple[datetime, datetime] | None = None) -> dict[date, float]:  # fmt: skip
    """OD-41: per-session compounded equity returns of the realized (closed-trade) equity on the ``xau-session-17ny/1``
    calendar; every Monday-to-Friday session of ``window`` counts, sessions without an exit as zero returns."""
    first = last = None
    if window is not None:
        first = sessions.session_date(window[0])
        last = sessions.last_session_before(window[1] - timedelta(seconds=1))
    return sessions.closed_trade_returns(trades, balance, first=first, last=last)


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


#: F17 (independent audit 2026-12-13): the REPORTED N_eff diagnostic is a bounded projection. At most this many series
#: (so at most N_EFF_MAX_SERIES * (N_EFF_MAX_SERIES - 1) / 2 pairs) enter the mean pairwise correlation; the binding
#: N_sel / N_raw and every other total are computed from the full input and never read this.
N_EFF_MAX_SERIES: Final = 128
N_EFF_PROJECTION: Final = "even-spread/1"


def _n_eff_projection(n: int, cap: int) -> list[int]:
    """Deterministic, evenly spread indices into the input order (``even-spread/1``): all of them when ``n <= cap``,
    else ``cap`` distinct indices ``floor(i * n / cap)``, always including the first. Same input, same selection."""
    if n <= cap:
        return list(range(n))
    return [i * n // cap for i in range(cap)]


def n_eff(
    series: Sequence[Mapping[date, float]], *, max_series: int = N_EFF_MAX_SERIES
) -> dict[str, Any]:
    """Reported (never binding) N_eff = N / (1 + (N - 1) * mean pairwise correlation). ``N`` is always the full
    count; above ``max_series`` the mean correlation is estimated on a deterministic evenly spread projection of
    ``max_series`` series (``truncated: true``), so time and memory stay bounded at any ledger size (F17)."""
    if max_series < 2:
        raise ValueError("max_series must be at least 2")
    n = len(series)
    chosen = _n_eff_projection(n, max_series)
    pairs = [
        c
        for x, i in enumerate(chosen)
        for j in chosen[x + 1 :]
        if (c := _correlation(series[i], series[j])) is not None
    ]
    bound: dict[str, Any] = {"truncated": n > max_series, "series_considered": len(chosen),
                             "max_series": max_series, "projection": N_EFF_PROJECTION}  # fmt: skip
    if n < 2 or not pairs:
        return {"n": n, "mean_correlation": None, "n_eff": None, "pairs": len(pairs),
                "unavailable": "fewer than two trials with 10 shared days", **bound}  # fmt: skip
    rho = max(0.0, statistics.fmean(pairs))
    return {
        "n": n,
        "mean_correlation": round(rho, 6),
        "n_eff": round(n / (1 + (n - 1) * rho), 3),
        "pairs": len(pairs),
        **bound,
    }


class IncompleteAccounting(RuntimeError):
    """F09: the trial accounting could not read every input; it is never a binding basis."""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("trial accounting incomplete: " + "; ".join(reasons))
        self.reasons = list(reasons)


def _factory_complete(session: Session) -> tuple[list[float], dict[str, int], list[dict[str, Any]], dict[str, Any]]:
    """``_factory`` plus its completeness (F09): ``attempted_runs`` (every recorded run), ``missing_sharpe_runs``
    (runs without a readable daily Sharpe, ``trial/index``) and ``trials_without_sharpe`` (trials with no readable
    run, runs recorded or not). Any missing run or trial makes the ledger incomplete: never a smaller burden."""
    from maq_api.factory.campaign import program_family

    programs = dict(
        session.execute(select(FactoryStrategyVersion.id, FactoryStrategyVersion.strategy_id)).all()
    )
    sharpes: list[float] = []
    families: dict[str, int] = defaultdict(int)
    units: list[dict[str, Any]] = []
    attempted = 0
    missing: list[str] = []
    empty: list[str] = []
    for trial in session.execute(select(FactoryTrial.id, FactoryTrial.strategy_version_id, FactoryTrial.result)
                                 .where(FactoryTrial.kind == "backtest").order_by(FactoryTrial.id)
                                 .execution_options(yield_per=READ_PORTION)):  # fmt: skip
        runs = (trial.result or {}).get("runs", [])
        runs = runs if isinstance(runs, list) else []
        attempted += len(runs)
        family = program_family(str(programs.get(trial.strategy_version_id, "unknown")))[0]
        families[family] += len(runs)
        recorded: list[tuple[dict[str, Any], float]] = []  # (run, its OOS daily Sharpe)
        for index, run in enumerate(runs):
            try:
                value = float(run["out_of_sample"]["daily_sharpe"])
            except (KeyError, TypeError, ValueError):
                missing.append(f"{trial.id}/{index}")
                continue
            sharpes.append(value)
            recorded.append((run, value))
        if not recorded:
            empty.append(str(trial.id))
            continue
        base_runs = [r for r, _ in recorded
                     if (r.get("scenario"), float(r.get("slippage") or 0.0)) == FACTORY_REPRESENTATIVE]  # fmt: skip
        base = [v for r, v in recorded
                if (r.get("scenario"), float(r.get("slippage") or 0.0)) == FACTORY_REPRESENTATIVE]  # fmt: skip
        units.append({"kind": "factory_trial", "ref": str(trial.id), "strategy_version": trial.strategy_version_id,
                      "runs": len(recorded), "representative": "profile_base/slippage 0.0" if base else
                      "first recorded run (no profile_base/0.0 run)",
                      "sharpe": base[0] if base else recorded[0][1], "calendar": sessions.LEGACY_CALENDAR,
                      "t": _run_days(base_runs[0] if base_runs else recorded[0][0])})  # fmt: skip
    status = {"attempted_runs": attempted, "missing_sharpe_runs": missing, "trials_without_sharpe": empty}
    return sharpes, dict(families), units, status


def _run_days(run: Mapping[str, Any]) -> int | None:
    """The recorded sample length (days) of a factory run's out-of-sample daily Sharpe; None when not recorded (the
    unit then contributes no sampling-variance correction: conservative, see ``selection_variance``)."""
    try:
        days = int((run.get("out_of_sample") or {})["days"])
    except (KeyError, TypeError, ValueError):
        return None
    return days if days >= 3 else None


def _factory(session: Session) -> tuple[list[float], dict[str, int], list[dict[str, Any]]]:
    """(every run's OOS Sharpe, runs per family, one selection unit per trial with its representative Sharpe)."""
    sharpes, families, units, _ = _factory_complete(session)
    return sharpes, families, units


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


def _validation_looks(session: Session) -> tuple[int, int]:
    """G11 (conservative): (validation claims, executions); (0, 0) when unreadable (an input fingerprint only:
    the ledger itself uses ``_validation_looks_complete`` and is incomplete then, F09)."""
    found = _validation_looks_complete(session)
    return (0, 0) if found is None else found


def _validation_looks_complete(session: Session) -> tuple[int, int] | None:
    """G11 (conservative): (validation claims, executions). Each claim is one selection unit; its executions are its
    recorded window runs, at least one per claim (a claim never counts as less than one look). Read from the
    immutable ``config_versions`` rows of kind ``validation_evaluation``; no record = (0, 0); a failed read = None
    (F09: never 0)."""
    from maq_api.db.models import ConfigVersion

    try:
        with session.begin_nested():
            rows = session.execute(select(ConfigVersion.doc_key, ConfigVersion.content)
                                   .where(ConfigVersion.kind == "validation_evaluation")).all()  # fmt: skip
    except SQLAlchemyError:
        return None
    claims: set[str] = set()
    runs: dict[str, int] = defaultdict(int)
    for key, content in rows:
        record = (content or {}).get("record")
        if record == "claim":
            claims.add(key)
        elif record == "window_run":
            runs[key] += 1
    return len(claims), sum(max(1, runs[k]) for k in claims)


def _factor_looks(session: Session) -> tuple[int, int] | None:
    """AD-05: (N_sel units, N_raw executions) of the started factor studies; None on a failed read (F09, never 0)."""
    from maq_api.research import factor_studies

    try:
        with session.begin_nested():
            return factor_studies.counted_looks(session)
    except SQLAlchemyError:
        return None


def _confirmatory_looks(session: Session) -> int | None:
    """MCI: claimed G4-C looks are executions (N_raw); they bind N_conf, never N_sel. None on a failed read."""
    from maq_api.research import confirmatory

    try:
        with session.begin_nested():
            return sum(1 for c in confirmatory.claims(session) if c.get("look_claimed_at"))
    except SQLAlchemyError:
        return None


def _evolution(session: Session) -> tuple[int, list[float], int]:
    """(distinct hypotheses, their daily Sharpe ratios, executions); see ``_evolution_complete`` (a failed read
    gives zeros here; the ledger uses ``_evolution_complete`` and is incomplete then, F09)."""
    found = _evolution_complete(session)
    return (0, [], 0) if found is None else found


def _evolution_complete(session: Session) -> tuple[int, list[float], int] | None:
    """SF2 (OD-SF2-02, conservative): the number of DISTINCT hypotheses any evolution campaign screened (screened or
    errored: every attempted evaluation), the CANONICAL daily Sharpe of each screened one (``_evolution_detail``) and the
    number of EXECUTIONS (every screening row of every campaign, a hypothesis screened again by another campaign
    included, plus every finalist evaluation of a recorded selection look). Repetition or splitting over campaigns never
    reduces either count (deduplication only avoids re-running inside a campaign); no effective-N estimate is used
    (unverified). F09: a failed read (a missing table or a transient error) is None, never 0, and is read inside a
    savepoint (the caller's transaction is never rolled back)."""
    found = _evolution_detail(session)
    if found is None:
        return None
    return found["n"], [float(u["sharpe"]) for u in found["units"]], found["executions"]


def _window_sessions(window: Mapping[str, Any] | None, calendar: str) -> list[date] | None:
    """The sessions of a screening window: ``xau-session-17ny/1`` sessions (``calendar`` = the session calendar) or
    Monday-to-Friday UTC dates (``utc-date`` keys of screenings recorded before techi-trial-accounting/3), start
    inclusive, end exclusive. None when the window is missing or unreadable (the caller falls back conservatively)."""
    if not isinstance(window, Mapping):
        return None
    try:
        start = datetime.fromisoformat(str(window["start"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(window["end"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return None
    if end <= start:
        return None
    if calendar == sessions.SESSION_CALENDAR:
        return sessions.sessions_between(sessions.session_date(start),
                                         sessions.last_session_before(end))  # fmt: skip
    first, last = start.date(), (end - timedelta(microseconds=1)).date()
    return [first + timedelta(days=k) for k in range((last - first).days + 1)
            if (first + timedelta(days=k)).weekday() < 5]  # fmt: skip


def canonical_series(daily: Mapping[str, Any], days: Sequence[date] | None, *,
                     fold_weekends: bool = False) -> tuple[dict[date, float], str] | None:
    """techi-trial-accounting/3 (AD-02): the canonical daily series of one screening = its daily P&L on EVERY session
    of the screened window, a session without an exit being a zero (realized-equity semantics, as OD-41 for research
    records). Basis ``window_zero_filled``. Without a readable window the exit-day series is kept and labelled
    ``exit_days_fallback`` (its larger dispersion can only raise the selection bar: conservative). A P&L dated outside
    the window, an unreadable value or an empty series gives None (no Sharpe; the hypothesis still counts in N)."""
    try:
        values = {date.fromisoformat(str(d)): float(v) for d, v in daily.items()}
    except (TypeError, ValueError):
        return None
    if not values or any(not math.isfinite(v) for v in values.values()):
        return None
    if fold_weekends:  # utc-date keys: a weekend date (Sunday open) belongs to the next Monday, as the session calendar
        folded: dict[date, float] = defaultdict(float)
        for d, v in values.items():
            folded[d + timedelta(days=7 - d.weekday()) if d.weekday() >= 5 else d] += v
        values = dict(folded)
    if days is None:
        return values, "exit_days_fallback"
    grid = set(days)
    if any(d not in grid for d in values):
        return values, "exit_days_fallback"
    return {d: values.get(d, 0.0) for d in days}, "window_zero_filled"


def _evolution_detail(session: Session) -> dict[str, Any] | None:
    """The evolution selection units of techi-trial-accounting/3: per distinct screened hypothesis its canonical Sharpe,
    sample length T and basis, plus the legacy exit-day Sharpe (reported, /2). None on a failed read (F09)."""
    from maq_api.db.models import EvolutionGeneration, EvolutionMember, ResearchJob

    portion = {"yield_per": READ_PORTION}
    executions = 0
    seen: set[str] = set()
    units: list[dict[str, Any]] = []
    legacy: list[float] = []
    try:
        with session.begin_nested():
            for pop in session.scalars(select(EvolutionGeneration.population)
                                       .where(EvolutionGeneration.kind == "selection")
                                       .execution_options(**portion)):  # fmt: skip
                executions += len([x for x in (pop or []) if "selected" in x])
            screened_by = select(EvolutionMember.screen_job_id).where(EvolutionMember.screen_job_id.is_not(None))
            windows = {jid: (spec or {}).get("window") for jid, spec in session.execute(
                select(ResearchJob.id, ResearchJob.spec).where(ResearchJob.id.in_(screened_by))
                .execution_options(**portion))}  # fmt: skip
            # AF21-05: the daily series of every screening are tens of megabytes: read and reduced in portions
            for key, status, metrics, job_id in session.execute(
                    select(EvolutionMember.member_key, EvolutionMember.status, EvolutionMember.metrics,
                           EvolutionMember.screen_job_id).order_by(EvolutionMember.id)
                    .execution_options(**portion)):  # fmt: skip
                executions += 1
                if key in seen:
                    continue
                seen.add(key)
                unit, old = _screening_unit(status, metrics, windows.get(job_id))
                if old is not None:
                    legacy.append(old)
                if unit is not None:
                    units.append(unit)
    except SQLAlchemyError:
        return None
    return {"n": len(seen), "units": units, "legacy_sharpes": legacy, "executions": executions}


def _screening_unit(status: str, metrics: Mapping[str, Any] | None,
                    window: Mapping[str, Any] | None) -> tuple[dict[str, Any] | None, float | None]:  # fmt: skip
    """One screening as (its selection unit, its legacy exit-day Sharpe); None where it has no readable series."""
    base = (metrics or {}).get("base") or {} if status == "screened" else {}
    by_session = base.get("sessions") if isinstance(base, Mapping) else None
    daily = by_session if isinstance(by_session, Mapping) and by_session else (
        base.get("daily") if isinstance(base, Mapping) else None)  # fmt: skip
    if not (isinstance(daily, Mapping) and daily):
        return None, None
    calendar = sessions.SESSION_CALENDAR if daily is by_session else EVOLUTION_LEGACY_CALENDAR
    try:
        old = sharpe_stats({date.fromisoformat(str(d)): float(v) for d, v in daily.items()})
    except (TypeError, ValueError):
        old = None
    legacy = float(old["daily_sharpe"]) if old is not None else None
    found = canonical_series(daily, _window_sessions(window, calendar),
                             fold_weekends=calendar == EVOLUTION_LEGACY_CALENDAR)  # fmt: skip
    stats = sharpe_stats(found[0]) if found is not None else None
    if found is None or stats is None:
        return None, legacy
    return {"sharpe": float(stats["daily_sharpe"]), "t": int(stats["days"]), "basis": found[1],
            "calendar": calendar}, legacy  # fmt: skip


def _evolution_counts(session: Session) -> tuple[int, int] | None:
    """(distinct hypotheses, executions) of ``_evolution_detail`` without reading a daily series; None on a failed read."""
    from maq_api.db.models import EvolutionGeneration, EvolutionMember

    try:
        with session.begin_nested():
            looks = sum(len([x for x in (pop or []) if "selected" in x]) for pop in session.scalars(
                select(EvolutionGeneration.population).where(EvolutionGeneration.kind == "selection")
                .execution_options(yield_per=READ_PORTION)))  # fmt: skip
            distinct, rows = session.execute(select(
                func.count(EvolutionMember.member_key.distinct()), func.count())
                .select_from(EvolutionMember)).one()  # fmt: skip
    except SQLAlchemyError:
        return None
    return int(distinct), looks + int(rows)


def counts(session: Session, research: set[str], reruns: set[str], stress: set[str] | frozenset[str] = frozenset(),
           reevaluations: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:  # fmt: skip
    """``accounting``'s ``n_raw`` / ``n_sel`` for DISPLAY, without its Sharpe statistics (a header needs two numbers, not
    seconds of CPU in the process that runs the engines). ``research``: the ids of the accepted, non-synthetic records.
    No gate reads it: they use ``accounting``. ``test_trial_counts.py`` holds the two equal for every kind of input."""
    factory_sharpes, _, factory_units, _ = _factory_complete(session)
    counted = research - reruns
    version_of = {row.evidence_id: row.strategy_version for row in session.execute(
        select(ResearchEvidence.evidence_id, ResearchEvidence.strategy_version))}  # fmt: skip
    reeval = (set(reevaluations) & counted) - set(stress)
    selected = counted - set(stress) - reeval
    gated = {u["strategy_version"] for u in factory_units} | {version_of.get(k) for k in selected}
    extra = {version_of.get(k) for k in reeval} - gated  # one unit per version that has none
    looks, evolution = _holdout_looks(session), _evolution_counts(session)
    validation, factor = _validation_looks_complete(session), _factor_looks(session)
    confirmatory = _confirmatory_looks(session)
    evo_n, evo_runs = evolution or (0, 0)
    v_looks, v_runs = validation or (0, 0)
    f_sel, f_raw = factor or (0, 0)
    return {
        "format": FORMAT, "binding": "N_sel",
        "n_raw": len(factory_sharpes) + len(counted) + (looks or 0) + max(evo_runs, evo_n) + v_runs + f_raw
        + (confirmatory or 0),
        "n_sel": len(factory_units) + len(selected) + len(extra) + (looks or 0) + evo_n + v_looks + f_sel,
        "readable": None not in (looks, evolution, validation, factor, confirmatory),
    }  # fmt: skip


def accounting(session: Session, research: Mapping[str, Mapping[date, float]], reruns: set[str],
               stress: set[str] | frozenset[str] = frozenset(),
               reevaluations: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:  # fmt: skip
    """``research``: evidence id -> daily returns of every accepted, non-synthetic record; ``reruns``: registered
    technical reruns (not counted again); ``stress``: registered stress scenarios (N_raw only, never N_sel);
    ``reevaluations``: registered methodology re-evaluations (N_raw; N_sel only for a version without a unit)."""
    factory_sharpes, families, factory_units, factory_status = _factory_complete(session)
    incomplete: list[str] = []
    if factory_status["missing_sharpe_runs"]:
        incomplete.append(f"factory runs without a daily Sharpe: {len(factory_status['missing_sharpe_runs'])}")
    if factory_status["trials_without_sharpe"]:
        incomplete.append(f"factory trials without any run Sharpe: {len(factory_status['trials_without_sharpe'])}")
    counted = {k: v for k, v in research.items() if k not in reruns}
    looks = _holdout_looks(session)
    if looks is None:
        incomplete.append("hold-out looks unreadable")
    research_sharpes = [
        s["daily_sharpe"] for v in counted.values() if (s := sharpe_stats(v)) is not None
    ]
    by_strategy: dict[str, int] = defaultdict(int)
    version_of: dict[str, str] = {}
    for row in session.execute(
        select(ResearchEvidence.evidence_id, ResearchEvidence.strategy_version)
    ):
        version_of[row.evidence_id] = row.strategy_version
        if row.evidence_id in counted:
            by_strategy[row.strategy_version] += 1
    n_raw = len(factory_sharpes) + len(counted) + (looks or 0)
    reeval = (set(reevaluations) & set(counted)) - set(stress)
    selected = {k: v for k, v in counted.items() if k not in stress and k not in reeval}
    # WA-1 (T7): a re-evaluation becomes a unit only for a version without any gating unit (once per version)
    gated: set[str | None] = {u["strategy_version"] for u in factory_units}
    gated |= {version_of.get(k) for k in selected}
    for k in sorted(reeval):
        if version_of.get(k) not in gated:
            gated.add(version_of.get(k))
            selected[k] = counted[k]
    research_units = [{"kind": "research_evidence", "ref": k, "strategy_version": version_of.get(k),
                       "sharpe": s["daily_sharpe"] if s else None,
                       "calendar": sessions.SESSION_CALENDAR, "t": int(s["days"]) if s else None}
                      for k, v in sorted(selected.items()) for s in [sharpe_stats(v)]]  # fmt: skip
    units = factory_units + research_units
    # SF2 (OD-SF2-02): every distinct screened hypothesis is a selection trial; every execution is in N_raw
    evolution = _evolution_detail(session)
    if evolution is None:
        incomplete.append("evolution members unreadable")
    evo = evolution or {"n": 0, "units": [], "legacy_sharpes": [], "executions": 0}
    evo_n, evo_runs = evo["n"], evo["executions"]
    evo_sharpes = [float(u["sharpe"]) for u in evo["units"]]
    n_raw += max(evo_runs, evo_n)
    # G11: validation looks (N_sel + 1 per claim, N_raw + every window run); none recorded = nothing changes
    validation = _validation_looks_complete(session)
    if validation is None:
        incomplete.append("validation looks unreadable")
    v_looks, v_runs = validation or (0, 0)
    n_raw += v_runs
    # AD-05: every (factor, horizon, span) look of a STARTED factor study (counted from its start, never reset)
    factor = _factor_looks(session)
    if factor is None:
        incomplete.append("factor studies unreadable")
    f_sel, f_raw = factor or (0, 0)
    n_raw += f_raw
    c_looks = _confirmatory_looks(session)
    if c_looks is None:
        incomplete.append("confirmatory claims unreadable")
    n_raw += c_looks or 0
    n_sel = len(units) + (looks or 0) + evo_n + v_looks + f_sel
    sel_sharpes = [float(u["sharpe"]) for u in units if u["sharpe"] is not None] + evo_sharpes
    sel_lengths = [u.get("t") for u in units if u["sharpe"] is not None] + [int(u["t"]) for u in evo["units"]]
    legacy_sharpes = [float(u["sharpe"]) for u in units if u["sharpe"] is not None] + list(evo["legacy_sharpes"])
    bases: defaultdict[str, int] = defaultdict(int)
    for u in evo["units"]:
        bases[u["basis"]] += 1
    return {
        "format": FORMAT, "binding": "N_sel", "superseded": SUPERSEDED,
        "completeness": COMPLETENESS, "status": "incomplete" if incomplete else "complete",
        "incomplete": incomplete,
        "attempted": {"factory_runs": factory_status["attempted_runs"],
                      "factory_runs_with_sharpe": len(factory_sharpes),
                      "factory_runs_missing_sharpe": factory_status["missing_sharpe_runs"],
                      "factory_trials_without_sharpe": factory_status["trials_without_sharpe"],
                      "notice": "N_raw / N_sel count the readable inputs; when status is incomplete they are a "
                                "lower bound and never a binding basis"},
        "n_raw": n_raw, "components": {"factory_runs": len(factory_sharpes), "research_trials": len(counted),
                                       "technical_reruns_not_counted": len(reruns & set(research)),
                                       "methodology_reevaluations": len(reeval),
                                       "holdout_looks": looks, "evolution_screened_hypotheses": evo_n,
                                       "evolution_executions": evo_runs, "validation_looks": v_looks,
                                       "validation_executions": v_runs, "factor_looks": f_sel,
                                       "factor_executions": f_raw, "confirmatory_looks": c_looks},
        "n_sel": n_sel, "selection": {
            "factory_trials": len(factory_units), "research_units": len(research_units), "holdout_looks": looks,
            "evolution_screened_hypotheses": evo_n, "validation_looks": v_looks, "factor_looks": f_sel,
            "stress_scenarios_not_counted": len(stress & set(counted)),
            "technical_reruns_not_counted": len(reruns & set(research)),
            "methodology_reevaluations_not_counted": len(reeval - set(selected)),
            "representative": {"factory": "the pre-registered base run (profile_base, slippage 0.0), never the best "
                                          "scenario", "research": "the gating record (its registered stress "
                                          "scenarios and technical reruns are not selection trials; nor is a "
                                          "methodology re-evaluation of a version that has a unit)"},
            "calendars": {"factory_recorded": sessions.LEGACY_CALENDAR, "research": sessions.SESSION_CALENDAR,
                          "new_factory_runs": sessions.SESSION_CALENDAR},
            "annualization": f"sqrt({sessions.ANNUALIZATION_SESSIONS}) sessions per year (reporting only)",
            "units": units},
        "reported": {"factory_by_family": families, "research_by_strategy": dict(by_strategy),
                     "research_n_eff": n_eff(list(selected.values()))},
        "sharpe_list_size": len(factory_sharpes) + len(research_sharpes),
        "g4_min_dsr": G4_MIN_DSR, "limitations": list(LIMITATIONS),
        "evolution_series": {"canonical": EVOLUTION_CANONICAL, "bases": dict(sorted(bases.items())),
                             "screened_without_sharpe": evo_n - len(evo["units"])},
        "_sharpes": factory_sharpes + research_sharpes,
        "_sel_sharpes": sel_sharpes,
        "_sel_lengths": sel_lengths,
        "_sel_sharpes_v2": legacy_sharpes,
    }  # fmt: skip


def _dsr(sr: float, n: int, variance: float, days: int, skew: float, kurt: float) -> float:
    """The deflated Sharpe of ``maq_markets.backtest.metrics.deflated_sharpe`` with an explicit N and variance."""
    from statistics import NormalDist

    bar = expected_max_sharpe(n, variance)
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0 or days < 2:
        return 0.0
    return NormalDist().cdf((sr - bar) * math.sqrt(days - 1) / math.sqrt(denom))


def binding_n_sel(ledger: Mapping[str, Any]) -> int:
    """F09: the binding N_sel, or ``IncompleteAccounting`` when the ledger is not complete (fail closed)."""
    if ledger.get("status") != "complete":
        raise IncompleteAccounting(list(ledger.get("incomplete") or ["completeness unknown"]))
    from maq_api.research import (
        ledger_floor,  # MCI: never a binding N below the recorded production floor
    )

    regressed = ledger_floor.regressions(ledger)
    if regressed:
        raise IncompleteAccounting(regressed)
    return int(ledger["n_sel"])


@functools.lru_cache(maxsize=8)
def _variance(values: tuple[float, ...]) -> float:
    """``statistics.variance`` of exactly these values. The same ledger pools are asked for once per strategy version on the learning
    page (AQ #30); other values are another key, so a changed ledger is never answered from here."""
    return statistics.variance(values)


def selection_variance(sharpes: Sequence[float], lengths: Sequence[int | None], t_candidate: int) -> dict[str, Any]:
    """techi-selection-variance/1 (AD-02): the cross-trial Sharpe variance at the CANDIDATE's sample length.

    The DSR bar of Bailey & Lopez de Prado uses V = Var({SR_n}) of trials measured on the candidate's T. Each recorded
    SR_i = SR_i(true) + e_i with Var(e_i) ~ (1 + SR_i^2/2) / T_i (Lo 2002, normal returns), so the true dispersion is
    tau2 = max(0, Var(SR_i) - mean(Var(e_i))) and the variance of the same population measured on T is
    V_T = tau2 + 1/T (zero-skill sampling variance at T). Conservative choices: a unit without T contributes
    Var(e_i) = 0 (tau2 can only grow); the normal-theory Var(e_i) is smaller than the heavy-tailed one (tau2 can only
    grow); V_T >= 1/T always."""
    if len(sharpes) < 2 or t_candidate < 2:
        raise ValueError("at least two selection units and a candidate sample of two sessions")
    naive = _variance(tuple(sharpes))
    noise = [(1 + sr * sr / 2) / t if t and t >= 3 else 0.0 for sr, t in zip(sharpes, lengths, strict=True)]
    sampling = statistics.fmean(noise)
    tau2 = max(0.0, naive - sampling)
    return {"format": SELECTION_VARIANCE, "naive_variance": naive, "sampling_term": sampling, "tau2": tau2,
            "candidate_t": t_candidate, "variance": tau2 + 1 / t_candidate,
            "units": len(sharpes), "units_without_t": sum(1 for t in lengths if not t or t < 3)}  # fmt: skip


def dsr_at_bases(candidate: Mapping[date, float], ledger: Mapping[str, Any]) -> dict[str, Any]:
    """DSR of one candidate at the binding N_sel with the /3 selection variance at the candidate's T; the /2 value
    (pool variance as recorded before AD-02), N_raw and N_eff are reported beside it; a pass only at N_eff is
    CONDITIONAL. F09: an incomplete ledger gives ``available: False`` (never a DSR at a reduced burden)."""
    try:
        binding_n_sel(ledger)
    except IncompleteAccounting as error:
        return {"available": False, "reason": str(error), "status": "incomplete", "incomplete": error.reasons}
    stats = sharpe_stats(candidate)
    if stats is None:
        return {"available": False, "reason": "fewer than three daily returns or no variance"}
    pool = list(ledger.get("_sel_sharpes") or [])
    if len(pool) < 2:
        return {"available": False, "reason": "fewer than two selection units with a Sharpe ratio"}
    lengths = list(ledger.get("_sel_lengths") or [None] * len(pool))
    if len(lengths) != len(pool):
        lengths = [None] * len(pool)  # unreadable lengths: no correction (conservative)
    sr, days, skew, kurt = (
        stats["daily_sharpe"],
        int(stats["days"]),
        stats["skew"],
        stats["kurtosis"],
    )
    sv = selection_variance(pool, lengths, days)
    variance = sv["variance"]
    n_sel = max(int(ledger["n_sel"]), 2)
    binding = _dsr(sr, n_sel, variance, days, skew, kurt)
    v2_pool = list(ledger.get("_sel_sharpes_v2") or [])
    v2 = _dsr(sr, n_sel, _variance(tuple(v2_pool)), days, skew, kurt) if len(v2_pool) > 1 else None
    runs = list(ledger.get("_sharpes") or [])
    raw = (
        _dsr(sr, max(int(ledger["n_raw"]), 2), _variance(tuple(runs)), days, skew, kurt)
        if len(runs) > 1
        else None
    )
    eff = ledger["reported"]["research_n_eff"].get("n_eff")
    reported = (
        None if eff is None or eff < 2 else _dsr(sr, math.ceil(eff), variance, days, skew, kurt)
    )
    status = "pass" if binding >= G4_MIN_DSR else ("conditional" if reported is not None and reported >= G4_MIN_DSR
                                                  else "fail")  # fmt: skip
    return {"available": True, "daily_sharpe": round(sr, 6), "days": days, "dsr_n_sel": round(binding, 6),
            "n_sel": ledger["n_sel"], "dsr_n_raw": None if raw is None else round(raw, 6), "n_raw": ledger["n_raw"],
            "dsr_n_eff": None if reported is None else round(reported, 6), "n_eff": eff, "g4_status": status,
            "binding_basis": "N_sel", "methodology": FORMAT, "sharpe_variance": round(variance, 8),
            "selection_variance": {k: (round(v, 8) if isinstance(v, float) else v) for k, v in sv.items()},
            "selection_bar": round(expected_max_sharpe(n_sel, variance), 6),
            "previous_methodology": {"format": PREVIOUS_FORMAT, "dsr_n_sel": None if v2 is None else round(v2, 6),
                                     "sharpe_variance": round(_variance(tuple(v2_pool)), 8) if len(v2_pool) > 1
                                     else None, "binding": False},
            "notice": "a report: qualification still needs every gate, validation and factory/promotion"}  # fmt: skip


def public(ledger: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ledger.items() if not k.startswith("_")}


def research_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(ResearchEvidence)) or 0)
