"""B3: techi-strategy/2 primitives on deterministic synthetic bars (never market data).

Covers: DST-aware London / New York clocks against the ScalpTime.mqh switch rules, session anchors and a
missing anchor bar, decision windows and time-of-day exits, complete-bucket higher timeframes with a
missing bar, the since-extreme leg, no look-ahead for every kind of the B3 versions, techi-strategy/1
parity, stop / target / stop-floor / stop-cap calculations and the H1 / H3 regime filters.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

from maq_api.factory import indicators as ind
from maq_api.factory import primitives as pr
from maq_api.factory import timeframes
from maq_api.factory.spec import (
    PRICE_FIELDS,
    SINCE_KINDS,
    Exits,
    Indicator,
    LocalTime,
    StrategySpec,
    TimeWindow,
    load,
)

ROOT = Path(__file__).resolve().parents[3]
B3 = ROOT / "docs" / "phase-3" / "b3"
INDEX = json.loads((B3 / "B3_WAVE1_INDEX.json").read_text(encoding="utf-8"))
RULE = "gmt2_gmt3_us_dst"  # the verified D-span server rule


def _spec(name: str) -> StrategySpec:
    return load(yaml.safe_load((B3 / "strategies" / name).read_text(encoding="utf-8")))


def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


# ---------------------------------------------------------------------------- synthetic bars
def bars(start: datetime, count: int, *, minutes: int = 5, skip: Sequence[int] = (),
         drift: float = 0.0) -> tuple[list[datetime], dict[str, list[float]]]:  # fmt: skip
    """Deterministic M5 (or ``minutes``) bid bars: a small LCG walk plus an optional drift per bar."""
    times: list[datetime] = []
    prices: dict[str, list[float]] = {f: [] for f in PRICE_FIELDS}
    state, last = 12345, 2000.0
    for k in range(count):
        state = (1103515245 * state + 12345) % 2**31
        step = ((state % 2001) - 1000) / 1000.0  # -1.0 .. 1.0
        o = last
        c = round(o + step + drift, 2)
        spread = ((state >> 11) % 50) / 100.0
        h, lo = round(max(o, c) + spread, 2), round(min(o, c) - spread / 2, 2)
        last = c
        if k in skip:
            continue
        times.append(start + timedelta(minutes=minutes * k))
        for f, v in zip(PRICE_FIELDS, (o, h, lo, c), strict=True):
            prices[f].append(v)
    return times, prices


def compute_all(spec: StrategySpec, times: Sequence[datetime], prices: dict[str, list[float]],
                rule: str = RULE) -> tuple[dict[str, list[float | None]], dict[str, int]]:  # fmt: skip
    """Every indicator of a spec through ``compute_indicator`` (inputs first): the call pattern an engine uses."""
    values: dict[str, list[float | None]] = {}
    ready: dict[str, int] = {}
    minutes = {"M5": 5, "M15": 15}[spec.timeframe]

    def build(name: str) -> None:
        if name in values:
            return
        spec_ind = spec.indicators[name]
        for ref in (spec_ind.source, spec_ind.subtrahend):
            if ref in spec.indicators and spec_ind.kind not in ("atr", *SINCE_KINDS):
                build(ref)
        values[name], ready[name] = pr.compute_indicator(spec_ind, times, prices, values, rule,
                                                         bar_minutes=minutes, ready=ready)  # fmt: skip

    for name in spec.indicators:
        build(name)
    return values, ready


# ============================================================================ clocks and DST
def _last_sunday(year: int, month: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - 6) % 7)


def _nth_sunday(year: int, month: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _london_offset(utc: datetime) -> timedelta:  # ScalpTime.mqh TechiScalpLondonOffset
    y = utc.year
    start = datetime.combine(_last_sunday(y, 3), datetime.min.time(), UTC) + timedelta(hours=1)
    end = datetime.combine(_last_sunday(y, 10), datetime.min.time(), UTC) + timedelta(hours=1)
    return timedelta(hours=1) if start <= utc < end else timedelta(0)


def _new_york_offset(utc: datetime) -> timedelta:  # ScalpTime.mqh TechiScalpNewYorkOffset
    y = utc.year
    start = datetime.combine(_nth_sunday(y, 3, 2), datetime.min.time(), UTC) + timedelta(hours=7)
    end = datetime.combine(_nth_sunday(y, 11, 1), datetime.min.time(), UTC) + timedelta(hours=6)
    return timedelta(hours=-4) if start <= utc < end else timedelta(hours=-5)


class TestClocks:
    def test_zoneinfo_matches_the_scalptime_rules_2018_2026(self) -> None:
        t, end = _utc(2018, 1, 1), _utc(2027, 1, 1)
        while t < end:
            assert pr.local_time("london", t, "") - t.replace(tzinfo=None) == _london_offset(t), t
            assert pr.local_time("new_york", t, "") - t.replace(tzinfo=None) == _new_york_offset(
                t
            ), t
            t += timedelta(minutes=30)

    @pytest.mark.parametrize(
        ("clock", "local", "utc"),
        [
            # London: last Sunday of March 2024 = 31 March, of October = 27 October (01:00 UTC switches)
            ("london", datetime(2024, 3, 29, 8, 0), _utc(2024, 3, 29, 8, 0)),
            ("london", datetime(2024, 4, 1, 8, 0), _utc(2024, 4, 1, 7, 0)),
            ("london", datetime(2024, 10, 25, 8, 0), _utc(2024, 10, 25, 7, 0)),
            ("london", datetime(2024, 10, 28, 8, 0), _utc(2024, 10, 28, 8, 0)),
            ("london", datetime(2024, 3, 31, 0, 59), _utc(2024, 3, 31, 0, 59)),
            ("london", datetime(2024, 3, 31, 2, 0), _utc(2024, 3, 31, 1, 0)),
            ("london", datetime(2025, 3, 31, 8, 0), _utc(2025, 3, 31, 7, 0)),  # 2025: 30 March
            ("london", datetime(2025, 10, 27, 8, 0), _utc(2025, 10, 27, 8, 0)),  # 2025: 26 October
            # New York: 2nd Sunday of March 2024 = 10 March, 1st Sunday of November = 3 November
            ("new_york", datetime(2024, 3, 8, 11, 0), _utc(2024, 3, 8, 16, 0)),
            ("new_york", datetime(2024, 3, 11, 11, 0), _utc(2024, 3, 11, 15, 0)),
            ("new_york", datetime(2024, 11, 1, 11, 0), _utc(2024, 11, 1, 15, 0)),
            ("new_york", datetime(2024, 11, 4, 11, 0), _utc(2024, 11, 4, 16, 0)),
            ("new_york", datetime(2025, 3, 10, 11, 0), _utc(2025, 3, 10, 15, 0)),  # 2025: 9 March
            (
                "new_york",
                datetime(2025, 11, 3, 11, 0),
                _utc(2025, 11, 3, 16, 0),
            ),  # 2025: 2 November
            # the server clock by the recorded rule (GMT+2 / GMT+3 on the US dates)
            ("server", datetime(2024, 7, 10, 0, 0), _utc(2024, 7, 9, 21, 0)),
            ("server", datetime(2024, 1, 10, 0, 0), _utc(2024, 1, 9, 22, 0)),
            ("utc", datetime(2024, 1, 10, 0, 0), _utc(2024, 1, 10, 0, 0)),
        ],
    )
    def test_transitions(self, clock: str, local: datetime, utc: datetime) -> None:
        assert pr.to_utc(clock, local, RULE) == utc
        assert pr.local_time(clock, utc, RULE) == local

    def test_us_eu_mismatch_weeks(self) -> None:
        # US summer time, UK winter time: 11:00 New York = 15:00 UTC = 15:00 London (not 16:00)
        for day in (date(2024, 3, 12), date(2024, 3, 28), date(2024, 10, 29), date(2025, 3, 25)):
            instant = pr.to_utc(
                "new_york", datetime.combine(day, datetime.min.time()).replace(hour=11), ""
            )
            assert instant.hour == 15
            assert pr.local_time("london", instant, "").hour == 15

    def test_fail_closed(self) -> None:
        with pytest.raises(pr.PrimitiveError):
            pr.local_time("server", _utc(2024, 1, 1), "")  # no recorded rule: never a guess
        with pytest.raises(pr.PrimitiveError):
            pr.local_time("london", datetime(2024, 1, 1), "")  # naive instant
        with pytest.raises(ValueError):
            pr.local_time("server", _utc(2024, 1, 1), "no_such_rule")


# ============================================================================ windows and time exits
class TestWindowsAndTimeExits:
    H1_WINDOW: ClassVar[list[TimeWindow]] = [
        TimeWindow(clock="new_york", start="11:00", end="11:05")
    ]
    H3_WINDOWS: ClassVar[list[TimeWindow]] = [
        TimeWindow(clock="london", start="08:00", end="16:30"),
        TimeWindow(clock="new_york", start="08:00", end="16:55"),
    ]

    @pytest.mark.parametrize(
        ("entry_utc", "expected"),
        [
            (
                _utc(2024, 7, 10, 15, 0),
                True,
            ),  # 11:00 EDT: the bar after the decision bar ending 11:00
            (_utc(2024, 7, 10, 14, 55), False),
            (_utc(2024, 7, 10, 15, 5), False),
            (_utc(2024, 1, 10, 16, 0), True),  # 11:00 EST
            (_utc(2024, 1, 10, 15, 0), False),
            (_utc(2024, 3, 12, 15, 0), True),  # mismatch week
            (_utc(2024, 11, 4, 16, 0), True),  # the Monday after the US switch back
            (_utc(2024, 11, 4, 15, 0), False),
        ],
    )
    def test_h1_decision_window(self, entry_utc: datetime, expected: bool) -> None:
        assert pr.time_window_open(self.H1_WINDOW, entry_utc, "") is expected

    @pytest.mark.parametrize(
        ("entry_utc", "expected"),
        [
            (_utc(2024, 7, 10, 7, 0), True),  # 08:00 BST
            (_utc(2024, 7, 10, 6, 55), False),
            (_utc(2024, 1, 10, 8, 0), True),  # 08:00 GMT
            (_utc(2024, 1, 10, 7, 55), False),
            (_utc(2024, 7, 10, 20, 50), True),  # 16:50 EDT
            (_utc(2024, 7, 10, 20, 55), False),  # 16:55 EDT: the session end
            (_utc(2024, 1, 10, 21, 50), True),  # 16:50 EST
            (_utc(2024, 1, 10, 21, 55), False),
            (_utc(2024, 7, 10, 22, 0), False),
        ],
    )
    def test_h3_session_windows(self, entry_utc: datetime, expected: bool) -> None:
        assert pr.time_window_open(self.H3_WINDOWS, entry_utc, "") is expected

    def test_a_single_window_is_accepted(self) -> None:
        assert pr.time_window_open(self.H1_WINDOW[0], _utc(2024, 7, 10, 15, 0), "")

    @pytest.mark.parametrize(
        ("entry", "not_yet", "due"),
        [
            (_utc(2024, 7, 10, 15, 0), _utc(2024, 7, 10, 19, 50), _utc(2024, 7, 10, 19, 55)),  # EDT
            (_utc(2024, 1, 10, 16, 0), _utc(2024, 1, 10, 20, 50), _utc(2024, 1, 10, 20, 55)),  # EST
            (
                _utc(2024, 3, 8, 16, 0),
                _utc(2024, 3, 8, 20, 50),
                _utc(2024, 3, 8, 20, 55),
            ),  # last EST day
            (_utc(2024, 3, 11, 15, 0), _utc(2024, 3, 11, 19, 50), _utc(2024, 3, 11, 19, 55)),
            # entered after 15:55: the next day's 15:55
            (_utc(2024, 7, 10, 20, 0), _utc(2024, 7, 11, 19, 50), _utc(2024, 7, 11, 19, 55)),
        ],
    )
    def test_h1_time_exit(self, entry: datetime, not_yet: datetime, due: datetime) -> None:
        exit_at = LocalTime(clock="new_york", time="15:55")
        assert not pr.at_time_exit_due(exit_at, entry, not_yet, "")
        assert pr.at_time_exit_due(exit_at, entry, due, "")
        assert pr.at_time_exit_due(exit_at, entry, due + timedelta(minutes=5), "")  # a missing bar

    def test_exactly_at_the_entry_instant_is_not_due(self) -> None:
        exit_at = LocalTime(clock="new_york", time="15:55")
        entry = _utc(2024, 7, 10, 19, 55)
        assert not pr.at_time_exit_due(exit_at, entry, entry, "")
        assert pr.next_local_instant("new_york", "15:55", entry, "") == _utc(2024, 7, 11, 19, 55)

    def test_server_clock_exit(self) -> None:
        exit_at = LocalTime(clock="server", time="23:50")
        entry = _utc(2024, 7, 10, 12, 0)  # 15:00 server (GMT+3)
        assert pr.at_time_exit_due(exit_at, entry, _utc(2024, 7, 10, 20, 50), RULE)
        assert not pr.at_time_exit_due(exit_at, entry, _utc(2024, 7, 10, 20, 45), RULE)
        with pytest.raises(pr.PrimitiveError):
            pr.at_time_exit_due(exit_at, entry, _utc(2024, 7, 10, 20, 50), "")


# ============================================================================ session anchor
class TestSessionOpen:
    ANCHOR = Indicator(kind="session_open", period=1, source="open", clock="london", at="08:00")

    def _two_days(self, skip: Sequence[int] = ()) -> tuple[list[datetime], dict[str, list[float]]]:
        # Friday 2024-03-29 (GMT) and Monday 2024-04-01 (BST): 06:00-17:00 UTC each, M5
        t1, p1 = bars(_utc(2024, 3, 29, 6, 0), 132, skip=skip)
        t2, p2 = bars(_utc(2024, 4, 1, 6, 0), 132)
        return t1 + t2, {f: p1[f] + p2[f] for f in PRICE_FIELDS}

    def test_anchor_follows_dst(self) -> None:
        times, prices = self._two_days()
        out, first = pr.compute_indicator(self.ANCHOR, times, prices, {}, "")
        assert first == 0
        fri = times.index(_utc(2024, 3, 29, 8, 0))
        mon = times.index(_utc(2024, 4, 1, 7, 0))
        assert out[fri - 1] is None and out[fri] == prices["open"][fri]
        assert all(v == prices["open"][fri] for v in out[fri:132])
        assert out[mon - 1] is None  # a new London day: no anchor before 08:00 local
        assert out[mon] == prices["open"][mon] and out[-1] == prices["open"][mon]

    def test_missing_anchor_bar_is_missing_all_day(self) -> None:
        times, prices = self._two_days(skip=[24])  # 08:00 UTC Friday = 08:00 London
        out, _ = pr.compute_indicator(self.ANCHOR, times, prices, {}, "")
        assert all(v is None for v in out[:131])  # never the 08:05 bar instead
        assert out[-1] is not None  # Monday has its own anchor

    def test_h1_signal_value_at_the_decision_bar(self) -> None:
        spec = _spec("SF-XAU-B3-H1-TSM.v0.1.yaml")
        times, prices = bars(_utc(2024, 7, 8, 0, 0), 288 * 5)  # Mon..Fri, US + UK summer time
        values, _ = compute_all(spec, times, prices)
        decision = times.index(_utc(2024, 7, 10, 14, 55))  # the bar ending 11:00 EDT
        anchor = times.index(_utc(2024, 7, 10, 7, 0))  # the bar opening 08:00 BST
        rl = values["rl"][decision]
        assert rl == pytest.approx(prices["close"][decision] - prices["open"][anchor])


# ============================================================================ higher timeframe
class TestHigherTimeframe:
    H1_CLOSE = Indicator(kind="highest", period=1, source="close", timeframe="H1")  # exact close
    H1_ATR = Indicator(kind="atr", period=3, timeframe="H1")

    def test_value_is_the_last_closed_complete_bucket(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 12 * 6)
        out, first = pr.compute_indicator(self.H1_CLOSE, times, prices, {}, "", bar_minutes=5)
        assert out[:11] == [None] * 11  # hour 0 is closed only at its 00:55 bar
        assert first == 11
        for t in range(11, len(times)):
            hour_end = (t + 1) // 12 * 12 - 1  # the last :55 bar at or before t
            assert out[t] == prices["close"][hour_end]

    def test_a_missing_bar_drops_the_bucket_never_shortens_it(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 12 * 4, skip=[12 + 5])  # hour 1 incomplete
        out, _ = pr.compute_indicator(self.H1_CLOSE, times, prices, {}, "", bar_minutes=5)
        hour0_close = prices["close"][11]
        # hour 1 (11 bars present) is dropped: its bars and hour 2's bars still see hour 0
        assert all(v == hour0_close for v in out[11 : 11 + 12 + 11])
        assert out[11 + 12 + 11] == prices["close"][11 + 12 + 11]  # hour 2 closed

    def test_buckets_equal_techi_aggregate_1(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 12 * 30, skip=[30, 31, 200])
        ours = pr.higher_timeframe_buckets(times, prices, 5, "H1")
        source = [timeframes.SourceBar(t, prices["open"][k], prices["high"][k], prices["low"][k],
                                       prices["close"][k], 0) for k, t in enumerate(times)]  # fmt: skip
        theirs = timeframes.aggregate(source, "H1", dataset_sha256="0" * 64, rule="fixed_utc").bars
        assert [(b.open, b.high, b.low, b.close, b.last) for b in ours] == [
            (b.open, b.high, b.low, b.close, b.source_first + b.source_bars - 1) for b in theirs
        ]

    def test_atr_on_the_aggregated_series(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 12 * 10)
        out, first = pr.compute_indicator(self.H1_ATR, times, prices, {}, "", bar_minutes=5)
        buckets = pr.higher_timeframe_buckets(times, prices, 5, "H1")
        expected = ind.atr([b.high for b in buckets], [b.low for b in buckets],
                           [b.close for b in buckets], 3)  # fmt: skip
        assert first == buckets[3].last  # ATR(3) is ready at the 4th H1 bar
        assert out[buckets[5].last] == expected[5]
        assert out[buckets[5].last + 3] == expected[5]

    def test_needs_the_decision_timeframe_and_a_grid(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 24)
        with pytest.raises(pr.PrimitiveError, match="bar_minutes"):
            pr.compute_indicator(self.H1_CLOSE, times, prices, {}, "")
        with pytest.raises(pr.PrimitiveError, match="higher timeframe"):
            pr.compute_indicator(self.H1_CLOSE, times, prices, {}, "", bar_minutes=60)
        shifted = [t + timedelta(minutes=1) for t in times]
        with pytest.raises(pr.PrimitiveError, match="grid"):
            pr.compute_indicator(self.H1_CLOSE, shifted, prices, {}, "", bar_minutes=5)

    def test_m15_decision_bars(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 4 * 5, minutes=15)
        out, first = pr.compute_indicator(self.H1_CLOSE, times, prices, {}, "", bar_minutes=15)
        assert first == 3 and out[3] == prices["close"][3] and out[6] == prices["close"][3]


# ============================================================================ since-extreme leg, diff
class TestLegAndDiff:
    def test_lowest_since_highest_by_hand(self) -> None:
        high = [10.0, 15.0, 12.0, 13.0, 11.0, 15.0, 14.0]
        low = [9.0, 13.0, 10.0, 12.0, 10.5, 14.0, 12.5]
        pl, anchors = ind.lowest_since_highest(high, low, 4, exclude_current=True)
        # t=4: window 0..3, HH 15 at bar 1, PL = min(low[2..3]) = 10
        assert (pl[4], anchors[4]) == (10.0, 1)
        # t=5: window 1..4, HH bar 1, PL = min(10, 12, 10.5) = 10
        assert (pl[5], anchors[5]) == (10.0, 1)
        # t=6: window 2..5, HH 15 at bar 5 = the window end: no bar after it, no value
        assert (pl[6], anchors[6]) == (None, None)
        assert pl[:4] == [None] * 4

    def test_ties_take_the_latest_extreme(self) -> None:
        high = [15.0, 12.0, 15.0, 13.0, 0.0]
        low = [14.0, 8.0, 14.0, 11.0, 0.0]
        pl, anchors = ind.lowest_since_highest(high, low, 4, exclude_current=True)
        assert (pl[4], anchors[4]) == (11.0, 2)  # bar 2 (latest 15), not bar 0 (whose leg saw 8)

    def test_mirror(self) -> None:
        high = [10.0, 7.0, 9.0, 8.5, 0.0]
        low = [9.0, 5.0, 8.0, 7.0, 0.0]
        ph, anchors = ind.highest_since_lowest(high, low, 4, exclude_current=True)
        assert (ph[4], anchors[4]) == (9.0, 1)

    def test_including_the_current_bar(self) -> None:
        high, low = [10.0, 15.0, 12.0], [9.0, 13.0, 10.0]
        pl, anchors = ind.lowest_since_highest(high, low, 3)
        assert (pl[2], anchors[2]) == (10.0, 1)

    def test_leg_anchors_primitive(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 300)
        spec_ind = Indicator(kind="lowest_since_highest", period=24, exclude_current=True)
        anchors = pr.leg_anchors(spec_ind, prices)
        values, _ = pr.compute_indicator(spec_ind, times, prices, {}, "")
        assert [a is None for a in anchors] == [v is None for v in values]
        assert all(a is None or t - 24 <= a < t - 1 for t, a in enumerate(anchors))
        with pytest.raises(pr.PrimitiveError):
            pr.leg_anchors(Indicator(kind="highest", period=3, source="high"), prices)

    def test_diff_and_its_readiness(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 40)
        ema = Indicator(kind="ema", period=3, source="close")
        e, e_ready = pr.compute_indicator(ema, times, prices, {}, "")
        spec_ind = Indicator(kind="diff", period=1, source="close", subtrahend="e3")
        d, d_ready = pr.compute_indicator(
            spec_ind, times, prices, {"e3": e}, "", ready={"e3": e_ready}
        )
        assert d_ready == e_ready == 29
        assert d[1] is None and d[2] == pytest.approx(prices["close"][2] - e[2])  # type: ignore[operator]
        _, fallback = pr.compute_indicator(spec_ind, times, prices, {"e3": e}, "")
        assert fallback == 2  # without ``ready``: the first defined input


# ============================================================================ techi-strategy/1 parity
class TestV1Parity:
    @pytest.mark.parametrize(
        ("kind", "period", "source", "exclude"),
        [
            ("ema", 5, "close", False),
            ("rsi", 7, "close", False),
            ("sma", 4, "open", False),
            ("highest", 10, "high", True),
            ("lowest", 10, "low", True),
            ("highest", 3, "high", False),
            ("atr", 14, "close", False),
        ],
    )
    def test_price_kinds_equal_the_engine_formulas(self, kind: str, period: int, source: str,
                                                   exclude: bool) -> None:  # fmt: skip
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 200)
        spec_ind = Indicator.model_validate(
            {"kind": kind, "period": period, "source": source, "exclude_current": exclude}
        )
        out, ready = pr.compute_indicator(spec_ind, times, prices, {}, "")
        if kind == "atr":
            expected = ind.atr(prices["high"], prices["low"], prices["close"], period)
        elif kind == "ema":
            expected = ind.ema(prices[source], period)
        elif kind == "rsi":
            expected = ind.rsi(prices[source], period)
        elif kind == "sma":
            expected = ind.sma_series(prices[source], period)
        elif kind == "highest":
            expected = ind.highest(prices[source], period, exclude)
        else:
            expected = ind.lowest(prices[source], period, exclude)
        assert out == expected
        assert ready == ind.ready_from(kind, period) + (1 if exclude and kind != "atr" else 0)

    def test_sma_of_a_derived_series(self) -> None:
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 200)
        atr14 = ind.atr(prices["high"], prices["low"], prices["close"], 14)
        spec_ind = Indicator(kind="sma", period=50, source="atr14")
        out, ready = pr.compute_indicator(spec_ind, times, prices, {"atr14": atr14}, "",
                                          ready={"atr14": 14})  # fmt: skip
        assert out == ind.sma_series(atr14, 50) and ready == 14 + 49

    def test_bundled_v1_template_through_the_primitives(self) -> None:
        spec = load(
            yaml.safe_load((ROOT / "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml").read_text())
        )
        times, prices = bars(_utc(2024, 1, 8, 0, 0), 900, minutes=15)
        values, ready = compute_all(spec, times, prices)
        assert values["ema20"] == ind.ema(prices["close"], 20)
        assert ready["atr14_avg50"] == 14 + 49 and max(ready.values()) == 499


# ============================================================================ no look-ahead
B3_SPECS = sorted({row["file"] for row in INDEX["strategies"]})


class TestNoLookAhead:
    @pytest.mark.parametrize("rel", B3_SPECS)
    def test_prefixes_never_change_and_future_bars_are_never_read(self, rel: str) -> None:
        spec = load(yaml.safe_load((ROOT / rel).read_text(encoding="utf-8")))
        minutes = {"M5": 5, "M15": 15}[spec.timeframe]
        times, prices = bars(_utc(2024, 3, 7, 0, 0), 1200, minutes=minutes, skip=[150, 700])
        full, ready_full = compute_all(spec, times, prices)
        for cut in (1, 13, 97, 288, 451, 800, len(times) - 1):
            part, _ = compute_all(spec, times[:cut], {f: v[:cut] for f, v in prices.items()})
            for name, series in part.items():
                assert series == full[name][:cut], (rel, name, cut)
        # changing every bar after k leaves every value up to k unchanged
        k = 600
        shocked = {f: v[: k + 1] + [x + 50.0 for x in v[k + 1 :]] for f, v in prices.items()}
        moved, _ = compute_all(spec, times, shocked)
        for name in full:
            assert moved[name][: k + 1] == full[name][: k + 1], (rel, name)
        assert all(isinstance(v, int) for v in ready_full.values())


# ============================================================================ stops, targets, regime
def _exits(**kw: Any) -> Exits:
    return Exits(atr="atr", **kw)


class TestBracket:
    def test_h5_atr_stop_and_target(self) -> None:
        ex = _spec("SF-XAU-B3-H5-VEX.v0.1.yaml").exits
        b, why = pr.bracket(ex, "buy", 2000.0, atr=2.0)
        assert why == "ok" and b is not None
        assert (b.stop, b.target, b.distance) == (1997.0, 2006.0, 3.0)  # 1.5 x 2.0; 2 x stop
        b, _ = pr.bracket(ex, "sell", 2000.0, atr=2.0)
        assert b is not None and (b.stop, b.target) == (2003.0, 1994.0)

    def test_atr_stop_equals_the_engine_v1_arithmetic(self) -> None:
        ex = _exits(stop_loss_atr=1.5, take_profit_atr=2.0)
        for fill, a in ((2034.17, 1.337), (1999.99, 0.4567), (2400.01, 7.25)):
            b, _ = pr.bracket(ex, "buy", fill, atr=a)
            assert (
                b is not None
                and b.stop == fill - ex.stop_loss_atr * a
                and b.target == fill + 2.0 * a
            )
            b, _ = pr.bracket(ex, "sell", fill, atr=a)
            assert (
                b is not None
                and b.stop == fill + ex.stop_loss_atr * a
                and b.target == fill - 2.0 * a
            )

    def test_h5_and_h1_floor_conditions(self) -> None:
        # the floor is written as an entry condition: atr >= 3.0 / stop_loss_atr
        for name, atr_id in (
            ("SF-XAU-B3-H5-VEX.v0.1.yaml", "atr14"),
            ("SF-XAU-B3-H1-TSM.v0.1.yaml", "atr_h1"),
        ):
            spec = _spec(name)
            (cond,) = [c for c in spec.entries[0].all if c.left == atr_id and c.op == "ge"]
            assert isinstance(cond.right, float)
            assert spec.exits.stop_loss_atr * cond.right == pytest.approx(3.0)
            assert spec.exits.stop_loss_atr * (cond.right - 0.01) < 3.0  # 2.99 USD: no entry

    def test_h1_target_is_three_r(self) -> None:
        ex = _spec("SF-XAU-B3-H1-TSM.v0.1.yaml").exits
        b, _ = pr.bracket(ex, "buy", 2000.0, atr=4.0)
        assert b is not None and b.distance == 4.0 and b.target == 2000.0 + 3 * b.distance

    def test_h3_structural_stop_floor_and_cap(self) -> None:
        ex = _spec("SF-XAU-B3-H3-SPB.v0.1.yaml").exits
        # PL 100.0, ATR_M5 1.0 -> stop 99.9
        b, why = pr.bracket(ex, "buy", 102.9, atr=1.0, level=100.0, cap_reference=1.2)
        assert why == "ok" and b is not None
        assert b.stop == pytest.approx(99.9) and b.distance == pytest.approx(3.0)
        assert b.target == pytest.approx(102.9 + 2 * 3.0)
        assert pr.bracket(ex, "buy", 102.89, atr=1.0, level=100.0, cap_reference=1.2) == (
            None,
            "stop_below_floor",
        )
        # cap 3 x ATR_H1 = 3.0: a 3.01 stop is skipped, never resized
        assert (
            pr.bracket(ex, "buy", 102.91, atr=1.0, level=100.0, cap_reference=1.0)[1]
            == "stop_above_cap"
        )
        assert pr.bracket(ex, "buy", 102.9, atr=1.0, level=100.0, cap_reference=1.0)[1] == "ok"
        # sell: PH 100.0 -> stop 100.1
        b, why = pr.bracket(ex, "sell", 97.0, atr=1.0, level=100.0, cap_reference=2.0)
        assert why == "ok" and b is not None
        assert b.stop == pytest.approx(100.1) and b.target == pytest.approx(97.0 - 2 * 3.1)
        assert (
            pr.bracket(ex, "sell", 100.2, atr=1.0, level=100.0, cap_reference=2.0)[1]
            == "stop_wrong_side"
        )
        assert (
            pr.bracket(ex, "buy", 103.0, atr=1.0, level=None, cap_reference=2.0)[1]
            == "stop_level_missing"
        )
        assert (
            pr.bracket(ex, "buy", 103.0, atr=1.0, level=100.0, cap_reference=None)[1]
            == "stop_cap_missing"
        )
        with pytest.raises(pr.PrimitiveError):
            pr.bracket(ex, "long", 103.0, atr=1.0, level=100.0, cap_reference=2.0)

    def test_no_target_without_one(self) -> None:
        b, _ = pr.bracket(_exits(stop_loss_atr=1.0, max_bars=10), "buy", 10.0, atr=1.0)
        assert b is not None and b.target is None


class TestRegimeEligibility:
    def test_h3_h1_context_follows_closed_h1_bars(self) -> None:
        spec = _spec("SF-XAU-B3-H3-SPB.v0.1.yaml")
        up_t, up_p = bars(_utc(2024, 1, 8, 0, 0), 12 * 80, drift=0.5)
        values, _ = compute_all(spec, up_t, up_p)
        last = len(up_t) - 1
        assert values["h1_close"][last] > values["h1_ema50"][last]  # type: ignore[operator]
        dn_t, dn_p = bars(_utc(2024, 1, 8, 0, 0), 12 * 80, drift=-0.5)
        values, _ = compute_all(spec, dn_t, dn_p)
        assert values["h1_close"][last] < values["h1_ema50"][last]  # type: ignore[operator]
        # the context changes only on the bars that close an H1 bucket (the :55 bars)
        changes = [
            t for t in range(1, len(dn_t)) if values["h1_close"][t] != values["h1_close"][t - 1]
        ]
        assert changes and all(dn_t[t].minute == 55 for t in changes)

    def test_h3_pullback_signal_by_construction(self) -> None:
        # a rising leg to HH, a pullback of real depth with a higher low, then a close above the previous high
        times = [_utc(2024, 1, 8, 9, 0) + timedelta(minutes=5 * k) for k in range(60)]
        closes = [2000.0 + k * 0.5 for k in range(40)] + [2019.5 - 1.0 * k for k in range(1, 8)]
        closes += [2012.5, 2014.0] + [2014.0] * 11
        prices = {"open": [c - 0.1 for c in closes], "high": [c + 0.3 for c in closes],
                  "low": [c - 0.4 for c in closes], "close": closes}  # fmt: skip
        spec = _spec("SF-XAU-B3-H3-SPB.v0.1.yaml")
        values, _ = compute_all(spec, times, prices)
        t = 48  # the 2014.0 close after the 2012.5 bar
        assert values["hh24"][t] == pytest.approx(2019.8)
        assert values["pl"][t] == pytest.approx(min(prices["low"][40:48]))
        assert values["depth_long"][t] == pytest.approx(2019.8 - values["pl"][t])  # type: ignore[operator]
        assert values["pl"][t] > values["ll48"][t]  # type: ignore[operator]
        prev_high, hh24 = values["prev_high"][t], values["hh24"][t]
        assert prev_high is not None and hh24 is not None
        assert prev_high < prices["close"][t] < hh24
        assert math.isfinite(values["atr_m5"][t])  # type: ignore[arg-type]
