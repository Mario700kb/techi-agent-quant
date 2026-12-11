"""WS-B1: the techi-strategy/3 indicators against hand-computed values; point in time for every kind.

SYNTHETIC inputs only (tiny hand-written series and a seeded random walk); no market data, no I/O.
"""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.factory import indicators_ext as ext
from maq_api.factory.spec import Indicator

SERIES = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]


def approx(values: list[float | None], expected: list[float | None]) -> None:
    assert len(values) == len(expected)
    for got, want in zip(values, expected, strict=True):
        if want is None:
            assert got is None
        else:
            assert got == pytest.approx(want, abs=1e-9)


# ---------------------------------------------------------------------------- rolling windows
class TestBands:
    def test_population_standard_deviation(self) -> None:
        # [2,4,4,4] mean 3.5 -> var 0.75; [4,4,4,5] mean 4.25 -> var 0.1875; [4,4,5,5] -> 0.25;
        # [4,5,5,7] mean 5.25 -> var 1.1875; [5,5,7,9] mean 6.5 -> var 2.75
        approx(ext.stdev(SERIES, 4), [None, None, None, math.sqrt(0.75), math.sqrt(0.1875), 0.5,
                                      math.sqrt(1.1875), math.sqrt(2.75)])  # fmt: skip
        assert ext.stdev(SERIES, 8)[-1] == pytest.approx(2.0)  # the textbook example: mean 5, sd 2

    def test_bollinger_bands(self) -> None:
        sd = math.sqrt(2.75)
        assert ext.bollinger(SERIES, 4, "mid")[-1] == pytest.approx(6.5)
        assert ext.bollinger(SERIES, 4, "upper", 2.0)[-1] == pytest.approx(6.5 + 2 * sd)
        assert ext.bollinger(SERIES, 4, "lower", 2.0)[-1] == pytest.approx(6.5 - 2 * sd)
        assert ext.bollinger(SERIES, 4, "upper", 2.0)[:3] == [None] * 3
        with pytest.raises(ext.IndicatorError):
            ext.bollinger(SERIES, 4, "mid", 2.0)
        with pytest.raises(ext.IndicatorError):
            ext.bollinger(SERIES, 4, "upper")

    def test_zscore_and_a_flat_window(self) -> None:
        z = ext.zscore(SERIES, 4)
        assert z[-1] == pytest.approx((9 - 6.5) / math.sqrt(2.75))
        assert z[3] == pytest.approx((4 - 3.5) / math.sqrt(0.75))
        assert ext.zscore([3.0, 3.0, 3.0, 3.0, 4.0], 4)[3] is None  # sd = 0: no z-score
        assert ext.zscore([3.0, 3.0, 3.0, 3.0, 4.0], 4)[4] == pytest.approx(
            (4 - 3.25) / math.sqrt(0.1875)
        )

    def test_warm_up(self) -> None:
        assert (
            ext.ready_from("stdev", 20)
            == ext.ready_from("bollinger", 20)
            == ext.ready_from("zscore", 20)
            == 19
        )
        assert ext.ready_from("plus_di", 14) == ext.ready_from("minus_di", 14) == 140
        assert ext.ready_from("adx", 14) == 153
        assert ext.ready_from("session_high", 1) == ext.ready_from("retest", 1) == 0


# ---------------------------------------------------------------------------- Wilder ADX / DI
HIGH = [10.0, 11.0, 12.0, 11.5, 10.5, 11.0]
LOW = [8.0, 9.0, 10.0, 9.5, 8.0, 8.5]
CLOSE = [9.0, 10.5, 11.0, 10.0, 8.5, 10.5]


