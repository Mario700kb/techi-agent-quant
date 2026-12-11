"""WS-C ``techi-regime/1``: causal (decision-time) features versus retrospective diagnostic labels (SYNTHETIC bars)."""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime, timedelta

import pytest

from maq_api.research import regimes

from .ws_c_synthetic import D_START, price_path, schedule_times


def bars(n: int, *, drift: float = 0.0, seed: int = 5, path: list[tuple[float, float, float, float]] | None = None,
         start: datetime = D_START) -> regimes.Bars:  # fmt: skip
    times = schedule_times(start, n)
    ohlc = path or price_path(n, drift=drift, seed=seed)
    return regimes.Bars(times, [p[0] for p in ohlc], [p[1] for p in ohlc], [p[2] for p in ohlc],
                        [p[3] for p in ohlc])  # fmt: skip


def prefix(b: regimes.Bars, n: int) -> regimes.Bars:
    return regimes.Bars(b.time[:n], b.open[:n], b.high[:n], b.low[:n], b.close[:n], b.clock)


PER_BAR = ("ema_slope_atr", "adx", "plus_di", "minus_di", "efficiency", "volatility_percentile", "trend_state",
           "structure", "volatility_state", "session")  # fmt: skip


def test_the_parameters_are_frozen_and_versioned() -> None:
    assert regimes.FORMAT == "techi-regime/1" and regimes.PARAMS["format"] == regimes.FORMAT
    # a change of any threshold is a new format version: this pin fails first
    assert (
        regimes.PARAMS_SHA256 == "05596bb29e46f91b357479b188269289d4c510859a64cb40e6eb8dee31dfac52"
    )


def test_causal_features_are_invariant_to_appending_future_bars() -> None:
    """The look-ahead test: two DIFFERENT futures appended to the same past leave every past value unchanged."""
    n, extra = 1500, 700
    calm = price_path(n + extra, drift=0.0, seed=5)
    crash = calm[:n] + [(o - 40, h - 40, lo - 60, c - 60) for o, h, lo, c in calm[n:]]
    past = regimes.causal_features(bars(n, path=calm[:n]))
    for future in (calm, crash):
        full = regimes.causal_features(bars(n + extra, path=future))
        for name in PER_BAR:
            assert getattr(full, name)[:n] == getattr(past, name), name
    assert past.decision_time is True and past.retrospective is False


def test_retrospective_labels_may_change_when_the_future_is_known() -> None:
    n = 288 * 25
    rising = price_path(n, drift=0.03, seed=3)
    last = rising[-1][3]
    fall = [(last - 0.5 * i, last - 0.5 * i + 0.2, last - 0.5 * (i + 1) - 0.2, last - 0.5 * (i + 1))
            for i in range(288 * 8)]  # fmt: skip
    alone = regimes.retrospective_labels(bars(n, path=rising))
    with_future = regimes.retrospective_labels(bars(n + len(fall), path=rising + fall))
    assert alone.retrospective is True and alone.decision_time_input is False
    assert (
        alone.market[-1] == "bull" and with_future.market[n - 1] != "bull"
    )  # the last days were relabelled


def test_retrospective_labels_are_never_decision_time_inputs() -> None:
    b = bars(600)
    with pytest.raises(regimes.RegimeError) as refused:
        regimes.decision_inputs(regimes.retrospective_labels(b))
    assert refused.value.code == "retrospective_not_decision_time"
    with pytest.raises(regimes.RegimeError):
        regimes.decision_inputs({"trend_state": ["trend_up"]})
    assert regimes.decision_inputs(regimes.causal_features(b)).decision_time is True
    names = {f.name for f in fields(regimes.CausalFeatures)}
    assert not names & {"market", "volatility", "volatility_change", "segments"}


def test_trend_and_market_labels_follow_a_clear_synthetic_trend() -> None:
    up = regimes.classify(bars(288 * 20, drift=0.08, seed=1))
    down = regimes.classify(bars(288 * 20, drift=-0.08, seed=1))
    assert up["decision_time"]["trend_state"]["trend_up"]["share"] > 0.5
    assert down["decision_time"]["trend_state"]["trend_down"]["share"] > 0.5
    assert up["retrospective"]["market"]["bull"]["share"] == 1.0
    assert down["retrospective"]["market"]["bear"]["share"] == 1.0
    flat = regimes.classify(bars(288 * 20, drift=0.0, seed=4))
    assert flat["decision_time"]["trend_state"]["range"]["share"] > 0.2


def test_the_output_is_deterministic_and_hashes_itself() -> None:
    b = bars(2000, drift=0.01)
    one, two = regimes.classify(b), regimes.classify(bars(2000, drift=0.01))
    assert one == two and len(one["sha256"]) == 64
    body = {k: v for k, v in one.items() if k != "sha256"}
    assert regimes.sha256(body) == one["sha256"]
    other = regimes.classify(bars(2000, drift=0.01, seed=6))
    assert other["sha256"] != one["sha256"]
    assert (
        one["decision_time"]["retrospective"] is False
        and one["retrospective"]["retrospective"] is True
    )


def test_sessions_use_fixed_utc_hours_and_an_unverified_clock_has_none() -> None:
    at = datetime(2024, 3, 4, tzinfo=UTC)
    assert [regimes.session_of(at + timedelta(hours=h)) for h in (0, 7, 12, 16, 21, 23)] == [
        "asia", "london", "overlap_london_new_york", "new_york", "late", "late"]  # fmt: skip
    b = bars(400)
    server = regimes.Bars([t.replace(tzinfo=None) for t in b.time], b.open, b.high, b.low, b.close,
                          clock="server_unverified")  # fmt: skip
    assert set(regimes.causal_features(server).session) == {"unavailable"}


def test_invalid_bars_are_refused() -> None:
    t = datetime(2024, 3, 4, tzinfo=UTC)
    with pytest.raises(regimes.RegimeError):
        regimes.Bars([t, t], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0])
    with pytest.raises(regimes.RegimeError):
        regimes.Bars([], [], [], [], [])
