"""LAB: what a gold trade of one bar costs against how far the bar moves, and how much history a test would need (``techi-feasibility-map/1``).

For M1, M5, M15, H1, H4 and D1 and for every session: the size of the move and of the range, the cost of our two accounts, their ratio, the
effective number of observations and the smallest effect a test could see. It DESCRIBES: no rule, no direction, no profit. A large move is no
advantage, so a move loses its sign before anything is measured and no mean direction can be read from the result. Comparing the timeframes does
show whether moves continue: see ``PLAN["also_shows"]``.

Not a module and no engine: one script on the readers that exist. ``PLAN`` holds every rule; its sha256 also covers this code, what it calls
(``CODE``), the files, the costs and the number of bars. ``plan`` opens the files, checks them and counts bars; it prints no size of a move.
``run`` needs that exact sha256, approved by the operator, and starts once: a mark in ``docs/evidence/ledger``.

    python -m tools.research.feasibility_map plan --ticks DIR --data DIR --costs FILE --out plan.json
    python -m tools.research.feasibility_map run  ... --out result.json --approve-sha256 SHA
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import maq_markets.sessions
from maq_api.factory import market_research, mt5_export
from maq_api.factory import timezone as tz
from maq_api.research import datasets, instrument_spans, instruments, lab_looks, multi_asset, spans
from maq_api.research.acquisition import clock, sources
from maq_api.services import research_costs
from research_engine import backtest, engine, factors, market, market_run, runner, scalp_edge_study
from tools.research import tick_order_study

FORMAT: Final = "techi-feasibility-map/1"
GOLD: Final = "XAUUSD"
MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}
RULE: Final = instruments.TIMEZONE_RULE
ALL: Final = "all"

PLAN: Final[dict[str, Any]] = {
    "format": FORMAT, "written": "2026-12-30", "document": "docs/phase-3/SF_FEASIBILITY_MAP.md",
    "question": "for a trade of one bar: which share of the usual move goes to costs, how often would a rule have to be right to pay them, and how "
                "much history would show a rule that is",
    "says_nothing_about": "direction, a strategy or a profit. A move loses its sign when its bar is read",
    "also_shows": "the root mean squares of two timeframes built from the same bars tell whether moves tend to continue or to turn back. That cannot be taken out of a "
                  "map of sizes. A later trend or reversal idea may not use it as evidence, or must count this map as a look at its data",
    "timeframes": list(MINUTES),
    "windows": {
        "M1": {"2018-2019": tick_order_study.PLAN["windows"]["2018-2019"], "2020-2021": tick_order_study.PLAN["windows"]["2020-2021"]},
        "others": {"2019-2020": ["2019-01-10", "2020-12-01", "0722d296b781cbefa9012dacefb2dd3c2c0096e29bfd2c4eacc996045b07bdd3"],
                   "2024-2025": ["2024-01-02", "2025-09-25", "1a6e3a55e5c10bfa7a275162d5a04dbdb30cd35e234da793def0b76ae6f17ead"]},
    },
    "source": {"M1": "HistData ticks (bid), development span xauusd-histdata-d: ANOTHER FEED than our broker's",
               "others": "the broker's registered M5 bars; M15, H1, H4 and D1 are built from them by market.aggregate, complete bars only, on the broker's clock"},
    "never_read": "2022, 2023, anything from 2025-09-25 on, the quarantined M1 history of the broker, 2010-2017, COMEX",
    "session": "research_costs.session_bucket of the bar's open (UTC); D1 has none; 'all' = every bar. An H4 bar reaches into the next session, its first bar of a day "
               "has three hours, and none opens in the Asia/London overlap",
    "move": "the bar's close against its open, in basis points of its open; without its sign wherever it is shown",
    "range": "the bar's high against its low, in basis points of its open: the most that could be caught, never what a rule gets",
    "left_out": "bars that touch the broker's daily break (server hour 0): we cannot trade then, only the other feed has a few. They are counted",
    "holding": "one bar. A rule that decides on M5 and holds for an hour has the economics of H1",
    "quantiles": [0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99],
    "cost": {
        "of_a_trade": "half of the spread at the open and at the close of the bar + 2 x slippage + commission, in basis points of the open",
        "raw": "cp-0004: the account of Scalping", "standard": "the account of Intraday: spread of the server hour",
        "normal": "the values as recorded", "stressed": "spread and slippage twice (cp-0004 combined_stress; the scenario 'doubled' of the Standard file)",
        "financing": "none: one bar never crosses the broker's midnight. A longer trade pays swap, and there is no dated swap history",
    },
    "basis": {
        "measured": ["moves, ranges and number of bars, each on its own feed", "Standard spread by hour, in June 2026 only"],
        "model": ["the Standard spread in every earlier year", "the Raw spread by session (cp-0004)"],
        "assumption": ["slippage 0.10 USD a fill: no fill of ours was ever measured", "commission 7 USD a lot: not checked on a statement"],
        "unavailable": ["dated swap", "M1 of our own broker (quarantine)"],
    },
    "ratio": "mean cost / mean move without sign",
    "break_even": "0.5 + ratio / 2: how often a rule must be right to pay its costs, if it is right as often on large moves as on small ones; null = "
                  "not even a rule that is always right pays them",
    "cost_class": {"LOW": 0.55, "MIDDLE": 0.60, "HIGH": "below 1", "IMPOSSIBLE": "1 and above",
                   "meaning": "the largest break-even of the class: a convention fixed before the run, no evidence, and it says nothing about the history needed"},
    "effective_sample": {
        "of_a_rule": "the rule's own: how often it decides anew. one_a_day and every_bar are two reference cases and no limits",
        "of_the_size": "(standard deviation of the sizes / (width of their interval / 3.92))^2: large and quiet bars come in clusters",
    },
    "smallest_effect": {
        "power": 0.8, "family_alpha": 0.05, "two_sided": True, "formula": "(z(1 - alpha/2) + z(0.8)) x root mean square of the moves / sqrt(decisions)",
        "entries": {"one_a_day": "one trade per session date. A rule that trades on fewer days needs MORE history than this",
                    "every_bar": "a new and independent decision in every bar. How close a frequent rule comes to it depends on how far its trades move together"},
        "validation_years": 1.5,
        "validation": "the length of 2022-2023 without the excluded months 2023-02 to 2023-07: the only untouched validation data. It is not read here",
    },
    "families": {
        "this_map": "0 selection units: no hypothesis is tested and nothing is chosen by a result with a sign. It is recorded in the ledger all the same",
        "one_test": "a single test written down before its data are read",
        "lab": "that test after every unit of the LAB ledger, the studies on the same gold bars included",
        "programme": "that test after every selection unit of the programme",
    },
    "programme_units": 4810,
    "history": {"right": [0.52, 0.55, 0.60], "answer": "years until such a rule would be seen after normal Raw costs; null = it does not even pay them"},
    "interval": {"ci": 0.95, "draws": 2000, "block_sessions": 20, "seed": 20261230,
                 "of": "the mean size in THIS window; volatility lasts for months, so another year can lie far outside: by_year and the two windows show that"},
    "feed_check": "M5 bars built from the ticks against the broker's M5 bars of the same minutes, 2019-01-10 to 2020-12-01: how far M1 can stand for our feed",
    "enough": {"bars": 200, "days": 100, "else": "the cell says too_few and shows no figure; a year with fewer days shows its days only"},
    "after": "nothing by itself. A cell with cost class LOW in both windows whose years_needed exist and can be had is a place where a question may be asked; "
             "OD-57 stays, a hypothesis needs its own reason, plan, count and approval. No second run and no other cut of the same data",
}  # fmt: skip
CODE: Final = (engine, factors, runner, backtest, market, market_run, scalp_edge_study, tick_order_study, clock, sources, spans, instrument_spans, instruments,
               datasets, mt5_export, market_research, research_costs, maq_markets.sessions, tz)  # fmt: skip
MARKS: Final = Path(__file__).resolve().parents[2] / "docs" / "evidence" / "ledger"
SMALLEST: Final = PLAN["smallest_effect"]


class Refused(Exception):
    """Nothing was run."""


# --------------------------------------------------------------------------- bars
def bars_of_ticks(ticks: Iterable[tuple[datetime, float, float]], minutes: int) -> Iterator[engine.Bar]:
    """Bars of the bid, by whole UTC minutes; a minute without a tick has no bar."""
    slot: datetime | None = None
    o = h = low = c = 0.0
    for when, bid, _ in ticks:
        start = when.replace(minute=when.minute - when.minute % minutes, second=0, microsecond=0)
        if start != slot:
            if slot is not None:
                yield engine.Bar(slot, o, h, low, c, 0.0)
            slot, o, h, low = start, bid, bid, bid
        h, low, c = max(h, bid), min(low, bid), bid
    if slot is not None:
        yield engine.Bar(slot, o, h, low, c, 0.0)


@dataclass(frozen=True)
class Costs:
    """USD per ounce of a whole trade, from the time of its open and of its close: ``{"raw normal": f, ...}``."""

    of: Mapping[str, Callable[[datetime, datetime], float]]


def costs_of(standard: bytes) -> Costs:
    def raw(model: factors.CostModel) -> Callable[[datetime, datetime], float]:
        def spread(t: datetime) -> float:
            return model.spread_at(engine.Bar(t, 1.0, 1.0, 1.0, 1.0, 0.0))

        return lambda a, b: (spread(a) + spread(b)) / 2 + 2 * model.slippage + model.commission_price

    file = market_run.load_costs(standard, instruments.get(GOLD))
    hours, slip = {int(h): v[0] for h, v in file["spread"]["hours"].items()}, file["slippage"]["value"]
    twice = file["scenarios"].get("doubled")
    if twice is None or file["commission"]["value"] or any(x.get("commission_add") for x in file["scenarios"].values()):
        raise Refused("the Standard costs hold a commission, or no scenario 'doubled': this map would leave it out")

    def measured(times: float, slips: float) -> Callable[[datetime, datetime], float]:
        return lambda a, b: sum(hours[tz.to_server(RULE, t).hour] for t in (a, b)) / 2 * times + 2 * slip * slips

    models = scalp_edge_study.cost_models()
    return Costs({"raw normal": raw(models["base"]), "raw stressed": raw(models["combined_stress"]),
                  "standard normal": measured(1, 1), "standard stressed": measured(twice["spread_multiplier"], twice["slippage_multiplier"])})  # fmt: skip


# --------------------------------------------------------------------------- the measurement (pure)
@dataclass(frozen=True)
class Row:
    day: date
    session: str
    size: float  # bp, the move without its sign: the sign ends here
    range: float  # bp
    cost: tuple[float, ...]  # bp, in the order of ``Costs.of``


def last_minute(start: datetime, minutes: int) -> datetime:
    """The last minute of the bar that holds ``start``, on the broker's clock (gold's D1 begins at 01:00)."""
    server = tz.to_server(RULE, start)
    begun = server.hour * 60 + server.minute
    return start + timedelta(minutes=(begun // minutes + 1) * minutes - begun - 1)


def tradable(start: datetime, end: datetime) -> bool:
    return tz.to_server(RULE, start).hour > 0 and tz.to_server(RULE, end).hour > 0


def rows_of(bars: Iterable[engine.Bar], minutes: int, costs: Costs) -> list[Row]:
    out: list[Row] = []
    known: dict[tuple[datetime, datetime], tuple[float, ...]] = {}
    for b in bars:
        end = last_minute(b.time, minutes)
        if not tradable(b.time, end):
            continue
        key = (b.time.replace(minute=0), end.replace(minute=0))  # every cost changes with the hour at most
        if key not in known:
            known[key] = tuple(f(*key) for f in costs.of.values())
        bp = 1e4 / b.open
        out.append(Row(maq_markets.sessions.session_date(b.time), research_costs.session_bucket(b.time), abs(b.close - b.open) * bp, (b.high - b.low) * bp,
                       tuple(c * bp for c in known[key])))  # fmt: skip
    return out


def quantiles(values: Sequence[float]) -> dict[str, float]:
    s = sorted(values)
    return {f"p{round(q * 100)}": round(s[min(len(s) - 1, int(q * len(s)))], 3) for q in PLAN["quantiles"]}


def multiple(units: int) -> float:
    """How many errors of the mean an effect must have to be seen in 80 % of the cases, as one test among ``units``."""
    normal = statistics.NormalDist()
    return normal.inv_cdf(1 - SMALLEST["family_alpha"] / units / 2) + normal.inv_cdf(SMALLEST["power"])


def cost_class(break_even: float) -> str:
    return next((k for k in ("LOW", "MIDDLE") if break_even <= PLAN["cost_class"][k]), "HIGH" if break_even < 1 else "IMPOSSIBLE")


def right(share: float) -> float | None:
    """A share of right trades; None when no share is enough."""
    return round(share, 4) if share < 1 else None


def cell(rows: Sequence[Row], years: float, names: Sequence[str], families: Mapping[str, int]) -> dict[str, Any]:
    """One timeframe, window and session, from sizes alone."""
    days = [r.day for r in rows]
    dates = len(set(days))
    counted = {"bars": len(rows), "days": dates}
    if len(rows) < PLAN["enough"]["bars"] or dates < PLAN["enough"]["days"]:
        return {**counted, "too_few": True}
    sizes = [r.size for r in rows]
    size, rms = statistics.fmean(sizes), math.sqrt(statistics.fmean(x * x for x in sizes))
    interval = PLAN["interval"]
    ci = factors.block_bootstrap(sizes, days, draws=interval["draws"], block=interval["block_sessions"], seed=interval["seed"], ci=interval["ci"])
    wide = (ci["ci_high"] - ci["ci_low"]) / 3.92
    of_size = min(float(len(rows)), (statistics.pstdev(sizes) / wide) ** 2) if wide > 0 else None
    a_year = {"one_a_day": dates / years, "every_bar": len(rows) / years}
    by_year = {}
    for y in sorted({d.year for d in days}):
        its = [r for r in rows if r.day.year == y]
        n = len({r.day for r in its})
        by_year[str(y)] = {"days": n, "mean": round(statistics.fmean(r.size for r in its), 3) if n >= PLAN["enough"]["days"] else None}
    cost = {}
    for k, name in enumerate(names):
        mean = statistics.fmean(r.cost[k] for r in rows)
        even = 0.5 + mean / size / 2
        cost[name] = {"bp": round(mean, 3), "share_of_move": round(mean / size, 4), "break_even": right(even), "class": cost_class(even)}
    paid = statistics.fmean(r.cost[names.index("raw normal")] for r in rows)
    effect: dict[str, Any] = {}
    history: dict[str, Any] = {}
    for family, units in families.items():
        z = multiple(units)
        seen = {e: z * rms / math.sqrt(n * SMALLEST["validation_years"]) for e, n in a_year.items()}
        effect[family] = {e: {"bp": round(x, 3), "right_to_pay_and_be_seen": right(0.5 + (paid + x) / size / 2)} for e, x in seen.items()}
        history[family] = {e: {f"{p:.2f}": round((z * rms / net) ** 2 / n, 1) if (net := (2 * p - 1) * size - paid) > 0 else None
                               for p in PLAN["history"]["right"]} for e, n in a_year.items()}  # fmt: skip
    return {**counted, "move": {"mean": round(size, 3), "ci95": [round(ci["ci_low"], 3), round(ci["ci_high"], 3)], "by_year": by_year, **quantiles(sizes)},
            "root_mean_square": round(rms, 3), "range": {"mean": round(statistics.fmean(r.range for r in rows), 3), **quantiles([r.range for r in rows])},
            "cost": cost, "effective_sample": {"of_the_size": None if of_size is None else round(of_size, 1), "one_a_day": dates, "every_bar": len(rows)},
            "decisions_a_year": {e: round(n, 1) for e, n in a_year.items()},
            "smallest_effect": effect, "years_needed": history}  # fmt: skip


def cells(rows: Sequence[Row], minutes: int, years: float, names: Sequence[str], families: Mapping[str, int]) -> dict[str, Any]:
    by: dict[str, list[Row]] = {ALL: list(rows)}
    if minutes < 1440:
        by |= {s: [r for r in rows if r.session == s] for s in research_costs.BUCKETS}
    return {s: cell(mine, years, names, families) for s, mine in by.items()}


def feeds(ours: Sequence[engine.Bar], other: Sequence[engine.Bar]) -> dict[str, Any]:
    """The same minutes on two feeds: how much larger the other's bars are."""
    theirs = {b.time: b for b in other}
    both = [(a, theirs[a.time]) for a in ours if a.time in theirs]
    if len(both) < PLAN["enough"]["bars"]:
        return {"bars": len(both), "too_few": True}

    def mean(k: int, f: Callable[[engine.Bar], float]) -> float:
        return statistics.fmean(f(pair[k]) / pair[k].open for pair in both)

    found = {name: round(mean(1, f) / mean(0, f), 4) for name, f in (("move", lambda b: abs(b.close - b.open)), ("range", lambda b: b.high - b.low))}
    return {"bars": len(both), "of_ours": round(len(both) / len(ours), 4), "other_over_ours": found}