class TestDirectional:
    def test_hand_computed_period_two(self) -> None:
        # TR: -, 2, 2, 2, 2.5, 2.5; +DM: -, 1, 1, 0, 0, 0.5; -DM: -, 0, 0, 0.5, 1.5, 0
        # t=2: A(TR)=2, A(+DM)=1, A(-DM)=0 -> +DI 50, -DI 0, DX 100
        # t=3: A(TR)=2, A(+DM)=0.5, A(-DM)=0.25 -> 25, 12.5, DX 33.33; ADX(3) = (100 + 33.33)/2
        # t=4: A(TR)=2.25, A(+DM)=0.25, A(-DM)=0.875 -> 11.11, 38.89, DX 55.56; ADX = (66.67 + 55.56)/2
        # t=5: A(TR)=2.375, A(+DM)=0.375, A(-DM)=0.4375 -> 15.79, 18.42, DX 7.69; ADX = (61.11 + 7.69)/2
        plus, minus, adx = ext.directional(HIGH, LOW, CLOSE, 2)
        approx(plus, [None, None, 50.0, 25.0, 100 * 0.25 / 2.25, 100 * 0.375 / 2.375])
        approx(minus, [None, None, 0.0, 12.5, 100 * 0.875 / 2.25, 100 * 0.4375 / 2.375])
        dx4 = 100 * abs(0.25 - 0.875) / (0.25 + 0.875)
        dx5 = 100 * abs(0.375 - 0.4375) / (0.375 + 0.4375)
        adx3 = (100.0 + 100 / 3) / 2
        approx(adx, [None, None, None, adx3, (adx3 + dx4) / 2, ((adx3 + dx4) / 2 + dx5) / 2])

    def test_flat_market_is_zero_not_a_division_error(self) -> None:
        flat = [5.0] * 8
        plus, minus, adx = ext.directional(flat, flat, flat, 3)
        assert plus[3:] == [0.0] * 5 and minus[3:] == [0.0] * 5 and adx[5:] == [0.0] * 3

    def test_short_series(self) -> None:
        assert ext.directional(HIGH[:2], LOW[:2], CLOSE[:2], 2) == ([None] * 2,) * 3


# ---------------------------------------------------------------------------- clock periods
def m5_bars(start: datetime, count: int) -> tuple[list[datetime], list[float], list[float]]:
    """SYNTHETIC M5 bars: the high is 100 + the bar's minute of the day / 1000, the low 100 - the same."""
    times = [start + timedelta(minutes=5 * i) for i in range(count)]
    minute = [t.hour * 60 + t.minute for t in times]
    return times, [100 + m / 1000 for m in minute], [100 - m / 1000 for m in minute]


class TestSessions:
    def test_new_york_window_across_the_us_dst_switch(self) -> None:
        # NY 03:00-04:00 = 08:00-09:00 UTC on Fri 2024-03-08 (EST), 07:00-08:00 UTC on Mon 2024-03-11 (EDT)
        fri, hi_f, lo_f = m5_bars(datetime(2024, 3, 8, 7, 0, tzinfo=UTC), 36)  # 07:00 .. 09:55 UTC
        mon, hi_m, lo_m = m5_bars(datetime(2024, 3, 11, 6, 0, tzinfo=UTC), 36)  # 06:00 .. 08:55 UTC
        times, high, low = fri + mon, hi_f + hi_m, lo_f + lo_m
        hi, lo = ext.session_extremes(times, high, low, "new_york", "03:00", "04:00", "", 5)
        idx = {t: i for i, t in enumerate(times)}
        fri_last = idx[datetime(2024, 3, 8, 8, 55, tzinfo=UTC)]  # closes at 09:00 UTC = 04:00 NY
        assert (
            hi[:fri_last] == [None] * fri_last and lo[:fri_last] == [None] * fri_last
        )  # never before it closed
        assert hi[fri_last] == pytest.approx(100 + (8 * 60 + 55) / 1000)  # the 08:55 bar's high
        assert lo[fri_last] == pytest.approx(100 - (8 * 60 + 55) / 1000)
        mon_last = idx[datetime(2024, 3, 11, 7, 55, tzinfo=UTC)]
        assert hi[mon_last - 1] == hi[fri_last]  # Monday's window is open: still Friday's session
        assert hi[mon_last] == pytest.approx(100 + (7 * 60 + 55) / 1000)  # EDT: 07:00-08:00 UTC
        assert lo[mon_last] == pytest.approx(
            100 - (7 * 60 + 55) / 1000
        )  # the low falls during the window
        assert hi[-1] == hi[mon_last]

    def test_server_clock_needs_the_rule_and_follows_it(self) -> None:
        times, high, low = m5_bars(datetime(2024, 3, 5, 0, 0, tzinfo=UTC), 60)
        with pytest.raises(ValueError):
            ext.session_extremes(times, high, low, "server", "02:00", "03:00", "", 5)
        hi, _ = ext.session_extremes(
            times, high, low, "server", "02:00", "03:00", "gmt2_gmt3_us_dst", 5
        )
        last = times.index(
            datetime(2024, 3, 5, 0, 55, tzinfo=UTC)
        )  # server 02:55 (GMT+2 before the switch)
        assert hi[last - 1] is None and hi[last] == pytest.approx(100 + 55 / 1000)

    def test_a_session_the_data_starts_inside_is_never_published(self) -> None:
        times, high, low = m5_bars(
            datetime(2024, 3, 5, 8, 30, tzinfo=UTC), 24
        )  # starts inside 08:00-09:00
        hi, lo = ext.session_extremes(times, high, low, "utc", "08:00", "09:00", "", 5)
        assert hi == [None] * 24 and lo == [None] * 24

    def test_previous_day(self) -> None:
        times, high, low = m5_bars(datetime(2024, 3, 5, 0, 0, tzinfo=UTC), 2 * 288 + 12)
        hi, lo = ext.day_extremes(times, high, low, "utc", "", 5)
        assert hi[286] is None and hi[287] == pytest.approx(
            100 + 1435 / 1000
        )  # the 23:55 bar closes the day
        assert (
            lo[287] == pytest.approx(100 - 1435 / 1000)
            and hi[288] == hi[287]
            and hi[575] == hi[287]
        )
        assert lo[576] == lo[287] and hi[-1] == pytest.approx(100 + 1435 / 1000)
        late, h2, l2 = m5_bars(
            datetime(2024, 3, 5, 7, 0, tzinfo=UTC), 300
        )  # starts inside day 1: truncated
        assert ext.day_extremes(late, h2, l2, "utc", "", 5)[0][:204] == [None] * 204


