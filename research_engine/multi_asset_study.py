"""The first multi-asset study (LAB, OD-55; ``docs/phase-3/SF_MULTI_ASSET_STUDY_1.md``): what is tested, on which days, at which cost.

    python -m research_engine.multi_asset_study costs --measured <folder> --out <folder>      # cost files from the spread measurement
    python -m research_engine.multi_asset_study plan  --data .. --costs .. --marks .. --out ..    # the plan, its sha256 and its trials
    python -m research_engine.multi_asset_study run   --data .. --costs .. --marks .. --out .. --approve-sha256 <sha>

``costs`` and ``plan`` read no price: a dataset is named by its sha256 and its header. ``run`` is the one historical run and starts only with
the sha256 the operator approved. One rule for every market: a market differs only by the opening hours of its own exchange,
which are published, never fitted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.factory import indicators, mt5_export, primitives, timeframes
from maq_api.factory import spec as strategy_format
from maq_api.factory import timezone as server_clock
from maq_api.factory.spec import StrategySpec
from maq_api.research import (
    cross_market,
    datasets,
    instrument_spans,
    instruments,
    multi_asset,
    portfolio,
    regimes,
    scalp_stats,
    spans,
)
from research_engine import market_run

NAME: Final = "multi-asset-1"
#: everything beside ``market_run.engine_sha256`` that can move a result or its judgement: fixed with the plan
JUDGES: Final = (cross_market, portfolio, multi_asset, instruments, instrument_spans, spans, datasets, regimes, scalp_stats,
                 strategy_format, indicators, primitives, timeframes, server_clock, mt5_export)  # fmt: skip
#: a file may start or end this many days inside its window (holidays); oil's history starts later
SLACK_DAYS: Final = 5
STARTS: Final = {"XTIUSD": "2016-07-01"}
SCENARIOS: Final = {"base": {"spread_multiplier": 1, "slippage_multiplier": 1, "commission_add": 0},
                    "doubled": {"spread_multiplier": 2, "slippage_multiplier": 2, "commission_add": 0}}  # fmt: skip
#: what the Standard account pays above the raw price in the tick history, in points
MARK_UP: Final = {"XAUUSD": 10, "EURUSD": 8, "USDJPY": 8, "US500": 0, "DE40": 0, "XTIUSD": 0}
WINDOWS: Final[Mapping[str, tuple[str, str]]] = {
    "m15_2024": ("2024-01-02", "2025-01-01"), "m15_2025": ("2025-01-01", "2025-09-25"),
    "h1_2016_2018": ("2016-01-04", "2019-01-01"), "h1_2019_2021": ("2019-01-01", "2021-12-31"),
    "h1_2019_2020": ("2019-01-10", "2020-12-01"), "h1_2024_2025": ("2024-01-02", "2025-09-25"),
}  # fmt: skip
#: symbol -> clock, then per timeframe: the first hour of the home session (start, end), the last entry, the exit at the home close
OPENING: Final[Mapping[str, tuple[str, Mapping[str, tuple[str, str, str, str]]]]] = {
    "XAUUSD": ("new_york", {"M15": ("08:30", "09:30", "12:30", "13:30"), "H1": ("09:00", "10:00", "12:00", "13:00")}),
    "EURUSD": ("new_york", {"M15": ("08:30", "09:30", "14:00", "15:00"), "H1": ("09:00", "10:00", "14:00", "15:00")}),
    "USDJPY": ("new_york", {"M15": ("08:30", "09:30", "14:00", "15:00"), "H1": ("09:00", "10:00", "14:00", "15:00")}),
    "US500": ("new_york", {"M15": ("09:30", "10:30", "15:00", "16:00"), "H1": ("10:00", "11:00", "15:00", "16:00")}),
    "DE40": ("london", {"M15": ("08:00", "09:00", "15:30", "16:30"), "H1": ("08:00", "09:00", "15:00", "16:00")}),
    "XTIUSD": ("new_york", {"M15": ("09:00", "10:00", "13:30", "14:30"), "H1": ("09:00", "10:00", "13:00", "14:00")}),
}  # fmt: skip
MECHANISMS: Final = (
    {"id": "opening_range", "kind": "breakout",
     "why": "Traders who must hedge or rebalance before the close trade in the direction of the day; the first hour of the home session shows "
            "it. Published for index, commodity and currency futures (Baltussen, Da, Lammers, Martens 2021) and as an opening range breakout "
            "in crude oil (Holmberg, Lonnbark, Lundstrom 2013)."},
)  # fmt: skip
CRITERIA: Final = {
    "go": "a mechanism is works_together or works_in_several (cross_market): the ONLY next step is one unchanged confirmation on data nobody has "
          "read, which needs its own approval",
    "no_go": "everything else, works_in_one included: the mechanism is closed for these markets and timeframes, without variants",
    "thresholds": "together: at least 30 trades on 20 days; the mean without the market's own move and the mean above the average random double "
                  "both at p <= 0.025 after Holm over the pools, a day counted once; positive in every period, without each group of markets that "
                  "move together, and at doubled costs. One market: p <= 0.025 after Holm over every unit, positive in every window and at "
                  "doubled costs, above 95 of 100 random sets in every window",
}  # fmt: skip


# --------------------------------------------------------------------------- the rules
def _spec(symbol: str, timeframe: str, name: str, **body: Any) -> StrategySpec:
    return StrategySpec.model_validate({
        "format": "techi-strategy/3", "strategy_id": f"SF-{symbol}-{timeframe}-{name}", "version": "1.0", "status": "RESEARCH",
        "engine": "agent_quant_mt5", "instrument": symbol, "timeframe": timeframe, "type": "session",
        "description": f"{NAME} (LAB)", "entry_conflict": "abstain",
        "risk": {"risk_per_trade": 0.0025, "max_positions": 1, "max_trades_per_day": 1}, **body})  # fmt: skip


def opening_range(symbol: str, timeframe: str) -> StrategySpec:
    """The first close outside the first hour's range, at most one trade a day; stop behind the other side of the range; out at the home close."""
    clock, hours = OPENING[symbol]
    start, end, last, out = hours[timeframe]
    window = {"period": 1, "clock": clock, "start": start, "end": end}
    return _spec(symbol, timeframe, "OPEN-RANGE",
                 indicators={"atr14": {"kind": "atr", "period": 14}, "range_high": {"kind": "session_high", **window}, "range_low": {"kind": "session_low", **window}},
                 entries=[{"side": "buy", "all": [{"op": "cross_above", "left": "close", "right": "range_high"}]},
                          {"side": "sell", "all": [{"op": "cross_below", "left": "close", "right": "range_low"}]}],
                 exits={"atr": "atr14", "stop_loss_atr": 0.1, "stop_level": {"buy": "range_low", "sell": "range_high"}, "at_time": {"clock": clock, "time": out}},
                 filters={"time_window": [{"clock": clock, "start": end, "end": last}]})  # fmt: skip