# --------------------------------------------------------------------------- files, the plan and the one run
@dataclass(frozen=True)
class Loaded:
    inputs: Mapping[str, str]
    #: timeframe -> window -> bars
    bars: Mapping[str, Mapping[str, Sequence[engine.Bar]]]
    ticks_m5: Sequence[engine.Bar]
    costs: Costs
    #: bars that were not built because a part of them is missing (holidays, gaps)
    dropped: Mapping[str, Mapping[str, int]] = field(default_factory=dict)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def month(path: Path, name: str) -> tuple[list[engine.Bar], list[engine.Bar]]:
    """(M1, M5) of one month of ticks."""
    year, number = map(int, name.split("-"))
    try:
        ticks = list(tick_order_study.accepted(path.read_bytes(), year, number))
    except (sources.SourceError, tick_order_study.Refused) as error:  # it cannot travel back from a worker process
        raise Refused(f"{name}: {error}") from None
    return list(bars_of_ticks(ticks, 1)), list(bars_of_ticks(ticks, 5))


def _broker(folder: Path, first: str, last: str, sha: str) -> list[engine.Bar]:
    """The registered M5 file of a window, checked by the reader of the multi-asset runs (it refuses another period from the header)."""
    raw = (folder / sha).read_bytes()
    if _sha(raw) != sha:
        raise Refused(f"{sha[:8]}: not the file its name says")
    read, start, end = market_run.read_bars(raw, GOLD), market.utc(first), market.utc(last)
    if read.minutes != 5:
        raise Refused(f"{sha[:8]}: no M5 file")
    return [b for b in read.bars if start <= b.time and b.time + timedelta(minutes=5) <= end]


