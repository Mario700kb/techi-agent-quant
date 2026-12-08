"""v03.4.5 P3: multi-timeframe research support (M15 / H1 DERIVED from M5), SYNTHETIC data only.

Covers ``factory/timeframes.py`` (alignment, completeness, gaps, boundaries, provenance, point in
time), the timeframe-aware market research (the M5 snapshot hash is pinned and unchanged; M15 / H1
snapshots split on M5 first), the per-timeframe campaign exit bounds, and the indicators and the
engine on 15 / 60-minute bars (bar timing, holding time, session filter, swap at server midnight).
No AI call, no backtest of a real dataset, no campaign."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.factory import campaign as campaigns
from maq_api.factory import indicators as ind
from maq_api.factory import market_research as mr
from maq_api.factory import mt5_export
from maq_api.factory import timeframes as tfs
from maq_api.factory import timezone as tz

from .test_factory_market_research import (
    RULE,
    SERVER,
    SPEC,
    export_from,
    flat_profile,
    lesson_trial,
)

DS = "d" * 64
MONDAY = datetime(2024, 1, 8, tzinfo=UTC)


# --------------------------------------------------------------------------- synthetic inputs
def _lcg(seed: int) -> Any:
    """A tiny integer LCG (platform independent): steps in -0.50..+0.50 USD, two decimals."""
    state = seed
    while True:
        state = (state * 6364136223846793005 + 1442695040888963407) % 2**64
        yield ((state >> 33) % 101 - 50) / 100


def walk_times(n: int, *, start: datetime = MONDAY, break_hour: int | None = 22) -> list[datetime]:
    """n M5 times on weekdays (UTC), without the hour ``break_hour`` (a daily break)."""
    out, t = [], start
    while len(out) < n:
        if t.weekday() < 5 and t.hour != break_hour:
            out.append(t)
        t += timedelta(minutes=5)
    return out


def walk(n: int, seed: int = 7, **kw: Any) -> tuple[list[float], list[datetime]]:
    steps, price, closes = _lcg(seed), 3000.0, []
    for _ in range(n):
        price = round(price + next(steps), 2)
        closes.append(price)
    return closes, walk_times(n, **kw)


def src(times: list[datetime], closes: list[float] | None = None) -> list[tfs.SourceBar]:
    """M5 source bars: open = previous close, high/low = +/- 0.5, spread = 10 + i % 7 points."""
    closes = closes or [3000.0 + 0.1 * i for i in range(len(times))]
    opens = [closes[0], *closes[:-1]]
    return [tfs.SourceBar(t, o, max(o, c) + 0.5, min(o, c) - 0.5, c, 10 + i % 7)
            for i, (t, o, c) in enumerate(zip(times, opens, closes, strict=True))]  # fmt: skip


def continuous(n: int, start: datetime = MONDAY) -> list[datetime]:
    return [start + timedelta(minutes=5 * i) for i in range(n)]


# --------------------------------------------------------------------------- aggregation
def test_ohlc_spread_alignment_and_provenance_of_complete_buckets() -> None:
    bars = src(continuous(36, MONDAY + timedelta(minutes=0)))
    h1 = tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE)
    assert [b.time for b in h1.bars] == [
        MONDAY,
        MONDAY + timedelta(hours=1),
        MONDAY + timedelta(hours=2),
    ]
    for k, b in enumerate(h1.bars):
        group = bars[12 * k : 12 * k + 12]
        assert (b.open, b.close) == (group[0].open, group[-1].close)
        assert b.high == max(x.high for x in group) and b.low == min(x.low for x in group)
        assert b.spread_points == min(x.spread_points for x in group) == 10
        assert (
            b.spread_points_max_of_minimums == 16
            and b.source_bars == 12
            and b.source_first == 12 * k
        )
    m15 = tfs.aggregate(bars, "M15", dataset_sha256=DS, rule=RULE)
    assert len(m15.bars) == 12 and {b.time.minute for b in m15.bars} == {0, 15, 30, 45}
    p = h1.provenance
    assert p["method"] == "techi-aggregate/1" and p["broker_verified"] is False
    assert "Not broker-verified" in p["not_claimed"] and p["label"] == tfs.LABEL
    assert p["source"] == {"dataset_sha256": DS, "timeframe": "M5", "rule": RULE, "m5_bars_read": 36,
                           "m5_first_bar_utc": bars[0].time.isoformat(),
                           "m5_last_bar_utc": bars[-1].time.isoformat()}  # fmt: skip
    assert (p["complete_buckets"], p["dropped_gap"], p["dropped_boundary"]) == (3, 0, 0)
    assert (p["first_bucket_utc"], p["last_bucket_utc"]) == (
        MONDAY.isoformat(),
        (MONDAY + timedelta(hours=2)).isoformat(),
    )
    assert p["bars_sha256"] == tfs.bars_sha256(h1.bars) and "tick_volume" in p["rules"]
    # deterministic: the same input gives the same output, byte for byte
    assert tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE) == h1


def test_buckets_start_on_the_timeframe_grid_whatever_the_first_bar() -> None:
    bars = src(continuous(30, MONDAY + timedelta(minutes=35)))  # 00:35 .. 03:00
    h1 = tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE)
    # 00:35..00:55 is an incomplete 00:00 bucket (5 of 12 bars) and 03:00 holds 1 bar: both dropped,
    # counted, never shortened
    assert [b.time.hour for b in h1.bars] == [1, 2] and h1.provenance["dropped_gap"] == 2
    assert h1.provenance["gap_report"]["first_dropped"][0] == {
        "bucket_utc": MONDAY.isoformat(),
        "m5_bars": 5,
        "needed": 12,
    }
    m15 = tfs.aggregate(bars, "M15", dataset_sha256=DS, rule=RULE)
    assert m15.bars[0].time == MONDAY + timedelta(minutes=45) and m15.provenance["dropped_gap"] == 2
    assert m15.bars[-1].time == MONDAY + timedelta(hours=2, minutes=45)


def test_a_bucket_with_a_missing_bar_is_dropped_and_reported_never_filled() -> None:
    times = continuous(48)
    del times[17]  # 01:25 missing: the 01:00 H1 bucket and the 01:15 M15 bucket are incomplete
    h1 = tfs.aggregate(src(times), "H1", dataset_sha256=DS, rule=RULE)
    assert [b.time.hour for b in h1.bars] == [0, 2, 3]
    assert h1.provenance["dropped_gap"] == 1
    assert h1.provenance["gap_report"]["dropped_by_utc_hour"] == {"01": 1}
    m15 = tfs.aggregate(src(times), "M15", dataset_sha256=DS, rule=RULE)
    assert MONDAY + timedelta(minutes=75) not in [b.time for b in m15.bars] and len(m15.bars) == 15


def test_the_end_boundary_is_never_crossed_and_later_prices_are_never_read() -> None:
    bars = src(continuous(48))
    # end = 30: bars 0..29 (00:00 .. 02:25); the 02:00 bucket would need bars 30..35: it straddles
    a = tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE, end=30)
    assert [b.time.hour for b in a.bars] == [0, 1]
    assert a.provenance["dropped_boundary"] == 1 and a.provenance["dropped_gap"] == 0
    assert a.provenance["gap_report"]["boundary_dropped"] == [
        (MONDAY + timedelta(hours=2)).isoformat()
    ]
    # an end on a bucket edge drops nothing
    assert (
        tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE, end=36).provenance[
            "dropped_boundary"
        ]
        == 0
    )
    # the prices of bars at or after end never matter (only the time of bar `end`)
    wild = [*bars[:30], *(tfs.SourceBar(b.time, 1.0, 9e9, 0.5, 2.0, 999) for b in bars[30:])]
    assert tfs.aggregate(wild, "H1", dataset_sha256=DS, rule=RULE, end=30) == a
    # a boundary instant strictly inside a bucket drops it; one on its open edge does not
    cut = tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE,
                        boundaries_utc=[MONDAY + timedelta(hours=1, minutes=20), MONDAY + timedelta(hours=3)])  # fmt: skip
    assert [b.time.hour for b in cut.bars] == [0, 2, 3] and cut.provenance["dropped_boundary"] == 1


def test_aggregation_is_point_in_time_over_every_prefix() -> None:
    closes, times = walk(900, break_hour=None)
    bars = src(times, closes)
    for target in ("M15", "H1"):
        full = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE).bars
        for end in range(1, len(bars), 7):
            part = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE, end=end).bars
            assert part == full[: len(part)]  # an earlier bucket never changes
            if part:
                assert (
                    part[-1].source_first + part[-1].source_bars <= end
                )  # never a bar at/after end


# --------------------------------------------------------------------------- techi-aggregate/2 (WA-1 design R)
def test_aggregate_v2_equals_v1_on_complete_data() -> None:
    """Acceptance 1 (aggregation): without an incomplete bucket /2 emits exactly /1 (bars and bars_sha256)."""
    closes, times = walk(
        2000
    )  # weekdays with a daily break hour: closures, never an incomplete bucket
    bars = src(times, closes)
    for target in ("M15", "H1"):
        v1 = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE)
        v2 = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE, method=tfs.METHOD_V2)
        assert v2.bars == v1.bars and not any(b.partial for b in v2.bars)
        assert v2.provenance["bars_sha256"] == v1.provenance["bars_sha256"]
        assert v2.provenance["complete_bars_sha256"] == v1.provenance["bars_sha256"]
        assert (
            v2.provenance["method"] == "techi-aggregate/2" and v1.provenance["method"] == tfs.METHOD
        )
        assert (v2.provenance["partial_buckets"], v2.provenance["aggregation_dropped_minutes"],
                v2.provenance["source_gap_minutes"]) == (0, 0, 0)  # fmt: skip
        assert "partial_buckets" not in v1.provenance  # /1 provenance keys are unchanged
    with pytest.raises(tfs.AggregationError):
        tfs.aggregate(bars, "M15", dataset_sha256=DS, rule=RULE, method="techi-aggregate/9")


def test_aggregate_v2_emits_partial_buckets_of_the_bars_present_never_filled() -> None:
    times = continuous(48)
    hole = [
        MONDAY + timedelta(minutes=m) for m in (70, 75, 80)
    ]  # 01:10..01:20: a 15-minute source hole
    times = [t for t in times if t not in hole]
    bars = src(times)
    v1 = tfs.aggregate(bars, "M15", dataset_sha256=DS, rule=RULE)
    v2 = tfs.aggregate(bars, "M15", dataset_sha256=DS, rule=RULE, method=tfs.METHOD_V2)
    complete = [b for b in v2.bars if not b.partial]
    assert (
        complete == v1.bars
        and v2.provenance["complete_bars_sha256"] == v1.provenance["bars_sha256"]
    )
    first, second = (b for b in v2.bars if b.partial)
    assert (first.time, second.time) == (
        MONDAY + timedelta(minutes=60),
        MONDAY + timedelta(minutes=75),
    )
    assert first.source_times == (MONDAY + timedelta(minutes=60), MONDAY + timedelta(minutes=65))
    assert second.source_times == (MONDAY + timedelta(minutes=85),) and second.source_bars == 1
    group = bars[first.source_first : first.source_first + first.source_bars]
    assert [g.time for g in group] == list(first.source_times)
    assert (first.open, first.close) == (group[0].open, group[-1].close)
    assert first.high == max(g.high for g in group) and first.low == min(g.low for g in group)
    p = v2.provenance
    assert (p["partial_buckets"], p["complete_buckets"], p["dropped_gap"]) == (2, 14, 0)
    assert p["aggregation_dropped_minutes"] == 15 and p["source_gap_minutes"] == 15
    assert p["partial_report"]["first_partial"][1] == {"bucket_utc": second.time.isoformat(), "m5_bars": 1,
                                                       "needed": 3}  # fmt: skip
    assert p["bars_sha256"] == tfs.bars_sha256(v2.bars) != v1.provenance["bars_sha256"]
    assert v1.provenance["dropped_gap"] == 2  # /1 unchanged: the same buckets dropped
    # the trailing bucket of the data (nothing after it) stays dropped, as in /1; boundary drops are unchanged
    tail = tfs.aggregate(
        src(continuous(47)), "M15", dataset_sha256=DS, rule=RULE, method=tfs.METHOD_V2
    )
    assert not any(b.partial for b in tail.bars) and tail.provenance["dropped_gap"] == 1
    cut = tfs.aggregate(bars, "H1", dataset_sha256=DS, rule=RULE, end=30, method=tfs.METHOD_V2)
    assert cut.provenance["dropped_boundary"] == 1


def test_aggregate_v2_is_point_in_time_over_every_prefix() -> None:
    closes, times = walk(900, break_hour=None)
    times = [t for k, t in enumerate(times) if k % 41 not in (5, 6)]  # recurring source holes
    bars = src(times, closes[: len(times)])
    for target in ("M15", "H1"):
        full = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE, method=tfs.METHOD_V2).bars
        assert any(b.partial for b in full)
        for end in range(1, len(bars), 7):
            part = tfs.aggregate(
                bars, target, dataset_sha256=DS, rule=RULE, end=end, method=tfs.METHOD_V2
            ).bars
            assert part == full[: len(part)]
            if part:
                assert part[-1].source_first + part[-1].source_bars <= end


@pytest.mark.parametrize("rule", ["gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst", "fixed_+02", "fixed_utc"])
def test_utc_buckets_are_aligned_on_the_server_clock_across_dst(rule: str) -> None:
    # 2024-03-04 .. 2024-04-05: the US (03-10) and EU (03-31) switches; the market is closed then
    times = walk_times(6500, start=datetime(2024, 3, 4, tzinfo=UTC))
    for target, minutes in (("M15", 15), ("H1", 60)):
        agg = tfs.aggregate(src(times), target, dataset_sha256=DS, rule=rule)
        assert agg.bars
        for b in agg.bars:
            server = tz.to_server(rule, b.time)
            assert (server.hour * 60 + server.minute) % minutes == 0 and server.second == 0
            assert tz.offset(rule, b.time) % timedelta(hours=1) == timedelta(0)
        # a DST switch only moves the server-clock day: the H1 buckets either side stay on :00 server
        assert {tz.to_server(rule, b.time).minute for b in agg.bars} <= {0, 15, 30, 45}


def test_the_export_path_equals_the_bar_path_and_refuses_what_it_cannot_aggregate() -> None:
    closes, times = walk(400, break_hour=None)
    data = export_from(closes, times)
    export = mt5_export.parse(data)
    a = tfs.aggregate_export(export, RULE, "H1")
    b = tfs.aggregate(tfs.source_bars(export, RULE), "H1", dataset_sha256=export.sha256, rule=RULE)
    assert a == b and a.provenance["source"]["dataset_sha256"] == export.sha256
    assert [(x.time, x.open, x.close) for x in tfs.source_bars(export, RULE)] == [
        (x.time, x.open, x.close) for x in mr.load_bars(export, RULE)
    ]
    m15 = mt5_export.parse(data.replace(b"# timeframe=PERIOD_M5", b"# timeframe=PERIOD_M15"))
    with pytest.raises(tfs.AggregationError, match="M5 export"):
        tfs.source_bars(m15, RULE)
    for bad in ("M5", "M30", "H4", "D1"):
        with pytest.raises(tfs.AggregationError):
            tfs.aggregate(tfs.source_bars(export, RULE), bad, dataset_sha256=DS, rule=RULE)
    off_grid = [tfs.SourceBar(MONDAY + timedelta(minutes=3), 1, 1, 1, 1, 1)]
    with pytest.raises(tfs.AggregationError, match="M5 grid"):
        tfs.aggregate(off_grid, "H1", dataset_sha256=DS, rule=RULE)
    with pytest.raises(tfs.AggregationError, match="timezone-aware"):
        tfs.bucket_start(datetime(2024, 1, 1), 60)


# --------------------------------------------------------------------------- market research
# The M5 snapshot of this synthetic export, computed with the v03.4.4 builder BEFORE the timeframe
# change (commit 4dee917) and pinned: the timeframe-aware builder must reproduce it byte for byte.
PINNED_M5_SHA256 = "0316aeb077656724aea1490328f2c6342db5268209f1537ad7d798f33a458a28"
# v03.4.7: derived snapshots are techi-market-research/2 (LOW-5 fixes + directional_balance); their pins
# changed on purpose (format 1 derived pins were b4de4289... / cb444dc3...); the M5 pin above did not.
# Final verification (2026-11-25): format-2 trial lessons keep the IN-SAMPLE run digest only (the out-of-sample
# digest is an out-of-sample datum); the format-2 pins changed on purpose again (they were 84066adf... /
# 66088fa6... / fa15ee3b...). No format-2 snapshot was ever recorded; the format-1 pin above is unchanged.
PINNED_M15_SHA256 = "781a9b43fe392bb1db96032c8fa5dea8adb40a1db85dcb0a1cffff158cafc5cf"
PINNED_H1_SHA256 = "d5fc6239c4fcc44401c0562ce32ca2998652ce9c06db824d841f0c858329863b"
PINNED_M5_V2_SHA256 = "f3d853727b685afc0ba3b12d4ab4a478f696a14d792dd93f382a0be68ec0bc6d"


def _pinned_export() -> bytes:
    closes, times = walk(12_000)  # weekdays only, no 22:00 UTC hour: closures and daily breaks
    return export_from(closes, times)


def _snap(data: bytes, target: str | None = None, **kw: Any) -> dict[str, Any]:
    export = mt5_export.parse(data)
    trials = [lesson_trial(export.sha256, mr.split(export.rows).is_end)]
    args = dict(server=SERVER, template_version_id="9" * 64, spec=SPEC, profile_row=flat_profile(),
                broker_costs_row=None, trials=trials, **kw)  # fmt: skip
    if target is None:
        return mr.build(export, RULE, **args)
    return mr.build_aggregated(export, RULE, target, **args)


def test_the_m5_frame_is_exactly_the_v03_4_4_constants() -> None:
    m5 = mr.frame(5)
    assert (m5.slope_bars, m5.block_bars, m5.horizons, m5.lags, m5.prefix) == (
        mr.SLOPE_BARS,
        mr.BLOCK_BARS,
        mr.HORIZONS_MINUTES,
        (1, 12, 288),
        "m5",
    )
    assert (
        mr.frame(15).slope_bars,
        mr.frame(15).block_bars,
        mr.frame(15).horizons,
        mr.frame(15).lags,
    ) == (4, 4, (15, 30, 60, 120, 240, 360), (1, 4, 96))
    assert (
        mr.frame(60).slope_bars,
        mr.frame(60).block_bars,
        mr.frame(60).horizons,
        mr.frame(60).lags,
    ) == (1, 1, (60, 120, 240, 360), (1, 24))
    with pytest.raises(mr.ResearchError):
        mr.frame(30)


def test_the_m5_snapshot_hash_is_unchanged() -> None:
    snap = _snap(_pinned_export())
    assert snap["source"]["timeframe"] == "PERIOD_M5" and "aggregation" not in snap["source"]
    assert mr.sha256(snap) == PINNED_M5_SHA256


def test_the_derived_snapshot_hashes_are_deterministic_and_pinned() -> None:
    data = _pinned_export()
    assert mr.sha256(_snap(data, "M15")) == PINNED_M15_SHA256
    assert mr.sha256(_snap(data, "H1")) == PINNED_H1_SHA256


@pytest.mark.parametrize(("target", "minutes", "prefix"), [("M15", 15, "m15"), ("H1", 60, "h1")])
def test_a_derived_snapshot_splits_on_m5_first_and_says_what_it_is(target: str, minutes: int,
                                                                   prefix: str) -> None:  # fmt: skip
    n = 6000
    closes, times = walk(n, break_hour=None)
    data = export_from(closes, times)
    snap = _snap(data, target)
    s, sp = snap["source"], mr.split(n)
    agg = s["aggregation"]
    # the protocol boundaries are the M5 ones; only in-sample M5 bars were aggregated
    assert s["is_end_index"] == sp.is_end and agg["end_index"] == sp.is_end
    assert s["oos_from_utc"] == times[sp.is_end].isoformat() and s["timeframe"] == target
    assert s["source_timeframe"] == "PERIOD_M5" and agg["broker_verified"] is False
    assert s["is_last_bar_utc"] < s["oos_from_utc"] and s["is_bars"] == agg["complete_buckets"]
    assert (
        datetime.fromisoformat(s["is_last_bar_utc"]) + timedelta(minutes=minutes)
        <= times[sp.is_end]
    )
    assert set(mr.DERIVED_LIMITATIONS) <= set(snap["limitations"])
    # horizons: only multiples of the bar length; k = minutes / bar length
    by = snap["sections"]["horizons"]["by_horizon"]
    assert list(by) == [f"{h}m" for h in mr.frame(minutes).horizons]
    assert all(by[f"{h}m"]["bars_ahead"] == h // minutes for h in mr.frame(minutes).horizons)
    assert f"{prefix}_return_stdev_by_month" in snap["sections"]["dataset_statistics"]
    assert f"{prefix}_log_return_stdev_bps_by_month" in snap["sections"]["volatility"]
    assert not any(k.startswith("m5_") for k in snap["sections"]["volatility"])
    # trial lessons stay bound to the M5 split of the same dataset (in-sample blocks only)
    assert [t["ref"] for t in snap["sections"]["trial_lessons"]["trials"]] == ["tl:53"]
    # nothing at or after the M5 in-sample boundary changes the derived snapshot
    wild = [c if i < sp.is_end else c * 1.7 + 40 for i, c in enumerate(closes)]
    other = _snap(export_from(wild, times), target)
    assert other["sections"] == snap["sections"]
    assert {
        k: v for k, v in other["source"].items() if k not in ("dataset_sha256", "aggregation")
    } == {k: v for k, v in s.items() if k not in ("dataset_sha256", "aggregation")}
    # the research context of a derived snapshot is still in-sample only
    ctx = mr.research_context(snap)
    assert ctx["window"] == "is_only" and ctx["statistics_bars"] == s["is_bars"]


def test_derived_horizon_values_match_independent_values() -> None:
    n = 6000  # continuous M5 closes 3000 + 0.1 i: an H1 close-to-close move is 12 x 0.1
    times = continuous(n)
    closes = [round(3000 + 0.1 * i, 2) for i in range(n)]
    snap = _snap(export_from(closes, times), "H1")
    h = snap["sections"]["horizons"]["by_horizon"]
    buckets = snap["source"]["is_bars"]
    assert buckets == mr.split(n).is_end // 12  # 3600 M5 bars = 300 complete hours
    for minutes in (60, 120, 240, 360):
        k = minutes // 60
        assert h[f"{minutes}m"]["samples"] == buckets - k - mr.WARMUP_BARS
        assert h[f"{minutes}m"]["abs_move_usd_quantiles_p25_p50_p75_p90"] == [round(1.2 * k, 4)] * 4


def test_too_few_derived_buckets_is_refused() -> None:
    closes, times = walk(1000, break_hour=None)
    with pytest.raises(mr.ResearchError, match="too few complete H1"):
        _snap(export_from(closes, times), "H1")


# --------------------------------------------------------------------------- campaign exit bounds
def test_the_exit_bounds_of_a_timeframe_cover_one_day_and_m5_is_unchanged() -> None:
    assert campaigns.ExitBounds().max_bars == (1, 288)  # the stored pre-registrations' default
    assert campaigns.day_exit_bounds("M5") == campaigns.ExitBounds()
    assert campaigns.day_exit_bounds("M15").max_bars == (1, 96)
    assert campaigns.day_exit_bounds("H1").max_bars == (1, 24)
    h1 = campaigns.day_exit_bounds("H1")
    assert (h1.stop_loss_atr, h1.take_profit_atr) == (campaigns.ExitBounds().stop_loss_atr,
                                                      campaigns.ExitBounds().take_profit_atr)  # fmt: skip
    with pytest.raises(campaigns.CampaignError):
        campaigns.day_exit_bounds("H4")
    pre = _prereg_model()
    assert campaigns.timeframe_exit_bounds(pre, "M5") is None  # M5: the body stays as before
    assert campaigns.timeframe_exit_bounds(pre, "H1") == campaigns.day_exit_bounds("H1")
    assert campaigns.timeframe_exit_bounds(pre, "M1") is None  # no research support: unchanged
    explicit = _prereg_model(exit_bounds={"max_bars": [1, 48]})
    assert campaigns.timeframe_exit_bounds(explicit, "H1") is None  # an explicit bound is kept
    # review LOW-2 (v03.4.6): bounds without max_bars never inherit the M5 288 bars
    atr_only = _prereg_model(exit_bounds={"stop_loss_atr": [1.0, 3.0]})
    got = campaigns.timeframe_exit_bounds(atr_only, "H1")
    assert got is not None and got.max_bars == (1, 24) and got.stop_loss_atr == (1.0, 3.0)
    empty = _prereg_model(exit_bounds={})
    assert campaigns.timeframe_exit_bounds(empty, "M15") == campaigns.day_exit_bounds("M15")
    assert campaigns.timeframe_exit_bounds(atr_only, "M5") is None  # M5 unchanged


def _prereg_model(**over: Any) -> campaigns.Preregistration:
    ctx = {"format": "techi-research-context/1", "dataset": DS, "rule": RULE,
           "holdout_from_utc": "2026-01-01T00:00:00Z", "holdout_to_utc": "2026-02-01T00:00:00Z",
           "last_bar_used_utc": "2025-12-31T23:55:00Z", "bars_used": 1000, "statistics": {}}  # fmt: skip
    return campaigns.Preregistration.model_validate({
        "name": "mtf-test", "program": "SF-XAU-H1-TEST", "instrument": "XAUUSD", "server": SERVER,
        "account_type": "standard", "template_version_id": "9" * 64, "research_context": ctx, **over})  # fmt: skip


# --------------------------------------------------------------------------- indicators on M15 / H1
@pytest.mark.parametrize("target", ["M15", "H1"])
def test_indicator_warm_up_and_point_in_time_on_derived_bars(target: str) -> None:
    closes, times = walk(9000)
    bars = src(times, closes)
    agg = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE).bars
    c = [b.close for b in agg]
    h, lo = [b.high for b in agg], [b.low for b in agg]
    series = {"ema20": ind.ema(c, 20), "ema50": ind.ema(c, 50), "rsi14": ind.rsi(c, 14),
              "atr14": ind.atr(h, lo, c, 14)}  # fmt: skip
    first = {"ema20": 19, "ema50": 49, "rsi14": 14, "atr14": 14}  # in bars of the derived timeframe
    for name, values in series.items():
        assert values[first[name] - 1] is None and values[first[name]] is not None, name
    # point in time: indicators of a derived prefix (aggregated from an M5 prefix) equal the prefix
    for end in (len(bars) // 3, len(bars) // 2, len(bars) - 5):
        part = tfs.aggregate(bars, target, dataset_sha256=DS, rule=RULE, end=end).bars
        pc = [b.close for b in part]
        assert ind.ema(pc, 50) == series["ema50"][: len(pc)]
        assert ind.rsi(pc, 14) == series["rsi14"][: len(pc)]
        assert (
            ind.atr([b.high for b in part], [b.low for b in part], pc, 14)
            == series["atr14"][: len(pc)]
        )
    # the canonical warm-up (10 x n bars) is counted in derived bars: EMA50 needs 500 H1 bars
    assert ind.WARMUP_FACTOR * 50 == 500


# --------------------------------------------------------------------------- engine on M15 / H1
def _m5_for(
    ohlc: list[tuple[float, float, float, float]], start: datetime, minutes: int
) -> list[tfs.SourceBar]:
    """M5 bars whose ``minutes`` buckets are exactly ``ohlc`` (first open, max high, min low, last close)."""
    width, out = minutes // 5, []
    for k, (o, hi, lo, c) in enumerate(ohlc):
        for j in range(width):
            op = o
            cl = c if j == width - 1 else o
            high = hi if j == 0 else max(op, cl)
            low = lo if j == min(1, width - 1) else min(op, cl)
            out.append(tfs.SourceBar(start + timedelta(minutes=minutes * k + 5 * j), op, max(high, op, cl),
                                     min(low, op, cl), cl, 0))  # fmt: skip
    return out


def _derived_engine_bars(
    ohlc: list[tuple[float, float, float, float]], start: datetime, target: str
) -> list[Any]:
    engine = pytest.importorskip("maq_api.factory.engine")
    minutes = tfs.minutes_of(target)
    agg = tfs.aggregate(_m5_for(ohlc, start, minutes), target, dataset_sha256=DS, rule=RULE)
    assert [(b.open, b.high, b.low, b.close) for b in agg.bars] == ohlc and len(agg.bars) == len(
        ohlc
    )
    return [
        engine.Bar(b.time, b.open, b.high, b.low, b.close, b.spread_points * 0.01) for b in agg.bars
    ]


@pytest.mark.parametrize("target", ["M15", "H1"])
def test_engine_timing_and_holding_time_on_derived_bars(target: str) -> None:
    engine = pytest.importorskip("maq_api.factory.engine")
    from .test_factory_engine import FLAT, GOLD, UP, simple_spec, warm

    minutes = tfs.minutes_of(target)
    quiet = (100.0, 100.3, 99.95, 100.0)
    bars = _derived_engine_bars([*warm(), UP, quiet, quiet, quiet, (100.1, 100.2, 100.0, 100.1), FLAT],
                                datetime(2026, 11, 3, 8, 0, tzinfo=UTC), target)  # fmt: skip
    t = engine.run(simple_spec(), bars, GOLD, engine.Costs()).trades[0]
    # the signal at the close of bar 3, the entry at the open of bar 4: one bar length later
    assert (t.signal_index, t.entry_index) == (3, 4)
    assert datetime.fromisoformat(t.entry_time) == bars[3].time + timedelta(minutes=minutes)
    assert t.entry_price == pytest.approx(bars[4].open)  # bucket spread column 0 in this fixture
    # the time exit after max_bars = 3 bars: 3 x 15 / 60 minutes of holding
    assert t.reason == "time" and t.exit_index == 7
    held = datetime.fromisoformat(t.exit_time) - datetime.fromisoformat(t.entry_time)
    assert held == timedelta(minutes=3 * minutes)


def test_swap_at_server_midnight_with_h1_bars() -> None:
    engine = pytest.importorskip("maq_api.factory.engine")
    from .test_factory_engine import FLAT, GOLD, UP, simple_spec, warm

    rule = "gmt2_gmt3_us_dst"
    spec = simple_spec(exits={"atr": "atr2", "stop_loss_atr": 20.0, "max_bars": 6})

    def trade(start: datetime) -> Any:
        bars = _derived_engine_bars([*warm(), UP, *[FLAT] * 8], start, "H1")
        return engine.run(
            spec, bars, GOLD, engine.Costs(swap_long_points=-50.0, timezone_rule=rule)
        ).trades[0]

    one = -50.0 * 0.01 * 100
    # November (server = UTC+2): entry 21:00 UTC = 23:00 server, held 6 h: crosses 22:00 UTC once
    nov = trade(datetime(2026, 11, 3, 17, 0, tzinfo=UTC))
    assert nov.entry_time.startswith("2026-11-03T21:00") and nov.swap == pytest.approx(
        one * nov.volume
    )
    # Wednesday's server midnight (Wed -> Thu) is triple
    wed = trade(datetime(2026, 11, 4, 17, 0, tzinfo=UTC))
    assert wed.swap == pytest.approx(3 * one * wed.volume)
    # July (server = UTC+3): the same UTC entry is 00:00 server, already past midnight: no swap
    assert trade(datetime(2026, 7, 7, 17, 0, tzinfo=UTC)).swap == 0.0
    # ... and one hour earlier (23:00 server) it crosses 21:00 UTC = server midnight: one swap
    jul = trade(datetime(2026, 7, 7, 16, 0, tzinfo=UTC))
    assert jul.entry_time.startswith("2026-07-07T20:00") and jul.swap == pytest.approx(
        one * jul.volume
    )


def test_the_session_filter_on_h1_bars_checks_the_entry_instant() -> None:
    engine = pytest.importorskip("maq_api.factory.engine")
    from .test_factory_engine import GOLD, warm
    from .test_factory_engine_sf2c import SEQ, model, session_spec

    def run(start: datetime) -> Any:
        bars = _derived_engine_bars(SEQ, start, "H1")
        return engine.run(session_spec(), bars, GOLD, engine.Costs(spread_model=model()))

    assert len(warm()) == 3  # SEQ = 3 warm bars, the signal bar, then flat bars: entry at bar 4
    # break 23:59 -> 01:02 server; blocked from 23:29 to 01:17 server (30 / 15 minutes)
    # entry at 01:00 server (23:00 UTC, November): inside the post-open window: refused
    blocked = run(datetime(2026, 11, 3, 19, 0, tzinfo=UTC))
    assert blocked.trades == [] and blocked.skipped["rollover_window"] >= 1
    # entry at 02:00 server: allowed
    ok = run(datetime(2026, 11, 3, 20, 0, tzinfo=UTC))
    assert len(ok.trades) == 1 and ok.trades[0].entry_time.startswith("2026-11-04T00:00")
    # entry at 23:00 server: the filter checks the entry INSTANT, so an H1 bar that opens before the
    # pre-break window is allowed although the break falls inside that bar (documented: an H1 template
    # needs before_break_minutes >= 60 to keep entries out of the bar that holds the break)
    late = run(datetime(2026, 11, 3, 17, 0, tzinfo=UTC))
    assert len(late.trades) == 1 and late.trades[0].entry_time.startswith("2026-11-03T21:00")


def test_a_derived_snapshot_never_serves_a_template_of_another_timeframe(
    make_client: Callable[..., TestClient],
) -> None:
    """A recorded M15 snapshot of the M5 template's dataset is refused for that (M5) template."""
    from .test_factory_market_research import PROGRAM, _prereg, _ready_with_lessons

    client, version, data, _ = _ready_with_lessons(make_client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        g = mr.gather(s, template_version_id=version, server=SERVER, program=PROGRAM)
        snap = mr.build_aggregated(mt5_export.parse(data), g["rule"], "M15", server=SERVER,
                                   template_version_id=version, spec=g["spec"], profile_row=g["profile_row"],
                                   broker_costs_row=g["broker_costs_row"], trials=g["trials"])  # fmt: skip
        mr.record(s, snap, template_version_id=version, operator="op")
    assert mr.snapshot_timeframe(snap) == "M15"
    with (
        db.session() as s,
        pytest.raises(campaigns.CampaignError, match=r"pre-registration: timeframe$"),
    ):
        campaigns.create(s, _prereg(version, snap), "op")


def test_the_generator_refuses_a_non_m5_template_before_any_reservation() -> None:
    """Review INFO-1 (v03.4.6): the prompts say M5 bars; an M15/H1 campaign cannot reach a paid call."""
    from maq_api.factory import generator

    generator.require_generator_timeframe("M5")
    for timeframe in ("M15", "H1", None):
        with pytest.raises(generator.GenerationError, match="new generator version"):
            generator.require_generator_timeframe(timeframe)
