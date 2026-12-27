"""Strategy Factory SF-2B: the intraday bar engine for ``techi-strategy/1`` (SF-XAU-M5-MOM-001 v0.2).

Pure and deterministic: the same bars, specification and costs give the same trades, byte for
byte. Point in time: a decision at the close of bar t reads bars 0..t only; the hourly spread
statistics (stress, rollover hours, spread gate) read the bars of the 28 days *before* t only.
Results carry ``label = modeled_spread`` (the bar's own spread is an approximation).

Execution, as decided in v0.2 (C-08..C-16):
* signal on the close of t; entry at the open of t+1: BUY at ask = open + spread, SELL at bid =
  open; slippage adverse on every fill except a target (a limit);
* SL / TP from the entry fill with ATR of bar t; BUY exits trigger on the bid (bar low/high),
  SELL exits on the ask (bid + the bar's spread); both inside one bar: stop first;
* a gap through a level fills at the bar open (the first executable price), never at the level;
  a target gap fills at the target price;
* time exit at the open of bar entry + max_bars; cooldown after any exit; one position; an
  opposite signal is ignored; entries per UTC day and the daily loss (realised + unrealised)
  block new entries only;
* size = risk x balance / (stop distance x value per price unit and lot + commission per lot),
  floored to the volume step; below the minimum volume: no trade.

SF-2C (v0.3, ``costs.execution_spread``): with a ``SpreadModel`` the fill pays the frozen
profile of the server and account type at the fill instant (server clock by the recorded D-SF-9
rule), never the fill bar's own spread column (the broker-reported bar spread field MqlRates.spread: known only
after the bar, not a tick-level spread and not an observed execution cost; equality with the bar's minimum tick spread
was observed only on an IC Markets 2024-2025 sample, "techi-bar-spread/2", and is unverified for 2018-2021);
inside the windows around the daily break every scenario pays at least the window's p95; an
hour missing from the profile pays the larger p95 of its nearest neighbours (counted in
``skipped["missing_bucket_fills"]``). Swap is charged at server midnight by the same rule; the
margin check uses a conservative leverage. Results carry ``modeled_execution_spread``.

External historical data (A6 / B4, ``techi-research-costs/2``): a ``SpreadModel`` of kind
``session_bucket`` is built from a registered ``techi-cost-profile/3`` (``from_session_buckets``: the
modeled spread of the exclusive session bucket of the fill instant, times the scenario multiplier).
With ``reject_unsupported_gaps`` the run never fabricates a price across missing data: a stretch of
missing bars of at least ``UNSUPPORTED_GAP_MINUTES`` of open market time (the CME daily break
17:00-18:00 America/New_York and the weekend closure Friday 17:00 -> Sunday 18:00 New York are
closed time) is an UNSUPPORTED gap. A pending entry whose fill bar lies after such a gap is dropped
(``skipped["gap_blocked_entries"]``); a position still open when such a gap starts rejects the whole
simulation (``GapRejected``): no exit is ever filled at a price that does not exist, and no trade is
silently voided. Without the flag (every ``techi-research-costs/1`` job) nothing changes. ``holiday_closures``
(``research_engine.holidays``, ``techi-xau-holiday-closures/1``: a broker's DOCUMENTED holiday closures, passed by the
runner only for that broker's exports) are closed time too, exactly like the weekend: a position held across one is
priced at the reopening bar (a stop the open gaps through fills at that open). An undocumented gap is unchanged.

``techi-strategy/2`` hooks (agent B's ``maq_api.factory.primitives``, imported lazily and only when a
specification uses them, so v1 results and digests are unchanged): indicator kinds outside
``V1_KINDS`` (or on a higher timeframe) delegate to ``primitives.compute_indicator``;
``filters.time_window`` blocks entries while closed (``primitives.time_window_open`` at the fill
instant); ``exits.at_time`` exits at the open of the first bar at which ``primitives.at_time_exit_due``
holds; ``exits.stop_level`` / ``take_profit_r`` / ``min_stop_distance`` / ``max_stop_distance`` take the
stop and target from ``primitives.bracket`` at the fill (signal-bar values): a trade outside the floor
or cap, or with its stop on the wrong side, is SKIPPED (counted in ``skipped`` under the reason) and
never resized; ``entries[].once_per`` allows one entry per side and leg anchor
(``primitives.leg_anchors`` at the signal bar; the anchor is used only when a trade is opened; a
signal without an anchor is skipped as ``once_per_no_anchor``).

Gap policy ``source_minutes/1`` (WA-1 design R, AQ #29; operator approval 2026-12-08; ``run(gap_policy=...)``, set by
the runner only for a job whose spec carries ``gap_policy``; absent = everything above, byte for byte):

* bars may include PARTIAL buckets (``Bar.partial``, ``Bar.source`` = the M5 source bars present; built by
  ``techi-aggregate/2``). A partial bucket is never a signal bar: indicators (the bracket ATR included), the decision,
  ``history()`` (trailing spreads, the last Friday close), the benchmark context and entry fills read the COMPLETE
  bars only, so their values equal the ``techi-aggregate/1`` run's. Entries keep the legacy behaviour: a pending
  entry fills only at the open of the complete bar right after its signal bar; a partial bucket in between DROPS it
  (``skipped["partial_bucket_blocked"]``), never a late fill; ``max_bars`` and ``cooldown_bars`` count complete bars;
  ``exits.at_time`` is evaluated at complete bar opens only (inside a partial bucket it defers to the next complete
  bar, as with ``techi-aggregate/1``).
* data gaps are measured on the SOURCE timeline (``source_holes``: the source bars of a partial bucket, the implied
  ``source_minutes`` grid of a complete bar; the same closed intervals, holidays and threshold). Aggregation-dropped
  minutes are never gated.
* a position open across a partial bucket is evaluated on each of its source bars in order with the same rules (gap
  through a level first, stop first inside a bar; a SELL on the ask = bid + the spread at the source bar's time).
* across truly missing open-market source minutes below the threshold, bound (d): from the last known close C0 to the
  next source open O1 (the trigger side: bid for a BUY, ask for a SELL), if [min(C0, O1), max(C0, O1)] holds the stop
  the position exits at worse(stop, O1) with the adverse slippage of every stop fill (reason
  ``stop_gap_missing_data``); a target is credited only when O1 is beyond it (filled at the target) or on observed
  bars; nothing is ever interpolated. Because the position survived the bar of C0, C0 lies on the safe side of the
  stop, so the containment test holds exactly when O1 is at or through the stop and the price equals the ``stop_gap``
  fill (O1 -/+ slippage): on native M5 data (no partial bucket) the change is a label only (``stop_gap`` ->
  ``stop_gap_missing_data``) after missing open-market minutes. An unsupported gap (>= ``UNSUPPORTED_GAP_MINUTES``
  source minutes) is unchanged: ``GapRejected`` with a position open, the pending entry dropped.

``techi-strategy/3`` (WS-B1; Python research engine only, never native; ``maq_api.factory.indicators_ext`` imported
lazily and only when a specification uses a /3 kind, so /1 and /2 results and digests are unchanged):

* indicators ``stdev`` / ``bollinger`` / ``zscore`` / ``adx`` / ``plus_di`` / ``minus_di`` / ``session_high`` /
  ``session_low`` / ``prev_day_high`` / ``prev_day_low`` / ``retest`` (formulas and warm-up in ``indicators_ext``);
  condition ops ``cross_above`` / ``cross_below``: left_p <= right_p and left_t > right_t (resp. >= / <) where p is the
  previous COMPLETE bar; False while any of the four values is undefined.
* exits, all evaluated on CLOSED bars; the protective stop stays mandatory and the stop-first rule on an ambiguous bar
  applies to the CURRENT stop:
  - ``trailing_atr``: at the close of every complete bar of the position (the entry bar included) the best favourable
    price since the entry (bid high for a buy; ask low = low + the fill spread of the bar for a sell) gives the
    candidate stop extreme -/+ multiple x ``exits.atr`` of that bar; with ``activation_atr`` only once the favourable
    excursion from the fill reached activation_atr x the SIGNAL bar's ATR. The stop only tightens and the new stop
    applies from the NEXT bar (gap through it: the open, as for any stop).
  - ``breakeven``: once the favourable excursion reached trigger_atr x the signal bar's ATR (at a bar close), the stop
    moves to the fill +/- offset_atr x that ATR (in the trade's favour) from the next bar; only tightens. With both,
    the tightest wins. A stop exit after a move is labelled ``trailing_stop`` / ``breakeven_stop`` (``_gap``,
    ``_gap_missing_data`` suffixes as for the initial stop); ``Trade.stop`` stays the INITIAL stop (the 1 R of the
    trade).
  - ``exit_when``: all the side's conditions true at the close of a complete bar of the position -> exit at the open
    of the next bar (``indicator_exit``; the exit-side price with the adverse slippage of a market exit). Under the gap
    policy ``source_minutes/1`` a next bar that is a partial bucket fills at its first source bar's open.
  - ``session_exit``: at the open of the first COMPLETE bar after the entry bar whose open instant lies outside the
    window (``session_exit``, the same fill as a time exit; inside a partial bucket it defers to the next complete
    bar, like ``exits.at_time``).
  - several exits at one open: max_bars, at_time, session_exit, then indicator_exit (all fill at that open; only the
    label differs), then the stop / target inside the bar.
* costs: no new cost; every fill pays the spread model, slippage and commission of the run. Swap as before.
* NO partial exits: position accounting stays single-lot (one entry fill, one exit fill per trade).

This module never reads a database, a broker or a file: SF-2B runs on synthetic data only.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import statistics
from collections import Counter, deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo

from maq_api.factory import indicators as ind
from maq_api.factory import timezone as tz
from maq_api.factory.spec import (
    Condition,
    Scaled,
    SessionRolloverFilter,
    SpreadScenario,
    StrategySpec,
)

LABEL = "modeled_spread"
EXECUTION_LABEL = "modeled_execution_spread"
PRICE_FIELDS = ("open", "high", "low", "close")
#: the indicator kinds of techi-strategy/1 handled here; any other kind is delegated (techi-strategy/2)
V1_KINDS: Final = frozenset({"atr", "ema", "rsi", "sma", "highest", "lowest"})
SESSION_BUCKET: Final = "session_bucket"
#: WA-1 design R (``maq_api.research.jobs.GAP_POLICY_CURRENT``): gaps on the source timeline, partial buckets exits only
GAP_POLICY_SOURCE: Final = "source_minutes/1"
#: the exit reason of bound (d): a stop crossed between the last known close and the next source open across
#: missing (open-market) source minutes below the unsupported-gap threshold
MISSING_DATA_STOP: Final = "stop_gap_missing_data"


@dataclass(frozen=True)
class Bar:
    time: datetime  # UTC, the bar's open time
    open: float  # bid
    high: float
    low: float
    close: float
    spread: float  # price units (MT5 bar spread x point)
    #: gap policy source_minutes/1: a PARTIAL bucket (techi-aggregate/2): never a signal bar, read for exits only
    partial: bool = False
    #: the source bars present in a partial bucket (in time order); None for a complete or native bar
    source: tuple[Bar, ...] | None = None


@dataclass(frozen=True)
class Contract:
    tick_size: float
    tick_value: float
    volume_min: float
    volume_step: float
    point: float
    contract_size: float = 0.0  # units per lot (gold: 100 oz); 0 = no margin check possible

    @property
    def value_per_price(self) -> float:
        """Money per 1.0 price move and 1 lot."""
        return self.tick_value / self.tick_size


@dataclass(frozen=True)
class SpreadModel:
    """The execution spread of one server and account type (SF-2C): a frozen profile table."""

    rule: str  # the server's recorded time-zone rule (D-SF-9)
    scenario: str
    kind: str  # bucket_p50 | bucket_p95 | flat
    value: float | None  # flat only
    hours: dict[int, tuple[float, float]]  # server hour -> (p50, p95)
    pre_break: tuple[int, int, float]  # [from, to) minute of the server day, the window p95
    post_open: tuple[int, int, float]
    close_minute: int  # the daily break (server clock; New York clock for session buckets)
    open_minute: int
    profile_sha256: str
    # session_bucket kind only: the exclusive session bucket (market_research.session_bucket) -> price units
    sessions: dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_profile(cls, profile: dict[str, Any], profile_sha256: str, scenario: SpreadScenario,
                     rule: str) -> SpreadModel:  # fmt: skip
        """From a recorded ``evidence_spread_profile`` result (``spread_profile.build``)."""
        brk, win = profile["break"], profile["windows"]
        close, open_ = int(brk["close_minute"]), int(brk["open_minute"])
        pre, post = win["pre_break"], win["post_open"]
        return cls(rule=rule, scenario=scenario.name, kind=scenario.rule, value=scenario.value,
                   hours={int(h): (float(v["p50"]), float(v["p95"])) for h, v in profile["hours"].items()},
                   pre_break=(close - int(pre["window_minutes"]), close, float(pre["p95"])),
                   post_open=(open_, open_ + int(post["window_minutes"]), float(post["p95"])),
                   close_minute=close, open_minute=open_, profile_sha256=profile_sha256)  # fmt: skip

    @classmethod
    def from_session_buckets(cls, buckets_points: dict[str, float], *, point: float, multiplier: float,
                             scenario: str, rule: str, profile_sha256: str) -> SpreadModel:  # fmt: skip
        """From the ``spread_by_session`` of a registered ``techi-cost-profile/3`` (points, every bucket given):
        the fill pays the bucket of its UTC instant x the scenario's ``spread_multiplier``. Never a bar column."""
        from maq_api.factory.market_research import BUCKETS

        if set(buckets_points) != set(BUCKETS):
            raise ValueError(
                f"a session spread model needs exactly the buckets {', '.join(BUCKETS)}"
            )
        if not (point > 0 and multiplier >= 1):
            raise ValueError(
                "point > 0 and a spread multiplier >= 1 (a stress never lowers a cost)"
            )
        sessions = {
            b: float(buckets_points[b]) * point * multiplier for b in sorted(buckets_points)
        }
        if any(not (v > 0) or math.isinf(v) for v in sessions.values()):
            raise ValueError("every session spread is a positive number")
        return cls(rule=rule, scenario=scenario, kind=SESSION_BUCKET, value=None, hours={},
                   pre_break=(0, 0, 0.0), post_open=(0, 0, 0.0), close_minute=17 * 60, open_minute=18 * 60,
                   profile_sha256=profile_sha256, sessions=sessions)  # fmt: skip

    def _hour(self, hour: int) -> tuple[tuple[float, float], bool]:
        if hour in self.hours:
            return self.hours[hour], False
        for k in range(1, 13):  # the nearest neighbours, the larger p95 of both sides
            near = [self.hours[h % 24] for h in (hour - k, hour + k) if h % 24 in self.hours]
            if near:
                worst = max(x[1] for x in near)
                return (worst, worst), True
        raise ValueError("an empty spread profile")

    def at(self, utc: datetime) -> tuple[float, bool]:
        """(spread in price units, True when the hour was missing from the profile)."""
        if self.kind == SESSION_BUCKET:
            from maq_api.factory.market_research import session_bucket

            return self.sessions[session_bucket(utc)], False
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
        for lo, hi, window_p95 in (self.pre_break, self.post_open):
            if lo <= minute < hi:
                value = max(value, window_p95)
        return value, flagged

    def in_session_block(self, utc: datetime, before_break: int, after_open: int) -> bool:
        if self.kind == SESSION_BUCKET:  # the CME daily break on the New York clock (17:00-18:00)
            ny = utc.astimezone(NEW_YORK)
            minute = ny.hour * 60 + ny.minute
            return self.close_minute - before_break <= minute < self.open_minute + after_open
        server = tz.to_server(self.rule, utc)
        minute = server.hour * 60 + server.minute
        return self.close_minute - before_break <= minute or minute < self.open_minute + after_open