def load(ticks: Path, data: Path, costs: Path, workers: int = 6) -> Loaded:
    windows = PLAN["windows"]
    names = [n for w in windows["M1"].values() for n in w]
    paths = {n: tick_order_study._file(ticks, n) for n in names}
    with ProcessPoolExecutor(workers) as pool:
        months = dict(zip(names, pool.map(month, paths.values(), names), strict=True))
    inputs = {n: _sha(p.read_bytes()) for n, p in paths.items()} | {"standard costs": _sha(costs.read_bytes())}
    bars: dict[str, dict[str, Sequence[engine.Bar]]] = {"M1": {w: [b for n in wanted for b in months[n][0]] for w, wanted in windows["M1"].items()}}
    dropped: dict[str, dict[str, int]] = {}
    m = market.Market(instruments.get(GOLD), {}, market.Financing(()))
    for w, (first, last, sha) in windows["others"].items():
        inputs[f"M5 {w}"], five = sha, _broker(data, first, last, sha)
        for frame, minutes in MINUTES.items():
            if minutes >= 5:
                built, told = (five, {"dropped_incomplete": 0}) if minutes == 5 else market.aggregate(five, 5, minutes, m)
                bars.setdefault(frame, {})[w] = built
                dropped.setdefault(frame, {})[w] = told["dropped_incomplete"]
    return Loaded(inputs, bars, [b for n in names for b in months[n][1]], costs_of(costs.read_bytes()), dropped)


