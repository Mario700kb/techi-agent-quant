"""LAB, experiment T2: after a sudden fast move with many ticks, does gold go on or turn back by more than our cost? (``techi-burst-study/1``)

Every 15 seconds of the London and New York hours the last 15 seconds are read: how far the middle moved and how many ticks came. A burst is a
move in the largest half percent of the last 20 sessions while the ticks are in their busiest tenth. The move of the next 1 and 5 minutes is
compared with other days at the same London hour and minute (``factors.compare``) and with the recorded cost of our own account.

T1 measured the ORDER of the ticks; their size, speed and number were left open. Not a module and no engine: one script on the readers of T1.
``PLAN`` holds every rule; its sha256 also covers this code, what it calls (``CODE``), the files, the costs and the number of events. ``plan``
finds the events from ticks BEFORE each decision; of what follows it notes only whether a tick came, never its price. ``run`` needs that exact
sha256, approved by the operator, and starts once. HistData is another feed: nothing here proves a fill or a cost of ours.

    python -m tools.research.burst_study plan --store DIR --out plan.json
    python -m tools.research.burst_study run  --store DIR --out result.json --approve-sha256 SHA
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import maq_markets.sessions
from maq_api.research import multi_asset
from maq_api.research.acquisition import sources
from research_engine import engine, factors
from tools.research import tick_order_study as t1

FORMAT: Final = "techi-burst-study/1"
STEP: Final = timedelta(seconds=15)
SIDES: Final = t1.SIDES
Refused = t1.Refused

PLAN: Final[dict[str, Any]] = {
    "format": FORMAT, "written": "2026-12-30", "document": "docs/phase-3/SF_EDGE_DISCOVERY_2.md",
    "question": "after a sudden fast move with many ticks, does the price go on or turn back within 1 or 5 minutes by more than our cost",
    "why": "a large order that is filled in seconds either moves a price that then comes back, because it paid for speed, or carries news that others follow. "
           "Both leave a trace in size, speed and number of ticks that a closed M1 or M5 bar mixes with quiet seconds",
    "new_against": "T1 read the order of the ticks and no size or speed; S03 read closed M5 bars of a size above 2.5 ATR; the COMEX study read volume and quotes on "
                   "another market. A burst inside 15 seconds was not measured by any of them",
    "source": "HistData XAUUSD ticks (development span xauusd-histdata-d), another feed than our broker's",
    "windows": t1.PLAN["windows"],
    "never_read": "2022, 2023, anything later, any file of our broker, COMEX",
    "hours_london": t1.PLAN["hours_london"],
    "horizons_minutes": [1, 5],
    "not_asked": "5, 15 and 30 seconds: the mean move of a whole minute is 1.2 to 1.9 bp against a cost of 2.8 to 3.7 bp (feasibility map)",
    "event": {
        "decision": "every 15 seconds; only ticks before it count",
        "move": "the middle at the last tick before the decision against the middle at the last tick before the 15 seconds; both 15-second pieces hold a tick",
        "largest": 0.995, "busiest": 0.9,
        "threshold": "size of the move and number of ticks at least at these quantiles of the usable decisions of the last 20 sessions, today left out",
        "sessions": 20,
        "warm_up": "each window starts its own 20 sessions: December 2018 and most of January 2020 give no event",
        "side": "the side of the move is continuation; the reversal is judged on the same rows",
        "apart": "an event starts only when the window of the last one has ended",
    },
    "entry": {"delay_seconds": 1, "price": "middle of bid and ask of the first tick at least one second after the decision", "longest_wait_seconds": 10,
              "wait": "counted from the first allowed moment: a tick up to 11 seconds after the decision (13 in the check)"},
    "exit": "the same rule 1 or 5 minutes later",
    "unit": "basis points of the price at the decision",
    "control": "factors.compare: the same London hour and minute on at least 30 days without an event in that minute, with its own error",
    "cost": "cp-0004 of our account: session spread + 2 x slippage + commission",
    "units": "2 horizons x 2 windows = 4 selection units; continuation and reversal together are one two-sided unit",
    "inference": t1.PLAN["inference"],
    "enough": t1.PLAN["enough"],
    "checks": {
        "later": "entry and exit 3 seconds after the decision instead of 1: the edge is above the cost too, on a sample that is itself large enough",
        "raw": "the mean move after cost, without any control, is above zero too",
        "charged": "both with the error of the quotes taken away, as below",
        "quotes": "when one side of a quote is out of place, too far out or too far in, the middle is wrong by exactly as much as the half spread differs from the usual: a move that nobody "
                  "can trade. Usual is the median of the quiet decisions of the same day and London hour. The error of a trade is the size of that difference at the entry plus the size at "
                  "the exit, never one against the other. A GO holds with the whole error taken from every trade (pessimistic), a NO-GO with the whole error given to it (optimistic)",
        "meaning": "they can only take a GO or a NO-GO away",
    },
    "diagnosis": {
        "size": "the size of the move after a burst and at other times, without its sign, and the share of trades that must go the right way to pay the cost. No unit, no verdict",
    },
    "verdict": {
        "GO": "one horizon and one direction: the lower bound of edge minus cost is above zero in BOTH windows, and all three checks hold in both",
        "NO-GO": "in both windows and for both horizons the upper bound of edge minus cost is below zero, for continuation and for reversal, with the error of the quotes given to every trade too",
        "INCONCLUSIVE": "anything else, too few events or controls included; no variant and no second run",
    },
    "after_go": "one written hypothesis, no strategy. Our own cost and fill stay unproven; a collection of broker ticks needs its own decision (OD-07)",
    "after_no_go": "measured is this one event: 15 seconds, the largest 0.5 % and the busiest 10 %, held for 1 and 5 minutes. By rule, not by proof, size, speed and number of ticks are "
                   "then closed as entries of Scalping at the cost they were judged with, and no ProScalping engine is built. The cost is nearly fixed in dollars, so its share of the "
                   "price is lower today (about 2.8 to 3.7 bp in these windows). ``above_todays_cost`` says for each unit whether the upper bound of the edge before cost, with the "
                   "error of the quotes given to it, is above it; it opens nothing by itself",
    "todays_cost_bp": 2.1,  # 2024-2025, feasibility map
    "limits": "one bad last quote makes a false burst and a second one back: it thins a real effect out and cannot make one. Wrong prices on BOTH sides for more than three seconds cannot be told from a real return on one feed: a GO keeps that doubt. A decision waits for the next quarter minute: a trader who acts inside the burst is not measured. Our own chain decides about a second after the tick",
}  # fmt: skip
CODE: Final = (*t1.CODE, t1)
MARKS: Final = t1.MARKS
RULE: Final = PLAN["event"]
WAIT: Final = timedelta(seconds=PLAN["entry"]["longest_wait_seconds"])
DELAYS: Final = (timedelta(seconds=1), timedelta(seconds=3))
FIRST, LAST = PLAN["hours_london"]
QUIET: Final = 20  # quiet decisions that make a usual spread


def positions(minutes: int) -> int:
    return minutes * 60 // int(STEP.total_seconds())


# --------------------------------------------------------------------------- ticks -> quarter minutes
@dataclass(slots=True)
class Step:
    """What was known at ``time`` (a whole quarter minute), and the quotes 1 and 3 seconds after it."""

    time: datetime
    ticks: int = 0  # in the 15 seconds before
    move: float | None = None  # of the middle over those 15 seconds, bp
    known: float | None = None  # the last middle before ``time``
    after: float | None = None  # the middle of the first tick at least 1 s later, within the longest wait; nan: one came, not read
    after3: float | None = None  # the same 3 s later
    half: float = math.nan  # half of that source's spread at ``after``
    half3: float = math.nan  # and at ``after3``
    quoted: float = math.nan  # the whole spread at the last tick before ``time``: known without a later price

    @property
    def usable(self) -> bool:
        return self.move is not None and self.known is not None


def steps(ticks: Iterable[tuple[datetime, float, float]], *, prices: bool) -> Iterator[Step]:
    """Every whole quarter minute from the first to the last tick, in order; ticks are (utc, bid, ask)."""
    now: Step | None = None
    waiting: tuple[deque[Step], deque[Step]] = (deque(), deque())
    middle = before = spread = 0.0
    seen = seen_before = False
    for when, b, a in ticks:
        if now is None:
            now = Step(when.replace(second=when.second - when.second % 15, microsecond=0) + STEP)
        while when >= now.time:
            if seen:
                now.known, now.quoted = middle, spread
                if seen_before:
                    now.move = (middle / before - 1) * 1e4
            for queue in waiting:
                queue.append(now)
            seen_before, seen, before = seen, False, middle
            now = Step(now.time + STEP)
        price = (b + a) / 2 if prices else math.nan
        for k, queue in enumerate(waiting):
            while queue and when >= queue[0].time + DELAYS[k]:
                done = queue.popleft()
                if when <= done.time + DELAYS[k] + WAIT:
                    half = (a - b) / 2 if prices else math.nan
                    if k == 0:
                        done.after, done.half = price, half
                    else:
                        done.after3, done.half3 = price, half
                if k == 1:
                    yield done
        now.ticks += 1
        middle, spread, seen = (b + a) / 2, a - b, True
    yield from waiting[1]


def month_steps(path: Path, name: str, prices: bool) -> list[Step]:
    year, month = map(int, name.split("-"))
    try:
        return [s for s in steps(t1.accepted(path.read_bytes(), year, month), prices=prices) if t1.in_hours(s.time)]
    except sources.SourceError as error:  # it cannot travel back from a worker process
        raise Refused(f"{name}: {error}") from None


# --------------------------------------------------------------------------- quarter minutes -> events
@dataclass
class Window:
    """A grid without a hole inside a day. ``view.bars[i + 1].open`` is the entry of the decision ``i``; ``view.atr[i]`` is one basis point."""

    view: factors.View
    late: factors.View  # the same decisions, entered 3 s after them
    half: list[float]
    half3: list[float]
    quoted: list[float]
    every: list[factors.Event]  # events before those that touch are left out
    exists: tuple[list[bool], list[bool]] = field(repr=False)  # whether a tick came, 1 and 3 s after

    def usable(self, h: int, late: bool = False) -> factors.View:
        """Only decisions whose entry and exit have a price inside the same day."""
        v, p, n = self.late if late else self.view, self.exists[late], positions(h)
        ok = [i + 1 + n < len(v) and p[i + 1] and p[i + 1 + n] and v.bars[i + 1 + n].time - v.bars[i + 1].time == n * STEP for i in range(len(v))]
        return replace(v, atr=[a if good else None for a, good in zip(v.atr, ok, strict=True)])

    def events(self, h: int) -> list[factors.Event]:
        kept: list[factors.Event] = []
        for i, side in self.every:
            if not kept or i > kept[-1][0] + positions(h):
                kept.append((i, side))
        return kept


def window(found: Sequence[Step]) -> Window:
    """Thresholds of the last 20 sessions, today left out. A decision without them is neither an event nor a control."""
    grid: list[Step] = []
    for s in found:
        while grid and s.time - grid[-1].time > STEP and grid[-1].time.date() == s.time.date():
            grid.append(Step(grid[-1].time + STEP))
        grid.append(s)
    london = [s.time.astimezone(factors.LONDON) for s in grid]
    session = [maq_markets.sessions.session_date(s.time) for s in grid]
    of: dict[date, list[int]] = defaultdict(list)
    for i, s in enumerate(grid):
        if FIRST <= london[i].hour < LAST and s.usable:
            of[session[i]].append(i)
    bp: list[float | None] = [None] * len(grid)
    every: list[factors.Event] = []
    past: deque[tuple[list[float], list[int]]] = deque(maxlen=RULE["sessions"])
    for day in sorted(of):
        mine = [(i, grid[i].move or 0.0, grid[i].ticks) for i in of[day]]
        if len(past) == RULE["sessions"]:
            large = t1.cut(sorted(x for sizes, _ in past for x in sizes), RULE["largest"])
            busy = t1.cut(sorted(float(n) for _, counts in past for n in counts), RULE["busiest"])
            for i, move, n in mine:
                bp[i] = (grid[i].known or math.nan) * 1e-4
                if abs(move) >= large > 0 and n >= busy:
                    every.append((i, 1 if move > 0 else -1))
        past.append(([abs(m) for _, m, _ in mine], [n for _, _, n in mine]))
    # position i + 1 holds the entry of the decision i, as ``factors`` expects, with the decision's own time: its hour sets the spread
    times = [grid[0].time - STEP, *(s.time for s in grid)]
    day_of, clock = [*session, session[-1]], [*london, london[-1]]

    def view(prices: Sequence[float | None]) -> factors.View:
        bars = [engine.Bar(t, x, x, x, x, 0.0) for t, p in zip(times, [None, *prices], strict=True) for x in (math.nan if p is None else p,)]
        return factors.View(bars, [*bp, None], clock, day_of)

    after, after3 = [s.after for s in grid], [s.after3 for s in grid]
    exists = ([False, *(p is not None for p in after)], [False, *(p is not None for p in after3)])
    return Window(view(after), view(after3), [math.nan, *(s.half for s in grid)], [math.nan, *(s.half3 for s in grid)], [*(s.quoted for s in grid), math.nan], every, exists)


def excluded(w: Window) -> set[int]:
    """Every decision of a minute that holds an event: the quarters beside it saw the same burst and are no quiet day."""
    v = w.view
    minutes = {(v.session[i], v.london[i].hour, v.london[i].minute) for i, _ in w.every}
    return {i for i in range(len(v)) if (v.session[i], v.london[i].hour, v.london[i].minute) in minutes}


def counts(w: Window, h: int) -> dict[str, int]:
    """The events of a unit, those with an entry and an exit tick, and those with a control; told by the days alone, without a price."""
    v, events, days = w.usable(h), excluded(w), defaultdict(set)
    for i, a in enumerate(v.atr):
        if a is not None and i not in events:
            days[v.london[i].hour, v.london[i].minute].add(v.session[i])
    priced = [i for i, _ in w.events(h) if v.atr[i] is not None]
    known = sum(len(days[v.london[i].hour, v.london[i].minute]) >= factors.MIN_CONTROL_DAYS for i in priced)
    return {"events": len(w.events(h)), "with_a_price": len(priced), "with_a_control": known}


def usual(w: Window, v: factors.View, half: Callable[[int], float]) -> Callable[[int], float]:
    """The usual half spread at the decision ``i``: the median of the quiet decisions of its day and London hour; of its day, or of the window, where those are too few."""
    noisy, of = excluded(w), defaultdict(list)

    def places(i: int) -> tuple[tuple[Any, ...], ...]:
        return (v.session[i], v.london[i].hour), (v.session[i],), ()

    for i, a in enumerate(v.atr):
        if a and i not in noisy:
            x = half(i)
            for place in places(i):
                of[place].append(x)
    middle = {place: statistics.median(xs) for place, xs in of.items() if len(xs) >= QUIET or not place}
    return lambda i: next(middle[place] for place in places(i) if place in middle)


def quoted(w: Window) -> dict[str, float]:
    """The source's spread at the last tick BEFORE the decision, mean in basis points, at events and at the other decisions of the same London hours, and how far its half is from the usual one.
    It tells nothing of what follows; it shows beforehand what the error of the quotes will cost a verdict: about the two last figures together."""
    v, noisy, hours, events = w.view, excluded(w), {w.view.london[i].hour for i, _ in w.every}, {i for i, _ in w.every}
    of: dict[bool, list[tuple[float, float]]] = {True: [], False: []}
    normal = usual(w, v, lambda i: w.quoted[i] / 2)
    for i, a in enumerate(v.atr):
        if a and (i in events or i not in noisy) and v.london[i].hour in hours:
            of[i in events].append((w.quoted[i] / a, abs(w.quoted[i] / 2 - normal(i)) / a))
    if not of[True] or not of[False]:
        return {}
    (there, off), (elsewhere, off_elsewhere) = ([statistics.fmean(x) for x in zip(*of[k], strict=True)] for k in (True, False))
    return {"at_events": round(there, 2), "at_other_times": round(elsewhere, 2), "error_at_events": round(off, 3), "error_at_other_times": round(off_elsewhere, 3)}


# --------------------------------------------------------------------------- the measurement
def error(w: Window, v: factors.View, h: int, late: bool = False) -> Callable[[int], float]:
    """How wrong the middle can be at entry and exit of the decision ``i`` together, in basis points, when one side of a quote is out of place. Never negative."""
    n, half = positions(h), w.half3 if late else w.half
    normal = usual(w, v, lambda i: half[i + 1])
    return lambda i: (abs(half[i + 1] - normal(i)) + abs(half[i + 1 + n] - normal(i))) / (v.atr[i] or math.nan)


def compared(w: Window, v: factors.View, h: int, cost: factors.CostModel) -> tuple[list[dict[str, Any]], factors.Compared]:
    n = positions(h)
    rows = factors.outcomes(v, w.events(h), n, 0, len(v), {"base": cost})
    found = factors.compare(v, rows, n, 0, len(v), excluded(w))
    return rows, replace(found, rows=[r for r in found.rows if r["control"] == "clock"])


def size(w: Window, v: factors.View, h: int, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Sizes without a sign: a large move is no advantage, it only lowers the share of right trades that pays the cost."""
    n, events, hours = positions(h), excluded(w), {r["hour"] for r in rows}
    quiet = [abs(v.bars[i + 1 + n].open - v.bars[i + 1].open) / a for i, a in enumerate(v.atr) if a and i not in events and v.london[i].hour in hours]
    burst, paid = statistics.fmean(abs(r["gross"]) for r in rows), statistics.fmean(r["cost_base"] for r in rows)
    even = 0.5 + paid / burst / 2
    return {"after_a_burst": round(burst, 3), "at_other_times": round(statistics.fmean(quiet), 3), "larger_than_cost": round(statistics.fmean(abs(r["gross"]) > r["cost_base"] for r in rows), 4),
            "break_even": round(even, 4) if even < 1 else None}  # fmt: skip