@dataclass(frozen=True)
class Costs:
    slippage: float = 0.0  # price units, adverse, per fill
    commission_per_lot: float = 0.0  # round trip
    spread_mode: str = "bar"  # "bar" | "hour_p95": max(bar spread, the hour's trailing p95)
    swap_long_points: float = 0.0
    swap_short_points: float = 0.0
    rollover_utc: time | None = None  # when the broker charges swap (needs the verified time zone)
    triple_swap_weekday: int = 2  # Monday = 0
    # SF-2C
    spread_model: SpreadModel | None = None  # the fill spread (v0.3); None = the legacy bar spread
    timezone_rule: str | None = None  # swap at server midnight by this rule (replaces rollover_utc)
    margin_leverage: float | None = None  # conservative margin check (e.g. the HMR 1:200)
    # OD-55: True = the recorded results' rule (every server midnight, 9 nights a week); False = 7 nights a week
    swap_weekend_nights: bool = True


# --------------------------------------------------------------------------- data gaps
NEW_YORK: Final = ZoneInfo("America/New_York")
#: a stretch of missing bars with at least this much OPEN market time is an unsupported gap
UNSUPPORTED_GAP_MINUTES: Final = 30
#: closed market time (America/New_York clock): the CME metals daily break Monday-Thursday ...
DAILY_BREAK_NY: Final = (time(17, 0), time(18, 0))
#: ... and the weekend closure Friday 17:00 -> Sunday 18:00
WEEKEND_CLOSE_NY: Final = (4, time(17, 0))
WEEKEND_OPEN_NY: Final = (6, time(18, 0))