def units() -> list[tuple[str, StrategySpec, tuple[str, ...]]]:
    """``(mechanism, strategy, windows)`` in a fixed order."""
    out: list[tuple[str, StrategySpec, tuple[str, ...]]] = []
    for symbol in instruments.SYMBOLS:
        out.append(("opening_range", opening_range(symbol, "M15"), ("m15_2024", "m15_2025")))
        hours = ("h1_2019_2020", "h1_2024_2025") if symbol == "XAUUSD" else ("h1_2016_2018", "h1_2019_2021", "h1_2024_2025")
        out.append(("opening_range", opening_range(symbol, "H1"), hours))
    return out


# --------------------------------------------------------------------------- costs
def _quantile(weights: Mapping[int, float], share: float) -> int:
    total, seen = sum(weights.values()), 0.0
    for value in sorted(weights):
        seen += weights[value]
        if seen >= share * total:
            return value
    raise ValueError("no spread measured")


def cost_file(raw: bytes, symbol: str) -> bytes:
    """The cost file of one instrument from its measurement: ``{"symbol", "point", "days": {day: {"ticks", "hours": {hour: [[points, ms]]}}}}``."""
    d, row = json.loads(raw), instruments.get(symbol)
    if d["symbol"] != symbol or abs(d["point"] - row.point) > 1e-12:
        raise ValueError(f"a measurement of {d['symbol']}, not of {symbol}")
    by: dict[int, dict[int, float]] = {}
    days = sorted(day for day, v in d["days"].items() if v["hours"])
    for day in days:
        for hour, cells in d["days"][day]["hours"].items():
            for points, ms in cells:
                slot = by.setdefault(int(hour), {})
                slot[points] = slot.get(points, 0.0) + ms
    add = MARK_UP[symbol]
    hours = {str(h): [round((_quantile(by[h], q) + add) * row.point, 10) for q in (0.5, 0.95)] for h in sorted(by)}
    source = "the register's assumption: no fill of this account was ever measured"
    body = {"format": market_run.COSTS_FORMAT, "instrument": symbol, "registry_sha256": instruments.REGISTRY_SHA256,
            "spread": {"basis": "measured", "measured": [days[0], days[-1]], "source_sha256": hashlib.sha256(raw).hexdigest(), "hours": hours},
            "slippage": {"value": row.slippage.value, "basis": row.slippage.basis, "source": source},
            "commission": {"value": row.commission.value, "basis": row.commission.basis, "source": row.commission.source},
            "scenarios": SCENARIOS, "financing": []}  # no unit holds a night: a night would stop the run  # fmt: skip
    text = json.dumps(body, indent=1, sort_keys=True).encode()
    market_run.load_costs(text, row)
    return text


