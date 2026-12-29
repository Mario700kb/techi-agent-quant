"""Market Factor Discovery FS-1 (``techi-factor-study/1``, catalog ``techi-fs1/1``): does a CAUSAL XAUUSD signal predict
the forward price move, net of the modeled execution cost, better than the same hour of other days? Pure, deterministic,
standard library only. Runs in the research sandbox as a screening job with ``purpose: factor_study`` (the launcher's
screen inputs: job, batch = the frozen protocol, dataset, base and combined-stress costs). NEVER evidence, never a gate,
never a strategy: the result stays on the job; a promising factor is exploratory only.

Data: the job's registered MT5 M5 export, aggregated to H1 by ``techi-aggregate/1`` (complete buckets only). The whole
read range (warm-up included) must be D (``spans``); a decision bar t and its exit bar t+1+h both lie in the window.

Outcome of an event at the close of H1 bar t with predicted side s (+1 / -1), horizon h bars:
  gross_h = s x (open[t+1+h] - open[t+1]) / ATR14(t)                                 (bid prices, no cost)
  net_h   = gross_h - (spread at the paying fill + 2 x slippage + commission / value per price) / ATR14(t)
           (BUY pays the entry spread, SELL the exit spread; the job's base and combined_stress cost models)
Time-matched control (``compare``; corrected 2026-12-29, defects L2 to L4 of docs/phase-3/SF_EDGE_DISCOVERY_1.md):
c_h(t) = s x (mean over NON-event bars at the same London hour AND minute of (open[k+1+h] - open[k+1]) / ATR14(k));
edge_h = gross_h - c_h: the part of the move the time of day (and the gold drift at that time) does not explain. The
control's own error is part of the interval and of both p-values, by day. Primary endpoint: mean edge_h > 0 (one-sided), day-block bootstrap (20 sessions per block, 2,000 draws, seed
fixed by the protocol), centred percentile p-value; the study-wide Benjamini-Hochberg correction is applied by the
API over every (factor, horizon, span) row (``classify``).
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import statistics
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_markets import sessions as session_calendar
from research_engine import engine

STUDY_FORMAT: Final = "techi-factor-study/1"
BATCH_FORMAT: Final = "techi-factor-batch/1"
CATALOG: Final = "techi-fs1/1"
LONDON: Final = ZoneInfo("Europe/London")
NEW_YORK: Final = ZoneInfo("America/New_York")
HORIZONS: Final = (1, 4, 8)
ATR_N: Final = 14
#: the frozen statistical protocol of FS-1 (part of the batch; a different value is a different study)
PROTOCOL_DEFAULTS: Final[dict[str, Any]] = {
    "catalog": CATALOG, "timeframe": "H1", "horizons": list(HORIZONS), "atr": ATR_N,
    "bootstrap": {"draws": 2000, "block_sessions": 5, "seed": 20261214, "ci": 0.95, "min_blocks": 20},
    "folds": 4, "min_n_eff": 100, "bh_q": 0.10, "nominal_alpha": 0.05,
    "p_value": "max(day-block bootstrap p, day-cluster-robust normal p with the lag-1 inflation (1 + rho) / (1 - rho), "
               "rho >= 0); fewer than min_blocks blocks holding events: p = 1 (insufficient)",
    "control": "same London hour and minute, non-event bars of at least 30 days, same side, with the control's own error; "
               "a one-sided event of every day at its time: the rest of the same day; neither: p = 1",
    "primary_endpoint": "mean edge_h > 0 (one-sided), day-block bootstrap",
    "promising_rule": "BH(q) discovery AND edge CI low > 0 AND net(combined_stress) mean > 0 AND >= 3/4 folds "
                      "positive AND n_eff >= min_n_eff, in BOTH D spans, for at least one horizon",
}  # fmt: skip


class FactorError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


# ---------------------------------------------------------------------------- the H1 view
@dataclass(frozen=True)
class View:
    bars: list[engine.Bar]
    atr: list[float | None]
    london: list[datetime]
    session: list[date]

    def __len__(self) -> int:
        return len(self.bars)


def atr_sma(bars: Sequence[engine.Bar], n: int) -> list[float | None]:
    """ATR as the simple mean of true range (C-03, the engine's definition), point in time."""
    tr: list[float | None] = [None]
    for i in range(1, len(bars)):
        b, pc = bars[i], bars[i - 1].close
        tr.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    out: list[float | None] = [None] * len(bars)
    for i in range(n, len(bars)):
        window = tr[i - n + 1 : i + 1]
        out[i] = sum(x for x in window if x is not None) / n
    return out


def ema(values: Sequence[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < n:
        return out
    a, e = 2 / (n + 1), sum(values[:n]) / n
    out[n - 1] = e
    for i in range(n, len(values)):
        e = a * values[i] + (1 - a) * e
        out[i] = e
    return out


def view(bars: Sequence[engine.Bar]) -> View:
    return View(list(bars), atr_sma(bars, ATR_N), [b.time.astimezone(LONDON) for b in bars],
                [session_calendar.session_date(b.time) for b in bars])  # fmt: skip


# ---------------------------------------------------------------------------- the frozen catalog techi-fs1/1
Event = tuple[int, int]  # (decision bar index, side)


def _in(t: time, lo: str, hi: str) -> bool:
    return time.fromisoformat(lo) <= t < time.fromisoformat(hi)


def _range_by_day(v: View, lo: str, hi: str) -> dict[date, tuple[float, float, int]]:
    """High, low and LAST bar index of the London-clock window [lo, hi) per London date (bars by their open)."""
    out: dict[date, tuple[float, float, int]] = {}
    for i, b in enumerate(v.bars):
        lt = v.london[i]
        if _in(lt.time(), lo, hi):
            h, low, _ = out.get(lt.date(), (-math.inf, math.inf, i))
            out[lt.date()] = (max(h, b.high), min(low, b.low), i)
    return out


def f01_long_drift(v: View) -> list[Event]:
    """Context baseline: long at every bar 08:00-16:00 London (the gold drift at the active hours). No time control."""
    return [(i, 1) for i in range(len(v)) if _in(v.london[i].time(), "08:00", "16:00")]


def f02_london_orb_break(v: View) -> list[Event]:
    """Session breakout: the first H1 close beyond the 07:00-10:00 London range, 10:00-13:00 London, its direction."""
    rng, seen, out = _range_by_day(v, "07:00", "10:00"), set(), []
    for i, b in enumerate(v.bars):
        d, t = v.london[i].date(), v.london[i].time()
        if d in seen or d not in rng or not _in(t, "10:00", "13:00") or i <= rng[d][2]:
            continue
        hi, lo, _ = rng[d]
        if b.close > hi or b.close < lo:
            out.append((i, 1 if b.close > hi else -1))
            seen.add(d)
    return out


def f03_london_failed_break(v: View) -> list[Event]:
    """Failed breakout: a 10:00-13:00 London bar trades beyond the opening range but closes back inside; fade it."""
    rng, seen, out = _range_by_day(v, "07:00", "10:00"), set(), []
    for i, b in enumerate(v.bars):
        d, t = v.london[i].date(), v.london[i].time()
        if d in seen or d not in rng or not _in(t, "10:00", "13:00") or i <= rng[d][2]:
            continue
        hi, lo, _ = rng[d]
        if b.high > hi and b.close <= hi:
            out.append((i, -1))
            seen.add(d)
        elif b.low < lo and b.close >= lo:
            out.append((i, 1))
            seen.add(d)
    return out


def _prev_session_levels(v: View) -> list[tuple[float, float] | None]:
    """High / low of the previous COMPLETED xau-session-17ny/1 session, known at bar i."""
    by: dict[date, tuple[float, float]] = {}
    for b, s in zip(v.bars, v.session, strict=True):
        h, low = by.get(s, (-math.inf, math.inf))
        by[s] = (max(h, b.high), min(low, b.low))
    days = sorted(by)
    prev = {days[k]: by[days[k - 1]] for k in range(1, len(days))}
    return [prev.get(s) for s in v.session]


def f04_prev_session_sweep(v: View) -> list[Event]:
    """Liquidity sweep and reclaim of the previous session's high / low (one per session and side)."""
    levels, seen, out = _prev_session_levels(v), set(), []
    for i, b in enumerate(v.bars):
        lv = levels[i]
        if lv is None:
            continue
        hi, lo = lv
        if b.high > hi and b.close < hi and (v.session[i], -1) not in seen:
            out.append((i, -1))
            seen.add((v.session[i], -1))
        elif b.low < lo and b.close > lo and (v.session[i], 1) not in seen:
            out.append((i, 1))
            seen.add((v.session[i], 1))
    return out


def f05_asia_sweep(v: View) -> list[Event]:
    """Sweep and reclaim of the 00:00-07:00 London (Asia) range, 07:00-12:00 London, once per day and side."""
    rng, seen, out = _range_by_day(v, "00:00", "07:00"), set(), []
    for i, b in enumerate(v.bars):
        d, t = v.london[i].date(), v.london[i].time()
        if d not in rng or not _in(t, "07:00", "12:00") or i <= rng[d][2]:
            continue
        hi, lo, _ = rng[d]
        if b.high > hi and b.close < hi and (d, -1) not in seen:
            out.append((i, -1))
            seen.add((d, -1))
        elif b.low < lo and b.close > lo and (d, 1) not in seen:
            out.append((i, 1))
            seen.add((d, 1))
    return out


def f06_compression_breakout(v: View) -> list[Event]:
    """Volatility compression then expansion: ATR14 / mean(ATR14 over 100 bars) < 0.8 and a close beyond the previous
    20-bar high (low): its direction."""
    out = []
    for i in range(120, len(v)):
        a = v.atr[i]
        hist = [x for x in v.atr[i - 99 : i + 1] if x is not None]
        if a is None or len(hist) < 100 or a >= 0.8 * statistics.fmean(hist):
            continue
        hi = max(b.high for b in v.bars[i - 20 : i])
        lo = min(b.low for b in v.bars[i - 20 : i])
        if v.bars[i].close > hi:
            out.append((i, 1))
        elif v.bars[i].close < lo:
            out.append((i, -1))
    return out


def f07_shock_reversion(v: View) -> list[Event]:
    """Mean reversion after a shock bar: |close - open| > 2.5 x ATR14 of the previous bar; fade its direction."""
    out = []
    for i in range(1, len(v)):
        a, b = v.atr[i - 1], v.bars[i]
        if a and abs(b.close - b.open) > 2.5 * a:
            out.append((i, -1 if b.close > b.open else 1))
    return out


def f08_trend_pullback(v: View) -> list[Event]:
    """Trend continuation: EMA20 above (below) EMA100 and the close crosses back above (below) EMA20 after a pullback."""
    closes = [b.close for b in v.bars]
    e20, e100 = ema(closes, 20), ema(closes, 100)
    out = []
    for i in range(1000, len(v)):  # 10 x 100 bars of warm-up (C-01)
        a, b, pa, pb = e20[i], e100[i], e20[i - 1], closes[i - 1]
        if a is None or b is None or pa is None:
            continue
        if a > b and pb <= pa and closes[i] > a:
            out.append((i, 1))
        elif a < b and pb >= pa and closes[i] < a:
            out.append((i, -1))
    return out


def f09_trend_exhaustion(v: View) -> list[Event]:
    """Exhaustion: the 5-bar move exceeds 3 x ATR14; fade it (once until the condition resets)."""
    out, armed = [], True
    for i in range(6, len(v)):
        a = v.atr[i]
        if a is None:
            continue
        move = v.bars[i].close - v.bars[i - 5].close
        if abs(move) > 3 * a:
            if armed:
                out.append((i, -1 if move > 0 else 1))
                armed = False
        else:
            armed = True
    return out


def f10_london_to_ny(v: View) -> list[Event]:
    """Intraday session momentum: at the bar opening 12:00 London, the 07:00-12:00 London move (> 0.5 ATR14) continues."""
    out, start = [], {}
    for i in range(len(v)):
        lt = v.london[i]
        if lt.time() == time(7, 0):
            start[lt.date()] = v.bars[i].open
        if lt.time() == time(11, 0) and lt.date() in start and v.atr[i]:
            move = v.bars[i].close - start[lt.date()]
            if abs(move) > 0.5 * float(v.atr[i] or 0):
                out.append((i, 1 if move > 0 else -1))
    return out


def f11_asia_position(v: View) -> list[Event]:
    """Session context: at the 06:00-07:00 London bar close, a close in the top (bottom) 20 % of the Asia range
    continues."""
    rng, out = _range_by_day(v, "00:00", "07:00"), []
    for i in range(len(v)):
        lt = v.london[i]
        if lt.time() != time(6, 0) or lt.date() not in rng:
            continue
        hi, lo, _ = rng[lt.date()]
        if hi - lo <= 0:
            continue
        pos = (v.bars[i].close - lo) / (hi - lo)
        if pos > 0.8:
            out.append((i, 1))
        elif pos < 0.2:
            out.append((i, -1))
    return out


def f12_trend_cross_control(v: View) -> list[Event]:
    """NEGATIVE CONTROL (the family the strategy factory searched 1,300+ times): EMA12 / EMA48 cross, its direction."""
    closes = [b.close for b in v.bars]
    e12, e48 = ema(closes, 12), ema(closes, 48)
    out = []
    for i in range(480, len(v)):
        a, b, pa, pb = e12[i], e48[i], e12[i - 1], e48[i - 1]
        if None in (a, b, pa, pb):
            continue
        if pa <= pb and a > b:  # type: ignore[operator]
            out.append((i, 1))
        elif pa >= pb and a < b:  # type: ignore[operator]
            out.append((i, -1))
    return out


FACTORS: Final[dict[str, tuple[str, Callable[[View], list[Event]]]]] = {
    "F01_long_drift": ("context: gold drift at active hours (no time control)", f01_long_drift),
    "F02_london_orb_break": ("session breakout", f02_london_orb_break),
    "F03_london_failed_break": ("failed breakout", f03_london_failed_break),
    "F04_prev_session_sweep": ("liquidity sweep and reclaim (previous session high/low)", f04_prev_session_sweep),
    "F05_asia_sweep": ("liquidity sweep and reclaim (Asia range)", f05_asia_sweep),
    "F06_compression_breakout": ("volatility compression then expansion", f06_compression_breakout),
    "F07_shock_reversion": ("mean reversion after a shock bar", f07_shock_reversion),
    "F08_trend_pullback": ("trend continuation after a pullback", f08_trend_pullback),
    "F09_trend_exhaustion": ("trend exhaustion", f09_trend_exhaustion),
    "F10_london_to_ny": ("intraday session momentum London -> New York", f10_london_to_ny),
    "F11_asia_position": ("session context: position in the Asia range", f11_asia_position),
    "F12_trend_cross_control": ("NEGATIVE CONTROL: the factory's trend-cross family", f12_trend_cross_control),
}  # fmt: skip
NO_TIME_CONTROL: Final = frozenset({"F01_long_drift"})


def catalog_sha256() -> str:
    """Identity of the catalog: names, mechanisms and this module's source bytes (any code change = a new identity)."""
    import inspect
    import sys

    src = inspect.getsource(sys.modules[__name__])
    body = json.dumps({"catalog": CATALOG, "factors": {k: m for k, (m, _) in FACTORS.items()}}, sort_keys=True)
    return hashlib.sha256((body + src).encode()).hexdigest()


# ---------------------------------------------------------------------------- outcomes and statistics
@dataclass(frozen=True)
class CostModel:
    spread_at: Callable[[engine.Bar], float]
    slippage: float
    commission_price: float  # commission per lot / value per price unit and lot


def outcomes(v: View, events: Sequence[Event], h: int, lo: int, hi: int, cost: Mapping[str, CostModel]
             ) -> list[dict[str, Any]]:  # fmt: skip
    """Per event inside [lo, hi): gross, net per cost scenario, the session date and the London hour."""
    out = []
    for i, s in events:
        e, x = i + 1, i + 1 + h
        a = v.atr[i]
        if i < lo or x >= hi or not a or a <= 0:
            continue
        move = v.bars[x].open - v.bars[e].open
        row = {"i": i, "side": s, "day": v.session[i], "hour": v.london[i].hour, "gross": s * move / a, "atr": a}
        for name, cm in cost.items():
            paying = v.bars[e] if s > 0 else v.bars[x]
            c = cm.spread_at(paying) + 2 * cm.slippage + cm.commission_price
            row[f"net_{name}"] = (s * move - c) / a
            row[f"cost_{name}"] = c / a
        out.append(row)
    return out


#: fewer days without the event at its time of day are no control: their mean is a few bars (L2)
MIN_CONTROL_DAYS: Final = 30
#: a row answers only when at least this share of its events has a control (as ``cross_market`` asks of its doubles)
MIN_CONTROLLED: Final = 0.8


@dataclass(frozen=True)
class Compared:
    """The events that have a control (``rows``, each with ``edge`` and ``control``), and per session what the control's
    own scatter adds to the SUM of the edges (it sums to zero: it moves no mean, only the error)."""

    rows: list[dict[str, Any]]
    control_error: dict[date, float]
    basis: dict[str, int]  # events by control: clock, rest_of_day, none

    @property
    def enough(self) -> bool:
        return sum(self.basis.values()) > 0 and len(self.rows) >= MIN_CONTROLLED * sum(self.basis.values())

    @property
    def edges(self) -> list[float]:
        return [r["edge"] for r in self.rows]


def compare(v: View, rows: Sequence[Mapping[str, Any]], h: int, lo: int, hi: int, exclude: set[int]) -> Compared:
    """The time-matched control of ``outcomes`` rows. ``exclude``: every event bar.

    One cell is one time of day, hour and minute (L3). A cell with too few days without the event has no such control
    (L2). A one-sided event of EVERY day is a time of day and is compared with the rest of its own day. One missing day is
    enough to end that: the price may have chosen the days, and then the hours before the event are no control, nor is it
    the same question. Anything else has no control: it is counted, never compared with zero."""
    exclude = exclude | {r["i"] for r in rows}  # a row is never its own control

    def clock(i: int) -> tuple[int, int]:
        return v.london[i].hour, v.london[i].minute

    def move(i: int) -> float | None:
        a = v.atr[i]
        return None if i + 1 + h >= hi or not a or a <= 0 else (v.bars[i + 1 + h].open - v.bars[i + 1].open) / a

    wanted = {clock(r["i"]) for r in rows}
    free: dict[tuple[int, int], list[tuple[date, float]]] = defaultdict(list)
    held: dict[tuple[int, int], set[date]] = defaultdict(set)
    sides: dict[tuple[int, int], set[int]] = defaultdict(set)
    session: dict[date, list[int]] = defaultdict(list)
    for r in rows:
        held[clock(r["i"])].add(r["day"])
        sides[clock(r["i"])].add(r["side"])
    for i in range(lo, hi):
        session[v.session[i]].append(i)
        if i not in exclude and clock(i) in wanted and (x := move(i)) is not None:
            free[clock(i)].append((v.session[i], x))
    days = {c: len({d for d, _ in xs}) for c, xs in free.items()}
    usual = {c: statistics.fmean(x for _, x in xs) for c, xs in free.items() if days[c] >= MIN_CONTROL_DAYS}
    # days before the first event and after the last one are the warm-up and the end of the data, not a choice of the rule
    every = {c for c in wanted if c not in usual and len(sides[c]) == 1 and len(held[c]) >= MIN_CONTROL_DAYS
             and not any(min(held[c]) <= d <= max(held[c]) for d, _ in free.get(c, []))}  # fmt: skip

    def rest(r: Mapping[str, Any]) -> float | None:
        """The mean move of the same session's bars outside the event's window, over ``h`` bars. Each bar in units of the ATR
        known BEFORE it, as the event's own move is: the ATR at the event holds the hours before it, and a fall would shrink itself."""
        own = [k for k in session[r["day"]] if k + 1 < hi and v.session[k + 1] == r["day"] and not r["i"] + 1 <= k < r["i"] + 1 + h]
        steps = [(v.bars[k + 1].open - v.bars[k].open) / a for k in own if k and (a := v.atr[k - 1])]
        return h * statistics.fmean(steps) if len(steps) >= max(h, 4) else None

    out: list[dict[str, Any]] = []
    basis = {"clock": 0, "rest_of_day": 0, "none": 0}
    used: dict[tuple[int, int], int] = defaultdict(int)
    for r in rows:
        c = clock(r["i"])
        control = usual.get(c) if c in usual else rest(r) if c in every else None
        kind = "none" if control is None else "clock" if c in usual else "rest_of_day"
        basis[kind] += 1
        if control is not None:
            out.append({**r, "edge": r["gross"] - r["side"] * control, "control": kind})
            used[c] += r["side"] if c in usual else 0
    error: dict[date, float] = defaultdict(float)
    for c, signed in used.items():  # edge sum = gross sum - sum over the cells of (signed events x the cell's mean)
        if c in usual and signed:
            for d, x in free[c]:
                error[d] -= signed * (x - usual[c]) / len(free[c])
    return Compared(out, dict(error), basis)


def block_bootstrap(values: Sequence[float], days: Sequence[date], *, draws: int, block: int, seed: int,
                    ci: float, min_blocks: int = 1, control_error: Mapping[date, float] | None = None
                    ) -> dict[str, float]:  # fmt: skip
    """Day-block bootstrap of the mean: consecutive sessions in blocks of ``block``; blocks resampled with replacement.
    p = one-sided centred percentile p-value for mean > 0. ``control_error``: what a session adds to the sum through the
    control (``Compared``); ``min_blocks`` counts sessions with an event only. The control's sessions stand between those
    of the events and would thin out a dependence among them: the wider interval and the larger p of both views count."""
    extra = control_error or {}
    if not values:
        return {"mean": math.nan, "ci_low": math.nan, "ci_high": math.nan, "p": 1.0}
    alone = block_bootstrap(values, days, draws=draws, block=block, seed=seed, ci=ci, min_blocks=min_blocks) if extra else None
    order = sorted({*days, *extra})
    idx = {d: k // block for k, d in enumerate(order)}
    nb = max(idx.values()) + 1
    holding = (len(set(days)) - 1) // block + 1  # ``block`` sessions WITH an event each: sessions of the control never count
    if holding < min_blocks:  # too few independent blocks to estimate the sampling variance: never a discovery
        mean = sum(values) / len(values)
        return {"mean": mean, "ci_low": math.nan, "ci_high": math.nan, "p": 1.0, "blocks": holding}
    sums, counts = [0.0] * nb, [0] * nb
    for x, d in zip(values, days, strict=True):
        sums[idx[d]] += x
        counts[idx[d]] += 1
    for d, x in extra.items():
        sums[idx[d]] += x
    mean = sum(values) / len(values)
    rng = random.Random(seed)  # noqa: S311 - a seeded, reproducible bootstrap, not a secret
    boots = []
    for _ in range(draws):
        s = c = 0.0
        for _ in range(nb):
            k = rng.randrange(nb)
            s += sums[k]
            c += counts[k]
        if c:
            boots.append(s / c)
    boots.sort()
    a = (1 - ci) / 2
    lo, hi = boots[int(a * (len(boots) - 1))], boots[int((1 - a) * (len(boots) - 1))]
    exceed = sum(1 for b in boots if b - mean >= mean)
    p = (exceed + 1) / (len(boots) + 1)
    if alone is not None:
        lo, hi, p = min(lo, alone["ci_low"]), max(hi, alone["ci_high"]), max(p, alone["p"])
    return {"mean": mean, "ci_low": lo, "ci_high": hi, "p": p, "blocks": holding}


def cluster_p(values: Sequence[float], days: Sequence[date], control_error: Mapping[date, float] | None = None) -> float:
    """One-sided normal p for mean > 0 with a day-cluster-robust variance, inflated by the lag-1 autocorrelation of the
    day residual sums ((1 + rho) / (1 - rho), rho clamped to [0, 0.9]: never deflated). Conservative companion of the
    bootstrap p. ``control_error`` as in ``block_bootstrap``; the small-sample factor counts the days with events, and the
    autocorrelation is the larger one of the days with events and of all days."""
    n = len(values)
    if n < 3:
        return 1.0
    mean = sum(values) / n
    by: dict[date, float] = defaultdict(float)
    for x, d in zip(values, days, strict=True):
        by[d] += x - mean
    g = len(by)
    if g < 3:
        return 1.0

    def lag1() -> float:
        sums = [by[d] for d in sorted(by)]
        den = sum(x * x for x in sums)
        return 0.0 if den == 0 else sum(sums[k] * sums[k - 1] for k in range(1, len(sums))) / den

    rho = lag1()
    for d, x in (control_error or {}).items():
        by[d] += x
    var = sum(x * x for x in by.values()) / (n * n) * g / (g - 1)
    rho = max(0.0, min(0.9, max(rho, lag1())))
    var *= (1 + rho) / (1 - rho)
    if var <= 0:
        return 1.0 if mean <= 0 else 0.0
    return 1 - statistics.NormalDist().cdf(mean / math.sqrt(var))


def n_eff(values: Sequence[float], days: Sequence[date]) -> dict[str, float]:
    """Effective sample size from the session-aggregated series: n_days x (1 - rho1) / (1 + rho1), rho1 clamped."""
    by: dict[date, float] = defaultdict(float)
    for x, d in zip(values, days, strict=True):
        by[d] += x
    series = [by[d] for d in sorted(by)]
    n = len(series)
    if n < 3:
        return {"days": n, "rho1": 0.0, "n_eff": float(n)}
    m = statistics.fmean(series)
    den = sum((x - m) ** 2 for x in series)
    rho = 0.0 if den == 0 else sum((series[k] - m) * (series[k - 1] - m) for k in range(1, n)) / den
    rho = max(-0.9, min(0.9, rho))
    return {"days": n, "rho1": round(rho, 6), "n_eff": max(1.0, min(n, n * (1 - rho) / (1 + rho)))}


def _mean(xs: Sequence[float]) -> float | None:
    return round(statistics.fmean(xs), 6) if xs else None


def evaluate(v: View, name: str, events: Sequence[Event], h: int, lo: int, hi: int, cost: Mapping[str, CostModel],
             protocol: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    rows = every = outcomes(v, events, h, lo, hi, cost)  # ``every``: an event without a control still pays its costs
    bs = protocol["bootstrap"]
    found = None if name in NO_TIME_CONTROL else compare(v, rows, h, lo, hi, {i for i, _ in events})
    if found is None:
        for r in rows:
            r["edge"] = r["gross"]
    else:
        rows = found.rows
    error = None if found is None else found.control_error
    edges, days = [r["edge"] for r in rows], [r["day"] for r in rows]
    boot = block_bootstrap(edges, days, draws=bs["draws"], block=bs["block_sessions"],
                           seed=bs["seed"] + 1000 * h + int(name[1:3]), ci=bs["ci"],
                           min_blocks=int(bs.get("min_blocks", 1)), control_error=error)  # fmt: skip
    p_cluster = cluster_p(edges, days, error) if edges else 1.0
    # too many events without a control: the row says nothing, and never "no edge"
    p_primary = max(boot["p"], p_cluster) if found is None or found.enough else 1.0
    ne = n_eff(edges, days)
    sd = statistics.stdev(edges) if len(edges) > 1 else math.nan
    folds = []
    k = max(1, int(protocol["folds"]))
    for f in range(k):
        part = [r["edge"] for r in rows if lo + (hi - lo) * f // k <= r["i"] < lo + (hi - lo) * (f + 1) // k]
        folds.append({"n": len(part), "edge": _mean(part)})
    atr_med = statistics.median([r["atr"] for r in rows]) if rows else None
    ordered = sorted((sum(r["edge"] for r in rows if r["day"] == d) for d in set(days)), reverse=True)
    pos_total = sum(x for x in ordered if x > 0)
    top = ordered[: max(1, len(ordered) // 20)]
    return {
        "factor": name, "h": h, "n_events": len(every), "n_days": ne["days"], "rho1": ne["rho1"],
        "n_eff": round(ne["n_eff"], 1), "control": None if found is None else found.basis,
        "controlled": found is None or found.enough,
        "gross": _mean([r["gross"] for r in every]),
        "net_base": _mean([r["net_base"] for r in every]), "net_combined_stress": _mean([r["net_combined_stress"] for r in every]),
        "cost_base": _mean([r["cost_base"] for r in every]), "cost_combined_stress": _mean([r["cost_combined_stress"] for r in every]),
        "edge": None if math.isnan(boot["mean"]) else round(boot["mean"], 6),
        "edge_ci_low": None if math.isnan(boot["ci_low"]) else round(boot["ci_low"], 6),
        "edge_ci_high": None if math.isnan(boot["ci_high"]) else round(boot["ci_high"], 6),
        "p": round(p_primary, 6), "p_bootstrap": round(boot["p"], 6), "p_cluster": round(p_cluster, 6),
        "blocks": boot.get("blocks", 0), "effect_size": None if not sd or math.isnan(sd) else round(boot["mean"] / sd, 6),
        "mde": None if not sd or math.isnan(sd) or ne["n_eff"] <= 0 else round(2.49 * sd / math.sqrt(ne["n_eff"]), 6),
        "folds": folds, "folds_positive": sum(1 for f in folds if f["edge"] is not None and f["edge"] > 0),
        "long": {"n": sum(1 for r in every if r["side"] > 0),
                 "net_combined_stress": _mean([r["net_combined_stress"] for r in every if r["side"] > 0])},
        "short": {"n": sum(1 for r in every if r["side"] < 0),
                  "net_combined_stress": _mean([r["net_combined_stress"] for r in every if r["side"] < 0])},
        "regime": {"high_vol": _mean([r["edge"] for r in rows if atr_med and r["atr"] > atr_med]),
                   "low_vol": _mean([r["edge"] for r in rows if atr_med and r["atr"] <= atr_med])},
        "sessions": {s: _mean([r["edge"] for r in rows if lo_h <= r["hour"] < hi_h])
                     for s, (lo_h, hi_h) in (("asia", (0, 7)), ("london", (7, 13)), ("new_york", (13, 21)))},
        "concentration_top5pct_days": None if pos_total <= 0 else round(sum(x for x in top if x > 0) / pos_total, 6),
    }  # fmt: skip


def study(bars: Sequence[engine.Bar], *, window_start: datetime, window_end: datetime, cost: Mapping[str, CostModel],
          protocol: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """Every frozen factor x horizon on one span's H1 bars (warm-up bars before ``window_start`` are read for the
    indicators only). Deterministic."""
    v = view(bars)
    lo = next((i for i, b in enumerate(v.bars) if b.time >= window_start), len(v))
    hi = next((i for i, b in enumerate(v.bars) if b.time >= window_end), len(v))
    if hi - lo < 500:
        raise FactorError("insufficient_bars", f"{hi - lo} H1 bars inside the window")
    rows = []
    counts = {}
    for name, (_, fn) in FACTORS.items():
        events = fn(v)
        counts[name] = sum(1 for i, _ in events if lo <= i < hi)
        for h in protocol["horizons"]:
            rows.append(evaluate(v, name, events, int(h), lo, hi, cost, protocol))
    return {"rows": rows, "events_in_window": counts, "h1_bars": hi - lo,
            "first_bar": v.bars[lo].time.isoformat(), "last_bar": v.bars[hi - 1].time.isoformat()}


# ---------------------------------------------------------------------------- study-wide correction and classes
def benjamini_hochberg(ps: Sequence[float], q: float) -> list[bool]:
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i])
    k_max = 0
    for rank, i in enumerate(order, 1):
        if ps[i] <= q * rank / m:
            k_max = rank
    out = [False] * m
    for rank, i in enumerate(order, 1):
        out[i] = rank <= k_max
    return out


CLASSES: Final = ("PROMISING_EXPLORATORY", "WEAK", "REJECTED", "INCONCLUSIVE")


def classify(spans: Mapping[str, Sequence[dict[str, Any]]], protocol: Mapping[str, Any]) -> dict[str, Any]:
    """The frozen FS-1 decision over every (factor, horizon, span) row: BH at q over ALL rows, then per factor:
    PROMISING_EXPLORATORY: some horizon passes (BH discovery, edge CI low > 0, net combined_stress > 0, >= 3/4 folds
      positive, n_eff >= min) in EVERY span;
    WEAK: not promising, but some row has edge > 0, nominal p < alpha and net combined_stress > 0;
    INCONCLUSIVE: no such row and some row of the factor has n_eff < min, or too few events with a control (not enough
      data to reject);
    REJECTED: otherwise (adequate data, no evidence). A span with a technical failure makes its rows missing:
    the factor can then be INCONCLUSIVE at best for that span."""
    flat = [(span, r) for span, rows in spans.items() for r in rows]
    bh = benjamini_hochberg([float(r["p"]) for _, r in flat], float(protocol["bh_q"]))
    for (_, r), d in zip(flat, bh, strict=True):
        r["bh_discovery"] = d
    min_n, alpha = float(protocol["min_n_eff"]), float(protocol["nominal_alpha"])

    def passes(r: Mapping[str, Any]) -> bool:
        return bool(r.get("bh_discovery") and (r.get("edge_ci_low") or 0) > 0
                    and (r.get("net_combined_stress") or 0) > 0 and r.get("folds_positive", 0) >= 3
                    and r.get("n_eff", 0) >= min_n)  # fmt: skip

    out: dict[str, Any] = {}
    names = sorted({r["factor"] for _, r in flat})
    for name in names:
        horizons = sorted({int(r["h"]) for _, r in flat if r["factor"] == name})
        mine = [(s, r) for s, r in flat if r["factor"] == name]
        promising = any(all(passes(r) for s, r in mine if int(r["h"]) == h) and
                        {s for s, r in mine if int(r["h"]) == h} == set(spans) for h in horizons)  # fmt: skip
        weak = any((r.get("edge") or 0) > 0 and float(r["p"]) < alpha and (r.get("net_combined_stress") or 0) > 0
                   for _, r in mine)  # fmt: skip
        thin = any(r.get("n_eff", 0) < min_n or not r.get("controlled", True) for _, r in mine)
        cls = ("PROMISING_EXPLORATORY" if promising else "WEAK" if weak else "INCONCLUSIVE" if thin else "REJECTED")
        out[name] = {"class": cls, "rows": len(mine), "bh_discoveries": sum(1 for _, r in mine if r["bh_discovery"])}
    return {"rows_tested": len(flat), "bh_q": protocol["bh_q"], "factors": out,
            "notice": "exploratory development-data screening: never a qualification, a gate or a strategy"}