#: the techi-strategy/2 elements this engine implements (``StrategySpec.v2_features`` names); a version that uses
#: any other (future) element is refused, never ignored
SUPPORTED_V2_PREFIXES: Final = ("indicators.", "filters.time_window", "exits.at_time", "exits.stop_level",
                                 "exits.take_profit_r", "exits.min_stop_distance", "exits.max_stop_distance",
                                 "entries.", "entry_conflict")  # fmt: skip
#: the exit elements that make the engine take the stop and target from ``primitives.bracket``
BRACKET_FIELDS: Final = ("stop_level", "take_profit_r", "min_stop_distance", "max_stop_distance")


#: the techi-strategy/3 elements this engine implements (``StrategySpec.v3_features`` names)
SUPPORTED_V3_PREFIXES: Final = ("indicators.", "entries.", "exits.trailing_atr", "exits.breakeven", "exits.exit_when",
                                 "exits.session_exit")  # fmt: skip
#: the techi-strategy/3 indicator kinds (computed by ``maq_api.factory.indicators_ext``)
V3_KINDS: Final = frozenset({"stdev", "bollinger", "zscore", "adx", "plus_di", "minus_di", "session_high",
                             "session_low", "prev_day_high", "prev_day_low", "retest"})  # fmt: skip
CROSS_OPS: Final = ("cross_above", "cross_below")
#: the techi-strategy/4 elements this engine implements (``StrategySpec.v4_features`` names): causal regime features
SUPPORTED_V4_PREFIXES: Final = ("indicators.", "min_history_bars")


class UnsupportedFeature(ValueError):
    """A techi-strategy/2 or /3 element this engine does not implement: refused, never ignored."""


def check_supported(spec: Any) -> None:
    features = getattr(spec, "v2_features", None)
    used = list(features()) if callable(features) else []
    missing = [f for f in used if not f.startswith(SUPPORTED_V2_PREFIXES)]
    v3 = getattr(spec, "v3_features", None)
    missing += [f for f in (list(v3()) if callable(v3) else []) if not f.startswith(SUPPORTED_V3_PREFIXES)]
    v4 = getattr(spec, "v4_features", None)
    missing += [f for f in (list(v4()) if callable(v4) else []) if not f.startswith(SUPPORTED_V4_PREFIXES)]
    if missing:
        raise UnsupportedFeature(f"not implemented by this engine: {', '.join(missing)}")


class GapRejected(ValueError):
    """A position was open when an unsupported gap started: the simulation is rejected (no price exists to exit)."""

    def __init__(self, before: datetime, after: datetime, open_minutes: float) -> None:
        super().__init__(f"a position is open across an unsupported data gap {before.isoformat()} -> "
                         f"{after.isoformat()} ({open_minutes:.0f} open-market minutes missing)")  # fmt: skip
        self.before, self.after, self.open_minutes = before, after, open_minutes


def _closed_intervals(lo: datetime, hi: datetime,
                      holidays: Sequence[tuple[datetime, datetime]] = ()) -> list[tuple[datetime, datetime]]:  # fmt: skip
    """The closed-market intervals (UTC) of every New York day that touches ``[lo, hi)``, plus the documented
    ``holidays`` that touch it, merged (an overlap is never counted twice)."""
    out: list[tuple[datetime, datetime]] = []
    day, last = lo.astimezone(NEW_YORK).date() - timedelta(days=1), hi.astimezone(NEW_YORK).date()
    midnight = time(0, 0)
    while day <= last:
        wd, nxt = day.weekday(), day + timedelta(days=1)
        if wd < WEEKEND_CLOSE_NY[0]:
            spans = [(day, DAILY_BREAK_NY[0], day, DAILY_BREAK_NY[1])]
        elif wd == WEEKEND_CLOSE_NY[0]:
            spans = [(day, WEEKEND_CLOSE_NY[1], nxt, midnight)]
        elif wd < WEEKEND_OPEN_NY[0]:
            spans = [(day, midnight, nxt, midnight)]
        else:
            spans = [(day, midnight, day, WEEKEND_OPEN_NY[1])]
        for d0, t0, d1, t1 in spans:
            out.append((datetime.combine(d0, t0, tzinfo=NEW_YORK).astimezone(UTC),
                        datetime.combine(d1, t1, tzinfo=NEW_YORK).astimezone(UTC)))  # fmt: skip
        day = nxt
    if not holidays:
        return out
    merged: list[tuple[datetime, datetime]] = []
    for a, b in sorted([*out, *((a, b) for a, b in holidays if a < hi and lo < b)]):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


class Market(Protocol):
    """Another instrument than gold (``research_engine.market.Market``): the three things the engine holds as constants
    for gold. None everywhere = gold, byte for byte."""

    def rate(self, when: datetime) -> float: ...  # account currency per unit of the profit currency

    def swap(self, side: str, volume: float, opened: datetime, closed: datetime) -> float: ...

    def closed(self, lo: datetime, hi: datetime) -> list[tuple[datetime, datetime]]: ...


def missing_open_minutes(previous_open: datetime, current_open: datetime, step: timedelta,
                         holidays: Sequence[tuple[datetime, datetime]] = (), market: Market | None = None) -> float:  # fmt: skip
    """Open-market minutes without a bar between two consecutive bars (closed market time excluded)."""
    lo, hi = previous_open + step, current_open
    if hi <= lo:
        return 0.0
    shut = _closed_intervals(lo, hi, holidays) if market is None else market.closed(lo, hi)
    closed = sum(((min(hi, b) - max(lo, a)) for a, b in shut if a < hi and lo < b), timedelta())
    return (hi - lo - closed).total_seconds() / 60


def unsupported_gaps(bars: Sequence[Bar], step: timedelta, holidays: Sequence[tuple[datetime, datetime]] = (),
                     market: Market | None = None) -> dict[int, float]:  # fmt: skip
    """``{i: open minutes}`` for every bar i that follows an unsupported gap (bars[i - 1] -> bars[i])."""
    out: dict[int, float] = {}
    for i in range(1, len(bars)):
        if bars[i].time - bars[i - 1].time > step:
            minutes = missing_open_minutes(bars[i - 1].time, bars[i].time, step, holidays, market)
            if minutes >= UNSUPPORTED_GAP_MINUTES:
                out[i] = minutes
    return out


def source_times(bar: Bar, bar_minutes: int, source_minutes: int) -> list[datetime]:
    """The source timeline of one bar: a partial bucket's source bar times, else the implied ``source_minutes`` grid
    of a complete bar (a native bar: its own time)."""
    if bar.source is not None:
        return [b.time for b in bar.source]
    width = max(bar_minutes, source_minutes)
    return [bar.time + timedelta(minutes=m) for m in range(0, width, source_minutes)]


def source_holes(bars: Sequence[Bar], bar_minutes: int, source_minutes: int,
                 holidays: Sequence[tuple[datetime, datetime]] = ()) -> dict[tuple[int, int], float]:  # fmt: skip
    """Gap policy source_minutes/1: ``{(i, p): open minutes}`` for every stretch of missing open-market SOURCE minutes
    (> 0) that lies before source bar p of bar i (p = 0: between bar i-1's last source bar and bar i's first). The
    measurement is ``missing_open_minutes`` with the source step (closed time and documented holidays excluded)."""
    step = timedelta(minutes=source_minutes)
    out: dict[tuple[int, int], float] = {}
    last: datetime | None = None
    for i, bar in enumerate(bars):
        for p, t in enumerate(source_times(bar, bar_minutes, source_minutes)):
            if last is not None and t - last > step:
                minutes = missing_open_minutes(last, t, step, holidays)
                if minutes > 0:
                    out[(i, p)] = minutes
            last = t
    return out


def source_gaps(bars: Sequence[Bar], bar_minutes: int, source_minutes: int,
                holidays: Sequence[tuple[datetime, datetime]] = ()) -> dict[int, float]:  # fmt: skip
    """``{i: open minutes}`` for every bar i with an UNSUPPORTED source gap before or inside it (the first one), the
    source-timeline counterpart of ``unsupported_gaps`` (equal to it on data without a partial bucket)."""
    out: dict[int, float] = {}
    holes = source_holes(bars, bar_minutes, source_minutes, holidays)
    for (i, _p), minutes in sorted(holes.items()):
        if minutes >= UNSUPPORTED_GAP_MINUTES and i not in out:
            out[i] = minutes
    return out


def bar_spread(bar: Bar, costs: Costs) -> float:
    """The spread a fill at the open of ``bar`` pays (no stress): the modeled spread at its time, else its column."""
    if costs.spread_model is not None:
        return costs.spread_model.at(bar.time)[0]
    return bar.spread


