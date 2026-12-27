"""LAB: is the size of the next bar known better than by ATR14, and does that lower the cost of trading? (``techi-volatility-check/1``)

One simple forecast, fixed before any result and without a fitted parameter: the usual size of the coming hour (the last 40 days),
scaled by how the last 14 bars compared with THEIR usual size. It says how far the market moves, never in which direction.

Not a module: one script on the readers that exist (``market_run.read_bars``, ``market.aggregate``, ``multi_asset_study.find``, the
measured spreads). ``PLAN`` holds every rule; its sha256 also covers this code, its readers (``CODE``), the files and the plans already
started in the folder of marks, so another folder is another plan. ``run`` needs that exact sha256,
approved by the operator, and starts once (a mark in the folder of the multi-asset marks, written once every file has been opened). NO-GO = ATR14 stays and nothing else is built.

    python -m tools.research.volatility_check plan --data DIR [--data DIR] --costs DIR --marks DIR
    python -m tools.research.volatility_check run  ... --approve-sha256 SHA --out result.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.research import datasets, instrument_spans, instruments, spans
from research_engine import backtest, engine, market, market_run, multi_asset_study

FORMAT: Final = "techi-volatility-check/1"
GOLD: Final = "XAUUSD"
OTHERS: Final = tuple(s for s in instruments.SYMBOLS if s != GOLD)
GOLD_WINDOWS: Final = ("h1_2019_2020", "h1_2024_2025")
OTHER_WINDOWS: Final = ("h1_2016_2018", "h1_2019_2021", "h1_2024_2025")
FORECASTS: Final = ("simple", "atr14", "usual_hour", "long_mean")
SPREADS: Final = ("median", "wide")

PLAN: Final[dict[str, Any]] = {
    "format": FORMAT, "written": "2026-12-27",
    "question": "is the range (high - low) of the next bar forecast better than by ATR14, and are the cheap bars found before they happen",
    "why": "the size of moves comes in clusters and follows the hour of the day, because activity gathers at openings, closes and releases",
    "units": {"H1": [GOLD, *OTHERS], "M15": [GOLD]},  # 7 units, one model
    "windows": {"gold": list(GOLD_WINDOWS), "others": list(OTHER_WINDOWS)},
    "never_read": "2022, 2023, anything from 2025-09-25 on, the quarantined M1 history, COMEX",
    "simple": "log forecast = usual log range of the coming server hour over the last 40 days + mean over the last 14 bars of (log range - its usual)",
    "references": {"atr14": "mean true range of the last 14 bars", "usual_hour": "the first term alone", "long_mean": "mean log range of the last 40 days"},
    "level": "each forecast is shifted by its own mean error over the earlier bars of the window: only the shape is compared",
    "error": "mean absolute error of the log range; a year with at least 1000 scored bars is a tested year",
    "warm_up": {"days": 40, "same_hour_at_least": 20, "earlier_errors_at_least": 200},
    "cost": "spread of the coming server hour + slippage on both sides, as a share of the range. The spread was measured in June 2026: a model for every "
            "earlier year. 'median' and 'wide' (95th percentile of the hour). A bar in an hour without a measured spread is counted and left out",
    "saving": "each year the 30 % of bars with the highest FORECAST cost share are left out; saving = 1 - (cost / range of the rest) / (cost / range of all). "
              "The 30 % is taken over the whole year, the same for every forecast: it compares forecasts and is no saving one could have had live",
    "go": {
        "1_error": "the simple forecast's error is at least 5 % below the BEST reference's in every tested year: gold H1, gold M15 and at least 4 of the 5 others",
        "2_saving": "its saving is at least 60 % of a perfect forecast's and above ATR14's in every window: gold H1, gold M15 and at least 4 of the 5 others",
        "3_wide": "point 2 also with the wide spread. A cost larger by the same factor in every hour changes nothing here: only its shape over the day counts",
    },
    "no_go": "anything else: ATR14 stays, no variant, no further development",
    "after_go": "nothing by itself. A use (context, schedule, cost check) needs its own approval; it lowers costs and creates no advantage",
}  # fmt: skip
CODE: Final = (engine, market, market_run, multi_asset_study, backtest, mt5_export, datasets, instrument_spans, spans, instruments, tz)
WARM: Final = PLAN["warm_up"]


class Refused(Exception):
    """Nothing was run."""


# --------------------------------------------------------------------------- the measurement (pure)
def forecasts(bars: Sequence[engine.Bar], step: timedelta, rule: str) -> list[dict[str, Any]]:
    """For every bar whose predecessor is the bar just before it: the four forecasts made at its open, and what it did. A forecast reads
    completed bars only. The daily break and gaps are skipped, never bridged."""
    atr = market_run.ranges(bars)
    keep = timedelta(days=WARM["days"])
    by_hour: dict[tuple[int, int], deque[tuple[datetime, float]]] = defaultdict(deque)
    every: deque[tuple[datetime, float]] = deque()
    total = 0.0
    deviations: deque[float] = deque(maxlen=14)
    out: list[dict[str, Any]] = []
    first = bars[0].time

    def usual(slot: tuple[int, int], now: datetime) -> float | None:
        seen = by_hour[slot]
        while seen and seen[0][0] < now - keep:
            seen.popleft()
        return statistics.fmean(v for _, v in seen) if len(seen) >= WARM["same_hour_at_least"] else None

    slots = [(s.hour, s.minute) for s in (tz.to_server(rule, b.time) for b in bars)]
    for i, bar in enumerate(bars):
        size = bar.high - bar.low
        normal = usual(slots[i], bar.time)
        while every and every[0][0] < bar.time - keep:
            total -= every.popleft()[1]
        known = i > 0 and bar.time - bars[i - 1].time == step and bar.time - first >= keep
        if known and size > 0 and normal is not None and len(deviations) == 14 and (before := atr[i - 1]):
            out.append({"time": bar.time, "hour": slots[i][0], "range": size, "actual": math.log(size), "simple": normal + statistics.fmean(deviations),
                        "atr14": math.log(before), "usual_hour": normal, "long_mean": total / len(every)})  # fmt: skip
        if size > 0:
            value = math.log(size)
            if normal is not None:
                deviations.append(value - normal)
            by_hour[slots[i]].append((bar.time, value))
            every.append((bar.time, value))
            total += value
    return out


def level(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each forecast shifted by its mean error over the EARLIER rows; the first rows only feed that mean."""
    sums = dict.fromkeys(FORECASTS, 0.0)
    out = []
    for n, r in enumerate(rows):
        if n >= WARM["earlier_errors_at_least"]:
            out.append({**r, **{f: r[f] - sums[f] / n for f in FORECASTS}})
        for f in FORECASTS:
            sums[f] += r[f] - r["actual"]
    return out