# ---------------------------------------------------------------------------- retest
def test_retest_state_machine() -> None:
    level: list[float | None] = [None, 10, 10, 10, 10, 10, 10, 12, 12, 12]
    source = [9.0, 9.0, 11.0, 10.0, 11.0, 12.0, 9.5, 13.0, 11.0, 13.0]
    assert ext.retest(source, level, "above") == [None, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    below = ext.retest([11.0, 9.0, 10.5, 9.5], [10.0, 10.0, 10.0, 10.0], "below")
    assert below == [0, 0, 0, 1]  # armed, broken (below), inside, re-break
    assert ext.retest([11.0, 11.0], [10.0, 10.0], "above") == [0, 0]  # a first break never emits


# ---------------------------------------------------------------------------- point in time
def walk(n: int, seed: int = 3) -> tuple[list[datetime], dict[str, list[float]]]:
    rng = random.Random(seed)
    times = [datetime(2024, 3, 4, tzinfo=UTC) + timedelta(minutes=5 * i) for i in range(n)]
    o, h, lo, c, price = [], [], [], [], 2000.0
    for _ in range(n):
        nxt = price + rng.gauss(0, 1.0)
        o.append(price)
        c.append(nxt)
        h.append(max(price, nxt) + abs(rng.gauss(0, 0.4)))
        lo.append(min(price, nxt) - abs(rng.gauss(0, 0.4)))
        price = nxt
    return times, {"open": o, "high": h, "low": lo, "close": c}


KINDS: dict[str, dict[str, Any]] = {
    "stdev": {"kind": "stdev", "period": 20},
    "boll_up": {"kind": "bollinger", "period": 20, "band": "upper", "k": 2.0},
    "boll_mid": {"kind": "bollinger", "period": 20, "band": "mid"},
    "z": {"kind": "zscore", "period": 20},
    "adx": {"kind": "adx", "period": 7},
    "pdi": {"kind": "plus_di", "period": 7},
    "mdi": {"kind": "minus_di", "period": 7},
    "s_hi": {
        "kind": "session_high",
        "period": 1,
        "clock": "london",
        "start": "07:00",
        "end": "09:00",
    },
    "s_lo": {
        "kind": "session_low",
        "period": 1,
        "clock": "london",
        "start": "07:00",
        "end": "09:00",
    },
    "d_hi": {"kind": "prev_day_high", "period": 1, "clock": "new_york"},
    "d_lo": {"kind": "prev_day_low", "period": 1, "clock": "server"},
    "rt": {"kind": "retest", "period": 1, "source": "close", "level": "s_hi", "direction": "above"},
}


@pytest.mark.parametrize("name", sorted(KINDS))
def test_appending_bars_never_changes_an_earlier_value(name: str) -> None:
    times, prices = walk(900)
    spec_ind = Indicator.model_validate(KINDS[name])

    def series(n: int) -> list[float | None]:
        cut = {k: v[:n] for k, v in prices.items()}
        values: dict[str, list[float | None]] = {}
        if name == "rt":
            level = Indicator.model_validate(KINDS["s_hi"])
            values["s_hi"] = ext.compute(level, times[:n], cut, {}, "gmt2_gmt3_us_dst", 5)[0]
        return ext.compute(spec_ind, times[:n], cut, values, "gmt2_gmt3_us_dst", 5)[0]

    full = series(900)
    assert any(v is not None for v in full)
    for n in (150, 333, 512, 777):
        assert series(n) == full[:n]