def fill_spread(bars: Sequence[Bar], i: int, costs: Costs) -> float:
    """The spread a fill at the open of bar i pays (no stress; the random benchmark uses it)."""
    return bar_spread(bars[i], costs)


def level_exit(side: str, stop: float, target: float | None, bar: Bar, spread: float, slippage: float,
               before: float | None = None) -> tuple[float, str] | None:  # fmt: skip
    """The stop / target exit of one bar (the engine's order: a gap through the stop at the open, a target gap at the
    open, the stop inside the bar first, then the target). ``before`` (gap policy source_minutes/1 only): the last
    known close on the trigger side (bid for a BUY, ask for a SELL) when missing source minutes precede the bar: bound
    (d) exits at worse(stop, open) with the stop slippage when the jump C0 -> O1 holds the stop."""
    if side == "buy":
        if before is not None and min(before, bar.open) <= stop <= max(before, bar.open):
            return min(stop, bar.open) - slippage, MISSING_DATA_STOP
        if bar.open <= stop:
            return bar.open - slippage, "stop_gap"
        if target is not None and bar.open >= target:
            return target, "target"
        if bar.low <= stop:
            return stop - slippage, "stop"  # SL first when both are inside the bar
        if target is not None and bar.high >= target:
            return target, "target"
        return None
    ask_open, ask_high, ask_low = bar.open + spread, bar.high + spread, bar.low + spread
    if before is not None and min(before, ask_open) <= stop <= max(before, ask_open):
        return max(stop, ask_open) + slippage, MISSING_DATA_STOP
    if ask_open >= stop:
        return ask_open + slippage, "stop_gap"
    if target is not None and ask_open <= target:
        return target, "target"
    if ask_high >= stop:
        return stop + slippage, "stop"
    if target is not None and ask_low <= target:
        return target, "target"
    return None


@dataclass
class Trade:
    side: str
    signal_index: int
    entry_index: int
    entry_time: str
    entry_price: float
    volume: float
    stop: float
    target: float | None
    exit_index: int | None = None
    exit_time: str | None = None
    exit_price: float | None = None
    reason: str | None = None
    gross: float = 0.0
    commission: float = 0.0
    swap: float = 0.0
    net: float = 0.0


def swap_nights(rule: str, opened: datetime, closed: datetime, triple_weekday: int, *, weekend: bool = False
                ) -> Iterator[tuple[datetime, date, int]]:  # fmt: skip
    """``techi-swap-nights/2``: (server midnight in UTC, the server day it ends, nights charged) in ``(opened, closed]``.
    A night belongs to the weekday that ends; the triple day carries Saturday and Sunday, so their own midnights are
    free: 7 nights a week. ``weekend=True`` charges them too (rule 1, 9 a week): kept only to reproduce the results
    recorded before 2026-12-27. The broker moves nights around value-date holidays; no history of that exists."""
    for instant in tz.server_midnights(rule, opened, closed):
        ended = tz.to_server(rule, instant).date() - timedelta(days=1)
        if weekend or ended.weekday() <= 4:
            yield instant, ended, 3 if ended.weekday() == triple_weekday else 1


def swap_charge(side: str, volume: float, opened: datetime, closed: datetime, costs: Costs,
                contract: Contract) -> float:  # fmt: skip
    """The financing (swap) of a position of ``volume`` lots on ``side`` held from ``opened`` to ``closed``: the
    engine's own rule, shared by every random-entry null (``techi-benchmark-financing/1``) so that a strategy and its
    benchmark pay the same carry. SF-2C: with a verified ``timezone_rule`` one charge at every server midnight passed
    (the day that ends decides the triple charge); else at ``rollover_utc`` (the date decides); without either the
    swap is not modelled (0.0, never invented). Positive points are a credit, negative a debit."""
    points = costs.swap_long_points if side == "buy" else costs.swap_short_points
    vpp = contract.value_per_price
    if costs.timezone_rule is not None:  # SF-2C: server midnight; the day that ends decides x3
        total = 0.0
        for _, _, nights in swap_nights(costs.timezone_rule, opened, closed, costs.triple_swap_weekday,
                                        weekend=costs.swap_weekend_nights):  # fmt: skip
            total += points * nights
        return total * contract.point * vpp * volume
    if costs.rollover_utc is None:
        return 0.0
    total, d = 0.0, opened.date()
    while d <= closed.date():
        instant = datetime.combine(d, costs.rollover_utc, tzinfo=opened.tzinfo)
        if opened < instant <= closed:
            total += points * (3 if d.weekday() == costs.triple_swap_weekday else 1)
        d += timedelta(days=1)
    return total * contract.point * vpp * volume


@dataclass
class Result:
    trades: list[Trade]
    equity: list[tuple[str, float]]  # (bar time, equity at the bar close, marked at the exit side)
    skipped: dict[str, int]
    label: str = LABEL
    settings: dict[str, Any] = field(default_factory=dict)
    #: v03.9.7 (techi-random-benchmark/2, diagnostic): for every bar k at whose open an entry is exogenously permitted
    #: (warm indicators, time window, session / rollover, weekend buffer, spread gate, no gap before k), the stop
    #: distance, stop and target of a hypothetical buy and sell from the decision bar k-1's values; plus the gap bars.
    #: Never part of the digest, never read by the strategy, None unless ``run(benchmark_context=True)``.
    context: dict[str, Any] | None = None

    def digest(self) -> str:
        body = json.dumps({"trades": [asdict(t) for t in self.trades], "equity": self.equity,
                           "skipped": self.skipped}, sort_keys=True, separators=(",", ":"))  # fmt: skip
        return hashlib.sha256(body.encode()).hexdigest()


# --------------------------------------------------------------------------- indicators
def _references(spec_ind: Any, names: Any) -> list[str]:
    """Indicator names a delegated (techi-strategy/2) indicator refers to, built before it."""
    found: list[str] = []
    for attr in ("source", "sources", "left", "right", "of", "minuend", "subtrahend", "series"):
        value = getattr(spec_ind, attr, None)
        for item in value if isinstance(value, list | tuple) else [value]:
            if isinstance(item, str) and item in names and item not in found:
                found.append(item)
    return found


def compute_indicators(
    spec: StrategySpec, bars: Sequence[Bar], timezone_rule: str | None = None,
    external: Mapping[str, Sequence[float | None]] | None = None,
) -> tuple[dict[str, list[float | None]], int]:
    """Every indicator of the specification over ``bars``, and the first index a signal may use."""
    prices = {f: [getattr(b, f) for b in bars] for f in PRICE_FIELDS}
    values: dict[str, list[float | None]] = {}
    ready: dict[str, int] = {}
    regime_cache: dict[str, Any] = {}  # techi-strategy/4: the causal regime features, computed once per bar series

    def build(name: str) -> None:
        if name in values:
            return
        spec_ind = spec.indicators[name]
        kind = spec_ind.kind
        if kind == "external":  # Market Intelligence P2: aligned cross-asset values supplied with the run (fail closed)
            column = None if external is None else external.get(str(spec_ind.feature))
            if column is None or len(column) != len(bars):
                raise UnsupportedFeature(f"external feature {spec_ind.feature}: no aligned values supplied with the run")
            values[name] = list(column)
            ready[name] = next((i for i, v in enumerate(column) if v is not None), len(bars))
            return
        if kind == "regime":  # techi-strategy/4 (Market Intelligence P1): imported only when a specification uses one
            from maq_api.factory import indicators_regime

            series_, first_ = indicators_regime.compute(spec_ind, [b.time for b in bars], prices, regime_cache)
            values[name], ready[name] = series_, int(first_)
            return
        if kind in V3_KINDS:  # techi-strategy/3: imported only when a specification uses one
            from maq_api.factory import indicators_ext  # type: ignore[attr-defined,unused-ignore]

            level = getattr(spec_ind, "level", None)
            if level is not None:
                build(level)
            computed, first = indicators_ext.compute(
                spec_ind, [b.time for b in bars], prices, values, timezone_rule or "",
                TIMEFRAME_MINUTES[spec.timeframe],
            )  # fmt: skip
            values[name], ready[name] = list(computed), int(first)
            return
        # techi-strategy/2 (agent B): pure primitives, imported only when a specification uses them
        # (a new kind, or a v1 kind on a higher timeframe)
        if kind not in V1_KINDS or getattr(spec_ind, "timeframe", None) is not None:
            from maq_api.factory import primitives  # type: ignore[attr-defined,unused-ignore]

            for ref in _references(spec_ind, spec.indicators):
                if ref != name:
                    build(ref)
            delegated, first = primitives.compute_indicator(
                spec_ind, [b.time for b in bars], prices, values, timezone_rule or "",
                bar_minutes=TIMEFRAME_MINUTES[spec.timeframe], ready=ready,
            )  # fmt: skip
            values[name], ready[name] = list(delegated), int(first)
            return
        n, src = spec_ind.period, spec_ind.source
        if kind == "atr":
            values[name] = ind.atr(prices["high"], prices["low"], prices["close"], n)
            ready[name] = ind.ready_from("atr", n)
            return
        if src in PRICE_FIELDS:
            series = prices[src]
            if kind == "ema":
                values[name] = ind.ema(series, n)
            elif kind == "rsi":
                values[name] = ind.rsi(series, n)
            elif kind == "sma":
                values[name] = ind.sma_series(list(series), n)
            elif kind == "highest":
                values[name] = ind.highest(series, n, spec_ind.exclude_current)
            else:
                values[name] = ind.lowest(series, n, spec_ind.exclude_current)
            ready[name] = ind.ready_from(kind, n) + (1 if spec_ind.exclude_current else 0)
            return
        build(src)
        if kind != "sma":
            raise NotImplementedError(f"engine v1: {kind} of a derived series ({name})")
        values[name] = ind.sma_series(values[src], n)
        ready[name] = ready[src] + n - 1

    for name in spec.indicators:
        build(name)
    # MI-02: a declared common eligibility floor (techi-strategy/4 min_history_bars) delays the first signal
    floor = int(getattr(spec, "min_history_bars", None) or 0)
    return values, max(max(ready.values(), default=0), floor)


