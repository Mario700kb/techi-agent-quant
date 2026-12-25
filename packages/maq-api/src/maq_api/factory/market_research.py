"""Dedicated market-only Strategy Research (v03.4.4, R-1; docs/phase-3/SF_R_MARKET_RESEARCH.md).

A deterministic, offline research snapshot (``techi-market-research/1``) of the registered MT5 export,
computed from the **in-sample bars only** (``protocol.split``: bars ``[0, is_end)``), plus the
in-sample diagnostics of the program's recorded trials and the frozen modeled cost profile.

Integrity rules (operator decisions D-R1..D-R6, 2026-11-25):

* Inputs: the export bytes (identity = their sha256), the recorded time-zone rule, the frozen cost
  profile row, the broker-cost row and the recorded backtest rows. Never a live analysis, an account,
  PAPER, a quote or any broker state: this module imports none of them (tested).
* Window: every statistic reads bars ``[0, is_end)`` only. Indicators are computed on those bars
  (point in time, so no later bar is read); forward windows end strictly before ``is_end`` and never
  span a market closure (the bar ``k`` steps ahead must be exactly ``k`` bar lengths later); the
  partial UTC day at the end of the window is excluded from daily statistics.
* Trials: only the ``in_sample`` block of each run (net, trades, costs, exit reasons, ...). No
  verdict, gate, DSR, benchmark or out-of-sample number is read into the snapshot.
* Identity: the snapshot holds no runtime timestamp; ``sha256`` of its canonical JSON
  (``evidence.canonical``) is its identity, so the same inputs always give the same hash.
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import json
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any

from maq_api.factory import indicators as ind
from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.factory.evidence import EvidenceError, canonical
from maq_api.factory.timezone import _last_sunday, _nth_sunday

FORMAT = "techi-market-research/1"
BUILDER = "techi-market-research-builder/1"
# v03.4.7 (SF-MTF): format 2 = format 1 with the LOW-5 statistic fixes (compression -> expansion pairs only of
# time-adjacent blocks, the block ATR taken BEFORE the block, time-based autocorrelation lags) and the
# in-sample ``directional_balance`` section. Derived M15/H1 snapshots are format 2 only; an M5 snapshot stays
# format 1 unless format 2 is asked for (the registered M5 snapshot 59da50df... is format 1, unchanged).
FORMAT_V2 = "techi-market-research/2"
BUILDER_V2 = "techi-market-research-builder/2"
FORMATS = {1: (FORMAT, BUILDER), 2: (FORMAT_V2, BUILDER_V2)}
DAY_CLASS_THRESHOLD = (
    0.25  # a day's net move beyond +/- 0.25 x the median range of the previous 20 days
)
MULTI_DAY_WINDOWS = (5, 20)  # non-overlapping windows of consecutive complete days
KIND = "evidence_market_research"
VERDICT = "RECORDED"
WINDOW = "is_only"
HORIZONS_MINUTES = (5, 15, 30, 60, 120, 240, 360)
WARMUP_BARS = 200  # indicator statistics start after EMA50/ATR14/RSI14 have settled (bars)
SLOPE_BARS = 12  # EMA50 slope over one hour of M5 bars (SLOPE_MINUTES on other timeframes)
SLOPE_MINUTES = 60
VOL_LOOKBACK_DAYS = (
    20  # the volatility regime of a day: its mean ATR14 against the previous 20 days
)
BLOCK_BARS = 12  # compression / expansion blocks of one hour of M5 bars (BLOCK_MINUTES elsewhere)
BLOCK_MINUTES = 60
DAY_MINUTES = 1440
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)
SESSIONS = {
    "asia": "Tokyo 09:00-18:00 local (UTC+9, no DST) = 00:00-09:00 UTC",
    "london": "London 08:00-17:00 local: UTC+0, UTC+1 from the last Sunday of March 01:00 UTC to the last "
              "Sunday of October 01:00 UTC",
    "new_york": "New York 08:00-17:00 local: UTC-5, UTC-4 from the second Sunday of March 07:00 UTC to the "
                "first Sunday of November 06:00 UTC",
}  # fmt: skip
BUCKETS = ("asia", "asia_london", "london", "london_new_york", "new_york", "off_hours")
STRUCTURAL_LESSONS = (
    "A rule whose in-sample result is negative before costs has no edge for costs to erode: lower "
    "turnover cannot make it profitable.",
    "The round-trip cost (spread once, adverse slippage on the entry and on every non-target exit) is "
    "paid on every trade; many trades per day multiply it (see mr:cost_efficiency).",
    "A stop or time exit pays slippage twice, a target (limit) once.",
    "Earlier tested rules are listed in trial_lessons: do not resubmit them or a numeric variation of them.",
)
LIMITATIONS = (
    "In-sample window only: regimes outside it (including the out-of-sample and hold-out periods) are not "
    "described.",
    "The cost profile is MODELED from quotes recorded in November 2026, inside the protected hold-out "
    "window: it carries the spread by hour of that period (no prices or returns); residual information "
    "exposure accepted by the operator (D-R5).",
    "Descriptive statistics only: forward-window samples overlap (see independent_blocks); nothing here "
    "is a strategy evaluation, and many statistics invite multiple-comparison bias.",
    "The parsed dataset keeps OHLC and the spread column only (no tick volume): session activity is "
    "measured by price movement only.",
    "Out-of-sample results, verdicts and gate outcomes of earlier trials are withheld on purpose.",
    "The language model's pre-training knowledge of gold prices is a residual risk that no data "
    "boundary removes; forward PAPER validation remains mandatory.",
)


DERIVED_LIMITATIONS = (
    "The bars are DERIVED from the M5 export by techi-aggregate/1 (complete buckets only), not broker-verified "
    "M15/H1 data: no MT5 export, indicator parity or bid-basis evidence exists at this timeframe.",
    "Buckets with a missing M5 bar (daily break, closures, gaps) are dropped, never filled: daily ranges and "
    "session statistics read complete buckets only (see source.aggregation.gap_report).",
    "Statistic names carry the timeframe prefix (e.g. h1_ instead of m5_); horizons shorter than the bar or "
    "not a multiple of it are omitted; slopes and blocks keep their one-hour meaning.",
)


V2_LIMITATIONS = (
    "directional_balance describes the direction of the in-sample window only (bullish / bearish / sideways "
    "days, drift per horizon): one historical period with its own drift, not a forecast and not a signal; a "
    "rule that only follows that drift inherits it, and the gates' random benchmark keeps each candidate's "
    "side mix.",
)


class ResearchError(EvidenceError):
    pass


@dataclass(frozen=True)
class Frame:
    """Bar-count parameters of a research timeframe, derived from its minutes. M5 gives exactly the
    v03.4.4 constants (WARMUP_BARS, SLOPE_BARS, BLOCK_BARS, HORIZONS_MINUTES, the lags 1/12/288 and
    the ``m5_`` statistic names): the M5 snapshot is unchanged byte for byte (pinned by a test)."""

    minutes: int
    prefix: str  # statistic-name prefix: m5 / m15 / h1

    @property
    def step(self) -> timedelta:
        return timedelta(minutes=self.minutes)

    @property
    def slope_bars(self) -> int:  # EMA50 slope over one hour
        return SLOPE_MINUTES // self.minutes

    @property
    def block_bars(self) -> int:  # compression / expansion blocks of one hour
        return BLOCK_MINUTES // self.minutes

    @property
    def horizons(self) -> tuple[int, ...]:  # only horizons the bar length divides
        return tuple(h for h in HORIZONS_MINUTES if h >= self.minutes and h % self.minutes == 0)

    @property
    def lags(self) -> tuple[int, ...]:  # one bar, one hour, one day of bars
        return tuple(sorted({1, SLOPE_MINUTES // self.minutes, DAY_MINUTES // self.minutes}))


FRAMES = {5: Frame(5, "m5"), 15: Frame(15, "m15"), 60: Frame(60, "h1")}


def frame(minutes: int) -> Frame:
    if minutes not in FRAMES:
        raise ResearchError(f"market research supports M5, M15 and H1 bars, not {minutes} minutes")
    return FRAMES[minutes]


# --------------------------------------------------------------------------- server-side equivalents
# The server image carries no backtest engine (engine.py, protocol.py and backtest.py are Mac-only). The
# three pieces this module needs are restated here and kept equal to the engine by parity tests
# (tests/test_factory_market_research.py, run where the engine exists).
@dataclass(frozen=True)
class Bar:
    time: datetime  # UTC, the bar's open time
    open: float  # bid
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Split:
    is_end: int  # bars [0, is_end) in-sample
    oos_end: int  # [is_end, oos_end) out-of-sample; [oos_end, n) hold-out
    n: int


def split(n: int) -> Split:
    """= protocol.split: exact integer boundaries of 60 / 30 / 10 by bar index."""
    if n < 100:
        raise ResearchError("too few bars to split")
    return Split(n * 6 // 10, n * 9 // 10, n)


def load_bars(export: mt5_export.Export, rule: str) -> list[Bar]:
    """= backtest.load_bars: UTC bars by the recorded rule (the spread column is not used here)."""
    out: list[Bar] = []
    for i, t in enumerate(export.time):
        utc = tz.to_utc(rule, t)
        if out and utc <= out[-1].time:
            raise ResearchError(f"bar {i} ({t}) is not after the previous bar in UTC under {rule}")
        out.append(Bar(utc, export.open[i], export.high[i], export.low[i], export.close[i]))
    return out


@dataclass(frozen=True)
class SpreadLookup:
    """= engine.SpreadModel.at: the execution spread of a frozen profile at a UTC instant."""

    rule: str
    kind: str  # bucket_p50 | bucket_p95 | flat
    value: float | None
    hours: dict[int, tuple[float, float]]
    windows: tuple[tuple[int, int, float], ...]  # [from, to) server minute -> window p95

    @classmethod
    def from_profile(cls, profile: dict[str, Any], scenario: Any, rule: str) -> SpreadLookup:
        brk, win = profile["break"], profile["windows"]
        close, open_ = int(brk["close_minute"]), int(brk["open_minute"])
        pre, post = win["pre_break"], win["post_open"]
        return cls(rule=rule, kind=scenario.rule, value=scenario.value,
                   hours={int(h): (float(v["p50"]), float(v["p95"])) for h, v in profile["hours"].items()},
                   windows=((close - int(pre["window_minutes"]), close, float(pre["p95"])),
                            (open_, open_ + int(post["window_minutes"]), float(post["p95"]))))  # fmt: skip

    def _hour(self, hour: int) -> tuple[tuple[float, float], bool]:
        if hour in self.hours:
            return self.hours[hour], False
        for k in range(1, 13):  # the nearest neighbours, the larger p95 of both sides
            near = [self.hours[h % 24] for h in (hour - k, hour + k) if h % 24 in self.hours]
            if near:
                worst = max(x[1] for x in near)
                return (worst, worst), True
        raise ResearchError("an empty spread profile")

    def at(self, utc: datetime) -> tuple[float, bool]:
        server = tz.to_server(self.rule, utc)
        minute = server.hour * 60 + server.minute
        (p50, p95), flagged = self._hour(server.hour)
        value = (
            p50
            if self.kind == "bucket_p50"
            else p95
            if self.kind == "bucket_p95"
            else float(self.value or 0)
        )
        for lo, hi, window_p95 in self.windows:
            if lo <= minute < hi:
                value = max(value, window_p95)
        return value, flagged


# --------------------------------------------------------------------------- helpers
def _q(
    values: Sequence[float], qs: Iterable[float] = (0.1, 0.5, 0.9), digits: int = 4
) -> list[float]:
    """Nearest-rank (lower) quantiles, as the legacy research context (deterministic)."""
    ordered = sorted(values)
    if not ordered:
        return []
    return [round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], digits) for q in qs]


def _r(x: float | None, digits: int = 4) -> float | None:
    return None if x is None else round(x, digits)


def _median(values: Sequence[float], digits: int = 4) -> float | None:
    return round(statistics.median(values), digits) if values else None


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def sha256(snapshot: dict[str, Any]) -> str:
    """The identity: sha256 of the canonical JSON (sorted keys, canonical numbers)."""
    body = json.dumps(canonical(snapshot), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


@lru_cache(maxsize=256)
def _eu_summer_bounds(year: int) -> tuple[datetime, datetime]:
    """[lo, hi) in UTC of EU summer time in ``year`` (pure; computed once per year, AQ #30)."""
    start, end = _last_sunday(year, 3), _last_sunday(year, 10)
    return (datetime(start.year, start.month, start.day, 1, tzinfo=UTC),
            datetime(end.year, end.month, end.day, 1, tzinfo=UTC))  # fmt: skip


@lru_cache(maxsize=256)
def _us_summer_bounds(year: int) -> tuple[datetime, datetime]:
    """[lo, hi) in UTC of US daylight time in ``year`` (pure; computed once per year, AQ #30)."""
    start, end = _nth_sunday(year, 3, 2), _nth_sunday(year, 11, 1)
    return (datetime(start.year, start.month, start.day, 7, tzinfo=UTC),
            datetime(end.year, end.month, end.day, 6, tzinfo=UTC))  # fmt: skip


def _eu_summer(utc: datetime) -> bool:
    lo, hi = _eu_summer_bounds(utc.year)
    return lo <= utc < hi


def _us_summer(utc: datetime) -> bool:
    lo, hi = _us_summer_bounds(utc.year)
    return lo <= utc < hi


def _in(local: datetime, start_hour: int, end_hour: int) -> bool:
    return local.weekday() < 5 and start_hour <= local.hour < end_hour


def session_bucket(utc: datetime) -> str:
    """The exclusive session bucket of a bar by its open time (UTC, aware), DST-aware."""
    tokyo = _in(utc + timedelta(hours=9), 9, 18)
    london = _in(utc + timedelta(hours=1 if _eu_summer(utc) else 0), 8, 17)
    new_york = _in(utc - timedelta(hours=4 if _us_summer(utc) else 5), 8, 17)
    if london and new_york:
        return "london_new_york"
    if tokyo and london:
        return "asia_london"
    if london:
        return "london"
    if new_york:
        return "new_york"
    if tokyo:
        return "asia"
    return "off_hours"


# --------------------------------------------------------------------------- window
def window(export: mt5_export.Export, rule: str) -> tuple[list[Bar], Split, dict[str, Any]]:
    """The UTC bars of the export and the protocol split; the in-sample window is ``bars[:is_end]``."""
    bars = load_bars(export, rule)
    sp = split(len(bars))
    bounds = {"bars_total": len(bars), "is_end_index": sp.is_end, "oos_end_index": sp.oos_end,
              "is_first_bar_utc": bars[0].time.isoformat(), "is_last_bar_utc": bars[sp.is_end - 1].time.isoformat(),
              "oos_from_utc": bars[sp.is_end].time.isoformat(),
              "last_bar_before_holdout_utc": bars[sp.oos_end - 1].time.isoformat(),
              "holdout_from_utc": bars[sp.oos_end].time.isoformat(), "holdout_to_utc": bars[-1].time.isoformat()}  # fmt: skip
    return bars, sp, bounds


def _complete_days(is_bars: Sequence[Bar], next_time: datetime) -> dict[date, list[Bar]]:
    """UTC days of the window; the first day and a last day continued past the boundary are partial."""
    days: dict[date, list[Bar]] = defaultdict(list)
    for b in is_bars:
        days[b.time.date()].append(b)
    first = is_bars[0].time.date()
    days.pop(first, None)
    if next_time.date() == is_bars[-1].time.date():
        days.pop(is_bars[-1].time.date(), None)
    return dict(sorted(days.items()))


# --------------------------------------------------------------------------- sections
def _dataset_statistics(is_bars: Sequence[Bar], days: dict[date, list[Bar]],
                        ema20: list[float | None], ema50: list[float | None],
                        rsi14: list[float | None], atr14: list[float | None], fr: Frame) -> dict[str, Any]:  # fmt: skip
    """The seven legacy research-context statistics, same definitions, in-sample bars only."""
    pairs = [(a, b) for a, b in zip(ema20, ema50, strict=True) if a is not None and b is not None]
    hourly: dict[str, list[float]] = defaultdict(list)
    months: dict[str, list[float]] = defaultdict(list)
    for i in range(1, len(is_bars)):
        prev, bar = is_bars[i - 1], is_bars[i]
        hourly[f"{bar.time.hour:02d}"].append(bar.high - bar.low)
        if prev.close > 0:
            months[bar.time.strftime("%Y-%m")].append(bar.close / prev.close - 1)
    trend_days, ranges = 0, []
    for group in days.values():
        hi, lo = max(b.high for b in group), min(b.low for b in group)
        ranges.append(hi - lo)
        if hi > lo and abs(group[-1].close - group[0].open) / (hi - lo) > 0.6:
            trend_days += 1
    return {
        "trend_share_ema20_above_ema50": _share(sum(1 for a, b in pairs if a > b), len(pairs)),
        "rsi14_quantiles_p10_p50_p90": _q([x for x in rsi14 if x is not None]),
        "atr14_usd_quantiles_p10_p50_p90": _q([x for x in atr14 if x is not None]),
        "bar_range_usd_median_by_utc_hour": {h: round(statistics.median(v), 4) for h, v in sorted(hourly.items())},
        "daily_range_usd_quantiles_p10_p50_p90": _q(ranges),
        "trend_day_share": _share(trend_days, len(days)),
        f"{fr.prefix}_return_stdev_by_month": {m: round(statistics.pstdev(v), 6) for m, v in sorted(months.items()) if len(v) > 1},
    }  # fmt: skip


def _day_vol_regimes(
    days: dict[date, list[Bar]], atr_by_time: dict[datetime, float]
) -> dict[date, str]:
    """low / normal / high: the day's mean ATR14 against the median of the previous 20 complete days
    (earlier days only; the first 20 days have no regime)."""
    means = []
    for d, group in days.items():
        vals = [atr_by_time[b.time] for b in group if b.time in atr_by_time]
        if vals:
            means.append((d, sum(vals) / len(vals)))
    out: dict[date, str] = {}
    for k in range(VOL_LOOKBACK_DAYS, len(means)):
        ref = statistics.median(m for _, m in means[k - VOL_LOOKBACK_DAYS : k])
        ratio = means[k][1] / ref if ref > 0 else 1.0
        out[means[k][0]] = "low" if ratio < 0.8 else "high" if ratio > 1.25 else "normal"
    return out


def _runs(states: list[str]) -> dict[str, float | None]:
    lengths: dict[str, list[int]] = defaultdict(list)
    current, length = None, 0
    for s in states:
        if s == current:
            length += 1
        else:
            if current is not None:
                lengths[current].append(length)
            current, length = s, 1
    if current is not None:
        lengths[current].append(length)
    return {k: _median(v, 1) for k, v in sorted(lengths.items())}


def _market_regimes(is_bars: Sequence[Bar], ema20: list[float | None], ema50: list[float | None],
                    atr14: list[float | None], day_regime: dict[date, str], fr: Frame) -> dict[str, Any]:  # fmt: skip
    trend: list[str] = []
    slopes: list[float] = []
    combined: Counter[str] = Counter()
    for i in range(WARMUP_BARS, len(is_bars)):
        a, b, atr = ema20[i], ema50[i], atr14[i]
        if a is None or b is None or atr is None or atr <= 0:
            continue
        state = "up" if a > b else "down"
        trend.append(state)
        prior = ema50[i - fr.slope_bars]
        if prior is not None:
            slopes.append((b - prior) / atr)
        vol = day_regime.get(is_bars[i].time.date())
        if vol is not None:
            combined[f"{state}_{vol}"] += 1
    buckets = Counter(
        "down_strong" if s < -0.5 else "down" if s < -0.1 else "flat" if s <= 0.1 else "up" if s <= 0.5 else "up_strong"
        for s in slopes
    )  # fmt: skip
    seq = [day_regime[d] for d in sorted(day_regime)]
    trans: dict[str, Counter[str]] = defaultdict(Counter)
    for x, y in itertools.pairwise(seq):
        trans[x][y] += 1
    total_c = sum(combined.values())
    return {
        "bars": len(trend),
        "trend_state_share": {s: _share(n, len(trend)) for s, n in sorted(Counter(trend).items())},
        "trend_state_median_run_bars": _runs(trend),
        "ema50_slope_atr_per_hour_share": {
            k: _share(buckets[k], len(slopes))
            for k in ("down_strong", "down", "flat", "up", "up_strong")
        },
        "ema50_slope_buckets": f"slope = (EMA50[t] - EMA50[t-{fr.slope_bars}]) / ATR14[t]: < -0.5, -0.5..-0.1, -0.1..0.1, 0.1..0.5, > 0.5",
        "volatility_regime_day_share": {
            k: _share(n, len(seq)) for k, n in sorted(Counter(seq).items())
        },
        "volatility_regime_definition": "day mean ATR14 / median of the previous 20 complete days: < 0.8 low, > 1.25 high",
        "volatility_regime_transitions": {
            x: {y: _share(n, sum(c.values())) for y, n in sorted(c.items())}
            for x, c in sorted(trans.items())
        },
        "volatility_regime_median_run_days": _runs(seq),
        "trend_x_volatility_share": {k: _share(n, total_c) for k, n in sorted(combined.items())},
    }


def _sessions(is_bars: Sequence[Bar], atr14: list[float | None], buckets: list[str],
              days: dict[date, list[Bar]], fr: Frame) -> dict[str, Any]:  # fmt: skip
    rng: dict[str, list[float]] = defaultdict(list)
    absmove: dict[str, list[float]] = defaultdict(list)
    signed: dict[str, list[float]] = defaultdict(list)
    atrs: dict[str, list[float]] = defaultdict(list)
    ups: Counter[str] = Counter()
    opens: Counter[str] = Counter()
    gaps: Counter[str] = Counter()
    for i in range(1, len(is_bars)):
        b, k = is_bars[i], buckets[i]
        rng[k].append(b.high - b.low)
        move = b.close - is_bars[i - 1].close
        absmove[k].append(abs(move))
        signed[k].append(move / is_bars[i - 1].close * 10_000)
        ups[k] += b.close > b.open
        atr = atr14[i]
        if atr is not None and i >= WARMUP_BARS:
            atrs[k].append(atr)
            if (
                buckets[i - 1] != k
            ):  # the first bar of a bucket after another bucket: a session open
                opens[k] += 1
                gaps[k] += abs(b.open - is_bars[i - 1].close) > 0.25 * atr
    total_abs = sum(sum(v) for v in absmove.values())
    weekday: dict[str, list[float]] = defaultdict(list)
    for d, group in days.items():
        weekday[d.strftime("%a")].append(max(x.high for x in group) - min(x.low for x in group))
    return {
        "definitions": SESSIONS,
        "buckets": "exclusive, by bar open time: asia, asia_london (Tokyo and London both open), london, "
        "london_new_york (overlap), new_york, off_hours (no listed session, incl. weekends)",
        "by_bucket": {
            k: {
                "bars": len(rng[k]),
                "bar_share": _share(len(rng[k]), sum(len(v) for v in rng.values())),
                "median_bar_range_usd": _median(rng[k]),
                f"median_abs_{fr.prefix}_move_usd": _median(absmove[k]),
                "share_of_total_abs_movement": _r(sum(absmove[k]) / total_abs)
                if total_abs
                else None,
                f"mean_{fr.prefix}_return_bps": _r(statistics.fmean(signed[k]), 4)
                if signed[k]
                else None,
                f"{fr.prefix}_return_stdev_bps": _r(statistics.pstdev(signed[k]), 3)
                if len(signed[k]) > 1
                else None,
                "up_bar_share": _share(ups[k], len(rng[k])),
                "median_atr14_usd": _median(atrs[k]),
                "opens": opens[k],
                "open_gap_share_over_0_25_atr": _share(gaps[k], opens[k]),
            }
            for k in BUCKETS
            if rng[k]
        },
        "median_daily_range_usd_by_utc_weekday": {
            d: _median(v) for d, v in sorted(weekday.items())
        },
    }


def _volatility(is_bars: Sequence[Bar], atr14: list[float | None], buckets: list[str],
                days: dict[date, list[Bar]], fr: Frame, fixed: bool = False) -> dict[str, Any]:  # fmt: skip
    """``fixed`` (format 2, LOW-5): time-based lags, block ATR before the block, pairs of time-adjacent blocks
    only. Without it (format 1) the v03.4.4 definitions, byte for byte (the M5 snapshot hash is pinned)."""
    if fixed:
        return _volatility_v2(is_bars, atr14, buckets, days, fr)
    step, block_bars = fr.step, fr.block_bars
    rets: list[float] = []
    by_month: dict[str, list[float]] = defaultdict(list)
    by_bucket: dict[str, list[float]] = defaultdict(list)
    for i in range(1, len(is_bars)):
        if is_bars[i].time - is_bars[i - 1].time != step:
            rets.append(math.nan)  # a closure breaks the return sequence
            continue
        r = math.log(is_bars[i].close / is_bars[i - 1].close) * 10_000
        rets.append(r)
        by_month[is_bars[i].time.strftime("%Y-%m")].append(r)
        by_bucket[buckets[i]].append(r)

    def autocorr(lag: int) -> float | None:
        xs = [(abs(rets[j]), abs(rets[j + lag])) for j in range(len(rets) - lag)
              if not math.isnan(rets[j]) and not math.isnan(rets[j + lag])]  # fmt: skip
        if len(xs) < 3:
            return None
        a = [x for x, _ in xs]
        b = [y for _, y in xs]
        ma, mb = statistics.fmean(a), statistics.fmean(b)
        num = sum((x - ma) * (y - mb) for x, y in xs)
        den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
        return _r(num / den) if den else None

    # one-hour blocks (12 contiguous M5 bars, non-overlapping) in ATR units: compression -> expansion
    blocks: list[float] = []
    i = WARMUP_BARS
    while i + block_bars <= len(is_bars):
        seg = is_bars[i : i + block_bars]
        atr = atr14[i]
        if seg[-1].time - seg[0].time == step * (block_bars - 1) and atr:
            blocks.append((max(b.high for b in seg) - min(b.low for b in seg)) / atr)
        else:
            blocks.append(math.nan)
        i += block_bars
    valid = sorted(x for x in blocks if not math.isnan(x))
    lo = valid[int(0.2 * len(valid))] if valid else math.nan
    hi = valid[int(0.8 * len(valid))] if valid else math.nan
    after = [(blocks[j], blocks[j + 1]) for j in range(len(blocks) - 1)
             if not math.isnan(blocks[j]) and not math.isnan(blocks[j + 1])]  # fmt: skip
    compressed = [y for x, y in after if x < lo]
    return {
        "atr14_usd_quantiles_p10_p25_p50_p75_p90": _q([x for x in atr14[WARMUP_BARS:] if x is not None], QUANTILES),
        "daily_range_usd_quantiles_p10_p25_p50_p75_p90": _q(
            [max(b.high for b in g) - min(b.low for b in g) for g in days.values()], QUANTILES),
        f"{fr.prefix}_log_return_stdev_bps_by_month": {m: _r(statistics.pstdev(v), 3) for m, v in sorted(by_month.items()) if len(v) > 1},
        f"{fr.prefix}_log_return_stdev_bps_by_bucket": {k: _r(statistics.pstdev(by_bucket[k]), 3) for k in BUCKETS if len(by_bucket[k]) > 1},
        "abs_return_autocorrelation": {(f"lag_{k}_bar" if k == 1 else f"lag_{k}_bars"): autocorr(k) for k in fr.lags},
        "hour_block_range_atr_quantiles_p10_p25_p50_p75_p90": _q(valid, QUANTILES),
        "expansion_after_compression": {
            "definition": f"one-hour blocks ({block_bars} contiguous bar{'s' if block_bars > 1 else ''}); compression = range below the 20th percentile; "
                          "expansion = the next block's range above the 80th percentile",
            "blocks": len(valid), "compressed_blocks": len(compressed),
            "next_block_expansion_share": _share(sum(1 for y in compressed if y > hi), len(compressed)),
            "unconditional_expansion_share": _share(sum(1 for _, y in after if y > hi), len(after)),
        },
    }  # fmt: skip


def _volatility_v2(is_bars: Sequence[Bar], atr14: list[float | None], buckets: list[str],
                   days: dict[date, list[Bar]], fr: Frame) -> dict[str, Any]:  # fmt: skip
    """Format 2 (v03.4.7, review LOW-5): the same statistics as format 1 with three definitions fixed.

    * autocorrelation of |returns| at lag k pairs the return of the bar at t with the return of the bar at
      exactly t + k bar lengths (a closure or a dropped bucket is never bridged; on H1 the one-day lag is 24
      hours, not 24 list positions);
    * a block's range is measured in the ATR14 of the bar BEFORE the block (known when the block starts; the
      block's own bars never enter it);
    * compression -> expansion pairs a block only with the block that starts exactly one block length after
      it (time-adjacent; on H1 a 1-bar block is never paired across the daily break or a weekend)."""
    step, block_bars = fr.step, fr.block_bars
    by_month: dict[str, list[float]] = defaultdict(list)
    by_bucket: dict[str, list[float]] = defaultdict(list)
    ret_at: dict[datetime, float] = {}
    for i in range(1, len(is_bars)):
        if is_bars[i].time - is_bars[i - 1].time != step:
            continue  # a closure breaks the return sequence
        r = math.log(is_bars[i].close / is_bars[i - 1].close) * 10_000
        ret_at[is_bars[i].time] = r
        by_month[is_bars[i].time.strftime("%Y-%m")].append(r)
        by_bucket[buckets[i]].append(r)

    def autocorr(lag: int) -> tuple[float | None, int]:
        ahead = step * lag
        xs = [(abs(r), abs(ret_at[t + ahead])) for t, r in ret_at.items() if t + ahead in ret_at]
        if len(xs) < 3:
            return None, len(xs)
        a = [x for x, _ in xs]
        b = [y for _, y in xs]
        ma, mb = statistics.fmean(a), statistics.fmean(b)
        num = sum((x - ma) * (y - mb) for x, y in xs)
        den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
        return (_r(num / den) if den else None), len(xs)

    blocks: list[tuple[datetime, float]] = []
    i = WARMUP_BARS
    while i + block_bars <= len(is_bars):
        seg = is_bars[i : i + block_bars]
        atr = atr14[i - 1]  # the ATR known before the block opens
        if seg[-1].time - seg[0].time == step * (block_bars - 1) and atr:
            blocks.append((seg[0].time, (max(b.high for b in seg) - min(b.low for b in seg)) / atr))
        else:
            blocks.append((seg[0].time, math.nan))
        i += block_bars
    valid = sorted(x for _, x in blocks if not math.isnan(x))
    lo = valid[int(0.2 * len(valid))] if valid else math.nan
    hi = valid[int(0.8 * len(valid))] if valid else math.nan
    span = step * block_bars
    after = [(x, y) for (t, x), (u, y) in itertools.pairwise(blocks)
             if not math.isnan(x) and not math.isnan(y) and u - t == span]  # fmt: skip
    compressed = [y for x, y in after if x < lo]
    lags = {(f"lag_{k}_bar" if k == 1 else f"lag_{k}_bars"): autocorr(k) for k in fr.lags}
    return {
        "atr14_usd_quantiles_p10_p25_p50_p75_p90": _q([x for x in atr14[WARMUP_BARS:] if x is not None], QUANTILES),
        "daily_range_usd_quantiles_p10_p25_p50_p75_p90": _q(
            [max(b.high for b in g) - min(b.low for b in g) for g in days.values()], QUANTILES),
        f"{fr.prefix}_log_return_stdev_bps_by_month": {m: _r(statistics.pstdev(v), 3) for m, v in sorted(by_month.items()) if len(v) > 1},
        f"{fr.prefix}_log_return_stdev_bps_by_bucket": {k: _r(statistics.pstdev(by_bucket[k]), 3) for k in BUCKETS if len(by_bucket[k]) > 1},
        "abs_return_autocorrelation": {k: v[0] for k, v in lags.items()},
        "abs_return_autocorrelation_pairs": {k: v[1] for k, v in lags.items()},
        "autocorrelation_definition": f"time-based: the |log return| of the {fr.minutes}-minute bar at t against the one "
                                      "at exactly t + k bar lengths (lags of one bar, one hour and one day; closures and "
                                      "dropped buckets are never bridged)",
        "hour_block_range_atr_quantiles_p10_p25_p50_p75_p90": _q(valid, QUANTILES),
        "expansion_after_compression": {
            "definition": f"one-hour blocks ({block_bars} contiguous bar{'s' if block_bars > 1 else ''}), range in the ATR14 "
                          "of the bar before the block; compression = range below the 20th percentile; expansion = the "
                          "range of the block that starts exactly one hour later above the 80th percentile",
            "blocks": len(valid), "compressed_blocks": len(compressed), "adjacent_pairs": len(after),
            "next_block_expansion_share": _share(sum(1 for y in compressed if y > hi), len(compressed)),
            "unconditional_expansion_share": _share(sum(1 for _, y in after if y > hi), len(after)),
        },
    }  # fmt: skip


def _day_classes(days: dict[date, list[Bar]]) -> dict[date, str]:
    """bullish / bearish / sideways per complete UTC day: the day's net move (last close - first open) against
    +/- DAY_CLASS_THRESHOLD x the median daily range of the previous 20 complete days (earlier days only; the
    first 20 days have no class)."""
    items = [
        (d, g[-1].close - g[0].open, max(b.high for b in g) - min(b.low for b in g))
        for d, g in days.items()
    ]
    out: dict[date, str] = {}
    for k in range(VOL_LOOKBACK_DAYS, len(items)):
        ref = statistics.median(r for _, _, r in items[k - VOL_LOOKBACK_DAYS : k])
        d, net, _ = items[k]
        band = DAY_CLASS_THRESHOLD * ref
        out[d] = "bullish" if net > band else "bearish" if net < -band else "sideways"
    return out


def _longest(states: list[str]) -> dict[str, int]:
    best: dict[str, int] = {}
    for state, group in itertools.groupby(states):
        best[state] = max(best.get(state, 0), sum(1 for _ in group))
    return dict(sorted(best.items()))


def _directional_balance(is_bars: Sequence[Bar], atr14: list[float | None], days: dict[date, list[Bar]],
                         costs: _Costs, gate: Sequence[str], slippages: Sequence[float], fr: Frame) -> dict[str, Any]:  # fmt: skip
    """Format 2 (v03.4.7): what the in-sample window says about DIRECTION, for genuinely different hypotheses:
    bullish / bearish / sideways day shares and their persistence, multi-day windows, the drift per horizon
    (also after each kind of day), the volatility and the cost of each holding horizon, with sample sizes.
    Descriptive only: no rule, no threshold for a strategy, no quota; never an out-of-sample bar."""
    classes = _day_classes(days)
    seq = [classes[d] for d in sorted(classes)]
    trans: dict[str, Counter[str]] = defaultdict(Counter)
    for x, y in itertools.pairwise(seq):
        trans[x][y] += 1
    ranges: dict[str, list[float]] = defaultdict(list)
    atrs: dict[str, list[float]] = defaultdict(list)
    atr_by_time = {b.time: a for b, a in zip(is_bars, atr14, strict=True) if a is not None}
    for d, cls in classes.items():
        g = days[d]
        ranges[cls].append(max(b.high for b in g) - min(b.low for b in g))
        vals = [atr_by_time[b.time] for b in g if b.time in atr_by_time]
        if vals:
            atrs[cls].append(sum(vals) / len(vals))
    ordered = list(days.items())
    windows: dict[str, Any] = {}
    for size in MULTI_DAY_WINDOWS:
        nets = []
        for k in range(0, len(ordered) - size + 1, size):
            chunk = ordered[k : k + size]
            w_first, w_last = chunk[0][1][0], chunk[-1][1][-1]
            nets.append((w_last.close / w_first.open - 1) * 100)
        windows[f"{size}d"] = {"windows": len(nets), "up_share": _share(sum(1 for x in nets if x > 0), len(nets)),
                               "net_change_pct_quantiles_p10_p50_p90": _q(nets, digits=3)}  # fmt: skip
    months: dict[str, list[Bar]] = defaultdict(list)
    for b in is_bars:
        months[b.time.strftime("%Y-%m")].append(b)
    month_up = sum(1 for g in months.values() if g[-1].close > g[0].open)
    # drift per horizon, overall and after each kind of (complete, earlier) day: point in time
    class_days = sorted(classes)
    step, n = fr.step, len(is_bars)
    base, stress = gate[0], (gate[1] if len(gate) > 1 else gate[0])
    s_lo, s_hi = slippages[0], slippages[-1]
    drift: dict[str, Any] = {}
    cost: dict[str, Any] = {}
    for minutes in fr.horizons:
        k = minutes // fr.minutes
        rel: list[float] = []
        absm: list[float] = []
        rt_lo: list[float] = []
        rt_hi: list[float] = []
        after: dict[str, list[float]] = defaultdict(list)
        starts: list[int] = []
        for i in range(WARMUP_BARS, n - k):
            if is_bars[i + k].time - is_bars[i].time != step * k or i + 1 >= n:
                continue
            atr = atr14[i]
            if atr is None or atr <= 0:
                continue
            m = is_bars[i + k].close - is_bars[i].close
            rel.append(m / atr)
            absm.append(abs(m))
            starts.append(i)
            entry = is_bars[i + 1].time
            rt_lo.append(costs.round_trip(base, s_lo, entry))
            rt_hi.append(costs.round_trip(stress, s_hi, entry))
            j = bisect.bisect_left(class_days, is_bars[i].time.date()) - 1
            if j >= 0:
                after[f"after_{classes[class_days[j]]}_day"].append(m / atr)
        independent, last = 0, -k
        for i in starts:
            if i >= last + k:
                independent, last = independent + 1, i
        drift[f"{minutes}m"] = {
            "samples": len(rel),
            "independent_blocks": independent,
            "up_share": _share(sum(1 for x in rel if x > 0), len(rel)),
            "down_share": _share(sum(1 for x in rel if x < 0), len(rel)),
            "mean_signed_move_atr": _r(statistics.fmean(rel)) if rel else None,
            "median_signed_move_atr": _median(rel),
            "by_previous_day": {
                lab: {
                    "samples": len(v),
                    "up_share": _share(sum(1 for x in v if x > 0), len(v)),
                    "mean_signed_move_atr": _r(statistics.fmean(v)),
                }
                for lab, v in sorted(after.items())
                if len(v) >= 30
            },
        }
        med_move = statistics.median(absm) if absm else None
        cost[f"{minutes}m"] = {
            "median_abs_move_usd": _r(med_move),
            f"median_round_trip_usd_{base}_s{s_lo:.2f}": _median(rt_lo),
            f"median_round_trip_usd_{stress}_s{s_hi:.2f}": _median(rt_hi),
            "round_trip_to_median_abs_move": _r(statistics.median(rt_lo) / med_move) if med_move else None,
            "round_trip_to_median_abs_move_stress": _r(statistics.median(rt_hi) / med_move) if med_move else None,
            "share_abs_move_above_round_trip": _share(sum(1 for a, c in zip(absm, rt_lo, strict=True) if a > c), len(absm)),
        }  # fmt: skip
    first, last_bar = is_bars[0], is_bars[-1]
    ups = [v["up_share"] for v in drift.values() if v["up_share"] is not None]
    net_pct = (last_bar.close / first.open - 1) * 100
    return {
        "definition": f"day class from the complete UTC day's net move (last close - first open) against "
                      f"+/- {DAY_CLASS_THRESHOLD} x the median daily range of the previous {VOL_LOOKBACK_DAYS} complete "
                      "days: bullish above, bearish below, sideways between; drift = close[t + k] - close[t] in ATR14 "
                      "of the bar at t (by_previous_day: the class of the last complete day before t); costs at the "
                      "next bar's open under the engine conventions (mr:cost_efficiency)",
        "days_classified": len(seq),
        "day_class_share": {k: _share(c, len(seq)) for k, c in sorted(Counter(seq).items())},
        "day_class_median_run_days": _runs(seq),
        "day_class_longest_run_days": _longest(seq),
        "day_class_transitions": {x: {y: _share(c, sum(t.values())) for y, c in sorted(t.items())}
                                  for x, t in sorted(trans.items())},
        "median_daily_range_usd_by_class": {k: _median(v) for k, v in sorted(ranges.items())},
        "median_day_mean_atr14_usd_by_class": {k: _median(v) for k, v in sorted(atrs.items())},
        "multi_day_windows": windows,
        "months": {"months": len(months), "up_months": month_up, "up_share": _share(month_up, len(months))},
        "window_net_change_pct": _r(net_pct, 2),
        "drift_by_horizon": drift,
        "cost_by_horizon": cost,
        "sample_sizes": {"bars": len(is_bars), "complete_days": len(days), "classified_days": len(seq),
                         "independent_blocks_by_horizon": {h: v["independent_blocks"] for h, v in drift.items()}},
        "bias_disclosure": (f"In-sample window: net change {net_pct:+.1f} %, {month_up} of {len(months)} calendar months "
                            f"up, up share {min(ups):.1%} to {max(ups):.1%} across horizons. This describes one "
                            "period; it is a limitation of the evidence, not a signal." if ups else
                            "In-sample window: too few samples for a drift statement."),
    }  # fmt: skip


class _Costs:
    """Round-trip cost per bar time under the engine's conventions (price units = USD per ounce)."""

    def __init__(self, profile_result: dict[str, Any], scenarios: Sequence[Any], rule: str,
                 commission_per_lot: float, contract_size: float) -> None:  # fmt: skip
        self.models = {s.name: SpreadLookup.from_profile(profile_result["profile"],
                                                               s, rule) for s in scenarios}  # fmt: skip
        self.commission = commission_per_lot / contract_size if contract_size else 0.0

    def spread(self, scenario: str, utc: datetime) -> tuple[float, bool]:
        return self.models[scenario].at(utc)

    def round_trip(
        self, scenario: str, slippage: float, utc: datetime, *, target_exit: bool = False
    ) -> float:
        spread, _ = self.spread(scenario, utc)
        return spread + slippage * (1 if target_exit else 2) + self.commission


def _cost_efficiency(is_bars: Sequence[Bar], atr14: list[float | None], buckets: list[str], costs: _Costs,
                     gate_scenarios: Sequence[str], slippages: Sequence[float], step: timedelta,
                     price_median: float) -> dict[str, Any]:  # fmt: skip
    base, stress = (
        gate_scenarios[0],
        (gate_scenarios[1] if len(gate_scenarios) > 1 else gate_scenarios[0]),
    )
    s1 = slippages[0]
    hourly: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    flagged: Counter[str] = Counter()
    per_bucket: dict[str, list[float]] = defaultdict(list)
    overall: dict[str, list[float]] = defaultdict(list)
    for i in range(WARMUP_BARS, len(is_bars) - 1):
        nxt = is_bars[i + 1]
        if nxt.time - is_bars[i].time != step:
            continue  # no next-bar entry across a closure
        atr = atr14[i]
        if atr is None or atr <= 0:
            continue
        h = f"{nxt.time.hour:02d}"
        sb, miss = costs.spread(base, nxt.time)
        ss, _ = costs.spread(stress, nxt.time)
        rt = costs.round_trip(base, s1, nxt.time)
        hourly[h]["spread_base"].append(sb)
        hourly[h]["spread_stress"].append(ss)
        hourly[h]["round_trip"].append(rt)
        hourly[h]["cost_atr"].append(rt / atr)
        hourly[h]["range"].append(nxt.high - nxt.low)
        flagged[h] += miss
        per_bucket[buckets[i + 1]].append(rt / atr)
        for scen in gate_scenarios:
            for s in slippages:
                key = f"{scen}_s{s:.2f}"
                c = costs.round_trip(scen, s, nxt.time)
                overall[f"{key}_usd"].append(c)
                overall[f"{key}_atr"].append(c / atr)
    return {
        "label": "modeled",
        "conventions": {
            "units": "price units = USD per ounce; USD per 1.00 lot = price units x contract size (100 oz); bps = 1/10 000 of price",
            "spread": "paid once per round trip (BUY at ask = bid + spread, SELL at bid); the frozen profile's hour p50 "
            "(profile_base) or p95 (profile_stress), at least the window p95 near the daily break",
            "slippage": "adverse, per fill, on the entry and on every exit except a target (limit): a stop or time exit "
            "pays it twice, a target once",
            "commission_per_ounce_round_trip": _r(costs.commission, 6),
            "swap": "not included (intraday holding)",
            "entry": "next bar open after the signal bar; entries across a market closure are not counted",
        },
        "round_trip_usd_per_oz_median": {
            k[:-4]: _median(v) for k, v in sorted(overall.items()) if k.endswith("_usd")
        },
        "round_trip_atr_median": {
            k[:-4]: _median(v) for k, v in sorted(overall.items()) if k.endswith("_atr")
        },
        "round_trip_bps_median": {
            k[:-4]: _r((statistics.median(v) / price_median) * 10_000, 3)
            for k, v in sorted(overall.items())
            if k.endswith("_usd")
        },
        "target_exit_saving_usd_per_oz": _r(s1),
        "by_utc_hour": {
            h: {
                "spread_base_usd": _median(v["spread_base"]),
                "spread_stress_usd": _median(v["spread_stress"]),
                f"round_trip_{base}_s{s1:.2f}_usd": _median(v["round_trip"]),
                "round_trip_atr_median": _median(v["cost_atr"]),
                "median_bar_range_usd": _median(v["range"]),
                "round_trip_to_bar_range": _r(
                    statistics.median(v["round_trip"]) / statistics.median(v["range"])
                )
                if v["range"] and statistics.median(v["range"]) > 0
                else None,
                "missing_bucket_share": _share(flagged[h], len(v["round_trip"])),
            }
            for h, v in sorted(hourly.items())
        },
        "round_trip_atr_median_by_bucket": {
            k: _median(per_bucket[k]) for k in BUCKETS if per_bucket[k]
        },
        "break_even": f"a trade needs a favourable move above the round-trip cost before it earns anything: at the median "
        f"{base} with {s1:.2f} slippage that is {_median(overall[f'{base}_s{s1:.2f}_atr'])} ATR14",
    }


def _horizons(is_bars: Sequence[Bar], atr14: list[float | None], buckets: list[str], day_regime: dict[date, str],
              ema20: list[float | None], ema50: list[float | None], costs: _Costs, base: str, slippage: float,
              fr: Frame) -> dict[str, Any]:  # fmt: skip
    step = fr.step
    n = len(is_bars)
    rt = [
        costs.round_trip(base, slippage, is_bars[i + 1].time) if i + 1 < n else math.nan
        for i in range(n)
    ]
    out: dict[str, Any] = {}
    for minutes in fr.horizons:
        k = minutes // fr.minutes
        moves, rel, beyond, beyond2, starts = [], [], 0, 0, []
        groups: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for i in range(WARMUP_BARS, n - k):  # i + k <= n - 1 = is_end - 1: never past the boundary
            if is_bars[i + k].time - is_bars[i].time != step * k:
                continue  # the window spans a market closure (or a missing bar)
            atr = atr14[i]
            if atr is None or atr <= 0:
                continue
            m = is_bars[i + k].close - is_bars[i].close
            moves.append(m)
            rel.append(m / atr)
            starts.append(i)
            beyond += abs(m) > rt[i]
            beyond2 += abs(m) > 2 * rt[i]
            labels = [
                "trend_" + ("up" if (ema20[i] or 0) > (ema50[i] or 0) else "down"),
                "session_" + buckets[i],
            ]
            vol = day_regime.get(is_bars[i].time.date())
            if vol:
                labels.append("vol_" + vol)
            for lab in labels:
                groups[lab]["rel"].append(m / atr)
        independent, last = 0, -k
        for i in starts:
            if i >= last + k:
                independent, last = independent + 1, i
        absm = [abs(x) for x in moves]
        out[f"{minutes}m"] = {
            "bars_ahead": k,
            "samples": len(moves),
            "independent_blocks": independent,
            "abs_move_usd_quantiles_p25_p50_p75_p90": _q(absm, (0.25, 0.5, 0.75, 0.9)),
            "signed_move_usd_quantiles_p10_p50_p90": _q(moves),
            "up_share": _share(sum(1 for x in moves if x > 0), len(moves)),
            "mean_signed_move_atr": _r(statistics.fmean(rel)) if rel else None,
            "abs_move_atr_quantiles_p50_p90": _q([abs(x) for x in rel], (0.5, 0.9)),
            "share_abs_move_above_round_trip": _share(beyond, len(moves)),
            "share_abs_move_above_2x_round_trip": _share(beyond2, len(moves)),
            "by_condition": {
                lab: {
                    "samples": len(g["rel"]),
                    "median_abs_move_atr": _median([abs(x) for x in g["rel"]]),
                    "mean_signed_move_atr": _r(statistics.fmean(g["rel"])),
                    "up_share": _share(sum(1 for x in g["rel"] if x > 0), len(g["rel"])),
                }
                for lab, g in sorted(groups.items())
                if len(g["rel"]) >= 30
            },
        }
    return {
        "definition": "move = close[t + k] - close[t] for every in-sample bar t after the warm-up whose bar k steps "
        "ahead lies inside the in-sample window and exactly k bar lengths later (no market closure); "
        f"round trip = {base} with {slippage:.2f} slippage at the next bar; descriptive, not a strategy",
        "overlap": "consecutive samples overlap (k - 1 shared bars); independent_blocks counts samples at least k bars apart",
        "by_horizon": out,
    }


# --------------------------------------------------------------------------- trial lessons
def _compact(value: Any) -> Any:
    """Drop null fields (the rules as the generator sees them)."""
    if isinstance(value, dict):
        return {k: _compact(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_compact(v) for v in value]
    return value


def _rules(spec: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = _compact({"indicators": sorted(spec.get("indicators") or {}), "entries": spec.get("entries"),
                     "exits": spec.get("exits"), "filters": spec.get("filters")})  # fmt: skip
    return out


def _matching(
    runs: Sequence[dict[str, Any]], scenario: str, slippage: float
) -> dict[str, Any] | None:
    return next((r for r in runs if r.get("scenario") == scenario and abs((r.get("slippage") or 0) - slippage) < 1e-9), None)  # fmt: skip


def _in_sample_digest(digest: Any) -> dict[str, Any] | None:
    """The in-sample part of a run digest (``protocol``: {in_sample, out_of_sample}); anything else is dropped
    (fail closed: a digest of unknown scope may cover out-of-sample data)."""
    if isinstance(digest, dict) and isinstance(digest.get("in_sample"), str):
        return {"in_sample": digest["in_sample"]}
    return None


def trial_lessons(trials: Sequence[dict[str, Any]], *, dataset: str, is_end: int,
                  gate_scenarios: Sequence[str], slippage: float,
                  with_timeframe: bool = False, in_sample_digest_only: bool = False) -> dict[str, Any]:  # fmt: skip
    """In-sample diagnostics of each recorded trial. ``trials``: dicts with row, row_hash, version_id,
    strategy_id, family, spec, settings, result (the official trial JSON) and optionally
    ``reconstruction`` {row, row_hash, analysis_sha256, result} (a recorded analysis_reconstruction of
    that trial). Only ``in_sample`` blocks are read; a value neither source holds is reported as
    unavailable, never filled in. ``with_timeframe`` (format 2): each item names the timeframe of its rules
    (``max_bars`` and ``cooldown_bars`` count bars of THAT timeframe). ``in_sample_digest_only`` (format 2,
    v03.4.7 final verification): the run digest keeps its ``in_sample`` part only; the ``out_of_sample`` digest
    (a hash of the run's out-of-sample result) is an out-of-sample datum and never enters an in-sample snapshot."""
    items, excluded = [], []
    for t in trials:
        result = t["result"] or {}
        split = result.get("split") or {}
        ref = f"tl:{t['row']}"
        if result.get("dataset") != dataset or split.get("is_end") != is_end:
            excluded.append({"ref": ref, "reason": "another dataset or split: not comparable"})
            continue
        runs = [
            r
            for r in result.get("runs", [])
            if r.get("scenario") in gate_scenarios and (r.get("slippage") or 0) > 0
        ]
        base = _matching(runs, gate_scenarios[0], slippage)
        if base is None:
            excluded.append(
                {"ref": ref, "reason": f"no {gate_scenarios[0]} run at slippage {slippage}"}
            )
            continue
        isb = base.get("in_sample")
        if not isb or "net" not in isb or "trades" not in isb:
            excluded.append({"ref": ref, "reason": "the trial run has no in-sample block"})
            continue
        rec: dict[str, Any] | None = t.get("reconstruction")
        rec_is = None
        if rec is not None:
            rec_run = _matching((rec["result"] or {}).get("runs", []), gate_scenarios[0], slippage)
            cand = (rec_run or {}).get("in_sample") or {}
            # used only if it is the same evaluation (same in-sample net and trades as the official trial)
            if (
                cand
                and abs(cand.get("net_usd", math.inf) - isb["net"]) < 0.01
                and cand.get("trades") == isb["trades"]
            ):
                rec_is = cand
        official = (isb.get("series") or {}).get("costs")
        unavailable: dict[str, str] = {
            "holding_time": "in neither the official trial nor a recorded reconstruction"
        }
        if official is not None:
            costs = {
                k: float(official.get(k, 0.0)) for k in ("spread", "slippage", "commission", "swap")
            }
            cost_source = "official trial"
        elif rec_is is not None and rec is not None:
            costs = {
                "spread": float(rec_is["spread_cost_usd"]),
                "slippage": float(rec_is["slippage_cost_usd"]),
                "commission": float(rec_is.get("commission_usd", 0.0)),
                "swap": float(rec_is.get("swap_usd", 0.0)),
            }
            cost_source = f"recorded reconstruction row {rec['row'] if rec else '?'}"
        else:
            costs, cost_source = None, None
            unavailable["costs"] = "in neither the official trial nor a recorded reconstruction"
        gross = cost_total = None
        if costs is not None:
            cost_total = costs["spread"] + costs["slippage"] + costs["commission"] - costs["swap"]
            gross = isb["net"] + cost_total
        if rec_is is None:
            unavailable["buy_sell_split"] = unavailable["skipped_entries"] = (
                "no recorded reconstruction of this trial"
            )
        nets = [
            r["in_sample"]["net"] for r in runs if (r.get("in_sample") or {}).get("net") is not None
        ]
        pf = isb.get("profit_factor", rec_is.get("profit_factor") if rec_is else None)
        reasons = isb.get("reasons") or {}
        exits = sum(reasons.values())
        diag: dict[str, Any] = {
            "scenario": f"{base['scenario']} / slippage {base['slippage']:.2f}",
            "days": isb.get("days"),
            "trades": isb["trades"],
            "trades_per_day": _r(isb["trades"] / isb["days"], 2) if isb.get("days") else None,
            "net_usd": _r(isb["net"], 2),
            "expectancy_usd_per_trade": _r(isb.get("expectancy"), 3),
            "win_rate": _r(isb.get("win_rate")),
            "profit_factor": _r(pf),
            "max_drawdown": _r(isb.get("max_drawdown")),
            "exit_reason_share": {k: _share(v, exits) for k, v in sorted(reasons.items())},
            "net_usd_range_over_gate_runs": [_r(min(nets), 2), _r(max(nets), 2)],
        }
        if costs is not None and gross is not None and cost_total is not None:
            diag.update(
                {
                    "gross_before_costs_usd": _r(gross, 2),
                    "costs_usd": _r(cost_total, 2),
                    "costs_breakdown_usd": {k: _r(v, 2) for k, v in costs.items()},
                    "costs_source": cost_source,
                    "costs_to_gross": _r(cost_total / gross, 3) if gross > 0 else None,
                    "gross_expectancy_usd_per_trade": _r(gross / isb["trades"], 3)
                    if isb["trades"]
                    else None,
                }
            )
        if rec_is is not None:
            diag["buy_sell_trades"] = {"buy": rec_is.get("buy"), "sell": rec_is.get("sell")}
            diag["skipped_entries"] = dict(sorted((rec_is.get("skipped") or {}).items()))
        recon_ref = (
            None
            if rec is None or rec_is is None
            else {
                "row": rec["row"],
                "row_hash": rec["row_hash"],
                "analysis_sha256": rec.get("analysis_sha256"),
            }
        )
        items.append(
            {
                "ref": ref,
                "row": t["row"],
                "row_hash": t["row_hash"],
                "trial_sha256": (t.get("settings") or {}).get("trial_sha256"),
                "run_digest": _in_sample_digest(base.get("digest"))
                if in_sample_digest_only
                else base.get("digest"),
                "reconstruction": recon_ref,
                "version": t["version_id"][:12],
                "strategy_id": t["strategy_id"],
                "family": t.get("family"),
                "rules": _rules(t["spec"]),
                "in_sample": diag,
                "unavailable": unavailable,
                **({"timeframe": t["spec"].get("timeframe")} if with_timeframe else {}),
            }
        )
    return {
        "source": "official trial rows and recorded reconstructions, in_sample blocks only (out-of-sample results, "
        "verdicts, gates and DSR withheld)",
        "trials": items,
        "not_comparable": excluded,
        "structural_lessons": list(STRUCTURAL_LESSONS),
    }


# --------------------------------------------------------------------------- build
def build(export: mt5_export.Export, rule: str, *, server: str, template_version_id: str, spec: Any,
          profile_row: dict[str, Any], broker_costs_row: dict[str, Any] | None,
          trials: Sequence[dict[str, Any]], research_format: int = 1) -> dict[str, Any]:  # fmt: skip
    """The snapshot of the export's own bars (M5 in production). ``spec``: the template's StrategySpec
    (cost scenarios and slippage); ``profile_row``: {row, row_hash, result} of the frozen
    evidence_spread_profile; ``broker_costs_row``: {row, row_hash, settings} of evidence_broker_costs
    (commission) or None. ``research_format`` 1 (default: the v03.4.4 snapshot, byte for byte) or 2."""
    bars, sp, bounds = window(export, rule)
    return build_from_bars(bars[: sp.is_end], None, export=export, rule=rule, split_=sp, bounds=bounds,
                           next_bar_time=bars[sp.is_end].time, timeframe_minutes=export.timeframe_minutes,
                           timeframe=export.meta.get("timeframe"), server=server,
                           template_version_id=template_version_id, spec=spec, profile_row=profile_row,
                           broker_costs_row=broker_costs_row, trials=trials,
                           research_format=research_format)  # fmt: skip


def build_aggregated(export: mt5_export.Export, rule: str, target: str, *, server: str,
                     template_version_id: str, spec: Any, profile_row: dict[str, Any],
                     broker_costs_row: dict[str, Any] | None,
                     trials: Sequence[dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    """The snapshot of M15 / H1 bars DERIVED from the M5 export (``timeframes.aggregate``, not
    broker-verified). The protocol split is applied on the M5 bars FIRST (by M5 bar index); only the
    in-sample M5 bars ``[0, is_end)`` are aggregated, and a bucket straddling ``is_end`` is dropped.
    v03.4.7: always ``techi-market-research/2`` (the format-1 statistics had the LOW-5 defects on M15/H1)."""
    from maq_api.factory import timeframes

    m5, sp, bounds = window(export, rule)
    agg = timeframes.aggregate_export(export, rule, target, end=sp.is_end)
    if len(agg.bars) <= WARMUP_BARS:
        raise ResearchError(f"too few complete {target} buckets in the in-sample window")
    is_bars = [Bar(b.time, b.open, b.high, b.low, b.close) for b in agg.bars]
    return build_from_bars(is_bars, agg.provenance, export=export, rule=rule, split_=sp, bounds=bounds,
                           next_bar_time=m5[sp.is_end].time, timeframe_minutes=agg.minutes, timeframe=target,
                           server=server, template_version_id=template_version_id, spec=spec,
                           profile_row=profile_row, broker_costs_row=broker_costs_row, trials=trials,
                           research_format=2)  # fmt: skip


def build_from_bars(is_bars: Sequence[Bar], aggregation: dict[str, Any] | None, *, export: mt5_export.Export,
                    rule: str, split_: Split, bounds: dict[str, Any], next_bar_time: datetime,
                    timeframe_minutes: int, timeframe: str | None, server: str, template_version_id: str,
                    spec: Any, profile_row: dict[str, Any], broker_costs_row: dict[str, Any] | None,
                    trials: Sequence[dict[str, Any]], research_format: int = 1) -> dict[str, Any]:  # fmt: skip
    """The snapshot of in-sample bars ``is_bars`` (all strictly before the out-of-sample start).
    ``aggregation``: None for the export's own bars, else the ``techi-aggregate/1`` provenance of
    derived bars (stored in ``source.aggregation``; derived limitations are added). ``split_`` and
    ``bounds`` are the M5 protocol split of the export; ``next_bar_time`` is the time of the first
    out-of-sample M5 bar (to exclude a partial last day: its time only, never its prices)."""
    fr = frame(timeframe_minutes)
    if research_format not in FORMATS:
        raise ResearchError(f"unknown market-research format {research_format}")
    if aggregation is not None and research_format != 2:
        raise ResearchError("a derived (M15/H1) snapshot is techi-market-research/2 only")
    v2 = research_format == 2
    fmt, builder = FORMATS[research_format]
    if not is_bars or is_bars[-1].time >= next_bar_time:
        raise ResearchError("the bars must end before the out-of-sample window")
    closes = [b.close for b in is_bars]
    ema20, ema50 = ind.ema(closes, 20), ind.ema(closes, 50)
    rsi14 = ind.rsi(closes, 14)
    atr14 = ind.atr([b.high for b in is_bars], [b.low for b in is_bars], closes, 14)
    days = _complete_days(is_bars, next_bar_time)
    atr_by_time = {b.time: a for b, a in zip(is_bars, atr14, strict=True) if a is not None}
    day_regime = _day_vol_regimes(days, atr_by_time)
    buckets = [session_bucket(b.time) for b in is_bars]
    es = spec.costs.execution_spread
    if es is None or not es.gate_scenarios:
        raise ResearchError("the template has no execution-spread gate scenarios")
    scenarios = [s for s in es.scenarios if s.name in es.gate_scenarios]
    slippages = [s for s in (spec.costs.slippage_scenarios or []) if s > 0]
    if not slippages:
        raise ResearchError("the template has no non-zero slippage scenario")
    commission = float(
        ((broker_costs_row or {}).get("settings") or {}).get("commission_per_lot_round_trip") or 0.0
    )
    costs = _Costs(
        profile_row["result"],
        scenarios,
        rule,
        commission,
        float(export.meta.get("contract_size") or 0.0),
    )
    gate = list(es.gate_scenarios)
    result = profile_row["result"]
    derived: dict[str, Any] = {}
    if aggregation is not None:  # derived bars: their own first/last bar, the M5 protocol kept
        derived = {"source_timeframe": export.meta.get("timeframe"), "aggregation": aggregation,
                   "is_first_bar_utc": is_bars[0].time.isoformat(),
                   "is_last_bar_utc": is_bars[-1].time.isoformat(),
                   "m5_is_first_bar_utc": bounds["is_first_bar_utc"],
                   "m5_is_last_bar_utc": bounds["is_last_bar_utc"]}  # fmt: skip
    snapshot = {
        "format": fmt, "builder": builder, "window": WINDOW,
        "source": {
            "dataset_sha256": export.sha256, "instrument": export.meta.get("symbol"), "timeframe": timeframe,
            "server": server, "rule": rule, "template_version_id": template_version_id, **bounds,
            "is_bars": len(is_bars), "warmup_bars": WARMUP_BARS, "complete_days": len(days),
            "excluded_days": "the first UTC day and a last UTC day continued in the out-of-sample window (partial days)",
            "cost_profile": {"row": profile_row["row"], "row_hash": profile_row["row_hash"],
                             "profile_sha256": result.get("profile_sha256"), "label": "modeled",
                             "provenance": "frozen evidence_spread_profile (C-16): quotes recorded in November 2026, "
                                           "inside the protected hold-out window; spread by hour only, no prices"},
            "broker_costs": None if broker_costs_row is None else {"row": broker_costs_row["row"], "row_hash": broker_costs_row["row_hash"],
                                                                   "commission_per_lot_round_trip": commission},
            "gate_scenarios": gate, "slippage_scenarios": slippages,
            "trial_rows": sorted([{"row": t["row"], "row_hash": t["row_hash"]} for t in trials], key=lambda x: x["row"]),
            **derived,
        },
        "sections": {
            "dataset_statistics": _dataset_statistics(is_bars, days, ema20, ema50, rsi14, atr14, fr),
            "market_regimes": _market_regimes(is_bars, ema20, ema50, atr14, day_regime, fr),
            "sessions": _sessions(is_bars, atr14, buckets, days, fr),
            "volatility": _volatility(is_bars, atr14, buckets, days, fr, fixed=v2),
            "cost_efficiency": _cost_efficiency(is_bars, atr14, buckets, costs, gate, slippages, fr.step,
                                                statistics.median(closes)),
            "horizons": _horizons(is_bars, atr14, buckets, day_regime, ema20, ema50, costs, gate[0], slippages[0], fr),
            "trial_lessons": trial_lessons(trials, dataset=export.sha256, is_end=split_.is_end, gate_scenarios=gate,
                                           slippage=slippages[0], with_timeframe=v2, in_sample_digest_only=v2),
        },
        "limitations": list(LIMITATIONS) + (list(DERIVED_LIMITATIONS) if aggregation is not None else [])
                       + (list(V2_LIMITATIONS) if v2 else []),
    }  # fmt: skip
    if v2:
        snapshot["sections"]["directional_balance"] = _directional_balance(  # type: ignore[index]
            is_bars, atr14, days, costs, gate, slippages, fr
        )
    out: dict[str, Any] = canonical(snapshot)
    return out


def snapshot_timeframe(snapshot: dict[str, Any]) -> str | None:
    """The bar timeframe a snapshot describes, in the spec's notation (``M5``, ``M15``, ``H1``)."""
    tf = snapshot["source"].get("timeframe")
    return None if tf is None else str(tf).removeprefix("PERIOD_")


def research_context(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The pre-registration's ``research_context`` for this snapshot: the protocol boundaries stay as in
    every research context; the seven statistics are the in-sample ones (window ``is_only``)."""
    s = snapshot["source"]
    return {"format": "techi-research-context/1", "dataset": s["dataset_sha256"], "rule": s["rule"],
            "holdout_from_utc": s["holdout_from_utc"], "holdout_to_utc": s["holdout_to_utc"],
            "last_bar_used_utc": s["last_bar_before_holdout_utc"], "bars_used": s["oos_end_index"],
            "window": WINDOW, "oos_from_utc": s["oos_from_utc"], "statistics_bars": s["is_bars"],
            "statistics_last_bar_utc": s["is_last_bar_utc"],
            "statistics": snapshot["sections"]["dataset_statistics"]}  # fmt: skip


SECTION_PRIORITY = (
    "cost_efficiency",
    "trial_lessons",
    "market_regimes",
    "sessions",
    "volatility",
    "horizons",
)
# format 2: directional_balance right after the costs (it carries the bias disclosure)
SECTION_PRIORITY_V2 = (
    "cost_efficiency",
    "directional_balance",
    "trial_lessons",
    "market_regimes",
    "sessions",
    "volatility",
    "horizons",
)


def research_format(snapshot: dict[str, Any]) -> int:
    """1 or 2 (``techi-market-research/<n>``); anything else is refused."""
    for n, (fmt, _builder) in FORMATS.items():
        if snapshot.get("format") == fmt:
            return n
    raise ResearchError(f"unknown market-research format {snapshot.get('format')!r}")


def derived(snapshot: dict[str, Any]) -> bool:
    """True for a snapshot of M15/H1 bars derived from M5 (not broker-verified)."""
    return snapshot["source"].get("aggregation") is not None


def generator_view(snapshot: dict[str, Any], budget_bytes: int, size: Callable[[Any], int] | None = None
                   ) -> tuple[dict[str, Any], list[str]]:  # fmt: skip
    """The market-research block for the generator: provenance, conventions and limitations always; the
    sections in ``SECTION_PRIORITY`` order, each whole or not at all (never a cut JSON or a partial
    table) while the block fits ``budget_bytes`` (raw JSON, or as ``size`` measures it). Returns (block, omitted
    section names)."""
    s = snapshot["source"]
    block: dict[str, Any] = {
        "snapshot_format": snapshot["format"], "window": snapshot["window"],
        "in_sample_utc": [s["is_first_bar_utc"], s["is_last_bar_utc"]], "bars": s["is_bars"],
        "dataset_sha256": s["dataset_sha256"], "timeframe": s["timeframe"],
        "cost_profile": s["cost_profile"], "limitations": snapshot["limitations"], "sections": {},
        "omitted_sections": [],
    }  # fmt: skip
    priority: tuple[str, ...] = SECTION_PRIORITY
    if research_format(snapshot) == 2:  # v03.4.7: format 1 views are unchanged
        priority = SECTION_PRIORITY_V2
        agg = s.get("aggregation")
        block["bars_basis"] = (
            {"derived": True, "source_timeframe": "M5", "method": agg["method"], "label": agg["label"],
             "broker_verified": False, "bars_sha256": agg["bars_sha256"], "not_claimed": agg["not_claimed"]}
            if agg is not None else {"derived": False, "broker_verified": True,
                                     "basis": "the registered MT5 export's own bars"})  # fmt: skip
    omitted: list[str] = []
    for i, name in enumerate(priority):
        # measured with every not-yet-decided section listed as omitted: the final block is never larger
        trial = {**block, "sections": {**block["sections"], name: snapshot["sections"][name]},
                 "omitted_sections": [*omitted, *priority[i + 1:]]}  # fmt: skip
        found = size(trial) if size else len(json.dumps(trial, sort_keys=True, separators=(",", ":")).encode())
        if found <= budget_bytes:
            block = {**trial, "omitted_sections": []}
        else:
            omitted.append(name)
    block["omitted_sections"] = omitted
    return block, omitted


# --------------------------------------------------------------------------- records (R-2)
def gather(session: Any, *, template_version_id: str, server: str, program: str,
           include_family: bool = False) -> dict[str, Any]:  # fmt: skip
    """The recorded inputs of a snapshot: the template, its server's time-zone rule, frozen cost
    profile and broker costs, and the program's recorded backtest trials (whole rows). ``include_family``
    (format 2, v03.4.7): the trials of every program of the family (``campaign.PROGRAM_FAMILIES``; an M15
    snapshot learns from the M5 trials, each lesson labelled with its rules' timeframe)."""
    from sqlalchemy import select

    from maq_api.db.models import FactoryCandidate, FactoryStrategyVersion, FactoryTrial
    from maq_api.factory import campaign as campaigns
    from maq_api.factory import evidence
    from maq_api.factory.spec import load

    tpl = session.get(FactoryStrategyVersion, template_version_id)
    if tpl is None or tpl.strategy_id != program:
        raise ResearchError("the template version is not a registered version of the program")
    status = evidence.status(session, tpl.id, server)
    if not status["backtest_ready"] or status["timezone"].get("status") != "TIMEZONE_VERIFIED":
        raise ResearchError(
            "the template is not backtest-ready (time zone, costs, profile) on the server"
        )
    profile = evidence.latest_spread_profile(session, tpl.id, server)
    if profile is None:
        raise ResearchError("no PASS cost profile of the server")
    costs = next((t for t in session.scalars(select(FactoryTrial).where(
        FactoryTrial.strategy_version_id == tpl.id, FactoryTrial.kind == "evidence_broker_costs",
        FactoryTrial.verdict == "RECORDED").order_by(FactoryTrial.id.desc()))
        if evidence.trial_server(session, t) == server), None)  # fmt: skip
    ids = (campaigns.family_versions if include_family else campaigns.program_versions)(
        session, program
    )
    families = {c.spec_sha256: (c.research or {}).get("family")
                for c in session.scalars(select(FactoryCandidate).where(FactoryCandidate.status == "accepted"))}  # fmt: skip
    recons = list(session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.ANALYSIS_KIND)
                                  .order_by(FactoryTrial.id)))  # fmt: skip
    trials = []
    for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND)
                             .order_by(FactoryTrial.id)):  # fmt: skip
        if t.strategy_version_id not in ids:
            continue
        version = session.get(FactoryStrategyVersion, t.strategy_version_id)
        rec = next((r for r in recons if (r.settings or {}).get("trial_row") == t.id), None)
        trials.append({"row": t.id, "row_hash": t.row_hash, "version_id": t.strategy_version_id,
                       "reconstruction": None if rec is None else {"row": rec.id, "row_hash": rec.row_hash,
                                                                   "analysis_sha256": (rec.settings or {}).get("analysis_sha256"),
                                                                   "result": rec.result},
                       "strategy_id": version.strategy_id if version else None,
                       "family": families.get(t.strategy_version_id), "spec": version.spec if version else {},
                       "settings": t.settings, "result": t.result})  # fmt: skip
    return {"rule": status["timezone"]["rule"], "spec": load(tpl.spec),
            "profile_row": {"row": profile.id, "row_hash": profile.row_hash, "result": profile.result},
            "broker_costs_row": None if costs is None else {"row": costs.id, "row_hash": costs.row_hash,
                                                            "settings": costs.settings},
            "trials": trials}  # fmt: skip


def find(session: Any, snapshot_sha256: str) -> Any:
    from sqlalchemy import select

    from maq_api.db.models import FactoryTrial

    return next((t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == KIND))
                 if (t.settings or {}).get("snapshot_sha256") == snapshot_sha256), None)  # fmt: skip


def load_verified(session: Any, snapshot_sha256: str) -> tuple[Any, dict[str, Any]]:
    """The recorded snapshot row, after recomputing its identity from the stored content."""
    row = find(session, snapshot_sha256)
    if row is None:
        raise ResearchError(f"no recorded market-research snapshot {snapshot_sha256[:12]}")
    if row.verdict != VERDICT or sha256(row.result or {}) != snapshot_sha256:
        raise ResearchError("the recorded market-research snapshot does not match its sha256")
    return row, row.result


def record(
    session: Any, snapshot: dict[str, Any], *, template_version_id: str, operator: str | None
) -> Any:
    """Append the snapshot once (``evidence_market_research``; never a backtest run, so N is unchanged)."""
    from maq_api.factory import evidence

    digest = sha256(snapshot)
    if find(session, digest) is not None:
        raise ResearchError(f"this market-research snapshot is already recorded ({digest[:12]})")
    chain = evidence.verify_chain(session)
    if not chain["ok"]:
        raise ResearchError(
            f"the factory_trials chain is broken at row {chain['first_bad']}: nothing recorded"
        )
    src = snapshot["source"]
    settings = {"snapshot_sha256": digest, "format": snapshot["format"], "builder": snapshot["builder"],
                "window": snapshot["window"], "server": src["server"], "rule": src["rule"],
                "is_first_bar_utc": src["is_first_bar_utc"], "is_last_bar_utc": src["is_last_bar_utc"],
                "is_bars": src["is_bars"], "cost_profile_row": src["cost_profile"]["row"],
                "trial_rows": [t["row"] for t in src["trial_rows"]], "recorded_by": operator}  # fmt: skip
    return evidence.append_trial(session, version_id=template_version_id, dataset_id=src["dataset_sha256"],
                                 kind=KIND, settings=settings, result=snapshot, verdict=VERDICT)  # fmt: skip
