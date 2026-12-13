"""F17 (independent audit 2026-12-13): the REPORTED N_eff diagnostic of the trial ledger is a bounded, deterministic
projection; the binding N_sel / N_raw and every other total stay exact. SYNTHETIC return series only."""

from __future__ import annotations

import itertools
import statistics
import time
import tracemalloc
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.research import trial_ledger

BASE = date(2025, 1, 1)


def _series(seed: int, days: int = 30) -> dict[date, float]:
    return {BASE + timedelta(days=d): ((d * 7 + seed * 13) % 11 - 5) / 1000 + (seed % 3) / 10_000
            for d in range(days)}  # fmt: skip


def _reference(series: Sequence[Mapping[date, float]]) -> tuple[float | None, int]:
    """The pre-F17 all-pairs computation (mean correlation, pairs), for inputs within the cap."""
    pairs = [c for i in range(len(series)) for j in range(i + 1, len(series))
             if (c := trial_ledger._correlation(series[i], series[j])) is not None]  # fmt: skip
    return (max(0.0, statistics.fmean(pairs)) if pairs else None), len(pairs)


def test_within_the_cap_the_diagnostic_is_the_exact_all_pairs_value() -> None:
    series = [_series(s) for s in range(40)]
    out = trial_ledger.n_eff(series)
    rho, pairs = _reference(series)
    assert rho is not None
    assert out["mean_correlation"] == round(rho, 6) and out["pairs"] == pairs == 40 * 39 // 2
    assert out["n_eff"] == round(40 / (1 + 39 * rho), 3)
    assert out["truncated"] is False and out["series_considered"] == 40


def test_the_projection_is_deterministic_and_evenly_spread() -> None:
    chosen = trial_ledger._n_eff_projection(10_000, 128)
    assert len(chosen) == len(set(chosen)) == 128 and chosen[0] == 0 and chosen == sorted(chosen)
    assert max(b - a for a, b in itertools.pairwise(chosen)) <= 10_000 // 128 + 1
    assert trial_ledger._n_eff_projection(50, 128) == list(range(50))
    with pytest.raises(ValueError):
        trial_ledger.n_eff([], max_series=1)


def test_10k_series_stay_bounded_in_time_and_memory_and_say_truncated() -> None:
    series = [_series(s) for s in range(10_000)]
    tracemalloc.start()
    started = time.perf_counter()
    out = trial_ledger.n_eff(series)
    elapsed = time.perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    cap = trial_ledger.N_EFF_MAX_SERIES
    assert out["n"] == 10_000 and out["truncated"] is True and out["series_considered"] == cap
    assert out["pairs"] <= cap * (cap - 1) // 2  # 8,128 instead of 49,995,000
    assert out["projection"] == "even-spread/1" and out["n_eff"] is not None
    assert elapsed < 30.0, elapsed  # measured about 1 s; the unbounded form is quadratic (hours)
    assert peak < 32 * 1024 * 1024, peak  # the series themselves are not copied
    assert trial_ledger.n_eff(series) == out  # same input, same answer


def test_the_bounded_diagnostic_never_changes_the_binding_totals(client: TestClient,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    research = {f"{i:064x}": _series(i) for i in range(10_000)}
    reruns = {f"{i:064x}" for i in range(0, 10_000, 1000)}
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        bounded = trial_ledger.accounting(db, research, reruns=reruns)
        monkeypatch.setattr(trial_ledger, "n_eff", lambda s, **_: {"n": len(s), "stub": True})
        stubbed = trial_ledger.accounting(db, research, reruns=reruns)

    def binding(ledger: Mapping[str, Any]) -> dict[str, Any]:
        selection = {k: v for k, v in ledger["selection"].items() if k != "units"}
        return {"n_sel": ledger["n_sel"], "n_raw": ledger["n_raw"], "components": ledger["components"],
                "selection": selection, "units": len(ledger["selection"]["units"]),
                "sel": ledger["_sel_sharpes"], "all": ledger["_sharpes"]}  # fmt: skip

    assert binding(bounded) == binding(stubbed)
    assert bounded["components"]["research_trials"] == 10_000 - len(reruns)
    assert bounded["selection"]["research_units"] == 10_000 - len(reruns)
    assert bounded["reported"]["research_n_eff"]["n"] == 10_000 - len(reruns)
    assert bounded["reported"]["research_n_eff"]["truncated"] is True