def _operand(value: float | str | Scaled | None, t: int, bars: Sequence[Bar],
             values: dict[str, list[float | None]]) -> float | None:  # fmt: skip
    if value is None:
        return None
    if isinstance(value, float | int):
        return float(value)
    if isinstance(value, Scaled):
        base = _operand(value.of, t, bars, values)
        return None if base is None else value.factor * base
    if value in PRICE_FIELDS:
        return float(getattr(bars[t], value))
    return values[value][t]


def condition_true(
    cond: Condition, t: int, bars: Sequence[Bar], values: dict[str, list[float | None]],
    prev: int | None = None,
) -> bool:
    """``cond`` at the close of bar t. ``prev`` (cross ops only): the previous complete bar (default t - 1)."""
    if cond.op in CROSS_OPS:  # techi-strategy/3
        p = t - 1 if prev is None else prev
        if p < 0:
            return False
        now = _operand(cond.left, t, bars, values), _operand(cond.right, t, bars, values)
        before = _operand(cond.left, p, bars, values), _operand(cond.right, p, bars, values)
        if now[0] is None or now[1] is None or before[0] is None or before[1] is None:
            return False
        if cond.op == "cross_above":
            return before[0] <= before[1] and now[0] > now[1]
        return before[0] >= before[1] and now[0] < now[1]
    left = _operand(cond.left, t, bars, values)
    if left is None:
        return False
    if cond.op == "between":
        assert cond.low is not None and cond.high is not None
        if cond.bounds == "inclusive":
            return cond.low <= left <= cond.high
        return cond.low < left < cond.high
    right = _operand(cond.right, t, bars, values)
    if right is None:
        return False
    return {"gt": left > right, "lt": left < right, "ge": left >= right, "le": left <= right}[
        cond.op
    ]


# --------------------------------------------------------------------------- spread statistics
class TrailingSpreads:
    """Hourly spread statistics over a trailing window, built from earlier bars only."""

    def __init__(self, days: int) -> None:
        self.window = timedelta(days=days)
        self.items: deque[tuple[datetime, int, float]] = deque()
        self.by_hour: dict[int, list[float]] = {h: [] for h in range(24)}
        self.all: list[float] = []

    def add(self, bar: Bar) -> None:
        self.items.append((bar.time, bar.time.hour, bar.spread))
        bisect.insort(self.by_hour[bar.time.hour], bar.spread)
        bisect.insort(self.all, bar.spread)

    def advance(self, now: datetime) -> None:
        while self.items and self.items[0][0] < now - self.window:
            _, hour, spread = self.items.popleft()
            del self.by_hour[hour][bisect.bisect_left(self.by_hour[hour], spread)]
            del self.all[bisect.bisect_left(self.all, spread)]

    @staticmethod
    def _q(sorted_values: list[float], q: float) -> float | None:
        if not sorted_values:
            return None
        return sorted_values[
            min(len(sorted_values) - 1, max(0, math.ceil(q * len(sorted_values)) - 1))
        ]

    def hour_p95(self, hour: int) -> float | None:
        return self._q(self.by_hour[hour], 0.95)

    def rollover(self, hour: int, multiple: float) -> bool | None:
        """Is ``hour`` a rollover hour (its median above ``multiple`` x the overall median)?"""
        if not self.by_hour[hour] or not self.all:
            return None
        return statistics.median(self.by_hour[hour]) > multiple * statistics.median(self.all)


# --------------------------------------------------------------------------- the run
def _floor(volume: float, step: float) -> float:
    return math.floor(volume / step + 1e-9) * step


