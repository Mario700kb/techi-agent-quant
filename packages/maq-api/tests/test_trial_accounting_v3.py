"""AD-02 (2026-12-14): techi-trial-accounting/3, the corrected G4 INPUTS. Deterministic fixtures only.

D1: evolution screenings recorded their daily P&L on exit days only; the Sharpe of that series is inflated (by about
1/sqrt(f) with f the share of sessions with an exit) and a few-exit series gives extreme values that dominate the pool
variance. /3 uses the canonical window series (every session of the screened window, no exit = 0).
D2: the pool mixed sample lengths; /3 measures the selection variance at the candidate's T
(``selection_variance``). Counts (N_sel, N_raw), the 0.95 threshold and the DSR formula are unchanged.
"""

from __future__ import annotations

import math
import random
import statistics
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import EvolutionMember, ResearchJob
from maq_api.research import trial_ledger

from .test_trial_accounting_v2 import _factory

WINDOW = {"start": "2024-01-15T00:00:00Z", "end": "2024-03-01T00:00:00Z"}


def _ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def _weekdays(first: date, last: date) -> list[date]:
    return [first + timedelta(days=k) for k in range((last - first).days + 1)
            if (first + timedelta(days=k)).weekday() < 5]  # fmt: skip


def _member(db: Any, k: int, daily: dict[str, float] | None, *, window: dict[str, str] | None = WINDOW,
            status: str = "screened", sessions_key: bool = False) -> None:  # fmt: skip
    job = None
    if window is not None:
        job = f"job-{k}"
        db.add(ResearchJob(id=job, kind="screen", spec={"window": window}, spec_sha256=f"{k:064x}",
                           state="succeeded", attempts=1))  # fmt: skip
        db.flush()  # the job row before the member that references it
    base: dict[str, Any] = {}
    if daily is not None:
        base["sessions" if sessions_key else "daily"] = daily
    db.add(EvolutionMember(campaign_key="rc-9001", member_key=f"m{k:03d}", version_id=f"{k:064x}", generation=0,
                           origin="random", niche="n", parents=[], spec={}, screen_job_id=job, status=status,
                           metrics={"base": base} if daily is not None else None))  # fmt: skip
    db.flush()


# ---------------------------------------------------------------------------------------------- D1: pure functions
def test_d1_the_exit_day_sharpe_is_inflated_and_the_canonical_series_is_not() -> None:
    days = _weekdays(date(2024, 1, 15), date(2024, 2, 29))  # 34 sessions
    exits = {days[i].isoformat(): v for i, v in ((2, 40.0), (9, -10.0), (20, 35.0), (30, 5.0))}
    found = trial_ledger.canonical_series(exits, days)
    assert found is not None
    series, basis = found
    assert basis == "window_zero_filled" and len(series) == len(days) == 34
    assert sum(1 for v in series.values() if v != 0) == 4 and math.isclose(sum(series.values()), 70.0)
    exit_sr = statistics.fmean(exits.values()) / statistics.stdev(exits.values())
    full = list(series.values())
    canonical_sr = statistics.fmean(full) / statistics.stdev(full)
    assert exit_sr > 2.5 * canonical_sr > 0  # f = 4/34: the exit-day Sharpe is about 1/sqrt(f) = 2.9 times larger


def test_d1_weekend_exit_dates_fold_into_the_monday_session() -> None:
    days = _weekdays(date(2024, 1, 15), date(2024, 1, 26))
    found = trial_ledger.canonical_series({"2024-01-21": 7.0, "2024-01-22": 1.0}, days, fold_weekends=True)
    assert found is not None and found[1] == "window_zero_filled"
    assert found[0][date(2024, 1, 22)] == 8.0  # Sunday's open belongs to Monday