def measure(w: Window, h: int, cost: factors.CostModel) -> dict[str, Any]:
    """One unit, in basis points: means, bounds and counts, never a price."""
    v, seed = w.usable(h), PLAN["inference"]["seed"] + h
    rows, found = compared(w, v, h, cost)
    n = {"events": len(w.events(h)), "with_a_price": len(rows), "with_a_control": len(found.rows)}
    out: dict[str, Any] = {**n, "sessions": len({r["day"] for r in rows}), "answers": t1.enough(n)}
    if not out["answers"]:
        return out
    late_view = w.usable(h, late=True)
    late_rows, late = compared(w, late_view, h, cost)
    late_enough = t1.enough({"events": n["events"], "with_a_price": len(late_rows), "with_a_control": len(late.rows)})
    wrong, wrong3 = error(w, v, h), error(w, late_view, h, late=True)
    paid = statistics.fmean(wrong(r["i"]) for r in rows)
    out |= {"move": round(statistics.fmean(r["gross"] for r in rows), 4), "edge": round(statistics.fmean(found.edges), 4),
            "cost": round(statistics.fmean(r["cost_base"] for r in rows), 2), "quote_error": round(paid, 4), "buys": sum(r["side"] > 0 for r in rows), "size": size(w, v, h, rows)}  # fmt: skip
    for name, sign in SIDES.items():
        def after(x: factors.Compared, given: int, of: Callable[[int], float] = wrong, sign: int = sign) -> dict[str, Any]:
            return t1.bounds([sign * r["edge"] - r["cost_base"] + given * of(r["i"]) for r in x.rows], [r["day"] for r in x.rows], {d: sign * e for d, e in x.control_error.items()}, seed)

        raw = statistics.fmean(sign * r["gross"] - r["cost_base"] for r in rows)
        slow = after(late, -1, wrong3) if late_enough else {"above": False}
        judged, worst, best = after(found, 0), after(found, -1), after(found, 1)
        highs = [x["high"] for x in (judged, best)]
        before = None if None in highs else round(max(highs) + out["cost"], 4)
        out[name] = {"after_cost": judged, "pessimistic": worst, "optimistic": best, "before_cost_high": before, "above_todays_cost": before is None or before > PLAN["todays_cost_bp"],
                     "three_seconds": slow, "raw_after_cost": round(raw, 4), "checks": {"later": slow["above"], "raw": raw - paid > 0, "quotes": worst["above"]}}  # fmt: skip
    return out