def run(spec: StrategySpec, bars: Sequence[Bar], contract: Contract, costs: Costs, *,
        balance: float = 10_000.0, start: int = 0, end: int | None = None,
        reject_unsupported_gaps: bool = False, clock_rule: str | None = None,
        holiday_closures: Sequence[tuple[datetime, datetime]] = (), benchmark_context: bool = False,
        gap_policy: str | None = None, source_minutes: int | None = None,
        external: Mapping[str, Sequence[float | None]] | None = None,
        market: Market | None = None) -> Result:  # fmt: skip
    """Trade ``bars[start:end]`` (indicators read from bar 0); a position open at ``end`` is
    closed at the last bar's close at the exit-side price (reason ``boundary``).

    ``reject_unsupported_gaps``: the data-gap policy (module docstring); ``clock_rule``: the clock the
    techi-strategy/2 primitives read (defaults to ``costs.timezone_rule``, then the spread model's rule);
    ``holiday_closures``: documented closed time for the gap policy (``research_engine.holidays``);
    ``gap_policy`` ``source_minutes/1`` (WA-1 design R): partial buckets and the source-timeline gap rule, with
    ``source_minutes`` the source bar length (default: the template's bar length). None = the legacy semantics, byte
    for byte; a partial bar is refused without the policy.
    ``market``: another instrument than gold. ``contract`` is then in the PROFIT currency; each result is converted at its
    exit, the size at the entry, an open position at the mark; the commission is in the account currency already."""
    end = len(bars) if end is None else end
    check_supported(spec)
    if gap_policy not in (None, GAP_POLICY_SOURCE):
        raise ValueError(f"unknown gap policy {gap_policy!r}")
    source_policy = gap_policy is not None
    if market is not None and (source_policy or holiday_closures or costs.timezone_rule or costs.rollover_utc):
        raise ValueError("a market brings its own calendar and financing: complete bars only, no swap in the costs")
    partial_any = any(b.partial for b in bars)
    if partial_any and not source_policy:
        raise ValueError(f"partial bars need the gap policy {GAP_POLICY_SOURCE}")
    if any(b.partial and not b.source for b in bars):
        raise ValueError("a partial bar carries its source bars")
    clock = (
        clock_rule
        or costs.timezone_rule
        or (costs.spread_model.rule if costs.spread_model else None)
    )
    # complete-bar index maps (identity without a partial bar): indicators, decisions, max_bars and cooldown read the
    # complete bars only, so their values equal those of the run on the complete buckets alone (techi-aggregate/1)
    cidx = [i for i, b in enumerate(bars) if not b.partial] if partial_any else []
    ccount: list[int] = []  # ccount[i] = complete bars before i (i in 0..len(bars))
    nxt_c: list[int] = []  # the next complete bar after i (len(bars) if none)
    prv_c: list[int] = []  # the previous complete bar before i (-1 if none)
    if partial_any:
        n_all, seen, last_c = len(bars), 0, -1
        for i in range(n_all):
            ccount.append(seen)
            prv_c.append(last_c)
            if not bars[i].partial:
                seen, last_c = seen + 1, i
        ccount.append(seen)
        nxt_c = [n_all] * n_all
        upcoming = n_all
        for i in range(n_all - 1, -1, -1):
            nxt_c[i] = upcoming
            if not bars[i].partial:
                upcoming = i
        cbars = [bars[i] for i in cidx]
        cext = None if external is None else {k: [v[i] for i in cidx] for k, v in external.items()}
        cvalues, cready = compute_indicators(spec, cbars, clock, cext)
        values: dict[str, list[float | None]] = {}
        for name, series in cvalues.items():
            full: list[float | None] = [None] * n_all
            for k, i in enumerate(cidx):
                full[i] = series[k]
            values[name] = full
        ready = cidx[cready] if cready < len(cidx) else n_all
    else:
        values, ready = compute_indicators(spec, bars, clock, external)

    def next_complete(i: int) -> int:
        return nxt_c[i] if partial_any else i + 1

    def prev_complete(i: int) -> int:
        return prv_c[i] if partial_any else i - 1

    entries: dict[str, Any] = {e.side: e for e in spec.entries}
    risk, exits, filters = spec.risk, spec.exits, spec.filters
    stats_days = spec.costs.spread_statistics.trailing_days if spec.costs.spread_statistics else 28
    trailing = TrailingSpreads(stats_days)
    vpp = contract.value_per_price

    def money(when: datetime) -> float:
        """The value per price and lot in the account currency at ``when`` (gold: the constant itself)."""
        return vpp if market is None else vpp * market.rate(when)

    skipped: Counter[str] = Counter()
    trades: list[Trade] = []
    equity: list[tuple[str, float]] = []
    position: Trade | None = None
    pending: tuple[str, int] | None = None  # (side, signal index) to enter at the next open
    cooldown_until = -1
    day, day_start_balance, day_realised, day_entries = None, balance, 0.0, 0
    last_friday_close: time | None = None
    step = timedelta(minutes=bar_step_minutes(spec))
    src_minutes = source_minutes or bar_step_minutes(spec)
    holes: dict[tuple[int, int], float] = {}
    if source_policy:  # WA-1 design R: missing minutes on the source timeline
        holes = source_holes(bars[:end], bar_step_minutes(spec), src_minutes, holiday_closures)
        gaps = source_gaps(bars[:end], bar_step_minutes(spec), src_minutes, holiday_closures) if (
            reject_unsupported_gaps) else {}  # fmt: skip
    elif reject_unsupported_gaps:
        gaps = unsupported_gaps(bars[:end], step, holiday_closures, market)
    else:
        gaps = {}
    at_time = getattr(exits, "at_time", None)
    # techi-strategy/3 exits (None for every /1 and /2 version: nothing below changes for them)
    trail = getattr(exits, "trailing_atr", None)
    breakeven = getattr(exits, "breakeven", None)
    exit_when = getattr(exits, "exit_when", None)
    session_exit = getattr(exits, "session_exit", None)
    dynamic_stop = trail is not None or breakeven is not None
    uses_bracket = any(getattr(exits, f, None) is not None for f in BRACKET_FIELDS)
    once_per: dict[str, str] = {
        e.side: str(e.once_per) for e in spec.entries if getattr(e, "once_per", None) is not None
    }
    primitives: Any = None
    if (at_time is not None or uses_bracket or once_per or session_exit is not None
            or getattr(filters, "time_window", None) is not None):  # fmt: skip
        from maq_api.factory import primitives  # type: ignore[attr-defined,no-redef,unused-ignore]
    # techi-strategy/2 once_per: the leg anchor (HH / LL bar) of every bar; one entry per side and anchor
    anchors: dict[str, list[int | None]] = {}
    if once_per:
        anchor_bars = [bars[i] for i in cidx] if partial_any else bars
        prices = {f: [getattr(b, f) for b in anchor_bars] for f in PRICE_FIELDS}
        anchors = {side: list(primitives.leg_anchors(spec.indicators[name], prices))
                   for side, name in once_per.items()}  # fmt: skip
        # complete-bar anchors at their full index (a partial bar never anchors an entry)
        if partial_any:
            for side, by_complete in list(anchors.items()):
                full_anchor: list[int | None] = [None] * len(bars)
                for k, i in enumerate(cidx):
                    full_anchor[i] = by_complete[k]
                anchors[side] = full_anchor
    used_anchors: dict[str, set[int]] = {side: set() for side in once_per}
    context: dict[str, Any] | None = {"entries": {}, "gaps": sorted(gaps)} if benchmark_context else None
    # the open position's CURRENT stop (techi-strategy/3 moves it; else always the trade's initial stop), what set it,
    # its best favourable price since the entry, the signal bar's ATR, and an indicator exit due at the next open
    live_stop, stop_source, entry_atr, pending_exit = 0.0, "stop", 0.0, False
    favourable: float | None = None
    scratch: Counter[str] = Counter()  # the context's filter checks never touch the run's own ``skipped`` counts

    def history(j: int) -> None:
        """Bar j becomes known history (after its close): trailing spreads, the weekend close."""
        nonlocal last_friday_close
        trailing.add(bars[j])
        q = prev_complete(j)  # the previous COMPLETE bar (a partial bucket never enters this logic)
        if (
            q >= 0
            and bars[j].time - bars[q].time >= timedelta(hours=24)
            and bars[q].time.weekday() == 4
        ):
            last_friday_close = (bars[q].time + step).time()  # seen only once the next week opened

    for j in range(start):  # the warm-up bars before the segment are history too
        if bars[j].partial:
            continue
        trailing.advance(bars[j].time)
        history(j)

    def spread_of(b: Bar) -> float:
        if costs.spread_model is not None:
            value, flagged = costs.spread_model.at(b.time)
            if flagged:
                skipped["missing_bucket_fills"] += 1
            return value
        s = b.spread
        if costs.spread_mode == "hour_p95":
            p95 = trailing.hour_p95(b.time.hour)
            s = max(s, p95) if p95 is not None else s
        return s

    def spread_at(i: int) -> float:
        return spread_of(bars[i])

    def close(
        trade: Trade, i: int, price: float, reason: str, when: datetime | None = None
    ) -> None:
        nonlocal balance, position, cooldown_until, day_realised, pending_exit
        pending_exit = False
        sign = 1.0 if trade.side == "buy" else -1.0
        # ``when``: the time of the source bar of a partial bucket the exit happened on
        exit_at = bars[i].time if when is None else when
        trade.exit_index, trade.exit_time, trade.exit_price, trade.reason = (
            i,
            exit_at.isoformat(),
            price,
            reason,
        )
        trade.gross = sign * (price - trade.entry_price) * money(exit_at) * trade.volume
        trade.commission = costs.commission_per_lot * trade.volume
        trade.swap = _swap(trade, bars[trade.entry_index].time, exit_at)
        trade.net = trade.gross - trade.commission + trade.swap
        balance += trade.net
        day_realised += trade.net
        position = None
        # cooldown in complete bars from the exit (the next complete bar for a partial bucket)
        if partial_any:
            target_c = ccount[i] + risk.cooldown_bars
            cooldown_until = cidx[target_c] if target_c < len(cidx) else len(bars) + target_c
        else:
            cooldown_until = i + risk.cooldown_bars

    def _swap(trade: Trade, opened: datetime, closed: datetime) -> float:
        if market is not None:
            return market.swap(trade.side, trade.volume, opened, closed)
        return swap_charge(trade.side, trade.volume, opened, closed, costs, contract)

    # source_minutes/1: the open position's last known close (on its trigger side)
    last_trigger: float | None = None

    def stop_reason(hit: tuple[float, str]) -> tuple[float, str]:
        """techi-strategy/3: a stop exit after the stop moved names what moved it."""
        if stop_source == "stop" or not hit[1].startswith("stop"):
            return hit
        return hit[0], hit[1].replace("stop", f"{stop_source}_stop", 1)

    def track(p: Trade, best: float) -> None:
        nonlocal favourable
        if favourable is None:
            favourable = best
        else:
            favourable = max(favourable, best) if p.side == "buy" else min(favourable, best)

    def last_source_time(j: int) -> datetime:
        if not source_policy:
            return bars[j].time
        return source_times(bars[j], bar_step_minutes(spec), src_minutes)[-1]

    for i in range(start, end):
        bar = bars[i]
        if day != bar.time.date():
            day, day_start_balance, day_realised, day_entries = bar.time.date(), balance, 0.0, 0
        # WA-1 design R: a partial bucket is exits only, on its source bars in order; never a signal bar
        if bar.partial:
            assert bar.source is not None
            for q, sb in enumerate(bar.source):
                missing = holes.get((i, q), 0.0)
                unsupported = missing >= UNSUPPORTED_GAP_MINUTES and reject_unsupported_gaps
                if unsupported and (i, q) != (start, 0):
                    previous = bar.source[q - 1].time if q else last_source_time(i - 1)
                    if position is not None:
                        raise GapRejected(previous, sb.time, missing)
                    if pending is not None:
                        skipped["gap_blocked_entries"] += 1
                        pending = None
                if pending is not None:  # entries keep the legacy rule: never filled late across a partial bucket
                    skipped["partial_bucket_blocked"] += 1
                    pending = None
                if position is not None:
                    p = position
                    spread = spread_of(sb)
                    if pending_exit:  # techi-strategy/3: an indicator exit fills at the first source bar's open
                        close(p, i, sb.open - costs.slippage if p.side == "buy"
                              else sb.open + spread + costs.slippage, "indicator_exit", when=sb.time)  # fmt: skip
                        continue
                    hit = level_exit(p.side, live_stop, p.target, sb, spread, costs.slippage,
                                     last_trigger if missing > 0 else None)  # fmt: skip
                    if hit is not None:
                        hit = stop_reason(hit)
                        close(p, i, hit[0], hit[1], when=sb.time)
                    else:
                        last_trigger = sb.close if p.side == "buy" else sb.close + spread
                        if dynamic_stop:  # the stop moves at complete bar closes only
                            track(p, sb.high if p.side == "buy" else sb.low + spread)
            last_spread = spread_of(bar.source[-1]) if position is not None else 0.0
            if position is not None and i == end - 1:
                p = position
                close(p, i, bar.close - costs.slippage if p.side == "buy"
                      else bar.close + last_spread + costs.slippage, "boundary")  # fmt: skip
            unrealised = 0.0
            if position is not None:
                p = position
                mark = bar.close if p.side == "buy" else bar.close + last_spread
                sign = 1.0 if p.side == "buy" else -1.0
                unrealised = sign * (mark - p.entry_price) * vpp * p.volume
            equity.append((bar.time.isoformat(), round(balance + unrealised, 8)))
            continue
        trailing.advance(bar.time)
        prev = prev_complete(i)  # the previous COMPLETE bar
        if (
            prev >= 0
            and bar.time - bars[prev].time >= timedelta(hours=24)
            and bars[prev].time.weekday() == 4
        ):
            last_friday_close = (bars[prev].time + step).time()
        if i in gaps and i > start:  # an unsupported gap lies between bars i-1 and i
            if position is not None:
                raise GapRejected(last_source_time(i - 1), bar.time, gaps[i])
            if pending is not None:  # the fill bar is not the bar after the signal: no entry
                skipped["gap_blocked_entries"] += 1
                pending = None
        # 1. entry at the open of i (signal at the close of i-1)
        if pending is not None and position is None:
            side, signal_index = pending
            spread = spread_at(i)
            fill = (
                bar.open + spread + costs.slippage if side == "buy" else bar.open - costs.slippage
            )
            a = values[exits.atr][signal_index]
            assert a is not None
            levels = _bracket(exits, side, fill, a, signal_index, bars, values, primitives) if uses_bracket else (
                _atr_levels(exits, side, fill, a))  # fmt: skip
            if isinstance(
                levels, str
            ):  # techi-strategy/2: skipped (stop floor / cap / wrong side), never resized
                skipped[levels] += 1
            else:
                stop_dist, stop, target = levels
                per_lot = stop_dist * money(bar.time) + costs.commission_per_lot
                volume = (
                    _floor(risk.risk_per_trade * balance / per_lot, contract.volume_step)
                    if per_lot > 0
                    else 0.0
                )
                margin = (
                    volume * contract.contract_size * fill * (1.0 if market is None else market.rate(bar.time)) / costs.margin_leverage
                    if costs.margin_leverage and contract.contract_size
                    else 0.0
                )
                if volume + 1e-12 < contract.volume_min:
                    skipped["below_min_volume"] += 1
                elif margin > balance:
                    skipped["insufficient_margin"] += 1
                else:
                    position = Trade(side=side, signal_index=signal_index, entry_index=i,
                                     entry_time=bar.time.isoformat(), entry_price=fill, volume=round(volume, 8),
                                     stop=stop, target=target)  # fmt: skip
                    live_stop, stop_source, favourable, entry_atr, pending_exit = stop, "stop", None, a, False
                    trades.append(position)
                    day_entries += 1
                    anchor = anchors[side][signal_index] if side in anchors else None
                    if anchor is not None:
                        used_anchors[side].add(anchor)
        pending = None
        # 2. exits during bar i
        if position is not None:
            p = position
            spread = spread_at(i)
            held = ccount[i] - ccount[p.entry_index] if partial_any else i - p.entry_index
            if exits.max_bars is not None and held >= exits.max_bars:
                close(
                    p,
                    i,
                    bar.open - costs.slippage
                    if p.side == "buy"
                    else bar.open + spread + costs.slippage,
                    "time",
                )
            elif at_time is not None and primitives.at_time_exit_due(
                at_time, bars[p.entry_index].time, bar.time, clock or ""
            ):  # techi-strategy/2: at the open of the first bar at which the exit is due
                close(p, i, bar.open - costs.slippage if p.side == "buy"
                      else bar.open + spread + costs.slippage, "at_time")  # fmt: skip
            elif session_exit is not None and i > p.entry_index and not primitives.time_window_open(
                session_exit, bar.time, clock or ""
            ):  # techi-strategy/3: the first bar after the entry bar that opens outside the window
                close(p, i, bar.open - costs.slippage if p.side == "buy"
                      else bar.open + spread + costs.slippage, "session_exit")  # fmt: skip
            elif pending_exit:  # techi-strategy/3: decided at the close of the previous complete bar
                close(p, i, bar.open - costs.slippage if p.side == "buy"
                      else bar.open + spread + costs.slippage, "indicator_exit")  # fmt: skip
            else:
                # source_minutes/1, bound (d): missing open-market source minutes before bar i while the position
                # was open (never for a position entered at this bar's open)
                before = (last_trigger if source_policy and p.entry_index < i and holes.get((i, 0), 0.0) > 0
                          else None)  # fmt: skip
                hit = level_exit(p.side, live_stop, p.target, bar, spread, costs.slippage, before)
                if hit is not None:
                    hit = stop_reason(hit)
                    close(p, i, hit[0], hit[1])
            if position is not None:
                last_trigger = bar.close if p.side == "buy" else bar.close + spread
                # techi-strategy/3: at the close of bar i (effective from the next bar)
                if dynamic_stop:
                    track(p, bar.high if p.side == "buy" else bar.low + spread)
                    assert favourable is not None
                    live_stop, stop_source = moved_stop(p.side, p.entry_price, live_stop, stop_source, favourable,
                                                        values[exits.atr][i], entry_atr, trail, breakeven)  # fmt: skip
                if exit_when is not None:
                    rules = getattr(exit_when, p.side)
                    pending_exit = bool(rules) and all(
                        condition_true(c, i, bars, values, prev_complete(i)) for c in rules
                    )
        if position is not None and i == end - 1:
            p = position
            close(
                p,
                i,
                bar.close - costs.slippage
                if p.side == "buy"
                else bar.close + spread_at(i) + costs.slippage,
                "boundary",
            )
        # 3. mark the equity at the close (exit side)
        unrealised = 0.0
        if position is not None:
            p = position
            mark = bar.close if p.side == "buy" else bar.close + spread_at(i)
            unrealised = (
                (1.0 if p.side == "buy" else -1.0) * (mark - p.entry_price) * money(bar.time) * p.volume
            )
        equity.append((bar.time.isoformat(), round(balance + unrealised, 8)))
        # the next complete bar (i + 1 without a partial bar): the fill bar of a decision at i
        k = next_complete(i)
        # v03.9.7: the exogenous entry permission of bar k (never the signal; the same state the decision reads)
        if context is not None and k == i + 1 and k < end and i >= ready and k not in gaps and (
                not _filters_block(i, bar, bars, filters, trailing, last_friday_close, scratch, costs.spread_model,
                                   clock, primitives, nxt=bars[k])):  # fmt: skip
            a = values[exits.atr][i]
            if a is not None:
                permitted: dict[str, tuple[float, float, float | None] | None] = {}
                for side in ("buy", "sell"):
                    fill = (bars[k].open + fill_spread(bars, k, costs) + costs.slippage if side == "buy"
                            else bars[k].open - costs.slippage)  # fmt: skip
                    bracket = (_bracket(exits, side, fill, a, i, bars, values, primitives) if uses_bracket
                               else _atr_levels(exits, side, fill, a))  # fmt: skip
                    permitted[side] = None if isinstance(bracket, str) else bracket
                context["entries"][k] = permitted
        # 4. the decision at the close of i (for the open of k)
        if k < end and position is None:
            pending = _decide(i, bar, bars, values, ready, entries, filters, trailing, last_friday_close,
                              cooldown_until, day_entries, risk, day_realised + unrealised, day_start_balance,
                              skipped, costs.spread_model, clock, primitives, nxt=bars[k],
                              prev=prev_complete(i), conflict=getattr(spec, "entry_conflict", None))  # fmt: skip
            if pending is not None and pending[0] in anchors:  # techi-strategy/2 once_per
                anchor = anchors[pending[0]][i]
                if anchor is None or anchor in used_anchors[pending[0]]:
                    skipped["once_per" if anchor is not None else "once_per_no_anchor"] += 1
                    pending = None
        trailing.add(bar)  # bar i is history from now on (its close is known)
    label = EXECUTION_LABEL if costs.spread_model is not None else LABEL
    model = costs.spread_model
    return Result(trades=trades, equity=equity, skipped=dict(sorted(skipped.items())), label=label, context=context,
                  settings={"costs": asdict(costs), "start": start, "end": end, "label": label,
                            "spread_model": None if model is None else {
                                "scenario": model.scenario, "rule": model.rule,
                                "profile_sha256": model.profile_sha256},
                            "gap_policy": None if not reject_unsupported_gaps and not source_policy else {
                                "unsupported_gap_minutes": UNSUPPORTED_GAP_MINUTES, "gaps": len(gaps),
                                "open_position_across_gap": "simulation_rejected",
                                **({} if not source_policy else {
                                    "policy": gap_policy, "measured_on": "source_timeline",
                                    "source_minutes": src_minutes, "rejects_unsupported_gaps": reject_unsupported_gaps,
                                    "partial_bars": sum(1 for b in bars[start:end] if b.partial),
                                    "missing_source_stretches": len(holes),
                                    "partial_bucket": "never_a_signal_bar; exits_on_source_bars",
                                    "missing_data_exit": MISSING_DATA_STOP})},
                            # without a verified rollover time the swap is not modelled (never invented)
                            "swap_modelled": costs.rollover_utc is not None or costs.timezone_rule is not None})  # fmt: skip