def families(marks: Path) -> dict[str, int]:
    lab = sum(r["n_sel"] for r in _record(marks) if not r["in_production_ledger"])
    return {"one_test": 1, "lab": lab + 1, "programme": PLAN["programme_units"] + 1}


def build_plan(x: Loaded, marks: Path) -> dict[str, Any]:
    code = _sha(b"".join(Path(str(m.__file__)).read_bytes() for m in CODE) + Path(__file__).read_bytes())
    hours = [datetime(2019, k, d, h, tzinfo=UTC) for k, d in ((1, 9), (6, 12)) for h in range(24)]  # two Wednesdays: winter and summer clock
    open_ = [t for t in hours if tz.to_server(RULE, t).hour > 0]  # gold is closed in the first server hour
    paid = {name: {f"{t:%m} {t:%H}": round(f(t, t), 6) for t in open_} for name, f in x.costs.of.items()}
    count = {frame: {w: len(b) for w, b in found.items()} for frame, found in x.bars.items()}
    runs = sum(len(w) for w in count.values())
    return {**PLAN, "code_sha256": code, "inputs": dict(x.inputs), "bars": count, "incomplete_bars_left_out": {k: dict(v) for k, v in x.dropped.items()}, "cost_usd_at_utc_hour": paid, "family_units": families(marks),
            "trials": {"n_sel": 0, "n_raw": runs, "n_raw_counts": "timeframes x windows; each is cut into its sessions"}}  # fmt: skip


