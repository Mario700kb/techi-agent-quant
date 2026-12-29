"""LAB, experiment T1: does the order of the ticks inside a minute say more than the candle, and more than our cost? (``techi-tick-order-study/1``)

At every whole minute of the London and New York hours the last 60 seconds of bid changes are counted: up, down. When the balance is in
the highest or lowest tenth of the last 20 sessions, the move of the next 1 and 5 minutes is compared with that of other days at the same
London hour and minute whose last minute moved alike (``factors.compare``), and with the recorded cost of our own account.

Not a module: one script on the readers that exist. ``PLAN`` holds every rule; its sha256 also covers this code, what it calls (``CODE``),
the files, the costs and the number of events. ``plan`` finds the events from ticks BEFORE each decision; of what follows it notes only whether
a tick came, never its price. ``run`` needs that exact sha256, approved by the operator, and starts once: a mark in ``docs/evidence/ledger``
and one beside the files. HistData is another feed: nothing
here proves a fill or a cost of ours.

    python -m tools.research.tick_order_study plan --store DIR --out plan.json
    python -m tools.research.tick_order_study run  --store DIR --out result.json --approve-sha256 SHA
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import re
import statistics
import sys
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import maq_markets.sessions
from maq_api.factory import market_research, timezone
from maq_api.research import spans
from maq_api.research.acquisition import clock, sources
from research_engine import engine, factors, runner, scalp_edge_study

FORMAT: Final = "techi-tick-order-study/1"
MINUTE: Final = timedelta(minutes=1)
SIDES: Final = {"continuation": 1, "reversal": -1}


def _months(first: tuple[int, int], last: tuple[int, int]) -> list[str]:
    return [f"{k // 12}-{k % 12 + 1:02d}" for k in range(first[0] * 12 + first[1] - 1, last[0] * 12 + last[1])]


PLAN: Final[dict[str, Any]] = {
    "format": FORMAT, "written": "2026-12-29", "approved_plan": "docs/phase-3/SF_RESEARCH_INTELLIGENCE_1.md, section 5 (operator, 2026-12-29)",
    "question": "does the balance of up-ticks and down-ticks of the last 60 seconds predict the next 1 or 5 minutes by more than the candle "
                "of the same minute shows, and by more than our cost",
    "why": "orders that are split arrive one after another in one direction; the four prices of a candle do not show it",
    "source": "HistData XAUUSD ticks (development span xauusd-histdata-d), another feed than our broker's",
    "windows": {"2018-2019": _months((2018, 12), (2019, 12)), "2020-2021": _months((2020, 1), (2021, 11))},
    "never_read": "2022, 2023, anything later, any file of our broker",
    "hours_london": [7, 20],
    "horizons_minutes": [1, 5],
    "event": {
        "decision": "every whole minute; only ticks before it count",
        "balance": "(up-ticks - down-ticks) / (up-ticks + down-ticks) of the bid in the 60 seconds before; a tick that leaves the bid unchanged is neither",
        "least_changes": 10,
        "threshold": "the highest and lowest tenth of the usable minutes of the last 20 sessions, today left out",
        "sessions": 20,
        "side": "a high balance is a buy, a low one a sell (continuation); the reversal is judged on the same rows",
        "apart": "an event starts only when the window of the last one has ended",
    },
    "entry": {"delay_seconds": 1, "price": "middle of bid and ask of the first tick at least one second after the minute", "longest_wait_seconds": 10},
    "exit": "the same rule 1 or 5 minutes later",
    "unit": "basis points of the price at the decision; the middle, because a bid moves when only the spread changes",
    "control": "factors.compare, separately in each third of the last minute's own move (thirds of the last 20 sessions): the same London hour and "
               "minute on at least 30 days without an event, with its own error",
    "cost": "cp-0004 of our account: session spread + 2 x slippage + commission",
    "units": "2 horizons x 2 windows = 4 selection units; continuation and reversal together are one two-sided unit",
    "inference": {"family_alpha": 0.05, "each_side": 0.05 / 4 / 2, "ci": 1 - 0.05 / 4, "draws": 10_000, "block_sessions": 5, "min_blocks": 20, "seed": 20261229,
                  "p": "the larger of the session-block bootstrap and the session-clustered normal p (factors.block_bootstrap, factors.cluster_p)"},
    "enough": {"events_with_a_control": 1000, "share_with_a_price": 0.8, "share_with_a_control": 0.8,
               "when": "asked before the start: a plan that cannot answer does not use the one run up"},
    "checks": {
        "candle": "the edge against minutes of other sessions in the same London hour and the same HUNDREDTH of the last minute's own move is above the "
                  "cost too: a third is a wide class, and what is left of the candle in it is no order of ticks",
        "raw": "the mean move after cost, without any control, is above zero too",
        "meaning": "they can only take a GO away. A NO-GO needs the check 'candle' below the cost as well",
    },
    "verdict": {
        "GO": "one horizon and one direction: the lower bound of edge minus cost is above zero in BOTH windows, and both checks hold in both",
        "NO-GO": "in both windows and for both horizons the upper bound of edge minus cost is below zero, for continuation and for reversal, also against the candle",
        "INCONCLUSIVE": "anything else, too few events or controls included; no variant and no second run",
    },
    "after_go": "one written hypothesis, no strategy. Our own cost and fill stay unproven; a collection of broker ticks needs its own decision (OD-07)",
    "after_no_go": "S7 is closed and no collection of ticks is built",
}  # fmt: skip
#: every source that decides a value
CODE: Final = (engine, factors, runner, scalp_edge_study, clock, sources, spans, maq_markets.sessions, market_research, timezone)
#: where a start is recorded: a fixed place, so that another output name or another copy of the data is no second run
MARKS: Final = Path(__file__).resolve().parents[2] / "docs" / "evidence" / "ledger"
RULE: Final = PLAN["event"]
WAIT: Final = timedelta(seconds=PLAN["entry"]["longest_wait_seconds"])
DELAY: Final = timedelta(seconds=PLAN["entry"]["delay_seconds"])
FIRST, LAST = PLAN["hours_london"]
STEPS: Final = 100  # classes of the own move in the check `candle`


class Refused(Exception):
    """Nothing was run."""


# --------------------------------------------------------------------------- ticks -> minutes
@dataclass(slots=True)
class Minute:
    """What was known at ``time`` (a whole minute), and the price one second after it."""

    time: datetime
    up: int = 0
    down: int = 0
    own: float | None = None  # the bid's move over the 60 seconds before, bp
    known: float | None = None  # the last middle before ``time``
    later: float | None = None  # the middle of the first tick at or after time + 1 s, within the longest wait; nan: one came, not read

    @property
    def balance(self) -> float | None:
        n = self.up + self.down
        return (self.up - self.down) / n if n >= RULE["least_changes"] and self.own is not None and self.known is not None else None


def minutes(ticks: Iterable[tuple[datetime, float, float]], *, prices: bool) -> Iterator[Minute]:
    """Every whole minute from the first to the last tick, in order; ticks are (utc, bid, ask). A minute without a tick in the 60 seconds before
    it or in the 60 seconds before those has no own move. ``prices=False``: ``later`` only says that a tick came."""
    now: Minute | None = None
    waiting: deque[Minute] = deque()
    bid: float | None = None
    middle = before = 0.0
    seen = seen_before = False  # a tick inside the running and inside the previous 60 seconds
    for when, b, a in ticks:
        if now is None:
            now = Minute(when.replace(second=0, microsecond=0) + MINUTE)
        while when >= now.time:
            if seen and bid is not None:
                now.known = middle
                if seen_before:
                    now.own = (bid / before - 1) * 1e4
            waiting.append(now)
            seen_before, seen, before = seen, False, bid or 0.0
            now = Minute(now.time + MINUTE)
        while waiting and when >= waiting[0].time + DELAY:
            done = waiting.popleft()
            if when <= done.time + DELAY + WAIT:
                done.later = (b + a) / 2 if prices else math.nan
            yield done
        if bid is not None and b != bid:
            now.up += b > bid
            now.down += b < bid
        bid, middle, seen = b, (b + a) / 2, True
    yield from waiting


def accepted(raw: bytes, year: int, month: int) -> Iterator[tuple[datetime, float, float]]:
    """The month's ticks in file order. Copied rows and rows of another month are left out, as in ``acquisition.ticks``; a doubtful timestamp or
    a crossed quote refuses the file."""
    source = sources.HistData()
    start, end = source.window(year, month)
    for t in source.ticks(raw):
        if t.status == clock.DUPLICATE:
            continue
        if t.status != clock.OK or t.utc is None or not t.ask >= t.bid > 0:
            raise Refused(f"{year}-{month:02d}: a row that cannot be used")
        if start <= t.utc < end:
            yield t.utc, t.bid, t.ask


def in_hours(when: datetime) -> bool:
    """The hours of a decision, and the minutes after the last one that its exit needs."""
    t = when.astimezone(factors.LONDON)
    return bool(FIRST * 60 <= t.hour * 60 + t.minute <= LAST * 60 + max(PLAN["horizons_minutes"]))


def month_minutes(path: Path, name: str, prices: bool) -> list[Minute]:
    year, month = map(int, name.split("-"))
    try:
        return [m for m in minutes(accepted(path.read_bytes(), year, month), prices=prices) if in_hours(m.time)]
    except sources.SourceError as error:  # it cannot travel back from a worker process
        raise Refused(f"{name}: {error}") from None


# --------------------------------------------------------------------------- minutes -> events
@dataclass
class Window:
    """One window: a grid without a hole inside a day (``factors`` counts its horizon in positions), what is known at each decision, and
    the events. ``view.bars[i + 1].open`` is the entry of the decision ``i``; ``view.atr[i]`` is one basis point of its price."""

    view: factors.View
    third: list[int | None]
    step: list[int | None]
    every: list[factors.Event]  # events before those that touch are left out
    prices: list[float | None] = field(repr=False)

    def usable(self, h: int) -> factors.View:
        """Only decisions whose entry and exit have a price inside the same day."""
        v, p = self.view, self.prices
        ok = [i + 1 + h < len(v) and p[i + 1] is not None and p[i + 1 + h] is not None and v.bars[i + 1 + h].time - v.bars[i + 1].time == h * MINUTE
              for i in range(len(v))]  # fmt: skip
        return replace(v, atr=[a if good else None for a, good in zip(v.atr, ok, strict=True)])

    def events(self, h: int) -> list[factors.Event]:
        """The events whose windows of ``h`` minutes never touch: the first one is kept."""
        kept: list[factors.Event] = []
        for i, side in self.every:
            if not kept or i > kept[-1][0] + h:
                kept.append((i, side))
        return kept


def counts(w: Window, h: int) -> dict[str, int]:
    """The events of a unit, those with an entry and an exit tick, and those with a control; told by the days alone, without a price."""
    v, events, days = w.usable(h), {i for i, _ in w.every}, defaultdict(set)

    def cell(i: int) -> tuple[int, int, int | None]:
        return v.london[i].hour, v.london[i].minute, w.third[i]

    for i, a in enumerate(v.atr):
        if a is not None and i not in events:
            days[cell(i)].add(v.session[i])
    priced = [i for i, _ in w.events(h) if v.atr[i] is not None]
    return {"events": len(w.events(h)), "with_a_price": len(priced), "with_a_control": sum(len(days[cell(i)]) >= factors.MIN_CONTROL_DAYS for i in priced)}


def enough(n: Mapping[str, int]) -> bool:
    e = PLAN["enough"]
    return bool(n["with_a_control"] >= max(e["events_with_a_control"], e["share_with_a_control"] * n["with_a_price"])
                and n["with_a_price"] >= e["share_with_a_price"] * n["events"])  # fmt: skip


def cut(values: Sequence[float], share: float) -> float:
    return values[min(len(values) - 1, int(share * len(values)))]


def window(found: Sequence[Minute]) -> Window:
    """Thresholds of the last 20 sessions, today left out. A minute without them is neither an event nor a control."""
    grid: list[Minute] = []
    for m in found:
        while grid and m.time - grid[-1].time > MINUTE and grid[-1].time.date() == m.time.date():
            grid.append(Minute(grid[-1].time + MINUTE))
        grid.append(m)
    london = [m.time.astimezone(factors.LONDON) for m in grid]
    session = [maq_markets.sessions.session_date(m.time) for m in grid]
    of: dict[date, list[int]] = defaultdict(list)
    for i, m in enumerate(grid):
        if FIRST <= london[i].hour < LAST and m.balance is not None:
            of[session[i]].append(i)
    n = len(grid)
    bp: list[float | None] = [None] * n
    third: list[int | None] = [None] * n
    step: list[int | None] = [None] * n
    every: list[factors.Event] = []
    past: deque[list[int]] = deque(maxlen=RULE["sessions"])
    for day in sorted(of):
        if len(past) == RULE["sessions"]:
            balances = sorted(x for s in past for i in s if (x := grid[i].balance) is not None)
            moves = sorted(x for s in past for i in s if (x := grid[i].own) is not None)
            low, high = cut(balances, 0.1), cut(balances, 0.9)
            steps, thirds = [cut(moves, k / STEPS) for k in range(1, STEPS)], [cut(moves, k / 3) for k in (1, 2)]
            for i in of[day]:
                m = grid[i]
                assert m.balance is not None and m.own is not None and m.known is not None
                bp[i] = m.known * 1e-4
                third[i], step[i] = bisect.bisect_right(thirds, m.own), bisect.bisect_right(steps, m.own)
                if (m.balance >= high) != (m.balance <= low):
                    every.append((i, 1 if m.balance >= high else -1))
        past.append(of[day])
    # position i + 1 holds the entry of the decision i, as ``factors`` expects, with the decision's own time: its hour sets the spread
    prices: list[float | None] = [None, *(m.later for m in grid)]
    times = [grid[0].time - MINUTE, *(m.time for m in grid)]
    bars = [engine.Bar(t, x, x, x, x, 0.0) for t, p in zip(times, prices, strict=True) for x in (math.nan if p is None else p,)]
    view = factors.View(bars, [*bp, None], [*london, london[-1]], [*session, session[-1]])
    return Window(view, [*third, None], [*step, None], every, prices)


# --------------------------------------------------------------------------- the measurement
def cost_model() -> factors.CostModel:
    return scalp_edge_study.cost_models()["base"]


def compared(w: Window, v: factors.View, rows: Sequence[Mapping[str, Any]], h: int) -> factors.Compared:
    """``factors.compare`` in each third of the last minute's own move: the other thirds are no control of it."""
    events = {i for i, _ in w.every}
    out: list[dict[str, Any]] = []
    error: dict[date, float] = defaultdict(float)
    basis: Counter[str] = Counter()
    for k in range(3):
        mine = [r for r in rows if w.third[r["i"]] == k]
        found = factors.compare(v, mine, h, 0, len(v), events | {i for i, x in enumerate(w.third) if x != k})
        out += [r for r in found.rows if r["control"] == "clock"]  # an event of every day has no other day: no answer here
        basis += Counter({"clock": found.basis["clock"], "none": found.basis["none"] + found.basis["rest_of_day"]})
        for d, x in found.control_error.items():
            error[d] += x
    out.sort(key=lambda r: int(r["i"]))
    return factors.Compared(out, dict(error), dict(basis))