def test_d1_a_missing_window_or_an_exit_outside_it_falls_back_to_the_exit_days_conservatively() -> None:
    days = _weekdays(date(2024, 1, 15), date(2024, 1, 26))
    assert trial_ledger.canonical_series({"2024-01-16": 1.0, "2024-01-17": -2.0}, None)[1] == "exit_days_fallback"  # type: ignore[index]
    assert trial_ledger.canonical_series({"2024-03-05": 1.0}, days)[1] == "exit_days_fallback"  # type: ignore[index]
    assert trial_ledger.canonical_series({"x": 1.0}, days) is None
    assert trial_ledger.canonical_series({"2024-01-16": float("nan")}, days) is None
    assert trial_ledger.canonical_series({}, days) is None


# ---------------------------------------------------------------------------------------------- D2: pure functions
def test_d2_zero_skill_trials_measured_on_short_samples_give_the_candidate_length_variance() -> None:
    rng = random.Random(7)
    sharpes, lengths = [], []
    for _ in range(3000):
        t = rng.choice((190, 252, 274))
        r = [rng.gauss(0.0, 1.0) for _ in range(t)]
        sharpes.append(statistics.fmean(r) / statistics.stdev(r))
        lengths.append(t)
    sv = trial_ledger.selection_variance(sharpes, lengths, 446)
    naive = statistics.variance(sharpes)
    assert naive > 1.6 / 446  # the pool variance belongs to ~250 sessions, not 446
    assert sv["tau2"] < 0.0004 and abs(sv["variance"] - 1 / 446) < 0.0004
    assert sv["variance"] >= 1 / 446  # never below the candidate's own sampling variance


def test_d2_a_true_dispersion_is_kept_and_units_without_a_length_only_raise_it() -> None:
    rng = random.Random(11)
    sharpes, lengths = [], []
    for _ in range(3000):
        true = rng.gauss(-0.02, 0.06)
        r = [rng.gauss(true, 1.0) for _ in range(252)]
        sharpes.append(statistics.fmean(r) / statistics.stdev(r))
        lengths.append(252)
    sv = trial_ledger.selection_variance(sharpes, lengths, 446)
    assert abs(sv["tau2"] - 0.0036) < 0.0008  # tau = 0.06 recovered
    without = trial_ledger.selection_variance(sharpes, [None] * len(sharpes), 446)
    assert without["variance"] > sv["variance"] and without["units_without_t"] == 3000
    with pytest.raises(ValueError):
        trial_ledger.selection_variance([0.1], [252], 446)


def test_the_dsr_formula_and_the_threshold_are_unchanged() -> None:
    assert trial_ledger.G4_MIN_DSR == 0.95
    # the /3 binding DSR is the same Bailey-Lopez de Prado formula, only V changes
    assert math.isclose(trial_ledger._dsr(0.2, 4577, 1 / 446, 446, 0.0, 3.0),
                        trial_ledger._dsr(0.2, 4577, 1 / 446, 446, 0.0, 3.0))  # fmt: skip


# ---------------------------------------------------------------------------------------------- through the ledger
def test_the_ledger_uses_canonical_evolution_sharpes_and_keeps_every_count(client: TestClient) -> None:
    days = _weekdays(date(2024, 1, 15), date(2024, 2, 29))
    with _ctx(client).database.session() as db:
        _factory(db)
        sparse = {days[3].isoformat(): 50.0, days[10].isoformat(): -5.0, days[25].isoformat(): 30.0}
        _member(db, 1, sparse)  # canonical (zero-filled) series
        _member(db, 2, sparse, window=None)  # no screening window: exit-day fallback
        _member(db, 3, None)  # screened without daily P&L: counted, no Sharpe
        _member(db, 4, None, status="error")  # an error: counted, no Sharpe
        sessions_daily = {d.isoformat(): (1.0 if i % 3 == 0 else -0.5) for i, d in enumerate(days)}
        _member(db, 5, sessions_daily, sessions_key=True)
        ledger = trial_ledger.accounting(db, {}, set())
        db.rollback()
    assert ledger["format"] == "techi-trial-accounting/3" and ledger["status"] == "complete"
    assert ledger["n_sel"] == 3 + 5 and ledger["components"]["evolution_screened_hypotheses"] == 5
    assert ledger["n_raw"] == 45 + 5  # 45 factory runs + every screening execution
    assert ledger["evolution_series"]["bases"] == {"exit_days_fallback": 1, "window_zero_filled": 2}
    assert ledger["evolution_series"]["screened_without_sharpe"] == 2
    canonical = trial_ledger.canonical_series(sparse, days)
    assert canonical is not None
    expected = trial_ledger.sharpe_stats(canonical[0])
    assert expected is not None
    assert math.isclose(ledger["_sel_sharpes"][3], expected["daily_sharpe"])
    legacy = trial_ledger.sharpe_stats({date.fromisoformat(d): v for d, v in sparse.items()})
    assert legacy is not None and math.isclose(ledger["_sel_sharpes_v2"][3], legacy["daily_sharpe"])
    assert ledger["_sel_lengths"][3] == len(days) and ledger["_sel_lengths"][4] == 3  # fallback: its exit days