# --------------------------------------------------------------------------- files
def catalogue(folders: Iterable[Path]) -> dict[tuple[str, str], list[tuple[str, str, Path]]]:
    """``{(symbol, timeframe): [(first day, last day, file)]}`` from the headers; a file of the protected period is refused there."""
    out: dict[tuple[str, str], list[tuple[str, str, Path]]] = {}
    for folder in folders:
        for path in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix in ("", ".csv")):
            with path.open("rb") as fh:
                head = fh.read(8192)
            meta = datasets.header(head[: head.rfind(b"\n") + 1])
            if meta.get("format") != mt5_export.FORMAT:
                continue
            datasets.holdout_guard(meta)
            key = (meta["symbol"], meta["timeframe"].removeprefix("PERIOD_"))
            out.setdefault(key, []).append((meta["first_bar"][:10].replace(".", "-"), meta["last_bar"][:10].replace(".", "-"), path))
    return out


def find(files: Mapping[tuple[str, str], Sequence[tuple[str, str, Path]]], symbol: str, window: str, timeframe: str | None = None) -> Path:
    """The one file of a window; gold has its registered M5 files, the others the broker's own bars."""
    frame = timeframe or ("M5" if symbol == "XAUUSD" else window.split("_")[0].upper())
    start, end = WINDOWS[window]
    slack = timedelta(days=SLACK_DAYS)
    first, last = (date.fromisoformat(max(start, STARTS.get(symbol, start))) + slack).isoformat(), (date.fromisoformat(end) - slack).isoformat()
    fit = [p for a, b, p in files.get((symbol, frame), []) if a <= first and b >= last]
    if len(fit) != 1:
        raise ValueError(f"{len(fit)} files cover {symbol} {frame} {window}, one is needed")
    return fit[0]


def rate_files(files: Mapping[tuple[str, str], Sequence[tuple[str, str, Path]]], symbol: str, window: str) -> dict[str, Path]:
    """DE40 is paid in euros: the hourly euro bars of the same time. USDJPY converts itself."""
    return {"EURUSD": find(files, "EURUSD", window, "H1")} if symbol == "DE40" else {}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def study_sha256() -> str:
    """The rules' vocabulary, the calendars and the code that judges: fixed with the plan, like the engine."""
    return hashlib.sha256(b"".join(Path(str(m.__file__)).read_bytes() for m in JUDGES) + Path(__file__).read_bytes()).hexdigest()


def earlier_units(marks: Path, but: str = "") -> int:
    """The units of every plan started in this folder before this one: in the plan, so another folder is another plan."""
    return sum(int(m["trials"]["units"]) for m in multi_asset.started(marks) if m["plan_sha256"] != but)


def build_plan(files: Mapping[tuple[str, str], Sequence[tuple[str, str, Path]]], costs: Path, earlier: int) -> dict[str, Any]:
    rows, inputs = [], dict[str, dict[str, Any]]()
    for mechanism, spec, windows in units():
        rows.append({"mechanism": mechanism, "instrument": spec.instrument, "timeframe": spec.timeframe, "strategy_version": spec.version_id(), "windows": list(windows)})
        for w in windows:
            inputs.setdefault(spec.instrument, {})[w] = {
                "dataset": _sha(find(files, spec.instrument, w)), "costs": _sha(costs / f"{spec.instrument}.json"),
                "rates": {k: _sha(p) for k, p in rate_files(files, spec.instrument, w).items()}}  # fmt: skip
    windows_utc = {k: (f"{a}T00:00:00+00:00", f"{b}T00:00:00+00:00") for k, (a, b) in WINDOWS.items()}
    return multi_asset.template(NAME, MECHANISMS, rows, windows_utc, list(SCENARIOS), {**CRITERIA, "study_sha256": study_sha256(), "earlier_multi_asset_units": str(earlier)},
                                market_run.engine_sha256(), inputs, days="home_market_full_days")  # fmt: skip