# v03.4.7 (SF-MTF): bar length of the template timeframe (spec.timeframe), in minutes
TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


def bar_step_minutes(spec: StrategySpec) -> int:
    """The bar step from the TEMPLATE timeframe (v03.4.7), never inferred from the first two bars: with
    derived M15/H1 bars a dropped first bucket would otherwise give a wrong step (it places the last
    Friday close for ``weekend_close_buffer_minutes``). On M5 data whose first two bars are adjacent (the
    registered export: 01:00 and 01:05 server time) the step is the same as before, so M5 results are
    unchanged. That the bars ARE of the template timeframe is checked by the caller
    (``backtest.trial_bars``: an M5 export for an M5 template, derived bars for M15/H1)."""
    return TIMEFRAME_MINUTES[spec.timeframe]


def _atr_levels(exits: Any, side: str, fill: float, a: float) -> tuple[float, float, float | None]:
    """The v1 stop and target (``stop_loss_atr`` / ``take_profit_atr`` x the signal bar's ATR)."""
    stop_dist = exits.stop_loss_atr * a
    stop = fill - stop_dist if side == "buy" else fill + stop_dist
    target = None
    if exits.take_profit_atr is not None:
        tp = exits.take_profit_atr * a
        target = fill + tp if side == "buy" else fill - tp
    return stop_dist, stop, target