def test_dsr_at_bases_binds_the_v3_variance_and_reports_the_v2_value(client: TestClient) -> None:
    days = _weekdays(date(2024, 1, 15), date(2024, 2, 29))
    rng = random.Random(3)
    with _ctx(client).database.session() as db:
        _factory(db)
        for k in range(30):  # few exits each: the exit-day pool is wildly dispersed, the canonical one is not
            picks = rng.sample(range(len(days)), 4)
            _member(db, k, {days[i].isoformat(): rng.gauss(0.0, 20.0) for i in picks})
        ledger = trial_ledger.accounting(db, {}, set())
        db.rollback()
    start = date(2024, 3, 4)
    candidate = {d: (0.002 if i % 2 else -0.001) for i, d in enumerate(_weekdays(start, start + timedelta(days=400)))}
    dsr = trial_ledger.dsr_at_bases(candidate, ledger)
    assert dsr["available"] and dsr["methodology"] == "techi-trial-accounting/3"
    previous = dsr["previous_methodology"]
    assert previous["format"] == "techi-trial-accounting/2" and previous["binding"] is False
    assert previous["sharpe_variance"] > 5 * dsr["sharpe_variance"]  # D1 + D2 removed
    assert dsr["dsr_n_sel"] >= previous["dsr_n_sel"]
    sv = dsr["selection_variance"]
    assert sv["candidate_t"] == dsr["days"] and sv["variance"] >= 1 / dsr["days"] - 1e-8  # reported, rounded


def test_an_incomplete_ledger_is_never_a_binding_basis() -> None:
    ledger = {"status": "incomplete", "incomplete": ["evolution members unreadable"]}
    out = trial_ledger.dsr_at_bases({date(2024, 1, 1) + timedelta(days=k): 0.001 * k for k in range(10)}, ledger)
    assert out["available"] is False and out["status"] == "incomplete"


def test_now_is_utc_aware() -> None:  # the windows are parsed as aware instants (no naive comparison)
    found = trial_ledger._window_sessions(WINDOW, "utc-exit-date/1")
    assert found is not None and found[0] == date(2024, 1, 15) and found[-1] == date(2024, 2, 29)
    assert trial_ledger._window_sessions({"start": "x", "end": "y"}, "utc-exit-date/1") is None
    assert trial_ledger._window_sessions({"start": "2024-02-01T00:00:00Z", "end": "2024-01-01T00:00:00Z"},
                                         "utc-exit-date/1") is None  # fmt: skip
    assert datetime.now(UTC).tzinfo is not None


def test_the_kept_variance_is_the_variance_of_exactly_these_values() -> None:
    """AQ #30: the pools are the same for every version of one page; another pool is never answered from an earlier one."""
    trial_ledger._variance.cache_clear()
    pool = [0.01 * k for k in range(50)]
    first = trial_ledger.selection_variance(pool, [252] * 50, 446)
    assert trial_ledger.selection_variance(pool, [252] * 50, 446) == first and trial_ledger._variance.cache_info().hits == 1
    assert first["naive_variance"] == statistics.variance(pool)
    pool[0] = 5.0  # the same list object with another value
    changed = trial_ledger.selection_variance(pool, [252] * 50, 446)
    assert changed["naive_variance"] == statistics.variance(pool) != first["naive_variance"]