def decide(units: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """``units``: ``{window: {"1": measure, "5": measure}}``."""
    every = [u for w in units.values() for u in w.values()]
    go = [f"{name} {h} min" for h in map(str, PLAN["horizons_minutes"]) for name in SIDES
          if all(w[h]["answers"] and w[h][name]["after_cost"]["above"] and all(w[h][name]["checks"].values()) for w in units.values())]  # fmt: skip
    closed = all(u["answers"] and all(u[name][x]["below"] for name in SIDES for x in ("after_cost", "optimistic")) for u in every)
    return {"verdict": "GO" if go else "NO-GO" if closed else "INCONCLUSIVE", "go": go}


# --------------------------------------------------------------------------- files, the plan and the one run
def load(store: Path, prices: bool, workers: int = 4) -> tuple[dict[str, str], dict[str, Window]]:
    names = [n for w in PLAN["windows"].values() for n in w]
    paths = {n: t1._file(store, n) for n in names}
    with ProcessPoolExecutor(workers) as pool:
        found = dict(zip(names, pool.map(month_steps, paths.values(), names, [prices] * len(names)), strict=True))
    built = {w: window([s for n in months for s in found[n]]) for w, months in PLAN["windows"].items()}
    return {n: t1._sha(p.read_bytes()) for n, p in paths.items()}, built


def build_plan(inputs: Mapping[str, str], windows: Mapping[str, Window]) -> dict[str, Any]:
    code = t1._sha(b"".join(Path(str(m.__file__)).read_bytes() for m in CODE) + Path(__file__).read_bytes())
    found = {w: {str(h): counts(x, h) for h in PLAN["horizons_minutes"]} for w, x in windows.items()}
    units = len(PLAN["horizons_minutes"]) * len(PLAN["windows"])
    paid = t1.build_plan({}, {})["cost_usd_at_utc_hour"]  # by value too: whatever decides the spread is bound
    return {**PLAN, "code_sha256": code, "inputs": dict(inputs), "events": found, "source_spread_bp": {w: quoted(x) for w, x in windows.items()}, "cost_usd_at_utc_hour": paid,
            "trials": {"n_sel": units, "n_raw": units}}


def plan_sha256(plan: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def run(store: Path, out: Path, approved: str, *, marks: Path = MARKS, load_: Callable[..., tuple[dict[str, str], dict[str, Window]]] = load) -> dict[str, Any]:
    if out.exists() or not out.parent.is_dir() or not marks.is_dir() or not all(os.access(p, os.W_OK) for p in (out.parent, marks, store)):
        raise Refused("run needs --out, a new file in a folder that exists, and the folder of marks; all of them writable, the store too")
    if any(any(place.glob("burst_*.started.jsonl")) for place in (marks, store)):  # whatever its plan or its checkout: T2 runs once
        raise Refused("T2 was already started")
    if waiting := multi_asset.uncounted(marks):
        raise Refused(f"a started study has no line in the ledger yet: {', '.join(waiting)}")
    inputs, windows = load_(store, True)
    plan = build_plan(inputs, windows)
    sha = plan_sha256(plan)
    if approved != sha:
        raise Refused(f"not approved: these files and this code make plan {sha}")
    t1.ready(plan)
    mark = marks / f"burst_{sha}.started.jsonl"

    def note(**facts: Any) -> None:
        with mark.open("a") as fh:
            fh.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), **facts}, sort_keys=True) + "\n")

    (store / mark.name).touch(exist_ok=False)
    mark.touch(exist_ok=False)  # from here on moves are measured
    note(event="started", plan_sha256=sha)
    try:
        cost = t1.cost_model()
        units = {name: {str(h): measure(w, h, cost) for h in PLAN["horizons_minutes"]} for name, w in windows.items()}
        done = {"plan_sha256": sha, "plan": plan, "units": units, **decide(units)}
        text = json.dumps(done, indent=1, sort_keys=True) + "\n"
        print(json.dumps({k: done[k] for k in ("verdict", "go", "units")}, indent=1))  # first: the result outlives a full disk
        out.write_text(text)
    except BaseException as error:  # the look is used up; the type only, never a value
        note(event="failed", error=type(error).__name__)
        raise
    note(event="finished", verdict=done["verdict"], result_sha256=t1._sha(text.encode()))
    return done


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T2: what follows a burst of ticks (LAB)")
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
        print(json.dumps({"plan_sha256": plan_sha256(plan), "events": plan["events"], "source_spread_bp": plan["source_spread_bp"], "trials": plan["trials"]}))
        t1.ready(plan)
        args.out.write_text(json.dumps(plan, indent=1, sort_keys=True) + "\n")
    except (Refused, sources.SourceError) as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    os.nice(10)
    sys.exit(main())