def plan_sha256(plan: Mapping[str, Any]) -> str:
    return _sha(json.dumps(plan, sort_keys=True).encode())


def measure(x: Loaded, units: Mapping[str, int]) -> dict[str, Any]:
    names = list(x.costs.of)
    out: dict[str, Any] = {}
    for frame, found in x.bars.items():
        for w, bars in found.items():
            years = (bars[-1].time - bars[0].time).total_seconds() / 86400 / 365.25
            rows = rows_of(bars, MINUTES[frame], x.costs)
            out.setdefault(frame, {})[w] = {**cells(rows, MINUTES[frame], years, names, units), "left_out": len(bars) - len(rows)}
    return {"map": out, "feed_check": feeds(x.bars["M5"]["2019-2020"], x.ticks_m5)}


def run(x: Loaded, out: Path, approved: str, *, beside: Path, marks: Path = MARKS) -> dict[str, Any]:
    if out.exists() or not out.parent.is_dir() or not marks.is_dir():
        raise Refused("run needs --out, a new file in a folder that exists, and the folder of marks")
    if any(any(place.glob("feasibility_map_*.started.jsonl")) for place in (marks, beside)) or any(r["study"] == FORMAT for r in _record(marks)):
        raise Refused("the map was already started")
    if waiting := multi_asset.uncounted(marks):
        raise Refused(f"a started study has no line in the ledger yet: {', '.join(waiting)}")
    plan = build_plan(x, marks)
    sha = plan_sha256(plan)
    if approved != sha:
        raise Refused(f"not approved: these files and this code make plan {sha}")
    mark = marks / f"feasibility_map_{sha}.started.jsonl"

    def note(**facts: Any) -> None:
        with mark.open("a") as fh:
            fh.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), **facts}, sort_keys=True) + "\n")

    (beside / mark.name).touch(exist_ok=False)  # beside the data: another checkout is no second run
    mark.touch(exist_ok=False)  # from here on sizes are measured
    note(event="started", plan_sha256=sha)
    try:
        done = {"plan_sha256": sha, "plan": plan, "verdict": "DIAGNOSIS", **measure(x, plan["family_units"])}
        text = json.dumps(done, indent=1, sort_keys=True) + "\n"
        out.write_text(text)
    except BaseException as error:  # the type only, never a value
        note(event="failed", error=type(error).__name__)
        raise
    note(event="finished", result_sha256=_sha(text.encode()))
    return done


