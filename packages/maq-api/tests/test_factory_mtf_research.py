"""SF-MTF v03.4.7: ``techi-market-research/2`` (SYNTHETIC data only).

* format 1 (the registered M5 snapshot's format) is unchanged byte for byte (pinned hash
  ``0316aeb0...`` in test_factory_timeframes.py); derived M15/H1 snapshots are format 2 only;
* the LOW-5 statistic fixes: time-adjacent compression -> expansion pairs, the block ATR taken BEFORE the
  block, time-based autocorrelation lags;
* the in-sample ``directional_balance`` section (bullish / bearish / sideways shares and persistence, drift
  per horizon, volatility, costs per holding horizon, sample sizes; never an out-of-sample bar);
* the generator view of a format-2 snapshot states the bar basis (derived, not broker-verified)."""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from maq_api.factory import market_research as mr
from maq_api.factory import mt5_export

from .test_factory_market_research import (
    RULE,
    SERVER,
    SPEC,
    export_from,
    flat_profile,
    lesson_trial,
)
from .test_factory_timeframes import PINNED_M5_V2_SHA256, _pinned_export, _snap, continuous, walk

H1 = mr.frame(60)


def hourly(times: list[datetime], closes: list[float]) -> list[mr.Bar]:
    return [mr.Bar(t, c, c + 0.5, c - 0.5, c) for t, c in zip(times, closes, strict=True)]


def test_format_1_is_the_default_and_derived_snapshots_are_format_2_only() -> None:
    data = _pinned_export()
    m5 = _snap(data)
    assert (m5["format"], m5["builder"]) == (
        "techi-market-research/1",
        "techi-market-research-builder/1",
    )
    assert "directional_balance" not in m5["sections"] and mr.research_format(m5) == 1
    assert not set(mr.V2_LIMITATIONS) & set(m5["limitations"])
    m5v2 = _snap(data, research_format=2)
    assert mr.sha256(m5v2) == PINNED_M5_V2_SHA256 and mr.research_format(m5v2) == 2
    assert (
        set(mr.V2_LIMITATIONS) <= set(m5v2["limitations"])
        and "directional_balance" in m5v2["sections"]
    )
    # only the fixed and new statistics differ between the formats of the same bars
    assert {k for k in m5["sections"] if m5["sections"][k] != m5v2["sections"][k]} == {
        "volatility",
        "trial_lessons",
    }
    # trial lessons differ only by the timeframe label of each lesson's rules and the run digest (format 2 keeps
    # its in-sample part only; this synthetic digest is a bare string of unknown scope, so it is dropped)
    for a, b in zip(
        m5["sections"]["trial_lessons"]["trials"],
        m5v2["sections"]["trial_lessons"]["trials"],
        strict=True,
    ):
        assert {k: v for k, v in b.items() if k not in ("timeframe", "run_digest")} == {
            k: v for k, v in a.items() if k != "run_digest"
        } and "timeframe" not in a
        assert a["run_digest"] == "d" * 64 and b["run_digest"] is None
    lesson = lesson_trial("x" * 64, 60)
    lesson["spec"]["timeframe"] = "M5"
    labelled = mr.trial_lessons([lesson], dataset="x" * 64, is_end=60, gate_scenarios=["profile_base"],
                                slippage=0.1, with_timeframe=True)  # fmt: skip
    assert labelled["trials"][0]["timeframe"] == "M5"
    for tf in ("M15", "H1"):
        snap = _snap(data, tf)
        assert (
            snap["format"] == mr.FORMAT_V2
            and mr.derived(snap)
            and mr.snapshot_timeframe(snap) == tf
        )
    export = mt5_export.parse(data)
    agg = {"method": "techi-aggregate/1"}
    bars, sp, bounds = mr.window(export, RULE)
    with pytest.raises(mr.ResearchError, match="techi-market-research/2 only"):
        mr.build_from_bars(bars[: sp.is_end], agg, export=export, rule=RULE, split_=sp, bounds=bounds,
                           next_bar_time=bars[sp.is_end].time, timeframe_minutes=5, timeframe="M15",
                           server=SERVER, template_version_id="9" * 64, spec=SPEC, profile_row=flat_profile(),
                           broker_costs_row=None, trials=[], research_format=1)  # fmt: skip
    with pytest.raises(mr.ResearchError, match="unknown market-research format"):
        mr.research_format({"format": "techi-market-research/9"})