def bounds(values: Sequence[float], days: Sequence[date], error: Mapping[date, float], seed: int) -> dict[str, Any]:
    """The interval and both one-sided p-values: above zero and below zero."""
    s = PLAN["inference"]

    def one(sign: int) -> tuple[dict[str, float], float]:
        xs, err = [sign * x for x in values], {d: sign * x for d, x in error.items()}
        boot = factors.block_bootstrap(xs, days, draws=s["draws"], block=s["block_sessions"], seed=seed, ci=s["ci"], min_blocks=s["min_blocks"], control_error=err)
        return boot, max(boot["p"], factors.cluster_p(xs, days, err))

    (up, p_above), (_, p_below) = one(1), one(-1)
    low, high = up["ci_low"], up["ci_high"]
    return {"mean": round(up["mean"], 4), "low": None if math.isnan(low) else round(low, 4), "high": None if math.isnan(high) else round(high, 4),
            "above": bool(low > 0 and p_above <= s["each_side"]), "below": bool(high < 0 and p_below <= s["each_side"])}  # fmt: skip


def measure(w: Window, h: int, cost: factors.CostModel) -> dict[str, Any]:
    """One unit, in basis points: means, bounds and counts, never a price."""
    v, events = w.usable(h), w.events(h)
    rows = factors.outcomes(v, events, h, 0, len(v), {"base": cost})
    found = compared(w, v, rows, h)
    seed = PLAN["inference"]["seed"] + h
    n = {"events": len(events), "with_a_price": len(rows), "with_a_control": len(found.rows)}
    out: dict[str, Any] = {**n, "sessions": len({r["day"] for r in rows}), "answers": enough(n)}
    if not out["answers"]:
        return out
    fine = scalp_edge_study.matched_means(v, h, 0, len(v), {i for i, _ in w.every}, lambda i: (v.london[i].hour, w.step[i]))
    near = [(r, c) for r in rows if (c := fine(r["i"])) is not None]
    days = [r["day"] for r in found.rows]
    out |= {"move": round(statistics.fmean(r["gross"] for r in rows), 4), "edge": round(statistics.fmean(found.edges), 4),
            "cost": round(statistics.fmean(r["cost_base"] for r in rows), 1), "buys": sum(r["side"] > 0 for r in rows)}  # fmt: skip
    for name, sign in SIDES.items():
        error = {d: sign * x for d, x in found.control_error.items()}
        after = bounds([sign * r["edge"] - r["cost_base"] for r in found.rows], days, error, seed)
        candle = bounds([sign * (r["gross"] - r["side"] * c) - r["cost_base"] for r, c in near], [r["day"] for r, _ in near], {}, seed)
        raw = statistics.fmean(sign * r["gross"] - r["cost_base"] for r in rows)
        out[name] = {"after_cost": after, "checks": {"candle": candle["above"], "raw": raw > 0}, "candle_after_cost": candle, "raw_after_cost": round(raw, 4)}
    return out


