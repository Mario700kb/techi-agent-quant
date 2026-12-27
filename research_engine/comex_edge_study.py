"""LAB study: does COMEX order flow say something about the next minutes of XAUUSD that the price does not (``techi-comex-edge-study/1``)?

Not a new engine: statistics, control, correction and classes are ``factors`` unchanged, the checks are ``scalp_edge_study.checks``, the
signals of existing strategies are judged by ``intelligence.comex_replay``. New here are the flow figures and three checks (price, roll, late).
``comex_m1_study`` uses the same functions with its own plan on one-minute bars.

* ``PLAN`` holds every number and was written before any result. ``plan_sha256`` binds it to the code and to the data files.
* :func:`run` needs ``MAQ_COMEX_EDGE_STUDY_AUTHORIZED`` = that sha256, which the operator approves. One plan runs once (mark in the ledger).
* What it PRINTS is GO / NO-GO / INCONCLUSIVE and counts. Every figure stays in the local result file: whoever reads the output may be a
  hosted AI model (``research.comex.GRANTS``). Fixed rules and resampling only, no machine learning.

    MAQ_COMEX_EDGE_STUDY_AUTHORIZED=<plan sha256> python -m research_engine.comex_edge_study run --store DIR --cells FILE --out result.json
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import sys
from collections import defaultdict, deque
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import yaml

import maq_api
from maq_api.factory import spec as strategy_spec
from maq_api.features import orderflow as of
from maq_api.intelligence import comex_replay, scorecard
from maq_api.intelligence import comex_value as cv
from maq_api.intelligence.counterfactual import DataGateClosed
from maq_api.intelligence.scorecard import Decision
from maq_api.research import comex, jobs, rule_screen

from . import comex_cells, comex_report, engine, factors, runner
from . import scalp_edge_study as base
from .cross_asset_study import StudyRefused, _file
from .factors import Event, View

FORMAT: Final = "techi-comex-edge-study/1"
ENV: Final = "MAQ_COMEX_EDGE_STUDY_AUTHORIZED"
XAU_M5: Final = "1a6e3a55e5c10bfa7a275162d5a04dbdb30cd35e234da793def0b76ae6f17ead"
FIVE: Final = timedelta(minutes=5)
FLAGGED: Final = ("2024-01-07", "2024-01-14", "2024-01-21", "2024-01-28", "2024-02-04", "2024-02-11", "2024-02-18", "2024-02-25", "2024-03-03", "2024-03-10",
                  "2024-03-17", "2024-03-24", "2024-03-29", "2024-03-31", "2024-04-07", "2024-04-14", "2024-04-21", "2024-04-28", "2024-05-05", "2024-05-12",
                  "2024-05-19", "2024-05-26", "2024-06-09", "2024-06-16", "2024-06-23", "2025-04-18")  # fmt: skip

PLAN: Final[dict[str, Any]] = {
    "format": FORMAT,
    "written": "2026-12-27",
    "question": "does the flow of GC predict XAUUSD beyond what the price move of the same minutes already says, and by more than the costs",
    "data": {
        "xauusd": XAU_M5, "xauusd_note": "registered M5 export of the broker, development span",
        "comex": "Databento GLBX.MDP3 mbp-1, GC.v.0 (leading contract by the volume of the day before)",
        "cells_sha256": "fc7c00049b646a361d636726a1c3af16a32744dd2f10350e21c30cde5c2ddf19",  # the one-minute cells made by comex_cells
        "dataset_checks": "2026-12-27: 18 of 19 PASS; the one that fails is named in failed_check",
        # A check that fails and cannot be mended without hindsight. ``decision`` is the operator's, in words and with its date; without it nothing runs
        "failed_check": {
            "name": "gc_and_xauusd_move_together_every_month", "months": ["2025-01", "2025-08"],
            "cause": {  # tools/research/comex_apart.py, whose rule was written before its first answer
                "2025-01": "technical, and only on 2025-01-30: the last day of a contract, too thin. The study had left this day out before the cause was "
                           "looked for; on the days it reads the month passes",
                "2025-08": "the market: no repair of clocks, contracts, gaps or quotes brings it over the limit; the futures premium moved on "
                           "2025-08-07, 08 and 29 (news of a US tariff on gold bars on 2025-08-08)",
            },
            "why_kept": "the correlation of a month is known at its end and holds the moves after each event, so leaving a month out would favour the "
                        "study (independent review, 2026-12-27). No limit is changed",
            "deviation": "the first protocol allowed the run only when every check of the data passes. One fails, so this run departs from it",
            "decision": "operator, 2026-12-27, written: one run with all 66 trials and all months when the cause is the market and not a defect; because a "
                        "required check failed it is exploratory, not a successful validation of the first protocol",
            "standing": "EXPLORATORY",
        },
        # days that failed a check of comex_dataset, or that the vendor calls degraded. Named by the checks alone, before any event was looked for
        "left_out_days": ["2024-01-12", "2024-02-06", "2024-03-27", "2024-07-16", "2024-07-30", "2024-08-14", "2024-09-18", "2024-11-28", "2025-01-30",
                          "2025-02-18", "2025-03-28", "2025-05-29", "2025-07-30", "2025-08-11", "2025-09-17", "2025-09-24", *FLAGGED],
        "left_out_why": {
            "degraded, says the vendor": ["2024-09-18", "2025-09-17", "2025-09-24"],
            "rows that arrive before their event (a wrong clock)": ["2024-01-12", "2024-02-06", "2024-07-16", "2024-08-14", "2025-02-18", "2025-08-11",
                                                                    "2025-09-17", "2025-09-24"],
            "the last day of a contract, too thin for a figure every minute": ["2024-03-27", "2024-07-30", "2024-11-28", "2025-01-30", "2025-03-28",
                                                                               "2025-05-29", "2025-07-30"],
            "Sundays and holidays whose rows the vendor flags as unreliable (no study hours; the filter's signals come at all hours)": [*FLAGGED],
        },
    },
    "windows": {"2024": ["2024-01-29", "2025-01-01"], "2025": ["2025-01-01", "2025-09-25"]},
    "bar_minutes": 5,
    "hours_london": [7, 20],
    "decision": "close of an M5 bar of XAUUSD, T; the flow used arrived before T - 5 seconds",
    "entry": "open of the next XAUUSD bar",
    "outcome": "signed move from that open to the open h minutes later, in ATR(14) of M5; no stop and no target",
    "horizons_minutes": [5, 15, 60],
    "engines": {"scalping": [5, 15], "intraday": [15, 60]},
    "usual": "root mean square of the same figure in the same London hour of the 20 sessions before (at least 10); z = figure / usual",
    "groups": {
        "C01_quote_imbalance": "order flow imbalance of the best quote over 5 minutes / mean size of the quote: |z| >= 2, its direction",
        "C02_net_volume": "aggressive buys - sells (cumulative volume delta) over 15 minutes: |z| >= 2, its direction",
        "C03_delta_leads": "cumulative delta beyond its range of the 60 minutes before while the price is inside its own, |z| of 15 minutes >= 1: "
                           "direction of the delta",
        "C04_absorption": "net volume of 5 minutes |z| >= 2 that moved GC by less than 0.25 of the usual move to its side: against the flow",
        "C05_exhaustion": "GC beyond its high (low) of the 60 minutes before without net buying (selling) in these 5 minutes: against the move",
        "C06_backed_move": "GC moved at least 1.5 ATR in 15 minutes and the net volume agrees, z >= 1: the move goes on",
        "C07_unbacked_move": "the same move, net volume zero or against it: the move comes back",
        "C08_gc_ahead": "GC moved further than XAUUSD between the same two full minutes (5 minutes apart), |z| of the difference >= 2: XAUUSD "
                        "follows. The only condition that reads GC up to T itself, so its late check enters one bar later: a lead of less than a "
                        "bar is a delay between two feeds and not claimed",
        "C09_placebo": "C02 with the flow of the session BEFORE at the same time of day: the negative control",
    },
    "event": "the first bar on which a condition holds or changes its side",
    "costs": "cp-0004 as in techi-scalp-edge-study/1: base, combined_stress, doubled",
    "protocol": {**factors.PROTOCOL_DEFAULTS, "catalog": FORMAT, "timeframe": "M5", "horizons": "minutes / 5",
                 "bootstrap": {**factors.PROTOCOL_DEFAULTS["bootstrap"], "seed": 20261225}},
    "go": {
        "class": "factors.classify unchanged over all 54 rows: Benjamini-Hochberg 10 %, lower 95 % bound of the edge above 0, net of doubled "
                 "spread and slippage above 0, 3 of 4 folds, at least 100 independent sessions (n_eff)",
        "both_windows": "for the same horizon in 2024 AND in 2025",
        "checks": {
            "direction, volatility, hour, overlap, doubled": "scalp_edge_study.checks unchanged",
            "price": "edge against bars of other sessions with the SAME price move of XAUUSD: same band of its 5- and 15-minute move (and a straight "
                     "line inside the band), same new high / new low / neither of 60 minutes, same part of the day. Lower 95 % bound above 0 AND the mean "
                     "above the stressed costs, with at least 30 such bars for an event and at least half of the events matched. Without it the flow "
                     "only repeats the price",
            "late": "the flow read one minute later still has an edge above 0. C08: the entry one bar later, and there the lower 95 % bound must be above 0, "
                    "because nothing else guards it against a mere delay of the broker's feed",
            "roll": "edge above 0 without the session of a change of contract and the two sessions on each side of it",
        },
        "void": "C09_placebo passes the class: the method is wrong, the whole study is VOID, the filter part too",
        "GO": "a proposal to buy 2020 and to repeat the passing rows there unchanged; never a strategy, never PAPER",
        "NO-GO": "no row passes: these conditions are closed, 2020 is not bought, no live subscription, no second look with other numbers",
        "INCONCLUSIVE": "a horizon fails ONLY because of fewer than 100 independent sessions or too few matched bars, or no horizon has "
                        "100 sessions in both windows and the class is not REJECTED: said, not tuned",
    },
    "words": {
        "what": "printed per condition and horizon beside the verdict, fixed before the run; no figure and no second way to pass",
        "passed": "every requirement and every check in both windows",
        "net_edge": "in both windows the lower 95 % bound of the edge is above 0 and the stressed net is above 0, but another requirement fails",
        "gross_edge": "in both windows the lower 95 % bound of the edge is above 0, but the stressed costs take it",
        "one_window_only": "the lower 95 % bound of the edge is above 0 in one window only",
        "nothing": "in neither",
    },
    "price_cells": {"move_5m_atr": [-3.0, -2.0, -1.0, -0.3, 0.3, 1.0, 2.0, 3.0], "move_15m_atr": [-4.5, -3.0, -1.5, -0.5, 0.5, 1.5, 3.0, 4.5],
                    "parts_of_day_london": [12, 16], "extreme_bars": 12, "min_control": 30, "min_matched": 0.5},
    "price_only": {
        "what": "XAUUSD's own move of 15 minutes, |z| >= 2, its direction: C02 with the price in the place of the flow, on the same bars, hours, entry, "
                "horizons and costs",
        "use": "shown beside the flow; never in the correction, never a GO",
    },
    "splits": {
        "what": "buy / sell; London 07-12, 12-16, 16-20; volatility thirds; XAUUSD up / down / flat over 4 hours; quarters",
        "trend_minutes": 240, "trend_atr": 3.0, "few": 30,
        "use": "described after the decision, for every row. No split makes, saves or changes a verdict, and none becomes a rule or a new hypothesis on "
               "these data",
    },
    "filter": {
        "what": "signals of the shipped templates, unchanged, with and without the flow (techi-comex-replay/1, techi-comex-value/1). The "
                "templates are test signals, not candidates; signals of protocol 6 need M1 bars and are not measured",
        "templates": {"SF-XAU-M5-MOM-001.v0.5.yaml": ["M5", "scalping"], "SF-XAU-M15-MOM-001.v0.4.yaml": ["M15", "intraday"],
                      "SF-XAU-H1-MOM-001.v0.5.yaml": ["H1", "intraday"]},
        "window": ["2024-01-29", "2025-09-25"],
        "go": "comex_value says adds_value AND its adjusted p is at most 0.025 / 3 (three templates), also with the flow one minute later, AND the "
              "kept signals beat the left out ones after what the price moves of 5 and 15 minutes explain is taken away (one-sided p <= 0.025)",
        "price_thirds": 3, "price_alpha": 0.025,
        "not_measured": "the 1-minute horizon of scalping: the registered bars have five minutes. It stays in the correction",
    },
    "budget": {"selection_units": 66, "executions": 138,
               "count": "54 rows (9 x 3 x 2) and 12 filter tests (3 templates x 2 rules x 2 horizons); every row also one minute later, every "
                        "filter test too; and 6 rows of the price alone",
               "raise": "never: no added group, horizon, hour or threshold after the first result"},
    "excluded": ["2020 (kept for the control, not bought)", "everything from 2025-09-25 on, so also the protected period",
                 "the quarantined broker M1 file", "machine learning and any hosted model"],
    "known_before": "the operator and the author know the results of price-only rules on these XAUUSD bars; no result of GC flow was seen",
}  # fmt: skip


def plan_sha256() -> str:
    """The identity the operator approves: the plan, the data files it names and every source that decides a value."""
    package, here = Path(maq_api.__file__).resolve().parent, Path(__file__).resolve()
    paths = [here, here.with_name("comex_cells.py"), *(package / p for p in (
        "features/orderflow.py", "research/comex.py", "research/rule_screen.py", "intelligence/comex_replay.py",
        "intelligence/comex_value.py", "intelligence/scorecard.py", "research/scalp_stats.py", "factory/indicators.py", "factory/spec.py", "factory/primitives.py")),
        *(_template(name) for name in PLAN["filter"]["templates"])]  # fmt: skip
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    return hashlib.sha256(runner.canonical({"plan": PLAN, "sources": files, "base": base.plan_sha256()})).hexdigest()


def _template(name: str) -> Path:
    return Path(__file__).resolve().parents[1] / "config" / "strategies" / name


# ------------------------------------------------------------------ the flow of one M5 bar
@dataclass(frozen=True, slots=True)
class Flow:
    """Five one-minute cells of one contract."""

    contract: str
    delta: int
    named: int
    volume: int
    pressure: float  # quote imbalance / mean size of the quote
    high: float
    low: float
    close: float  # middle of the best quote
    at: float | None = None  # the same at the close of the bar itself (C08 only)


def left_out(plan: Mapping[str, Any]) -> Callable[[date], bool]:
    """Days without a decision, an event, a control or a part in what is usual."""
    days = {date.fromisoformat(d) for d in plan["data"]["left_out_days"]}
    return lambda d: d in days


def flows(bars: Sequence[engine.Bar], minutes: Mapping[int, comex_cells.Minute], late: int = 0, size: int = 5) -> list[Flow | None]:
    """For every bar of ``size`` minutes the cells that arrived before its close - 5 seconds (``late`` minutes earlier still). A missing one,
    or two contracts: None, never a guess."""
    out: list[Flow | None] = []
    for b in bars:
        first = int(b.time.timestamp()) - comex_cells.LEAD - 60 * late
        part = [m for k in range(size) if (m := minutes.get(first + 60 * k)) is not None]
        if len(part) < size or len({m.contract for m in part}) > 1:
            out.append(None)
            continue
        updates = sum(m.updates for m in part)
        depth = sum(m.depth * m.updates for m in part) / updates if updates else 0.0
        buy, sell = sum(m.buy for m in part), sum(m.sell for m in part)
        after = minutes.get(first + 60 * (size + late))  # begins 5 seconds before the close; only its quote AT the close is read
        now = after.mid_at if after is not None and after.contract == part[-1].contract else 0.0
        out.append(Flow(part[-1].contract, buy - sell, buy + sell, buy + sell + sum(m.unnamed for m in part),
                        sum(m.ofi for m in part) / depth if depth else 0.0, max(m.mid_high for m in part), min(m.mid_low for m in part),
                        part[-1].mid_close, now or None))  # fmt: skip
    return out


def usual(v: View, xs: Sequence[float | None]) -> list[float | None]:
    """Root mean square of ``xs`` in the same London hour of the 20 sessions before this one (at least 10)."""
    past: dict[int, deque[tuple[float, int]]] = defaultdict(lambda: deque(maxlen=20))
    today: dict[int, list[float]] = defaultdict(list)
    out: list[float | None] = []
    session: date | None = None
    known: dict[int, float | None] = {}
    for i, x in enumerate(xs):
        if v.session[i] != session:
            for hour, seen in today.items():
                past[hour].append((sum(y * y for y in seen), len(seen)))
            today.clear()
            known.clear()
            session = v.session[i]
        hour = v.london[i].hour
        if hour not in known:
            old = past[hour]
            known[hour] = math.sqrt(sum(s for s, _ in old) / sum(n for _, n in old)) or None if len(old) >= 10 else None
        out.append(known[hour])
        if x is not None:
            today[hour].append(x)
    return out


def _z(v: View, xs: Sequence[float | None]) -> list[float | None]:
    return [None if x is None or not u else x / u for x, u in zip(xs, usual(v, xs), strict=True)]


def _side(x: float | None, least: float) -> int:
    return 0 if x is None or abs(x) < least else 1 if x > 0 else -1


def onsets(sides: Sequence[int | None]) -> list[Event]:
    """The bars on which a condition begins or turns. ``None`` (not known) changes nothing."""
    out: list[Event] = []
    last = 0
    for i, s in enumerate(sides):
        if s is None:
            continue
        if s and s != last:
            out.append((i, s))
        last = s
    return out


# ------------------------------------------------------------------ the nine conditions
def conditions(v: View, found: Sequence[Flow | None], step: timedelta = FIVE) -> tuple[dict[str, list[Event]], list[bool]]:
    """The events of every group, and the bars on which all figures were known (only those are events or control)."""
    n = len(v)

    def back(i: int, k: int) -> list[Flow] | None:
        """The flows of bars i - k .. i of one contract without a break in time."""
        if i < k or v.bars[i].time - v.bars[i - k].time != k * step:
            return None
        part = [f for f in found[i - k : i + 1] if f is not None]
        return part if len(part) == k + 1 and len({f.contract for f in part}) == 1 else None

    hour: list[list[Flow] | None] = [back(i, 12) for i in range(n)]
    d5: list[float | None] = []
    d15: list[float | None] = []
    ofi: list[float | None] = []
    move: list[float | None] = []
    ahead: list[float | None] = []
    for i, f in enumerate(found):
        two, four = back(i, 1), back(i, 3)
        named = four is not None and sum(x.named for x in four[1:]) >= of.PARAMS["min_signed_share"] * max(1, sum(x.volume for x in four[1:]))
        d5.append(f.delta if f is not None and f.named >= of.PARAMS["min_signed_share"] * max(1, f.volume) else None)
        d15.append(sum(x.delta for x in four[1:]) if four is not None and named else None)
        ofi.append(None if f is None else f.pressure)
        move.append(None if two is None else two[1].close - two[0].close)
        gc = None if two is None or two[0].at is None or two[1].at is None else two[1].at - two[0].at
        ahead.append(None if gc is None else gc - (v.bars[i].close - v.bars[i - 1].close))
    z5, z15, z_ofi, z_ahead, usual_move = _z(v, d5), _z(v, d15), _z(v, ofi), _z(v, ahead), usual(v, move)
    sides: dict[str, list[int | None]] = {name: [None] * n for name in PLAN["groups"]}
    ready = [False] * n
    earlier = {(s, t.hour, t.minute): i for i, (s, t) in enumerate(zip(v.session, v.london, strict=True))}
    order = sorted(set(v.session))
    before = {b: a for a, b in itertools.pairwise(order)}
    for i in range(n):
        f, h, a = found[i], hour[i], v.atr[i]
        m, um, x5, x15 = move[i], usual_move[i], z5[i], z15[i]
        if f is None or h is None or not a or m is None or not um or x5 is None or x15 is None or z_ofi[i] is None or z_ahead[i] is None:
            continue
        ready[i] = True
        old, now = h[:-1], h[-1]
        s5, s15 = _side(x5, 2), _side(x15, 2)
        sides["C01_quote_imbalance"][i] = _side(z_ofi[i], 2)
        sides["C02_net_volume"][i] = s15
        total, run = 0, []
        for x in old[1:]:  # the running delta since the oldest bar, which counts as 0
            total += x.delta
            run.append(total)
        last = total + now.delta
        inside = min(x.close for x in old) <= now.close <= max(x.close for x in old)
        leads = 1 if last > max(0, *run) else -1 if last < min(0, *run) else 0
        sides["C03_delta_leads"][i] = leads if inside and leads * x15 >= 1 else 0
        sides["C04_absorption"][i] = -s5 if s5 and s5 * m < 0.25 * um else 0
        up, down = now.high > max(x.high for x in old), now.low < min(x.low for x in old)
        sides["C05_exhaustion"][i] = 0 if up == down else -1 if up and now.delta <= 0 else 1 if down and now.delta >= 0 else 0
        way = _side((now.close - h[-4].close) / a, 1.5)
        sides["C06_backed_move"][i] = way if way * x15 >= 1 else 0
        sides["C07_unbacked_move"][i] = -way if way * x15 <= 0 else 0
        sides["C08_gc_ahead"][i] = _side(z_ahead[i], 2)
        then = earlier.get((before.get(v.session[i], date.min), v.london[i].hour, v.london[i].minute))
        sides["C09_placebo"][i] = _side(z15[then], 2) if then is not None and z15[then] is not None else None
    return {name: onsets(s) for name, s in sides.items()}, ready


# ------------------------------------------------------------------ one window
@dataclass(frozen=True)
class Market(base.Market):
    """``near_roll``: the session of a change of contract and the two on each side of it."""

    near_roll: frozenset[date] = frozenset()


def _near_roll(v: View, found: Sequence[Flow | None]) -> frozenset[date]:
    last: dict[date, str] = {}
    for day, f in zip(v.session, found, strict=True):
        if f is not None:
            last[day] = f.contract
    order = sorted(last)
    return frozenset(d for k in range(1, len(order)) if last[order[k]] != last[order[k - 1]] for d in order[max(0, k - 2) : k + 3])


def market(bars: Sequence[engine.Bar], minutes: Mapping[int, comex_cells.Minute], window: jobs.Window, *, late: int = 0, real: bool = True,
           plan: Mapping[str, Any] = PLAN, authorize: Callable[[], str] | None = None) -> Market:  # fmt: skip
    if real:
        (authorize or _require_authorization)()
    size, step = plan["bar_minutes"], timedelta(minutes=plan["bar_minutes"])
    kept = [b for b in bars if b.time + step <= window.end]
    v = factors.view(kept)
    out = left_out(plan)

    def seen(later: int) -> list[Flow | None]:
        return [None if out(t.date()) else f for f, t in zip(flows(kept, minutes, later, size), v.london, strict=True)]

    found = seen(late)
    events, ready = conditions(v, found, step)
    if late:  # C08 has no earlier flow to read: the same events, entered one bar later
        on_time, _ = conditions(v, seen(0), step)
        events["C08_gc_ahead"] = [(i + 1, s) for i, s in on_time["C08_gc_ahead"] if i + 1 < len(v) and kept[i + 1].time - kept[i].time == step]
    known = [a if ok and not out(t.date()) else None for a, ok, t in zip(v.atr, ready, v.london, strict=True)]
    return Market(replace(v, atr=known), base._ratio(v.atr), *base._bounds(kept, window), size, 20, events, real, _near_roll(v, found))


def _band(x: float, cuts: Sequence[float]) -> int:
    return sum(x >= c for c in cuts)


Point = tuple[Hashable, date, float, float, float]  # cell, session, two price moves, what came after


def explained(points: Iterable[Point]) -> Callable[[Hashable, date, float, float], tuple[float, int]]:
    """What came after the same price moves: per cell a least-squares plane over the points of all OTHER sessions, and their number. The plane
    matters: inside one band the events of the flow sit at the larger moves."""
    total: dict[Hashable, list[float]] = defaultdict(lambda: [0.0] * 9)
    own: dict[Hashable, list[float]] = defaultdict(lambda: [0.0] * 9)
    for cell, day, a, b, y in points:
        for acc in (total[cell], own[cell, day]):
            for k, value in enumerate((1.0, a, b, y, a * a, b * b, a * b, a * y, b * y)):
                acc[k] += value

    def at(cell: Hashable, day: date, a: float, b: float) -> tuple[float, int]:
        if cell not in total:
            return 0.0, 0
        n, sa, sb, sy, saa, sbb, sab, say, sby = (x - y for x, y in zip(total[cell], own.get((cell, day), [0.0] * 9), strict=True))
        if n < 1:
            return 0.0, 0
        vaa, vbb, vab, vay, vby = saa - sa * sa / n + 0.1, sbb - sb * sb / n + 0.1, sab - sa * sb / n, say - sa * sy / n, sby - sb * sy / n
        det = vaa * vbb - vab * vab  # above 0: 0.1 on the diagonal
        slope_a, slope_b = (vay * vbb - vby * vab) / det, (vby * vaa - vay * vab) / det
        return sy / n + slope_a * (a - sa / n) + slope_b * (b - sb / n), round(n)

    return at


def price_check(m: base.Market, v: View, name: str, h: int, cost: Mapping[str, factors.CostModel], plan: Mapping[str, Any] = PLAN) -> dict[str, Any]:
    """The edge against bars of other sessions on which the price had moved the same way and the flow made no event."""
    p, bars = plan["price_cells"], v.bars
    events = sorted(m.events[name])
    back = p["extreme_bars"]

    def moves(i: int) -> tuple[float, float]:
        a = v.atr[i] or math.nan
        return (bars[i].close - bars[i - 1].close) / a, (bars[i].close - bars[i - 3].close) / a

    def cell(i: int, one: float, three: float) -> Hashable:
        before = bars[i - back : i]
        extreme = (bars[i].high > max(b.high for b in before), bars[i].low < min(b.low for b in before))
        return _band(one, p["move_5m_atr"]), _band(three, p["move_15m_atr"]), extreme, _band(v.london[i].hour, p["parts_of_day_london"])

    exclude = {i for i, _ in events}

    def points() -> Iterable[Point]:
        for i in range(m.lo, m.hi - h - 1):
            if (a := v.atr[i]) and i not in exclude:
                one, three = moves(i)
                yield cell(i, one, three), v.session[i], one, three, (bars[i + 1 + h].open - bars[i + 1].open) / a

    after = explained(points())
    rows = factors.outcomes(v, events, h, m.lo, m.hi, cost)
    pairs = []
    for r in rows:
        one, three = moves(r["i"])
        usual_move, n = after(cell(r["i"], one, three), v.session[r["i"]], one, three)
        if n >= p["min_control"]:
            pairs.append((r, r["gross"] - r["side"] * usual_move))
    seed = plan["protocol"]["bootstrap"]["seed"] + 1000 * h + int(name[1:3])
    found = base.infer([r for r, _ in pairs], [e for _, e in pairs], seed)
    matched = len(pairs) / len(rows) if rows else 0.0
    net = base._mean([e - r["cost_combined_stress"] for r, e in pairs])
    return {**found, "net_combined_stress": net, "matched": round(matched, 6), "enough": matched >= p["min_matched"],
            "ok": matched >= p["min_matched"] and base._above(found["ci_low"]) and base._above(net)}  # fmt: skip


def splits(m: base.Market, v: View, rows: Sequence[Mapping[str, Any]], edge: Sequence[float], plan: Mapping[str, Any]) -> dict[str, Any]:
    """The same row cut in parts. A description: nothing reads it."""
    p, ratios = plan["splits"], sorted(x for i in range(m.lo, m.hi) if v.atr[i] and (x := m.ratio[i]) is not None)
    cuts = [ratios[len(ratios) * q // 3] for q in (1, 2)] if ratios else []
    long = p["trend_minutes"] // plan["bar_minutes"]
    near: frozenset[date] = getattr(m, "near_roll", frozenset())

    def parts(r: Mapping[str, Any]) -> dict[str, str]:
        i, t = r["i"], v.london[r["i"]]
        way = (v.bars[i].close - v.bars[i - long].close) / r["atr"] if i >= long else 0.0
        return {"side": "buy" if r["side"] > 0 else "sell", "session": ("london", "overlap", "new_york")[_band(t.hour, [12, 16])],
                "volatility": ("low", "middle", "high")[_band(m.ratio[i] or 0.0, cuts)], "quarter": f"{t.year}-Q{(t.month + 2) // 3}",
                "trend": "up" if way >= p["trend_atr"] else "down" if way <= -p["trend_atr"] else "flat",
                "contract": "near_roll" if r["day"] in near else "away"}  # fmt: skip

    out: dict[str, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    for r, e in zip(rows, edge, strict=True):
        for kind, part in parts(r).items():
            out[kind][part].append((e, r["net_combined_stress"]))
    return {kind: {part: {"n": len(xs), "edge": base._mean([e for e, _ in xs]), "net_combined_stress": base._mean([n for _, n in xs]),
                          "few": len(xs) < p["few"]} for part, xs in sorted(found.items())} for kind, found in out.items()}  # fmt: skip


def measure(m: base.Market, late: base.Market, plan: Mapping[str, Any] = PLAN, authorize: Callable[[], str] | None = None) -> list[dict[str, Any]]:
    """Every group x horizon of one window; ``late``: the same with the flow of one minute earlier."""
    if m.market or late.market:
        (authorize or _require_authorization)()
    cost, rows = base.cost_models(), []
    near: frozenset[date] = getattr(m, "near_roll", frozenset())
    for minutes in plan["horizons_minutes"]:
        h = minutes // plan["bar_minutes"]
        v, w = m.usable(h), late.usable(h)
        for name, events in m.events.items():
            row = factors.evaluate(v, name, events, h, m.lo, m.hi, cost, plan["protocol"])
            shown = base.checks(m, v, name, events, h, cost)
            price = price_check(m, v, name, h, cost, plan)
            mine = factors.outcomes(v, sorted(events), h, m.lo, m.hi, cost)
            usual_move = factors.hour_means(v, h, m.lo, m.hi, {i for i, _ in events})
            edge = [r["gross"] - r["side"] * usual_move.get(r["hour"], 0.0) for r in mine]
            away = base._mean([e for r, e in zip(mine, edge, strict=True) if r["day"] not in near])
            slower = factors.outcomes(w, late.events[name], h, late.lo, late.hi, cost)
            hourly = factors.hour_means(w, h, late.lo, late.hi, {i for i, _ in late.events[name]})
            then = base._mean([r["gross"] - r["side"] * hourly.get(r["hour"], 0.0) for r in slower])
            on_time = base._above(then)
            if name == "C08_gc_ahead":
                late_edges = [r["gross"] - r["side"] * hourly.get(r["hour"], 0.0) for r in slower]
                on_time = base._above(base.infer(slower, late_edges, plan["protocol"]["bootstrap"]["seed"] + 1000 * h + 8)["ci_low"])
            confirm = {**shown.pop("confirm"), "price": price["ok"], "late": on_time, "roll": base._above(away)}
            rows.append({**row, "minutes": minutes, **shown, "price": price, "late_edge": then, "edge_away_from_roll": away, "confirm": confirm,
                         "splits": splits(m, v, mine, edge, plan)})  # fmt: skip
    return rows


def price_only(m: base.Market, plan: Mapping[str, Any] = PLAN, authorize: Callable[[], str] | None = None) -> list[dict[str, Any]]:
    """C02 with the price in the place of the flow: what one gets on the same terms WITHOUT buying COMEX data. Shown, never decided on."""
    if m.market:
        (authorize or _require_authorization)()
    v, step = m.view, timedelta(minutes=plan["bar_minutes"])
    move = [v.bars[i].close - v.bars[i - 3].close if i >= 3 and v.bars[i].time - v.bars[i - 3].time == 3 * step else None for i in range(len(v))]
    events = onsets([None if z is None else _side(z, 2) for z in _z(v, move)])
    cost, rows = base.cost_models(), []
    for minutes in plan["horizons_minutes"]:
        h = minutes // plan["bar_minutes"]
        rows.append({**factors.evaluate(m.usable(h), "P10_price_only", events, h, m.lo, m.hi, cost, plan["protocol"]), "minutes": minutes})
    return rows


def _too_little(r: Mapping[str, Any]) -> bool:
    """Everything that can be judged holds, and only the amount of data does not."""
    others = all(ok for name, ok in r["confirm"].items() if name != "price")
    priced = r["confirm"].get("price", True) or not r.get("price", {}).get("enough", True)
    return base.registered_pass({**r, "n_eff": math.inf}) and others and priced


def decide(windows: Mapping[str, Sequence[dict[str, Any]]], plan: Mapping[str, Any] = PLAN) -> dict[str, Any]:
    """The registered class, then the checks, which only take away; per group one word."""
    found = factors.classify(windows, plan["protocol"])
    void = found["factors"]["C09_placebo"]["class"] == "PROMISING_EXPLORATORY"
    for name, view in found["factors"].items():
        mine = [r for rows in windows.values() for r in rows if r["factor"] == name]
        view["registered_class"] = view["class"]
        at = {x: rs for x in plan["horizons_minutes"] if len(rs := [r for r in mine if r["minutes"] == x]) == len(windows)}
        view["passed_minutes"] = [x for x, rs in at.items() if all(base.registered_pass(r) and all(r["confirm"].values()) for r in rs)]
        enough = any(all(r["n_eff"] >= plan["protocol"]["min_n_eff"] for r in rs) for rs in at.values())
        thin = view["class"] == "INCONCLUSIVE" or any(all(_too_little(r) for r in rs) for rs in at.values()) or (view["class"] == "WEAK" and not enough)
        view["verdict"] = "VOID" if void else "GO" if view["passed_minutes"] else "INCONCLUSIVE" if thin else "NO-GO"
    found["void"] = void
    return found


# ------------------------------------------------------------------ existing signals with and without the flow
def spread_of() -> comex_replay.SpreadOf:
    model = base.costing().costs
    return lambda at: engine.bar_spread(engine.Bar(at, 1.0, 1.0, 1.0, 1.0, 0.0), model)


def cells_of(minutes: Iterable[comex_cells.Minute], window: jobs.Window, plan: Mapping[str, Any] = PLAN) -> list[of.Cell]:
    out = left_out(plan)
    return [c for m in minutes if m.trades and window.start <= (c := m.cell).start < window.end and not out(c.start.date())]


def judged(found: Sequence[Decision], cells: Sequence[of.Cell], opens: Mapping[datetime, float], engine_name: str, *, window: jobs.Window, source: str,
           reference: str | None, resamples: int, templates: int) -> dict[str, Any]:  # fmt: skip
    """``comex_replay`` on time and with every cell one minute later, and the same comparison after what the price explains is taken away."""
    minute = timedelta(minutes=1)
    slower = [replace(c, start=c.start + minute) for c in cells if c.start + minute < window.end]
    runs = [comex_replay.evaluate(found, cs, engine_name, source=source, start=window.start, end=window.end, authorization_ref=reference,
                                  resamples=resamples) for cs in (cells, slower)]  # fmt: skip
    sides = comex_replay.flow_sides(found, cells, engine_name, comex.ASSUMED_DELAY)
    known = cv.with_flow([d for d in found if d.run_id in sides], sides)
    price = {}
    for h in cv.PROTOCOL["horizons_minutes"][engine_name]:
        priced = _beyond_price(known, opens, engine_name, h)
        for rule in cv.PROTOCOL["rules"]:
            parts: dict[bool, list[tuple[str, float]]] = {True: [], False: []}
            for d, left in priced:
                parts[cv.keeps(rule, cv._side(d, cv.SYSTEM), sides[d.run_id])].append((d.session, left))
            enough = min(map(len, parts.values())) >= cv.PROTOCOL["statistics"]["min_changed"]
            shown = cv._boot(parts[True], f"price:{rule}:{h}", resamples, parts[False]) if enough else {}
            price[f"{rule}:{h}"] = {"kept": len(parts[True]), "dropped": len(parts[False]), "kept_minus_dropped_atr": shown.get("estimate"),
                                    "p": shown.get("p_le_zero", 1.0), "ok": shown.get("p_le_zero", 1.0) <= PLAN["filter"]["price_alpha"]}  # fmt: skip
    result = {"decisions": len(found), "coverage": [c for r in runs for c in r["coverage"]], "on_time": runs[0], "one_minute_later": runs[1], "price": price}
    return {**result, "verdict": filter_verdict(result, templates)}


def _beyond_price(found: Sequence[Decision], opens: Mapping[datetime, float], engine_name: str, h: int) -> list[tuple[Decision, float]]:
    """Per signal its net result minus what signals of other sessions got after the same moves of the price (in the signal's direction)."""
    market_ = scorecard.Market(found, horizons=[h], costs=cv.PROTOCOL["costs"][engine_name])
    rows: list[tuple[Decision, float, float, float]] = []
    for d in market_.decisions:
        side, five, fifteen = cv._side(d, cv.SYSTEM), opens.get(d.t0 - FIVE), opens.get(d.t0 - 3 * FIVE)
        got = market_.outcome(d, side, h)
        if got is not None and five is not None and fifteen is not None:
            rows.append((d, side * (d.bid - five) / d.atr, side * (d.bid - fifteen) / d.atr, got[0] - got[1]))
    ranked = sorted(b for _, _, b, _ in rows)
    n = PLAN["filter"]["price_thirds"]
    cuts = [ranked[len(ranked) * q // n] for q in range(1, n)] if ranked else []

    def day(d: Decision) -> date:
        return date.fromisoformat(d.session)

    after = explained((_band(b, cuts), day(d), a, b, y) for d, a, b, y in rows)
    out = []
    for d, a, b, y in rows:
        usual_result, others = after(_band(b, cuts), day(d), a, b)
        if others >= PLAN["price_cells"]["min_control"]:
            out.append((d, y - usual_result))
    return out


def filters(raw: bytes, minutes: Sequence[comex_cells.Minute], *, source: str = "authorized_dev", reference: str | None = None,
            resamples: int = cv.PROTOCOL["statistics"]["resamples"]) -> dict[str, Any]:  # fmt: skip
    if source != "synthetic":
        _require_authorization()
    window = _window(PLAN["filter"]["window"])
    sha = hashlib.sha256(raw).hexdigest()
    prices = rule_screen.frame(raw, sha256=sha, rule=base.CLOCK, timeframe="M5")
    cells, opens, out = cells_of(minutes, window), dict(zip(prices.times, prices.prices["open"], strict=True)), {}
    for name, (timeframe, engine_name) in PLAN["filter"]["templates"].items():
        bars = prices if timeframe == "M5" else rule_screen.frame(raw, sha256=sha, rule=base.CLOCK, timeframe=timeframe)
        spec = strategy_spec.load(yaml.safe_load(_template(name).read_text()))
        found = [d for d in comex_replay.decisions(spec, bars, prices, window.start, window.end, spread_of(), engine_name) if not left_out(PLAN)(d.t0.date())]
        out[name] = judged(found, cells, opens, engine_name, window=window, source=source, reference=reference, resamples=resamples,
                           templates=len(PLAN["filter"]["templates"]))  # fmt: skip
    return out


def filter_verdict(result: Mapping[str, Any], templates: int) -> str:
    limit = cv.PROTOCOL["statistics"]["alpha_one_sided"] / templates
    both = (result["on_time"], result["one_minute_later"])
    for test in result["on_time"]["verdicts"]:
        if all(r["verdicts"][test] == "adds_value" and all(x["tests"][test]["p_adjusted"] <= limit for x in r["runs"]) for r in both):
            if result["price"][test]["ok"]:
                return "GO"
    open_ = {"not_enough_changes", "not_enough_coverage"}
    return "INCONCLUSIVE" if all(v in open_ for v in result["on_time"]["verdicts"].values()) else "NO-GO"


# ------------------------------------------------------------------ files, readiness and the one run
def _window(days: Sequence[str]) -> jobs.Window:
    start, end = (datetime.fromisoformat(f"{d}T00:00:00+00:00") for d in days)
    return jobs.Window(start=start, end=end)


def load(store: Path, cells: Path, plan: Mapping[str, Any] = PLAN) -> tuple[bytes, list[engine.Bar], list[comex_cells.Minute]]:
    if plan["data"].get("release", "") is None:
        raise StudyRefused("quarantined", "the operator has not released this price history")
    raw, data = _file(store, plan["data"]["xauusd"]), cells.read_bytes()
    if hashlib.sha256(data).hexdigest() != plan["data"]["cells_sha256"]:
        raise StudyRefused("cells_mismatch", "not the file the plan names")
    comex.check_window(datetime(2024, 1, 1, tzinfo=UTC), datetime(2025, 9, 25, tzinfo=UTC), source="authorized_dev", authorization_ref="operator 2026-12-27")
    costs = base.costing()
    third_party, provenance = runner.check_header(raw, costs)
    source = runner.parse_source(raw, costs, third_party, provenance, "development")
    if source.dataset_span["span_class"] != "D" or source.data_step != timedelta(minutes=plan["bar_minutes"]):
        raise StudyRefused("span_refused", plan["data"]["xauusd"][:12])
    return raw, source.bars, comex_cells.read(data.decode().splitlines())


def readiness(store: Path, cells: Path, plan: Mapping[str, Any] = PLAN) -> dict[str, Any]:
    """Can the study run? Counts of usable bars only: no event is looked for, no move is measured, nothing of the data is shown."""
    _, bars, minutes = load(store, cells, plan)
    by = {m.start: m for m in minutes}
    out = {}
    for name, days in plan["windows"].items():
        window = _window(days)
        kept = [b for b in bars if window.start <= b.time < window.end]
        v = factors.view(kept)
        first, last = plan["hours_london"]
        away = left_out(plan)
        inside = [f is not None for f, t in zip(flows(kept, by, 0, plan["bar_minutes"]), v.london, strict=True) if first <= t.hour < last and not away(t.date())]
        out[name] = {"sessions": len({s for s in v.session if not away(s)}), "bars_in_hours": len(inside), "with_flow": sum(inside)}
    return out


def _require_authorization() -> str:
    plan = plan_sha256()
    if None in (PLAN["data"]["cells_sha256"], PLAN["data"]["dataset_checks"]) or os.environ.get(ENV) != plan:
        raise StudyRefused("not_authorized", f"{ENV} must name the approved plan {plan}")
    if PLAN["data"]["failed_check"]["decision"] is None:
        raise StudyRefused("failed_check", "a check of the dataset fails and the operator has not decided about it")
    return plan


Note = Callable[..., None]
Files = tuple[bytes, list[engine.Bar], list[comex_cells.Minute]]


def once(name: str, plan: str, cells: Path, out: Path, files: Callable[[], Files], work: Callable[[Files, Note], dict[str, Any]],
         budget: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """One plan, one run: the mark lies in the evidence ledger AND beside the data, so a second checkout of the code finds it too. The files are
    read and checked first: a wrong path is not a run."""
    marks = (base.MARKS / f"{name}_{plan}.started.jsonl", cells.with_name(f"{name}_{plan}.started"))
    report = out.with_name(f"{out.stem}.RESULTS_LOCAL.md")
    for old in (out, report, *marks):
        if old.exists():
            raise StudyRefused("already_run", str(old))
    if not out.parent.is_dir() or not base.MARKS.is_dir():
        raise StudyRefused("no_place_for_the_result", str(out.parent))
    if out.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise StudyRefused("inside_the_repository", "the result holds figures derived from CME data: it must stay outside Git")
    read = files()
    for mark in marks:
        mark.touch(exist_ok=False)  # from here on prices are measured: a second start is the operator's decision

    def note(**entry: Any) -> None:
        base._note(marks[0], **entry)

    note(event="started", plan_sha256=plan, out=out.name)
    try:
        body = {**work(read, note), "plan_sha256": plan, "standing": PLAN["data"]["failed_check"]["standing"], "trials": {k: budget[k] for k in ("selection_units", "executions")}}
        body["sha256"] = hashlib.sha256(runner.canonical(body)).hexdigest()
        with out.open("x") as fh:
            json.dump(body, fh, indent=1, sort_keys=True)
        report.write_text(comex_report.text(body))
    except BaseException as error:  # the looks already taken stay on record; the type only, never a value
        note(event="failed", error=type(error).__name__)
        raise
    note(event="finished", result_sha256=body["sha256"])
    return body


def windows_measured(bars: Sequence[engine.Bar], minutes: Sequence[comex_cells.Minute], plan: Mapping[str, Any], authorize: Callable[[], str],
                     note: Note) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:  # fmt: skip
    """The rows of the flow and those of the price alone, per window."""
    by = {m.start: m for m in minutes}
    rows, alone = {}, {}
    for name, days in plan["windows"].items():
        now, late = (market(bars, by, _window(days), late=x, plan=plan, authorize=authorize) for x in (0, 1))
        rows[name], alone[name] = measure(now, late, plan, authorize), price_only(now, plan, authorize)
        note(event="measured", part="flow", window=name, rows=len(rows[name]))
    return rows, alone


def run(store: Path, cells: Path, out: Path) -> dict[str, Any]:
    plan = _require_authorization()

    def work(read: Files, note: Note) -> dict[str, Any]:
        raw, bars, minutes = read
        rows, alone = windows_measured(bars, minutes, PLAN, _require_authorization, note)
        kept = filters(raw, minutes, reference=f"plan {plan}")
        note(event="measured", part="filter", templates=len(kept))
        return {"format": FORMAT, "decisions": decide(rows), "rows": rows, "price_only": alone, "filter": kept}

    return once("comex_edge", plan, cells, out, lambda: load(store, cells), work, PLAN["budget"])


def words(body: Mapping[str, Any]) -> dict[str, str]:
    """``PLAN["words"]``: how far a condition came at one horizon."""
    at: dict[tuple[str, int], list[Mapping[str, Any]]] = defaultdict(list)
    for rows in body.get("rows", {}).values():
        for r in rows:
            at[r["factor"], r["minutes"]].append(r)
    out = {}
    for (name, minutes), rs in at.items():
        proven = [base._above(r["edge_ci_low"]) for r in rs]
        paid = all(proven) and all(base._above(r["net_combined_stress"]) for r in rs)
        word = ("passed" if minutes in body["decisions"]["factors"][name]["passed_minutes"] else "net_edge" if paid else "gross_edge" if all(proven)
                else "one_window_only" if any(proven) else "nothing")  # fmt: skip
        out[f"{name}_{minutes}_min"] = "VOID" if body["decisions"]["void"] else word
    return out


def shown(body: Mapping[str, Any]) -> dict[str, Any]:
    """What may leave the computer: one word a question, no figure of the data."""
    d = body["decisions"]
    flow: dict[str, Any] = {k: v["verdict"] for k, v in d["factors"].items() if k != "C09_placebo"}
    return {"plan_sha256": body["plan_sha256"], "standing": body["standing"], "void": d["void"], "flow": flow, "reached": words(body),
            "filter": {k: "VOID" if d["void"] else v["verdict"] for k, v in body["filter"].items()},
            "trials": body["trials"], "result_sha256": body["sha256"]}  # fmt: skip


def command(name: str, argv: Sequence[str] | None, *, plan: Callable[[], dict[str, Any]], ready: Callable[[Path, Path], dict[str, Any]],
            start: Callable[[Path, Path, Path], dict[str, Any]]) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(prog=f"research_engine.{name}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    for word in ("readiness", "run"):
        one = sub.add_parser(word)
        for option in ("--store", "--cells", *(("--out",) if word == "run" else ())):
            one.add_argument(option, type=Path, required=True)
    a = parser.parse_args(argv)
    try:
        if a.command == "plan":
            body = plan()
        elif a.command == "readiness":
            body = {**{k: v for k, v in plan().items() if k != "plan"}, "readiness": ready(a.store, a.cells)}
        else:
            body = shown(start(a.store, a.cells, a.out))
    except (StudyRefused, runner.RunError, DataGateClosed) as error:
        print(f"REFUSED {error}", file=sys.stderr)
        return 3
    except Exception as error:  # its message could hold a value of the data, and this output may reach a hosted model
        print(f"FAILED {type(error).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(body, indent=1, sort_keys=True))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return command("comex_edge_study", argv, plan=lambda: {"plan_sha256": plan_sha256(), "plan": PLAN}, ready=readiness, start=run)


if __name__ == "__main__":
    sys.exit(main())