def saving(rows: Sequence[Mapping[str, Any]], costs: Mapping[int, float], by: str) -> float:
    """How much smaller cost / range gets when the 30 % with the highest expected cost share are left out, year by year."""
    kept: list[Mapping[str, Any]] = []
    for year in sorted({r["time"].year for r in rows}):
        mine = sorted((r for r in rows if r["time"].year == year), key=lambda r: (math.log(costs[r["hour"]]) - r[by], r["time"]))
        kept += mine[: math.ceil(0.7 * len(mine))]

    def share(part: Sequence[Mapping[str, Any]]) -> float:
        return sum(costs[r["hour"]] for r in part) / sum(r["range"] for r in part)

    return 1 - share(kept) / share(rows)


def measure(bars: Sequence[engine.Bar], step: timedelta, rule: str, costs: Mapping[str, Mapping[int, float]]) -> dict[str, Any]:
    """One unit in one window: shares and counts, never a price."""
    scored = forecasts(bars, step, rule)
    rows = level([r for r in scored if r["hour"] in costs["median"]])  # an hour outside the sessions has no measured spread
    years: dict[str, Any] = {}
    for year in sorted({r["time"].year for r in rows}):
        mine = [r for r in rows if r["time"].year == year]
        if len(mine) < 1000:
            continue
        error = {f: statistics.fmean(abs(r[f] - r["actual"]) for r in mine) for f in FORECASTS}
        best = min(FORECASTS[1:], key=lambda f: error[f])
        years[str(year)] = {"bars": len(mine), "error": {f: round(e, 5) for f, e in error.items()}, "best_reference": best,
                            "lower_than_the_best_by": round(1 - error["simple"] / error[best], 5),
                            "lower_than_atr14_by": round(1 - error["simple"] / error["atr14"], 5)}  # fmt: skip
    saved = {s: {f: round(saving(rows, costs[s], f), 5) for f in ("actual", *FORECASTS)} for s in SPREADS} if rows else {}
    return {"bars": len(rows), "without_a_measured_spread": len(scored) - sum(r["hour"] in costs["median"] for r in scored), "years": years, "saving": saved}