def _h1_with_closures(n_days: int) -> list[datetime]:
    """Hourly bars 00:00..20:00 UTC on weekdays: a 3-hour daily break and weekends (time gaps)."""
    out, d = [], date(2024, 1, 8)
    while len(out) < n_days * 21:
        if d.weekday() < 5:
            out += [datetime(d.year, d.month, d.day, h, tzinfo=UTC) for h in range(21)]
        d += timedelta(days=1)
    return out


def test_compression_expansion_pairs_only_time_adjacent_blocks_with_the_atr_before_the_block() -> (
    None
):
    times = _h1_with_closures(40)
    n = len(times)
    # ranges 1.0 / 3.0 and ATR 1.0 / 2.0 alternate: the ATR of the bar before (v2) or of the block's own
    # first bar (v1) give different values
    bars = [mr.Bar(t, 3000.0, 3000.0 + (1.5 if i % 2 else 0.5), 3000.0 - (1.5 if i % 2 else 0.5), 3000.0)
            for i, t in enumerate(times)]  # fmt: skip
    atr = [2.0 if i % 2 else 1.0 for i in range(n)]
    buckets = ["off_hours"] * n
    v1 = mr._volatility(bars, atr, buckets, {}, H1)  # type: ignore[arg-type]
    v2 = mr._volatility(bars, atr, buckets, {}, H1, fixed=True)  # type: ignore[arg-type]
    blocks = list(range(mr.WARMUP_BARS, n))  # 1-bar blocks on H1
    adjacent = sum(1 for i in blocks[:-1] if times[i + 1] - times[i] == timedelta(hours=1))
    e1, e2 = v1["expansion_after_compression"], v2["expansion_after_compression"]
    assert (
        e2["adjacent_pairs"] == adjacent < len(blocks) - 1
    )  # the daily breaks and weekends are not bridged
    assert "adjacent_pairs" not in e1  # format 1 keeps its v03.4.4 keys
    # every block's range in the ATR of the bar BEFORE it (v2) or of its own first bar (v1)
    rng = [bars[i].high - bars[i].low for i in range(n)]
    want_v2 = mr._q(sorted(rng[i] / atr[i - 1] for i in blocks), mr.QUANTILES)
    want_v1 = mr._q(sorted(rng[i] / atr[i] for i in blocks), mr.QUANTILES)
    assert v2["hour_block_range_atr_quantiles_p10_p25_p50_p75_p90"] == want_v2
    assert v1["hour_block_range_atr_quantiles_p10_p25_p50_p75_p90"] == want_v1 != want_v2


def test_autocorrelation_lags_are_time_based_in_format_2() -> None:
    times = _h1_with_closures(30)
    closes, price = [], 3000.0
    for i in range(len(times)):
        price += 0.7 if i % 3 else -0.4
        closes.append(round(price, 2))
    bars = hourly(times, closes)
    n = len(bars)
    v2 = mr._volatility(bars, [1.0] * n, ["off_hours"] * n, {}, H1, fixed=True)  # type: ignore[arg-type]
    ret = {bars[i].time: math.log(bars[i].close / bars[i - 1].close) * 10_000
           for i in range(1, n) if bars[i].time - bars[i - 1].time == timedelta(hours=1)}  # fmt: skip
    for lag, key in ((1, "lag_1_bar"), (24, "lag_24_bars")):
        pairs = [
            (abs(r), abs(ret[t + timedelta(hours=lag)]))
            for t, r in ret.items()
            if t + timedelta(hours=lag) in ret
        ]
        assert v2["abs_return_autocorrelation_pairs"][key] == len(pairs)
        a, b = [x for x, _ in pairs], [y for _, y in pairs]
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        num = sum((x - ma) * (y - mb) for x, y in pairs)
        den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
        assert v2["abs_return_autocorrelation"][key] == (round(num / den, 4) if den else None)
    # a one-day lag never pairs Friday with Monday: 24 hours after Friday 20:00 is Saturday (no bar)
    assert v2["abs_return_autocorrelation_pairs"]["lag_24_bars"] < len(ret) - 24
    assert "time-based" in v2["autocorrelation_definition"]