def moved_stop(side: str, entry: float, stop: float, source: str, favourable: float, atr_now: float | None,
               entry_atr: float, trail: Any, breakeven: Any) -> tuple[float, str]:  # fmt: skip
    """techi-strategy/3: the stop after the close of a bar (module notes): the tightest of the current stop, the
    breakeven level (once triggered) and the ATR trail (once active); it never loosens. Returns (stop, its source)."""
    sign = 1.0 if side == "buy" else -1.0
    excursion = sign * (favourable - entry)
    best, best_source = stop, source
    if breakeven is not None and excursion >= breakeven.trigger_atr * entry_atr:
        level = entry + sign * breakeven.offset_atr * entry_atr
        if sign * (level - best) > 0:
            best, best_source = level, "breakeven"
    if trail is not None and atr_now is not None and (
        trail.activation_atr is None or excursion >= trail.activation_atr * entry_atr
    ):
        level = favourable - sign * trail.multiple * atr_now
        if sign * (level - best) > 0:
            best, best_source = level, "trailing"
    return best, best_source


def _bracket(exits: Any, side: str, fill: float, a: float, signal_index: int, bars: Sequence[Bar],
             values: dict[str, list[float | None]], primitives: Any) -> tuple[float, float, float | None] | str:  # fmt: skip
    """techi-strategy/2 (``primitives.bracket``, signal-bar values): (distance, stop, target) or the skip reason."""
    level_name = None if exits.stop_level is None else getattr(exits.stop_level, side)
    level = None if level_name is None else values[level_name][signal_index]
    cap = exits.max_stop_distance
    cap_reference = None if cap is None else _operand(cap.of, signal_index, bars, values)
    br, why = primitives.bracket(exits, side, fill, atr=a, level=level, cap_reference=cap_reference)
    if br is None:
        return str(why)
    return float(br.distance), float(br.stop), None if br.target is None else float(br.target)



def _filters_block(i: int, bar: Bar, bars: Sequence[Bar], filters: Any, trailing: TrailingSpreads,
                   last_friday_close: time | None, skipped: Counter[str], model: SpreadModel | None = None,
                   clock: str | None = None, primitives: Any = None, nxt: Bar | None = None) -> bool:  # fmt: skip
    """True when the strategy's filters forbid an entry at the open of bar i+1 (decided at the close of i): time
    window, session / rollover, weekend buffer, spread gate. Exogenous: never the entry signal. ``_decide`` and the
    v03.9.7 benchmark context read it (the context with a scratch counter)."""
    if filters is None:
        return False
    # the fill bar (source_minutes/1: the next COMPLETE bar)
    nxt = bars[i + 1] if nxt is None else nxt
    window = getattr(filters, "time_window", None)
    if window is not None and not primitives.time_window_open(window, nxt.time, clock or ""):
        skipped["time_window"] += 1  # techi-strategy/2: no entry while the window is closed
        return True
    if isinstance(filters.rollover, SessionRolloverFilter):
        if model is None:
            skipped["no_session"] += 1  # the broker session comes with the profile
            return True
        if model.in_session_block(nxt.time, filters.rollover.before_break_minutes,
                                  filters.rollover.after_open_minutes):  # fmt: skip
            skipped["rollover_window"] += 1
            return True
    elif filters.rollover is not None:
        roll = trailing.rollover(nxt.time.hour, filters.rollover.multiple)
        if roll is None:
            skipped["no_spread_statistics"] += 1
            return True
        if roll:
            skipped["rollover_hour"] += 1
            return True
    if filters.weekend_close_buffer_minutes is not None and nxt.time.weekday() == 4:
        if last_friday_close is None:
            skipped["weekend_close_unknown"] += (
                1  # no earlier Friday close known: no Friday entry
            )
            return True
        limit = (datetime.combine(nxt.time.date(), last_friday_close, tzinfo=nxt.time.tzinfo)
                 - timedelta(minutes=filters.weekend_close_buffer_minutes))  # fmt: skip
        if nxt.time >= limit:
            skipped["weekend_buffer"] += 1
            return True
    if filters.spread_gate == "above_hour_p95":
        p95 = trailing.hour_p95(nxt.time.hour)
        if p95 is None:
            skipped["no_spread_statistics"] += 1
            return True
        if bar.spread > p95:  # the last known spread (bar t), never the coming bar's
            skipped["spread_gate"] += 1
            return True
    return False


def _decide(i: int, bar: Bar, bars: Sequence[Bar], values: dict[str, list[float | None]], ready: int,
            entries: dict[str, Any], filters: Any, trailing: TrailingSpreads, last_friday_close: time | None,
            cooldown_until: int, day_entries: int, risk: Any, day_pnl: float, day_start: float,
            skipped: Counter[str], model: SpreadModel | None = None, clock: str | None = None,
            primitives: Any = None, nxt: Bar | None = None, prev: int | None = None,
            conflict: str | None = None) -> tuple[str, int] | None:  # fmt: skip
    if i < ready:
        return None
    if conflict == "abstain":  # SF2.2 / F02: both sides true = no entry, independent of the entries' order
        true = [s for s, e in entries.items() if all(condition_true(c, i, bars, values, prev) for c in e.all)]
        if len(true) > 1:
            skipped["entry_conflict"] += 1
            return None
        side = true[0] if true else None
    else:  # legacy (absent): the first listed entry whose conditions hold wins
        side = next(
            (s for s, e in entries.items() if all(condition_true(c, i, bars, values, prev) for c in e.all)),
            None,
        )
    if side is None:
        return None
    # the fill bar (source_minutes/1: the next COMPLETE bar)
    nxt = bars[i + 1] if nxt is None else nxt
    if i <= cooldown_until:
        skipped["cooldown"] += 1
        return None
    if (
        risk.max_trades_per_day is not None
        and day_entries >= risk.max_trades_per_day
        and nxt.time.date() == bar.time.date()
    ):
        skipped["max_trades_per_day"] += 1
        return None
    if risk.max_daily_loss is not None and day_pnl <= -risk.max_daily_loss * day_start:
        skipped["daily_loss"] += 1
        return None
    if _filters_block(
        i, bar, bars, filters, trailing, last_friday_close, skipped, model, clock, primitives, nxt
    ):
        return None
    return side, i