def decide(units: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """``units``: ``{window: {"1": measure, "5": measure}}``."""
    every = [u for w in units.values() for u in w.values()]
    go = [f"{name} {h} min" for h in map(str, PLAN["horizons_minutes"]) for name in SIDES
          if all(w[h]["answers"] and w[h][name]["after_cost"]["above"] and all(w[h][name]["checks"].values()) for w in units.values())]  # fmt: skip
    closed = all(u["answers"] and all(u[name][part]["below"] for name in SIDES for part in ("after_cost", "candle_after_cost")) for u in every)
    return {"verdict": "GO" if go else "NO-GO" if closed else "INCONCLUSIVE", "go": go}


# --------------------------------------------------------------------------- files, the plan and the one run
def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _file(store: Path, name: str) -> Path:
    """The month's original, checked against the sha256 the acquisition recorded."""
    year, month = name.split("-")
    folder = store / "histdata" / "XAUUSD" / name
    path = folder / "original" / f"HISTDATA_COM_ASCII_XAUUSD_T{year}{month}.zip"
    start, end = sources.HistData().window(int(year), int(month))
    if (found := spans.classify(start, end))["span_class"] != "D":
        raise Refused(f"{name} is not development data: {found['span_class']}")
    if not path.is_file():
        raise Refused(f"{name}: the tick file is missing")
    if _sha(path.read_bytes()) not in re.findall(r"[0-9a-f]{64}", (folder / "partition.json").read_text()):
        raise Refused(f"{name}: not the file that was recorded")
    return path


def load(store: Path, prices: bool, workers: int = 4) -> tuple[dict[str, str], dict[str, Window]]:
    names = [n for w in PLAN["windows"].values() for n in w]
    paths = {n: _file(store, n) for n in names}
    with ProcessPoolExecutor(workers) as pool:
        found = dict(zip(names, pool.map(month_minutes, paths.values(), names, [prices] * len(names)), strict=True))
    built = {w: window([m for n in months for m in found[n]]) for w, months in PLAN["windows"].items()}
    return {n: _sha(p.read_bytes()) for n, p in paths.items()}, built


def build_plan(inputs: Mapping[str, str], windows: Mapping[str, Window]) -> dict[str, Any]:
    code = _sha(b"".join(Path(str(m.__file__)).read_bytes() for m in CODE) + Path(__file__).read_bytes())
    found = {w: {str(h): counts(x, h) for h in PLAN["horizons_minutes"]} for w, x in windows.items()}
    cost = cost_model()  # by value too: whatever decides the spread is bound
    hours = [datetime(2019, month, 7, h, tzinfo=UTC) for month in (1, 6) for h in range(24)]
    paid = {f"{t:%m} {t:%H}": round(cost.spread_at(engine.Bar(t, 1.0, 1.0, 1.0, 1.0, 0.0)) + 2 * cost.slippage + cost.commission_price, 6) for t in hours}
    units = len(PLAN["horizons_minutes"]) * len(PLAN["windows"])
    return {**PLAN, "code_sha256": code, "inputs": dict(inputs), "events": found, "cost_usd_at_utc_hour": paid, "trials": {"n_sel": units, "n_raw": units}}


def plan_sha256(plan: Mapping[str, Any]) -> str:
    return _sha(json.dumps(plan, sort_keys=True).encode())


def ready(plan: Mapping[str, Any]) -> None:
    if poor := [f"{w} {h} min" for w, units in plan["events"].items() for h, n in units.items() if not enough(n)]:
        raise Refused(f"too few events with a price and a control, nothing was started: {', '.join(poor)}")


def run(store: Path, out: Path, approved: str, *, marks: Path = MARKS, load_: Callable[..., tuple[dict[str, str], dict[str, Window]]] = load) -> dict[str, Any]:
    if out.exists() or not out.parent.is_dir() or not marks.is_dir():
        raise Refused("run needs --out, a new file in a folder that exists, and the folder of marks")
    if any(any(place.glob("tick_order_*.started.jsonl")) for place in (marks, store)):  # whatever its plan or its checkout: T1 runs once
        raise Refused("T1 was already started")
    inputs, windows = load_(store, True)
    plan = build_plan(inputs, windows)
    sha = plan_sha256(plan)
    if approved != sha:
        raise Refused(f"not approved: these files and this code make plan {sha}")
    ready(plan)
    mark = marks / f"tick_order_{sha}.started.jsonl"
    beside = store / mark.name

    def note(**facts: Any) -> None:
        with mark.open("a") as fh:
            fh.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), **facts}, sort_keys=True) + "\n")

    beside.touch(exist_ok=False)
    mark.touch(exist_ok=False)  # from here on moves are measured
    note(event="started", plan_sha256=sha)
    try:
        cost = cost_model()
        units = {name: {str(h): measure(w, h, cost) for h in PLAN["horizons_minutes"]} for name, w in windows.items()}
        done = {"plan_sha256": sha, "plan": plan, "units": units, **decide(units)}
        text = json.dumps(done, indent=1, sort_keys=True) + "\n"
        print(json.dumps({k: done[k] for k in ("verdict", "go", "units")}, indent=1))  # first: the result outlives a full disk
        out.write_text(text)
    except BaseException as error:  # the look is used up; the type only, never a value
        note(event="failed", error=type(error).__name__)
        raise
    note(event="finished", verdict=done["verdict"], result_sha256=_sha(text.encode()))
    return done


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T1: the order of the ticks inside a minute (LAB)")
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--approve-sha256", default="")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            run(args.store, args.out, args.approve_sha256)
            return 0
        if args.out.exists():
            raise Refused("plan needs a new --out")
        plan = build_plan(*load(args.store, False))
        ready(plan)
        args.out.write_text(json.dumps(plan, indent=1, sort_keys=True) + "\n")
        print(json.dumps({"plan_sha256": plan_sha256(plan), "events": plan["events"], "trials": plan["trials"]}))
    except (Refused, sources.SourceError) as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    os.nice(10)
    sys.exit(main())