def test_directional_balance_on_a_known_trend_and_never_after_the_in_sample_end() -> None:
    n = 12_000  # continuous M5 bars, closes rising 0.1 per bar: every classified day is bullish
    times = continuous(n)
    closes = [round(3000 + 0.1 * i, 2) for i in range(n)]
    snap = _snap(export_from(closes, times), research_format=2)
    db = snap["sections"]["directional_balance"]
    assert db["day_class_share"] == {"bullish": 1.0} and db["months"]["up_share"] == 1.0
    assert db["day_class_longest_run_days"] == {"bullish": db["days_classified"]}
    hz = snap["sections"]["horizons"]["by_horizon"]
    for h, v in db["drift_by_horizon"].items():
        assert v["up_share"] == 1.0 and v["down_share"] == 0.0
        assert (
            v["samples"] == hz[h]["samples"]
            and v["independent_blocks"] == hz[h]["independent_blocks"]
        )
        c = db["cost_by_horizon"][h]
        assert c["median_round_trip_usd_profile_base_s0.10"] == pytest.approx(0.2 + 2 * 0.1)
        assert c["median_round_trip_usd_profile_stress_s0.30"] == pytest.approx(0.3 + 2 * 0.3)
        k = int(h[:-1]) // 5
        assert c["median_abs_move_usd"] == pytest.approx(0.1 * k)
    assert db["sample_sizes"]["bars"] == snap["source"]["is_bars"]
    assert "not a signal" in db["bias_disclosure"] and db["window_net_change_pct"] > 0
    # a down-trend: every classified day bearish, every horizon's up share 0
    down = _snap(
        export_from([round(5000 - 0.1 * i, 2) for i in range(n)], times), research_format=2
    )
    assert down["sections"]["directional_balance"]["day_class_share"] == {"bearish": 1.0}
    # nothing at or after the M5 in-sample boundary changes the section
    sp = mr.split(n)
    wild = [c if i < sp.is_end else c * 0.5 for i, c in enumerate(closes)]
    other = _snap(export_from(wild, times), research_format=2)
    assert other["sections"]["directional_balance"] == db


def test_directional_balance_classes_follow_their_definition() -> None:
    closes, times = walk(20_000, seed=3)
    snap = _snap(export_from(closes, times), "M15")
    db = snap["sections"]["directional_balance"]
    assert set(db["day_class_share"]) <= {"bullish", "bearish", "sideways"}
    assert math.isclose(sum(db["day_class_share"].values()), 1.0, abs_tol=1e-3)
    assert db["days_classified"] == snap["source"]["complete_days"] - mr.VOL_LOOKBACK_DAYS
    for x, row in db["day_class_transitions"].items():
        assert x in db["day_class_share"] and math.isclose(sum(row.values()), 1.0, abs_tol=1e-3)
    for v in db["drift_by_horizon"].values():
        assert all(c["samples"] >= 30 for c in v["by_previous_day"].values())
    assert list(db["drift_by_horizon"]) == [f"{h}m" for h in mr.frame(15).horizons]


def test_the_format_2_view_states_the_bar_basis_and_keeps_format_1_views_unchanged() -> None:
    data = _pinned_export()
    m5, h1 = _snap(data), _snap(data, "H1")
    v1, _ = mr.generator_view(m5, 1_000_000)
    assert "bars_basis" not in v1 and set(v1["sections"]) == set(mr.SECTION_PRIORITY)
    v2, omitted = mr.generator_view(h1, 1_000_000)
    assert omitted == [] and set(v2["sections"]) == set(mr.SECTION_PRIORITY_V2)
    basis = v2["bars_basis"]
    assert (
        basis["derived"] is True
        and basis["broker_verified"] is False
        and basis["method"] == "techi-aggregate/1"
    )
    assert basis["bars_sha256"] == h1["source"]["aggregation"]["bars_sha256"]
    # directional_balance is the second section to be kept when the budget is tight
    size = len(json.dumps(v2, sort_keys=True, separators=(",", ":")).encode())
    keep: dict[str, Any] = {}
    for budget in range(size - 1, 2000, -400):
        view, omitted = mr.generator_view(h1, budget)
        if "directional_balance" in omitted:
            break
        keep = view
    assert "cost_efficiency" in keep["sections"] and "directional_balance" in keep["sections"]