# --------------------------------------------------------------------------- the one run
def run(files: Mapping[tuple[str, str], Sequence[tuple[str, str, Path]]], costs: Path, marks: Path, approved: str) -> dict[str, Any]:
    """Every planned run, then the study. A second call after an interruption gives the same results (each is kept by its sha256)."""
    marks.mkdir(parents=True, exist_ok=True)
    plan = build_plan(files, costs, earlier_units(marks, approved))
    sha = multi_asset.plan_sha256(plan)
    if approved != sha:
        raise multi_asset.PlanRefused("not_authorized", f"these files and this code make plan {sha}")
    if not multi_asset.marked(sha, marks):
        multi_asset.open_run(plan, authorization=approved, marks=marks, engine_sha256=market_run.engine_sha256())
    results = []
    for _, spec, windows in units():
        text = json.dumps(spec.model_dump(mode="json", exclude_none=True)).encode()
        for w in windows:
            data, rates = find(files, spec.instrument, w).read_bytes(), {k: p.read_bytes() for k, p in rate_files(files, spec.instrument, w).items()}
            when = tuple(multi_asset.instant(x) for x in plan["windows"][w])
            for scenario in SCENARIOS:
                results.append(market_run.run(text, data, (costs / f"{spec.instrument}.json").read_bytes(), plan=plan, authorization=approved,
                                              marks=marks, window=(when[0], when[1]), scenario=scenario, rate_files=rates))  # fmt: skip
    returns: dict[str, dict[Any, float]] = {}
    for symbol in instruments.SYMBOLS:  # which markets move together: every development day this study reads
        for path in sorted({find(files, symbol, w) for _, s, ws in units() if s.instrument == symbol for w in ws if w.startswith("h1")}):
            returns.setdefault(symbol, {}).update(market_run.daily_returns(market_run.read_bars(path.read_bytes(), symbol)))
    end = max(multi_asset.instant(b) for _, b in plan["windows"].values()).date()
    returns = {s: {d: v for d, v in days.items() if d < end} for s, days in returns.items()}
    study = cross_market.study(plan, results, returns, marks)
    trades = [portfolio.Planned(r["instrument"], r["strategy_version"], t["side"], datetime.fromisoformat(t["entry_time"]),
                                # stopped inside its first bar: it held its place for that bar
                                max(datetime.fromisoformat(t["exit_time"]), datetime.fromisoformat(t["entry_time"]) + timedelta(hours=1)), t["net_r"])
              for r in results if r["scenario"] == "base" and r["timeframe"] == "H1" for t in r["trade_list"]]  # fmt: skip
    return {"plan": plan, "plan_sha256": sha, "results": results, "study": study, "lessons": cross_market.lessons(study),
            "shared_risk_h1": portfolio.replay(trades, returns)}  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="First multi-asset study (LAB)")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("costs")
    c.add_argument("--measured", type=Path, required=True)
    c.add_argument("--out", type=Path, required=True)
    for name in ("plan", "run"):
        p = sub.add_parser(name)
        p.add_argument("--data", type=Path, required=True, action="append")
        p.add_argument("--costs", type=Path, required=True)
        p.add_argument("--marks", type=Path, required=True)
        p.add_argument("--out", type=Path, required=name == "run")
        if name == "run":
            p.add_argument("--approve-sha256", required=True)
    args = parser.parse_args(argv)
    if args.command == "costs":
        args.out.mkdir(parents=True, exist_ok=True)
        for symbol in instruments.SYMBOLS:
            text = cost_file((args.measured / f"{symbol}.json").read_bytes(), symbol)
            (args.out / f"{symbol}.json").write_bytes(text)
            print(symbol, hashlib.sha256(text).hexdigest())
        return 0
    files = catalogue(args.data)
    if args.command == "plan":
        plan = build_plan(files, args.costs, earlier_units(args.marks))
        counted = multi_asset.validate(plan, engine_sha256=market_run.engine_sha256(), marks=args.marks)
        if args.out:
            args.out.write_text(json.dumps(plan, indent=1, sort_keys=True) + "\n")
        print(json.dumps({"plan_sha256": multi_asset.plan_sha256(plan), **counted}, indent=1))
        return 0
    done = run(files, args.costs, args.marks, args.approve_sha256)
    args.out.write_text(json.dumps(done, indent=1, sort_keys=True) + "\n")
    print(json.dumps(done["lessons"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