def passes(windows: Sequence[Mapping[str, Any]]) -> dict[str, bool]:
    """The three points for one unit over all its windows. A window without a tested year fails."""
    error = all(w["years"] and all(y["lower_than_the_best_by"] >= 0.05 for y in w["years"].values()) for w in windows)

    def cheaper(spread: str) -> bool:
        return all(w["saving"] and w["saving"][spread]["actual"] > 0 and w["saving"][spread]["simple"] >= 0.6 * w["saving"][spread]["actual"]
                   and w["saving"][spread]["simple"] > w["saving"][spread]["atr14"] for w in windows)  # fmt: skip

    return {"1_error": error, "2_saving": cheaper("median"), "3_wide": cheaper("wide")}


def decide(units: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """``units``: ``{"XAUUSD H1": {window: measure}}``. GO only when every point holds."""
    each = {u: passes(list(w.values())) for u, w in units.items()}
    points = {p: each[f"{GOLD} H1"][p] and each[f"{GOLD} M15"][p] and sum(each[f"{s} H1"][p] for s in OTHERS) >= 4 for p in PLAN["go"]}
    return {"verdict": "GO" if all(points.values()) else "NO-GO", "points": points, "passes": each}


# --------------------------------------------------------------------------- files, the plan and the one run
def units() -> list[tuple[str, str, int, tuple[str, ...]]]:
    return [(f"{GOLD} H1", GOLD, 60, GOLD_WINDOWS), (f"{GOLD} M15", GOLD, 15, GOLD_WINDOWS), *((f"{s} H1", s, 60, OTHER_WINDOWS) for s in OTHERS)]


Files = Mapping[tuple[str, str], Sequence[tuple[str, str, Path]]]


def _file(files: Files, symbol: str, window: str) -> Path:
    return multi_asset_study.find(files, symbol, window)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def build_plan(files: Files, costs: Path, marks: Path) -> dict[str, Any]:
    """The rules with the sha256 of the code and of every file. Reads headers and hashes, no price."""
    code = _sha(b"".join(Path(str(m.__file__)).read_bytes() for m in CODE) + Path(__file__).read_bytes())
    inputs = {name: {w: _sha(_file(files, symbol, w).read_bytes()) for w in windows} for name, symbol, _, windows in units()}
    return {**PLAN, "windows_utc": {w: list(multi_asset_study.WINDOWS[w]) for w in sorted({*GOLD_WINDOWS, *OTHER_WINDOWS})}, "code_sha256": code,
            "inputs": inputs, "costs": {s: _sha((costs / f"{s}.json").read_bytes()) for s in instruments.SYMBOLS},
            "earlier_multi_asset_units": multi_asset_study.earlier_units(marks),
            "trials": {"n_sel": len(inputs), "n_raw": sum(len(w) for w in inputs.values())}}  # fmt: skip


def plan_sha256(plan: Mapping[str, Any]) -> str:
    return _sha(json.dumps(plan, sort_keys=True).encode())


def hourly_costs(raw: bytes, symbol: str) -> dict[str, dict[int, float]]:
    d = market_run.load_costs(raw, instruments.get(symbol))
    both = 2 * d["slippage"]["value"]
    return {name: {int(h): v[i] + both for h, v in d["spread"]["hours"].items()} for i, name in enumerate(SPREADS)}


def bars_of(raw: bytes, symbol: str, minutes: int, window: str) -> list[engine.Bar]:
    read = market_run.read_bars(raw, symbol)
    start, end = (market.utc(day) for day in multi_asset_study.WINDOWS[window])
    bars = [b for b in read.bars if start <= b.time and b.time + timedelta(minutes=read.minutes) <= end]
    if read.minutes == minutes:
        return bars
    m = market.Market(instruments.get(symbol), {}, market.Financing(()))
    return market.aggregate(bars, read.minutes, minutes, m)[0]


def run(files: Files, costs: Path, marks: Path, approved: str) -> dict[str, Any]:
    plan = build_plan(files, costs, marks)
    sha = plan_sha256(plan)
    if approved != sha:
        raise Refused(f"not approved: these files and this code make plan {sha}")
    mark = marks / f"volatility_check_{sha}.started.json"
    if mark.exists():
        raise Refused(f"plan {sha} was already started")
    try:  # everything is opened first, and nothing measured: a file that cannot be read does not use the one run up
        price = {s: hourly_costs((costs / f"{s}.json").read_bytes(), s) for s in instruments.SYMBOLS}
        bars = {(name, w): bars_of(_file(files, symbol, w).read_bytes(), symbol, minutes, w) for name, symbol, minutes, windows in units() for w in windows}
    except Exception as error:
        raise Refused(f"an input cannot be read, nothing was started: {type(error).__name__}") from error
    if empty := [f"{name} {w}" for (name, w), found in bars.items() if not found]:
        raise Refused(f"no bars, nothing was started: {', '.join(empty)}")
    try:
        with mark.open("x") as fh:  # before anything is measured
            json.dump({"plan": plan, "plan_sha256": sha}, fh, indent=1, sort_keys=True)
    except FileExistsError as error:
        raise Refused(f"plan {sha} was already started") from error
    found: dict[str, dict[str, Any]] = {}
    for name, symbol, minutes, windows in units():
        for w in windows:
            found.setdefault(name, {})[w] = measure(bars[name, w], timedelta(minutes=minutes), instruments.TIMEZONE_RULE, price[symbol])
    return {"plan_sha256": sha, "plan": plan, "units": found, **decide(found)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The next bar's size against ATR14 (LAB)")
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--data", type=Path, required=True, action="append")
    parser.add_argument("--costs", type=Path, required=True)
    parser.add_argument("--marks", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--approve-sha256", default="")
    args = parser.parse_args(argv)
    files = multi_asset_study.catalogue(args.data)
    try:
        if args.command == "plan":
            plan = build_plan(files, args.costs, args.marks)
            text = json.dumps(plan, indent=1, sort_keys=True) + "\n"
            if args.out:
                args.out.write_text(text)
            print(json.dumps({"plan_sha256": plan_sha256(plan), "trials": plan["trials"]}))
            return 0
        if args.out is None or args.out.exists() or not args.out.parent.is_dir() or not args.marks.is_dir():
            raise Refused("run needs --out, a new file in a folder that exists, and the folder of marks")
        done = run(files, args.costs, args.marks, args.approve_sha256)
    except Refused as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return 3
    print(json.dumps({k: done[k] for k in ("verdict", "points", "passes", "units")}, indent=1))  # first: the result outlives a full disk
    args.out.write_text(json.dumps(done, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
