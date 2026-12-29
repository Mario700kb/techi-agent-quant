"""LAB study: does a completed-bar condition on XAUUSD predict the next 5 or 15 minutes? (``techi-scalp-edge-study/1``).

It measures the move after a signal, before any stop or target exists (``docs/phase-3/SF_SCALP_EDGE.md``). Not a new engine:
statistics, control, correction and classes are ``factors`` unchanged (``evaluate``, ``classify``), three of the six conditions are its
own functions, the signals of protocol 6 come from one ``scalp_replay_p6`` run, data and costs pass the runner's checks.

* ``PLAN`` holds every number and was written before any result. ``plan_sha256`` binds it to the code that decides a value.
* :func:`run` reads prices only when ``MAQ_SCALP_EDGE_STUDY_AUTHORIZED`` equals that sha256, which the operator approves; its start
  mark lies in the evidence ledger, not beside the result, so one plan runs once whatever the output is called. Without it only :func:`readiness` works: it checks the files and counts usable bars, never an event.
* Events are not independent. Every p-value and interval resamples or clusters whole sessions, the sample size counts sessions, and
  the ``overlap`` check repeats the measurement on events whose windows do not touch.
* The checks of ``confirm`` (market direction, volatility, hour, overlap, doubled costs) can only take a PROMISING away.

    MAQ_SCALP_EDGE_STUDY_AUTHORIZED=<plan sha256> python -m research_engine.scalp_edge_study run --store DIR --out result.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import maq_api
import maq_markets.sessions
from maq_api.research import jobs
from maq_api.scalping import signals
from maq_api.scalping.config import ScalpingConfig

from . import backtest, engine, factors, runner, scalp_replay, scalp_replay_p6
from .cross_asset_study import StudyRefused, _file
from .factors import Event, View

FORMAT: Final = "techi-scalp-edge-study/1"
ENV: Final = "MAQ_SCALP_EDGE_STUDY_AUTHORIZED"
CLOCK: Final = "gmt2_gmt3_us_dst"
SCENARIOS: Final = ("base", "combined_stress", "doubled")

PLAN: Final[dict[str, Any]] = {
    "format": FORMAT,
    "written": "2026-12-25",
    "draft_sha256": "22101805b6c3c3bff9ee8b797e974bc8f69a564bc2f30da03404be99327dafe5",
    "horizons_minutes": [5, 15],
    "entry": "open of the next bar",
    "outcome": "signed move from that open to the open 5 / 15 minutes later, in ATR(14) of M5; no stop and no target",
    "control": "non-event bars of the same London hour and minute, same side, with their own error (factors.compare)",
    "hours_london": [7, 20],
    "parts": {
        "protocol_6": {
            "what": "the signals of protocol 6, unchanged, on M1",
            "groups": {"P01_breakout": "breakout", "P02_pullback": "pullback", "P03_reversion": "reversion"},
            "bar_minutes": 1, "lookback_bars": 0,
            "windows": {
                "2018-2019": ["1828d9a96010b00ba0de4f71bab6687ebdaca7ee356e0849fdc2e451f5324913", "2018-01-02", "2020-01-01"],
                "2020-2021": ["aff8b732b136e18de6b9f3ea59128e8bd2603d9e3b61fa58b97a60a714c1e863", "2020-01-02", "2021-12-01"],
            },
            "replay": {"runs": "one path per window under the base costs, re-priced with combined_stress", "balance": 4_000_000.0,
                       "daily_drawdown_limit": 0.05},
        },
        "mechanisms": {
            "what": "five mechanisms and one negative control on the broker's own M5 bars",
            "groups": {
                "S01_momentum": "|close[t] - close[t-3]| > 1.5 ATR: its direction; once until it falls back to 1.5 or below",
                "S02_failed_breakout": "the bar trades beyond the high (low) of the 20 bars before it and closes back inside: against the "
                                       "break; both sides on one bar: none",
                "S03_shock_reversion": "|close - open| > 2.5 ATR of the bar before: against it",
                "S04_compression_breakout": "ATR14 < 0.8 x its mean over 100 bars and a close beyond the 20 bars before: its direction",
                "S05_regime_pullback": "H1 trend (EMA20 against EMA50, at least 0.25 ATR of H1, completed H1 bars) and the M5 close crosses "
                                       "back over EMA20 to the trend's side",
                "S06_control": "EMA12 / EMA48 cross on M5: the negative control",
            },
            "bar_minutes": 5, "lookback_bars": 20,
            "windows": {
                "2024-2025": ["1a6e3a55e5c10bfa7a275162d5a04dbdb30cd35e234da793def0b76ae6f17ead", "2024-01-08", "2025-09-25"],
                "2019-2020": ["0722d296b781cbefa9012dacefb2dd3c2c0096e29bfd2c4eacc996045b07bdd3", "2019-01-14", "2020-12-01"],
            },
        },
    },
    # cp-0004: points of 0.01 USD, slippage per fill, commission per lot and round turn
    "costs": {
        "profile": "cp-0004", "profile_sha256": "4a3b59327239aa20d4b82dcf9733c5e95bef274058b65b11963468e705e02081",
        "spread_points": {"london_new_york": 20, "london": 22, "new_york": 25, "asia_london": 25, "asia": 35, "off_hours": 60},
        "slippage_points": 10, "commission_per_lot": 7.0,
        "combined_stress": {"spread_multiplier": 2, "slippage_add_points": 10, "commission_multiplier": 1},
        "doubled": {"spread_multiplier": 2, "slippage_add_points": 10, "commission_multiplier": 2},
    },
    "protocol": {**factors.PROTOCOL_DEFAULTS, "catalog": FORMAT, "timeframe": "M1 / M5", "horizons": "minutes / bar length",
                 "bootstrap": {**factors.PROTOCOL_DEFAULTS["bootstrap"], "seed": 20261225}},
    "decision": {
        "class": "factors.classify per part, unchanged: Benjamini-Hochberg over the part's rows",
        "confirm": "for the same horizon in BOTH windows, every check holds; otherwise the class is WEAK",
        "checks": {
            "direction": "edge against the same London hour on the other sessions of the same MONTH: lower 95 % bound above 0, and buys and sells both above 0",
            "volatility": "edge against the same hour on other sessions in the same third of ATR14 / its mean over 100 M5 bars: lower 95 % bound above 0",
            "hour": "edge above 0 without the group's best London hour",
            "overlap": "edge of events whose windows do not overlap (the first is kept): lower 95 % bound above 0",
            "doubled": "mean net of doubled spread, slippage and commission above 0",
        },
        "void": "S06_control PROMISING before the checks: the method is wrong, the whole study is void",
        "WEAK": "recorded only: no strategy, no second look with other numbers",
    },
    "budget": {"selection_units": 38, "executions": 40,
               "count": "36 rows (3 x 2 x 2 + 6 x 2 x 2) and the replay of protocol 6 in 2 windows (2 units, 4 executions)",
               "raise": "never: no added group, horizon, hour or threshold after the first result"},
    "excluded": ["2022-2023", "everything from 2025-09-25 on, so also the protected period", "the quarantined broker M1 file"],
    # what the draft left open, decided before any run
    "clarifications": [
        "the second M1 window ends with its data on 2021-12-01, not 2021-12-31; each window starts one day into its file",
        "events and control bars alike need every bar from the decision to the exit, on M5 also the 20 bars before: no window crosses a break",
        "ATR of an M1 decision is that of the last M5 bar completed at its close",
        "signals of both sides on one M1 bar are none, as in the live engine; cooldowns, open positions and the entry check do not remove one",
        "the replay uses an account of 4,000,000 USD: at the loss a trade that B0 had, it stays above the smallest lot for about 9,000 trades, more "
        "than two years; entries refused for their size are counted (too_small), and a replay with any is reported as ending early",
        "doubled costs are a price column of the same rows, not another look; combined_stress decides as registered (commission not doubled)",
        "the checks were asked for by the operator on 2026-12-25 and only lower a class",
    ],
}  # fmt: skip

#: the sources that decide a value, beside the replay's identity (which holds the runner's, the signals' and the configuration's)
SOURCES: Final = ("factory/mt5_export.py", "factory/timezone.py", "factory/timeframes.py", "research/spans.py",
                          "research/jobs.py", "research/acquisition/clock.py")  # the last two decide refusals
#: where a start is recorded: a fixed place, so that another output name or another copy of the data is no second run
MARKS: Final = Path(__file__).resolve().parents[1] / "docs" / "evidence" / "ledger"
CONTRACT: Final = {"point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01, "contract_size": 100.0}


def configuration() -> ScalpingConfig:
    return ScalpingConfig(daily_drawdown_limit=PLAN["parts"]["protocol_6"]["replay"]["daily_drawdown_limit"])


def plan_sha256() -> str:
    """The identity the operator approves: the plan and every source that decides a value."""
    package, here = Path(maq_api.__file__).resolve().parent, Path(__file__).resolve()
    paths = [*(package / name for name in SOURCES), here, here.with_name("cross_asset_study.py"), Path(maq_markets.sessions.__file__)]
    files = {f"{p.parent.name}/{p.name}": hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    return hashlib.sha256(runner.canonical({"plan": PLAN, "sources": files, "factors": factors.catalog_sha256(),
                                            "replay": scalp_replay_p6.identity(configuration())})).hexdigest()  # fmt: skip


# ------------------------------------------------------------------ costs and data
def costing(scenario: str = "base") -> runner.Costing:
    """The plan's costs as a ``techi-research-costs/2`` document, so that the runner's own data checks apply."""
    c = PLAN["costs"]
    doc = {
        "format": runner.COSTS_FORMAT_V2, "timezone_rule": CLOCK,
        "cost_profile": {"format": runner.COST_PROFILE_FORMAT, "key": c["profile"], "version": 1, "sha256": c["profile_sha256"]},
        "spread_model": {"kind": "session_buckets", "unit": "points",
                         "buckets": {b: {"value": float(v), "basis": "modeled"} for b, v in c["spread_points"].items()}},
        "execution": {"slippage_points": {"value": float(c["slippage_points"]), "basis": "modeled"},
                      "commission_per_lot_round_turn": {"value": c["commission_per_lot"], "unit": "USD", "basis": "modeled",
                                                        "status": "provisional"},
                      "latency_ms": {"value": None, "basis": "unavailable", "simulated": False}},
        "swap": {"long_points": None, "short_points": None, "basis": "unavailable"},
        "scenario": {"id": scenario, **(c[scenario] if scenario != "base" else
                                        {"spread_multiplier": 1, "slippage_add_points": 0, "commission_multiplier": 1})},
        "contract": CONTRACT,
    }  # fmt: skip
    return runner.load_costing(runner.canonical(doc))


def cost_models() -> dict[str, factors.CostModel]:
    def of(costs: engine.Costs) -> factors.CostModel:
        value = CONTRACT["contract_size"]
        return factors.CostModel(lambda bar: engine.bar_spread(bar, costs), costs.slippage, costs.commission_per_lot / value)

    return {name: of(costing(name).costs) for name in SCENARIOS}


@dataclass(frozen=True)
class Market:
    """One window of one part: the bars, the ATR(14) of M5 at every decision, that ATR over its 100-bar mean, and the events.
    ``market``: real prices, which only an authorized run may measure; only synthetic ones are declared False."""

    view: View
    ratio: list[float | None]
    lo: int
    hi: int
    minutes: int
    lookback: int
    events: dict[str, list[Event]]
    market: bool = True

    def usable(self, h: int) -> View:
        """The view in which only a decision inside the hours, with every bar it needs, has an ATR: ``factors`` skips the others,
        as events and as control."""
        first, last = PLAN["hours_london"]
        v, step = self.view, timedelta(minutes=self.minutes)
        atr: list[float | None] = [None] * len(v)
        for i in range(max(self.lo, self.lookback), min(self.hi, len(v)) - h - 1):
            whole = v.bars[i + 1 + h].time - v.bars[i - self.lookback].time == (self.lookback + 1 + h) * step
            if whole and first <= v.london[i].hour < last and self.ratio[i] is not None:
                atr[i] = v.atr[i]
        return replace(v, atr=atr)


def _ratio(atr: Sequence[float | None], n: int = 100) -> list[float | None]:
    out: list[float | None] = [None] * len(atr)
    total, known = 0.0, 0
    for i, a in enumerate(atr):
        total, known = total + (a or 0.0), known + (a is not None)
        if i >= n:
            old = atr[i - n]
            total, known = total - (old or 0.0), known - (old is not None)
        if a is not None and known == n:
            out[i] = a / (total / n)
    return out


def _bounds(bars: Sequence[engine.Bar], window: jobs.Window) -> tuple[int, int]:
    lo = next((i for i, b in enumerate(bars) if b.time >= window.start), len(bars))
    return lo, next((i for i, b in enumerate(bars) if b.time >= window.end), len(bars))


def protocol_6(bars: Sequence[engine.Bar], window: jobs.Window, *, market: bool = True) -> tuple[Market, scalp_replay_p6.ReplayP6]:
    """Part 1: one run of the protocol 6 replay gives the trades and, whatever its book did, every signal."""
    if market:
        _require_authorization()
    part = PLAN["parts"]["protocol_6"]
    r = scalp_replay_p6.run_path(bars, window, costing().costs, engine.Contract(**CONTRACT), configuration(), part["replay"]["balance"])
    fives, at = backtest.aggregate_m1(r.bars, "M5")[0], {b.time: i for i, b in enumerate(r.bars)}
    slow = factors.atr_sma(fives, factors.ATR_N)
    slow_ratio = _ratio(slow)
    atr: list[float | None] = []
    ratio: list[float | None] = []
    k = 0
    for b in r.bars:  # the last M5 bar completed at this bar's close, unless it is stale
        end = b.time + timedelta(minutes=1)
        while k < len(fives) and fives[k].time + timedelta(minutes=5) <= end:
            k += 1
        fresh = k > 0 and end - fives[k - 1].time <= scalp_replay.M5_STALE
        atr.append(slow[k - 1] if fresh else None)
        ratio.append(slow_ratio[k - 1] if fresh else None)
    view = replace(factors.view(r.bars), atr=atr)
    events: dict[str, list[Event]] = {name: [] for name in part["groups"]}
    names = {v: k for k, v in part["groups"].items()}
    for when, strategy, side, *_ in r.decisions:
        events[names[strategy]].append((at[when], 1 if side == "BUY" else -1))
    return Market(view, ratio, *_bounds(r.bars, window), part["bar_minutes"], part["lookback_bars"], events, market), r


def mechanisms(bars: Sequence[engine.Bar], h1: Sequence[engine.Bar], window: jobs.Window, *, market: bool = True) -> Market:
    """Part 2: the six frozen conditions on M5 bars."""
    if market:
        _require_authorization()
    part = PLAN["parts"]["mechanisms"]
    v = factors.view([b for b in bars if b.time + timedelta(minutes=5) <= window.end])
    events = {"S01_momentum": s01_momentum(v), "S02_failed_breakout": s02_failed_breakout(v), "S03_shock_reversion": factors.f07_shock_reversion(v),
              "S04_compression_breakout": factors.f06_compression_breakout(v), "S05_regime_pullback": s05_regime_pullback(v, h1),
              "S06_control": factors.f12_trend_cross_control(v)}  # fmt: skip
    return Market(v, _ratio(v.atr), *_bounds(v.bars, window), part["bar_minutes"], part["lookback_bars"], events, market)


# ------------------------------------------------------------------ the conditions that ``factors`` does not have
def s01_momentum(v: View) -> list[Event]:
    out: list[Event] = []
    armed = True
    for i in range(3, len(v)):
        a = v.atr[i]
        if a is None:
            continue
        move = v.bars[i].close - v.bars[i - 3].close
        beyond = abs(move) > 1.5 * a
        if beyond and armed:
            out.append((i, 1 if move > 0 else -1))
        armed = not beyond
    return out


def s02_failed_breakout(v: View) -> list[Event]:
    out: list[Event] = []
    for i in range(20, len(v)):
        b, before = v.bars[i], v.bars[i - 20 : i]
        hi, lo = max(x.high for x in before), min(x.low for x in before)
        if not lo <= b.close <= hi:
            continue
        above, below = b.high > hi, b.low < lo
        if above != below:
            out.append((i, -1 if above else 1))
    return out


def s05_regime_pullback(v: View, h1: Sequence[engine.Bar]) -> list[Event]:
    closes = [b.close for b in v.bars]
    fast = factors.ema(closes, 20)
    out: list[Event] = []
    done, trend = 0, 0
    for i in range(200, len(v)):  # 10 x 20 bars of warm-up (C-01)
        end, k = v.bars[i].time + timedelta(minutes=5), done
        while k < len(h1) and h1[k].time + timedelta(hours=1) <= end:
            k += 1
        if k != done:
            done = k
            found = signals.trend(h1[max(0, done - scalp_replay.LIVE_BARS) : done])  # EMA20 / EMA50, 0.25 ATR
            trend = 0 if found is None else found[0]
        now, before = fast[i], fast[i - 1]
        if not trend or now is None or before is None:
            continue
        if trend * (closes[i - 1] - before) <= 0 < trend * (closes[i] - now):
            out.append((i, trend))
    return out


# ------------------------------------------------------------------ one row and its checks
Key = Callable[[int], Hashable]


def matched_means(v: View, h: int, lo: int, hi: int, exclude: set[int], key: Key) -> Callable[[int], float | None]:
    """The control of an event in a smaller cell than ``factors.compare``: the mean of the cell's non-event bars of all OTHER
    sessions. The event's own session is left out: the bars just before an event contain the move that made it."""
    total: dict[Hashable, list[float]] = defaultdict(lambda: [0.0, 0.0])
    own: dict[tuple[Hashable, Any], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for i in range(lo, hi):
        a, x = v.atr[i], i + 1 + h
        if a and x < hi and i not in exclude:
            move, cell = (v.bars[x].open - v.bars[i + 1].open) / a, key(i)
            for acc in (total[cell], own[cell, v.session[i]]):
                acc[0] += move
                acc[1] += 1

    def mean(i: int) -> float | None:
        (s, n), (s0, n0) = total.get(key(i), (0.0, 0.0)), own.get((key(i), v.session[i]), (0.0, 0.0))
        return (s - s0) / (n - n0) if n > n0 else None

    return mean


def infer(rows: Sequence[Mapping[str, Any]], values: Sequence[float], seed: int, control_error: Mapping[Any, float] | None = None) -> dict[str, Any]:
    """Mean, interval and the larger of the two session-clustered p-values: never one event = one observation."""
    if not values:
        return {"n": 0, "edge": None, "ci_low": None, "p": 1.0}
    b, days = PLAN["protocol"]["bootstrap"], [r["day"] for r in rows]
    boot = factors.block_bootstrap(values, days, draws=b["draws"], block=b["block_sessions"], seed=seed, ci=b["ci"], min_blocks=b["min_blocks"],
                                   control_error=control_error)  # fmt: skip
    low = None if math.isnan(boot["ci_low"]) else round(boot["ci_low"], 6)
    return {"n": len(values), "edge": round(boot["mean"], 6), "ci_low": low, "p": round(max(boot["p"], factors.cluster_p(values, days, control_error)), 6)}


def separate(rows: Sequence[Mapping[str, Any]], h: int) -> list[int]:
    """Positions of the events that start after the window of the last kept one has ended."""
    kept: list[int] = []
    for k, r in enumerate(rows):
        if not kept or r["i"] >= rows[kept[-1]]["i"] + h:
            kept.append(k)
    return kept


def _above(x: float | None) -> bool:
    return x is not None and x > 0


def checks(m: Market, v: View, name: str, events: Sequence[Event], h: int, cost: Mapping[str, factors.CostModel]) -> dict[str, Any]:
    """What else could explain a row's edge: the market's direction, its volatility, one hour, or one move counted many times."""
    events = sorted(events)
    rows = factors.outcomes(v, events, h, m.lo, m.hi, cost)
    exclude, seed = {i for i, _ in events}, PLAN["protocol"]["bootstrap"]["seed"] + 1000 * h + int(name[1:3])
    ratios = sorted(x for i in range(m.lo, m.hi) if v.atr[i] and (x := m.ratio[i]) is not None)
    cuts = [ratios[len(ratios) * q // 3] for q in (1, 2)] if ratios else [0.0, 0.0]

    def month(i: int) -> Hashable:
        return v.london[i].hour, v.london[i].year, v.london[i].month

    def third(i: int) -> Hashable:
        return v.london[i].hour, sum((m.ratio[i] or 0.0) >= c for c in cuts)

    def against(key: Key) -> tuple[list[dict[str, Any]], list[float]]:
        mean = matched_means(v, h, m.lo, m.hi, exclude, key)
        pairs = [(r, r["gross"] - r["side"] * c) for r in rows if (c := mean(r["i"])) is not None]
        return [r for r, _ in pairs], [e for _, e in pairs]

    in_month, by_month = against(month)
    in_third, by_third = against(third)
    every, rows = rows, factors.compare(v, rows, h, m.lo, m.hi, exclude).rows  # the registered control; only the costs count every event
    edge = [r["edge"] for r in rows]
    kept = separate(rows, h)
    apart = factors.compare(v, [rows[k] for k in kept], h, m.lo, m.hi, exclude)  # the control's error for these events alone
    alone = infer(apart.rows, apart.edges, seed, apart.control_error)
    hours: dict[int, list[float]] = defaultdict(list)
    for r, e in zip(rows, edge, strict=True):
        hours[r["hour"]].append(e)
    best = max(hours, key=lambda x: sum(hours[x]), default=None)
    rest = [e for x, es in hours.items() if x != best for e in es]
    sides = {s: _mean([e for r, e in zip(in_month, by_month, strict=True) if r["side"] == sign]) for s, sign in (("buy", 1), ("sell", -1))}
    direction, volatility = infer(in_month, by_month, seed), infer(in_third, by_third, seed)
    doubled, without_best = _mean([r["net_doubled"] for r in every]), _mean(rest)
    return {
        "net_doubled": doubled, "cost_doubled": _mean([r["cost_doubled"] for r in every]),
        "market_part": _mean([r["gross"] - e for r, e in zip(rows, edge, strict=True)]),  # gross = this + edge
        "direction": {**direction, **sides}, "volatility": volatility,
        "thirds": {str(q): _mean([e for r, e in zip(rows, edge, strict=True) if sum((m.ratio[r["i"]] or 0.0) >= c for c in cuts) == q])
                   for q in range(3)},
        "hours": {str(x): {"n": len(es), "edge": _mean(es)} for x, es in sorted(hours.items())}, "without_best_hour": without_best,
        "overlap": {**alone, "share_overlapping": round(1 - len(kept) / len(rows), 6) if rows else None},
        "excursions": _excursions(m, v, rows, h, exclude),
        "confirm": {"direction": _above(direction["ci_low"]) and _above(sides["buy"]) and _above(sides["sell"]),
                    "volatility": _above(volatility["ci_low"]), "hour": _above(without_best), "overlap": _above(alone["ci_low"]),
                    "doubled": _above(doubled)},
    }  # fmt: skip


def _mean(xs: Sequence[float]) -> float | None:
    return round(statistics.fmean(xs), 6) if xs else None


def _excursions(m: Market, v: View, rows: Sequence[Mapping[str, Any]], h: int, exclude: set[int]) -> dict[str, Any]:
    """Median best and worst move inside the horizon in ATR, of the events and of the control on the same sides. Described only."""

    def of(i: int, side: int) -> tuple[float, float]:
        window, entry, a = v.bars[i + 1 : i + 1 + h], v.bars[i + 1].open, float(v.atr[i] or math.nan)
        up, down = (max(b.high for b in window) - entry) / a, (entry - min(b.low for b in window)) / a
        return (up, down) if side > 0 else (down, up)

    mine = [of(r["i"], r["side"]) for r in rows]
    others = [of(i, 1) for i in range(m.lo, m.hi) if v.atr[i] and i not in exclude and i + 1 + h < m.hi]
    if not mine or not others:
        return {}
    buys = sum(r["side"] > 0 for r in rows) / len(rows)
    up, down = (statistics.median(x[k] for x in others) for k in (0, 1))
    return {"best": round(statistics.median(x[0] for x in mine), 4), "worst": round(statistics.median(x[1] for x in mine), 4),
            "control_best": round(buys * up + (1 - buys) * down, 4), "control_worst": round(buys * down + (1 - buys) * up, 4)}  # fmt: skip


def measure(m: Market) -> list[dict[str, Any]]:
    """Every group x horizon of one window: ``factors.evaluate`` unchanged, and the checks beside it."""
    if m.market:
        _require_authorization()
    cost, rows = cost_models(), []
    for minutes in PLAN["horizons_minutes"]:
        h = minutes // m.minutes
        v = m.usable(h)
        for name, events in m.events.items():
            row = factors.evaluate(v, name, events, h, m.lo, m.hi, cost, PLAN["protocol"])
            rows.append({**row, "minutes": minutes, **checks(m, v, name, events, h, cost)})
    return rows


# ------------------------------------------------------------------ the decision
def registered_pass(r: Mapping[str, Any]) -> bool:
    """The row condition inside ``factors.classify`` (equal by a test): which horizon carried the class."""
    p = PLAN["protocol"]
    return bool(r["bh_discovery"] and _above(r["edge_ci_low"]) and _above(r["net_combined_stress"]) and r["folds_positive"] >= 3
                and r["n_eff"] >= p["min_n_eff"])  # fmt: skip


def decide(windows: Mapping[str, Sequence[dict[str, Any]]]) -> dict[str, Any]:
    """One part: the registered class, then the checks, which only take away."""
    found = factors.classify(windows, PLAN["protocol"])
    for name, view in found["factors"].items():
        view["registered_class"] = view["class"]
        mine = [r for rows in windows.values() for r in rows if r["factor"] == name]
        carried = [h for h in PLAN["horizons_minutes"] if all(registered_pass(r) for r in mine if r["minutes"] == h)]
        view["confirmed_minutes"] = [h for h in carried if all(all(r["confirm"].values()) for r in mine if r["minutes"] == h)]
        if view["class"] == "PROMISING_EXPLORATORY" and not view["confirmed_minutes"]:
            view["class"] = "WEAK"
            view["failed_checks"] = sorted({c for r in mine if r["minutes"] in carried for c, ok in r["confirm"].items() if not ok})
    return found


def summary(r: scalp_replay_p6.ReplayP6) -> dict[str, Any]:
    """The replay's trades in R of ONE denominator, the planned loss. A diagnosis beside the rows, never a gate."""
    out = scalp_replay_p6.describe(r, {"combined_stress": costing("combined_stress").costs}, PLAN["parts"]["protocol_6"]["replay"]["balance"])
    seed = PLAN["protocol"]["bootstrap"]["seed"]

    def view(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        rows = [{"day": maq_markets.sessions.session_date(datetime.fromisoformat(t["fill"]))} for t in trades]
        gross = [t["before_costs"] / t["risk_money"] for t in trades]
        net = [t["net"]["base"] / t["risk_money"] for t in trades]
        return {"trades": len(trades), "inconclusive": sum(t["evidence"] == "inconclusive" for t in trades),
                "before_costs_r": infer(rows, gross, seed), "net_r": _mean(net),
                "net_stress_r": _mean([t["net"]["combined_stress"] / t["risk_money"] for t in trades]),
                "net_doubled_r": _mean([2 * n - g for n, g in zip(net, gross, strict=True)]),  # the costs taken twice, no new path
                "win_rate": _mean([float(n > 0) for n in net])}  # fmt: skip

    trades = out.pop("trades")
    groups = {"all": trades, **{f"{s}_{side}": [t for t in trades if (t["strategy"], t["side"]) == (s, side)]
                                for s in ("breakout", "pullback", "reversion") for side in ("BUY", "SELL")}}  # fmt: skip
    small = r.book.skipped.get("refused:volume_below_minimum", 0)
    return {**out, "last_fill": trades[-1]["fill"] if trades else None, "too_small": small, "ended_early": small > 0, "groups": {k: view(t) for k, t in groups.items()}}


# ------------------------------------------------------------------ files, readiness and the one run
def _load(store: Path, part: str, name: str) -> tuple[runner.Source, list[engine.Bar], jobs.Window]:
    """The checked file, its H1 bars (what the run derives is derived before the start mark) and the window."""
    sha, first, last = PLAN["parts"][part]["windows"][name]
    window = jobs.Window(start=datetime.fromisoformat(f"{first}T00:00:00+00:00"), end=datetime.fromisoformat(f"{last}T00:00:00+00:00"))
    raw, costs = _file(store, sha), costing()
    third_party, provenance = runner.check_header(raw, costs)
    source = runner.parse_source(raw, costs, third_party, provenance, "development")
    read = runner._span(source.bars[0].time, window.end, "development", "read range")
    if source.dataset_span["span_class"] != "D" or read["span_class"] != "D":
        raise StudyRefused("span_refused", name)
    if source.data_step != timedelta(minutes=PLAN["parts"][part]["bar_minutes"]):
        raise StudyRefused("timeframe_mismatch", name)
    if part == "protocol_6":
        backtest.aggregate_m1(source.bars, "M5")
        return source, backtest.aggregate_m1(source.bars, "H1")[0], window
    return source, runner.aggregate_export(source.export, CLOCK, "H1")[0], window


def readiness(store: Path) -> dict[str, Any]:
    """The files, their spans and the usable control bars. No event is looked for and no price is shown."""
    out: dict[str, Any] = {}
    for part, spec in PLAN["parts"].items():
        for name in spec["windows"]:
            source, _, window = _load(store, part, name)
            bars = [b for b in source.bars if b.time < window.end]
            v = factors.view(bars)
            m = Market(v, _ratio(v.atr), *_bounds(bars, window), spec["bar_minutes"], spec["lookback_bars"], {}, True)
            inside = sum(PLAN["hours_london"][0] <= t.hour < PLAN["hours_london"][1] for t in v.london[m.lo : m.hi])
            out[f"{part} {name}"] = {
                "first": bars[0].time.isoformat(), "last": bars[-1].time.isoformat(), "bars_in_hours": inside,
                "sessions": len(set(v.session[m.lo : m.hi])),
                "usable": {str(x): sum(a is not None for a in m.usable(x // m.minutes).atr) for x in PLAN["horizons_minutes"]}}  # fmt: skip
    return out


def _require_authorization() -> str:
    plan = plan_sha256()
    if os.environ.get(ENV) != plan:
        raise StudyRefused("not_authorized", f"{ENV} must name the approved plan {plan}")
    return plan


def _note(mark: Path, **facts: Any) -> None:
    with mark.open("a") as fh:
        fh.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), **facts}, sort_keys=True) + "\n")


def is_void(decisions: Mapping[str, Mapping[str, Any]]) -> bool:
    """The negative control passed by the registered rule, whatever the checks took away afterwards."""
    return bool(decisions["mechanisms"]["factors"]["S06_control"]["registered_class"] == "PROMISING_EXPLORATORY")


def run(store: Path, out: Path) -> dict[str, Any]:
    plan = _require_authorization()
    mark = MARKS / f"scalp_edge_{plan}.started.jsonl"
    if out.exists() or mark.exists():
        raise StudyRefused("already_run", str(out if out.exists() else mark))
    if not out.parent.is_dir() or not MARKS.is_dir():
        raise StudyRefused("no_place_for_the_result", str(out.parent if MARKS.is_dir() else MARKS))
    loaded = {(part, name): _load(store, part, name) for part, spec in PLAN["parts"].items() for name in spec["windows"]}
    mark.touch(exist_ok=False)  # from here on prices are measured: a second start is the operator's decision
    _note(mark, event="started", plan_sha256=plan, out=out.name)
    try:
        body = _measure_all(loaded, plan, mark)
        with out.open("x") as fh:
            json.dump(body, fh, indent=1, sort_keys=True)
    except BaseException as error:  # the looks already taken stay on record; the type only, never a value
        _note(mark, event="failed", error=type(error).__name__)
        raise
    _note(mark, event="finished", result_sha256=body["sha256"])
    return body


def _measure_all(loaded: Mapping[tuple[str, str], tuple[runner.Source, list[engine.Bar], jobs.Window]], plan: str, mark: Path) -> dict[str, Any]:
    rows: dict[str, dict[str, list[dict[str, Any]]]] = {part: {} for part in PLAN["parts"]}
    replays = {}
    for (part, name), (source, h1, window) in loaded.items():
        if part == "protocol_6":
            m, r = protocol_6(source.bars, window)
            replays[name] = summary(r)
        else:
            m = mechanisms(source.bars, h1, window)
        rows[part][name] = measure(m)
        _note(mark, event="measured", part=part, window=name, rows=len(rows[part][name]))
    decisions = {part: decide(found) for part, found in rows.items()}
    count = sum(len(x) for w in rows.values() for x in w.values())
    body = {"format": FORMAT, "plan_sha256": plan, "void": is_void(decisions), "decisions": decisions, "rows": rows, "replay_protocol_6": replays,
            "trials": {"selection_units": count + len(replays), "executions": count + 2 * len(replays)}}  # fmt: skip
    body["sha256"] = hashlib.sha256(runner.canonical(body)).hexdigest()
    return body


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research_engine.scalp_edge_study")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    for name in ("readiness", "run"):
        command = sub.add_parser(name)
        command.add_argument("--store", type=Path, required=True)
        if name == "run":
            command.add_argument("--out", type=Path, required=True)
    a = parser.parse_args(argv)
    try:
        if a.command == "plan":
            body: dict[str, Any] = {"plan_sha256": plan_sha256(), "plan": PLAN}
        elif a.command == "readiness":
            body = {"plan_sha256": plan_sha256(), "readiness": readiness(a.store)}
        else:
            body = {k: v for k, v in run(a.store, a.out).items() if k in ("plan_sha256", "void", "decisions", "trials", "sha256")}
    except (StudyRefused, runner.RunError) as error:
        print(f"REFUSED {error}", file=sys.stderr)
        return 3
    print(json.dumps(body, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