def _record(marks: Path) -> list[dict[str, Any]]:
    path = marks / lab_looks.FILE
    return lab_looks.read(path.read_text(encoding="utf-8").splitlines()) if path.exists() else []


def table(done: Mapping[str, Any]) -> str:
    """The cells of all hours, for the terminal."""
    lines = ["frame window     bars    move bp  cost bp  share  break-even  class       years to see 55 % right, one a day"]
    for frame, windows in done["map"].items():
        for w, by in windows.items():
            c = by[ALL]
            if "too_few" in c:
                lines.append(f"{frame:5} {w} {c['bars']:8} too few")
                continue
            p = c["cost"]["raw normal"]
            lines.append(f"{frame:5} {w} {c['bars']:8} {c['move']['mean']:8.2f} {p['bp']:8.2f} {p['share_of_move']:6.0%} {'none' if p['break_even'] is None else format(p['break_even'], '.1%'):>10}  "
                         f"{p['class']:10} {c['years_needed']['one_test']['one_a_day']['0.55'] or 'never'}")  # fmt: skip
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cost against movement of gold by timeframe and session (LAB)")
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--ticks", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--costs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--approve-sha256", default="")
    args = parser.parse_args(argv)
    try:
        if args.out.exists():
            raise Refused("--out exists already")
        if args.command == "run" and len(args.approve_sha256) != 64:
            raise Refused("run needs the approved sha256 of the plan")
        x = load(args.ticks, args.data, args.costs)
        if args.command == "run":
            print(table(run(x, args.out, args.approve_sha256, beside=args.ticks)))
            return 0
        plan = build_plan(x, MARKS)
        args.out.write_text(json.dumps(plan, indent=1, sort_keys=True) + "\n")
        print(json.dumps({"plan_sha256": plan_sha256(plan), "bars": plan["bars"], "family_units": plan["family_units"], "trials": plan["trials"]}))
    except (Refused, OSError, tick_order_study.Refused, market_run.RunRefused, multi_asset.PlanRefused, sources.SourceError) as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    os.nice(10)
    sys.exit(main())
