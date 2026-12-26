"""Order flow of COMEX gold futures from trade prints (``techi-features-orderflow/1``): pure, causal, standard library only.

LAB. Nothing here reads a file, a database or a feed, and no live module imports it. Which data may be used is ``research.comex``.

A trade carries the side of its AGGRESSOR (buy +1, sell -1, 0 = the exchange named none: implied and spread trades). Trades become
``Cell``s (one contract, one interval). A cell is known from ``known_at`` on: the later of its end and the arrival of its last trade,
plus the delivery delay. A decision reads only cells with ``known_at <= t`` (``known``).

One contract a session, chosen from the volumes of the session BEFORE it (``fronts``), never back to an earlier expiry. A window never
reaches over a change of contract or a session break: the jump between two contracts is no price move and no flow.

What trade prints can and cannot say is ``NEEDS``. Absorption and exhaustion are PROXIES here: the resting orders that absorb are not
in the prints.
"""

from __future__ import annotations

import bisect
import functools
import itertools
import math
import re
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Final

from maq_api.features.multiseries import Series
from maq_markets.sessions import session_date

FEATURE_SET: Final = "techi-features-orderflow/1"
TICK: Final = 0.10  # GC price step
PARAMS: Final[dict[str, Any]] = {
    "min_signed_share": 0.8,  # below it the sides are too incomplete for a net figure
    "value_area": 0.70,
    "history": 60,  # cells an unusual flow is compared with
    "min_history": 30,
    "strong_flow": 2.0,  # standard deviations of the net flow of the history
    "absorbed_move": 0.25,  # a strong flow that moved the price by less than this share of the usual range
    "extreme": 20,  # cells of a new high or low
    "divergence": 20,  # cells of the GC against XAUUSD comparison
    "signal_imbalance": 0.2,
}
#: what each figure needs. ``trades``: enough. ``tbbo``: the quote before each trade. ``mbp-10`` / ``mbo``: the order book
NEEDS: Final[dict[str, dict[str, str]]] = {
    "aggressor_volume": {"schema": "trades", "note": "side of the aggressor as the exchange reports it; none for implied trades"},
    "order_flow_imbalance": {"schema": "trades", "note": "of trades: (buy - sell) / (buy + sell). The imbalance of the ORDER BOOK is "
                                                         "another figure and needs mbp-1 or more"},
    "cvd": {"schema": "trades", "note": "running net volume of the session"},
    "volume_profile": {"schema": "trades", "note": "volume at price, point of control, value area"},
    "absorption_proxy": {"schema": "trades", "note": "much one-sided volume without a move. Whether resting orders were refilled needs mbo"},
    "exhaustion_proxy": {"schema": "trades", "note": "a new extreme without net volume behind it"},
    "gc_xau_divergence": {"schema": "trades", "note": "with the M1 bars of the broker"},
    "effective_spread": {"schema": "tbbo", "note": "trade price against the quote just before it"},
    "quote_imbalance": {"schema": "mbp-1", "note": "sizes at the best bid and ask"},
    "depth_and_liquidity": {"schema": "mbp-10", "note": "size on ten levels"},
    "absorption_and_icebergs": {"schema": "mbo", "note": "refills, cancellations, queue"},
}  # fmt: skip
OUTRIGHT: Final = re.compile(r"^GC([FGHJKMNQUVXZ])(\d{1,2})$")
_MONTHS: Final = "FGHJKMNQUVXZ"


@dataclass(frozen=True, slots=True)
class Trade:
    at: datetime  # the exchange's matching time
    received: datetime  # when the vendor captured it
    contract: str
    side: int  # +1 buyer aggressed, -1 seller, 0 not named
    price: float
    size: int
    sequence: int = 0


@dataclass
class Cell:
    """Trades of one contract in one interval."""

    start: datetime
    minutes: int
    contract: str
    open: float
    high: float
    low: float
    close: float
    buy: int = 0
    sell: int = 0
    unnamed: int = 0
    trades: int = 0
    received: datetime | None = None
    profile: dict[int, int] = field(default_factory=lambda: defaultdict(int))  # price in ticks -> contracts

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.minutes)

    @property
    def volume(self) -> int:
        return self.buy + self.sell + self.unnamed

    @property
    def delta(self) -> int:
        return self.buy - self.sell

    @property
    def signed_share(self) -> float:
        return (self.buy + self.sell) / self.volume if self.volume else 0.0

    def known_at(self, delay: timedelta) -> datetime:
        return max(self.end, self.received or self.end) + delay


# --------------------------------------------------------------------------- contracts
def expiry_key(contract: str, seen: date) -> tuple[int, int] | None:
    """(year, month) of an outright contract seen on a day, or None for a spread or another product. A one-digit year is the
    next one that ends in it: ``GCZ4`` in 2024 is December 2024, ``GCG5`` in 2024 is February 2025."""
    match = OUTRIGHT.match(contract)
    if match is None:
        return None
    month, digits = _MONTHS.index(match[1]) + 1, match[2]
    if len(digits) == 2:
        return 2000 + int(digits), month
    year = seen.year + (int(digits) - seen.year) % 10
    if (year, month) < (seen.year, seen.month):
        year += 10
    return year, month


def fronts(volume: Mapping[date, Mapping[str, int]]) -> dict[date, str]:
    """The contract of each session: the one traded most in the session before, never an earlier expiry than the last one used.
    The first session has none: nothing before it says which."""
    out: dict[date, str] = {}
    days = sorted(volume)
    used: tuple[int, int] = (0, 0)
    for before, day in itertools.pairwise(days):
        ranked = sorted(((n, key, c) for c, n in volume[before].items() if (key := expiry_key(c, before)) and key >= used), reverse=True)
        if not ranked:
            continue
        _, used, out[day] = ranked[0]
    return out


def session_volume(trades: Iterable[Trade]) -> dict[date, dict[str, int]]:
    out: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in trades:
        if expiry_key(t.contract, t.at.date()):
            out[session_date(t.at)][t.contract] += t.size
    return {d: dict(v) for d, v in out.items()}


# --------------------------------------------------------------------------- cells
def cells(trades: Iterable[Trade], minutes: int, front: Mapping[date, str] | None) -> list[Cell]:
    """The cells of the front contract of each session, in time order. An interval without a trade has no cell. ``front`` None: the
    file holds one contract at a time, chosen by the vendor from the volume of the day before; two in one interval are refused."""
    if minutes <= 0 or 60 % minutes:  # a longer one would join two sessions, and with them two contracts
        raise ValueError("the interval must divide an hour")
    made: dict[datetime, Cell] = {}
    for t in sorted(trades, key=lambda t: (t.at, t.sequence)):
        if front is not None and front.get(session_date(t.at)) != t.contract:
            continue
        minute = t.at.hour * 60 + t.at.minute
        start = t.at.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=minute // minutes * minutes)
        c = made.get(start)
        if c is None:
            c = made[start] = Cell(start, minutes, t.contract, t.price, t.price, t.price, t.price)
        elif c.contract != t.contract:
            raise ValueError(f"two contracts in one interval: {c.contract}, {t.contract}")
        c.high, c.low, c.close = max(c.high, t.price), min(c.low, t.price), t.price
        c.buy += t.size * (t.side > 0)
        c.sell += t.size * (t.side < 0)
        c.unnamed += t.size * (t.side == 0)
        c.trades += 1
        c.received = t.received if c.received is None else max(c.received, t.received)
        c.profile[round(t.price / TICK)] += t.size
    return [made[k] for k in sorted(made)]


def known(all_cells: Sequence[Cell], at: datetime, delay: timedelta) -> list[Cell]:
    """The cells a decision at ``at`` may read."""
    return [c for c in all_cells if c.known_at(delay) <= at]


@functools.lru_cache(maxsize=1 << 18)
def _session(at: datetime) -> date:
    """``session_date`` of a cell: every view asks it again for the same cells."""
    return session_date(at)


def _run(seen: Sequence[Cell]) -> list[Cell]:
    """The newest cells of one contract and one session: no window reaches further back."""
    if not seen:
        return []
    last = (seen[-1].contract, _session(seen[-1].start))
    k = len(seen)
    while k and (seen[k - 1].contract, _session(seen[k - 1].start)) == last:
        k -= 1
    return list(seen[k:])


# --------------------------------------------------------------------------- figures
def imbalance(part: Sequence[Cell]) -> float | None:
    """(buy - sell) / (buy + sell); None when too much of the volume names no side."""
    buy, sell, volume = sum(c.buy for c in part), sum(c.sell for c in part), sum(c.volume for c in part)
    if not buy + sell or (buy + sell) / volume < PARAMS["min_signed_share"]:
        return None
    return (buy - sell) / (buy + sell)


def cvd(session: Sequence[Cell]) -> list[int]:
    total, out = 0, []
    for c in session:
        total += c.delta
        out.append(total)
    return out


def profile(session: Sequence[Cell]) -> dict[str, float] | None:
    """Point of control and value area: from the busiest price outwards, the fuller side first, to 70 % of the volume."""
    at: dict[int, int] = defaultdict(int)
    for c in session:
        for price, n in c.profile.items():
            at[price] += n
    if not at:
        return None
    middle = statistics.fmean(sorted(at)[:: max(1, len(at) - 1)])
    poc = max(at, key=lambda p: (at[p], -abs(p - middle), -p))
    lo = hi = poc
    held, want = at[poc], PARAMS["value_area"] * sum(at.values())
    bottom, top = min(at), max(at)
    while held < want:
        below = at.get(lo - 1, 0) if lo > bottom else -1
        above = at.get(hi + 1, 0) if hi < top else -1
        if above >= below:
            hi += 1
            held += max(above, 0)
        else:
            lo -= 1
            held += max(below, 0)
    return {"point_of_control": round(poc * TICK, 2), "value_low": round(lo * TICK, 2), "value_high": round(hi * TICK, 2)}


def absorption(run: Sequence[Cell]) -> int:
    """+1: strong selling did not move the price down (buyers took it); -1: strong buying did not move it up; 0: neither or
    not enough cells. A proxy: the resting orders are not seen."""
    before, now = run[-1 - PARAMS["history"] : -1], run[-1] if run else None
    if now is None or len(before) < PARAMS["min_history"] or now.signed_share < PARAMS["min_signed_share"]:
        return 0
    deviation = statistics.pstdev([float(c.delta) for c in before])
    usual = statistics.median([c.high - c.low for c in before])
    if deviation <= 0 or usual <= 0 or abs(now.delta) < PARAMS["strong_flow"] * deviation:
        return 0
    side = 1 if now.delta > 0 else -1
    return -side if side * (now.close - now.open) < PARAMS["absorbed_move"] * usual else 0


def exhaustion(run: Sequence[Cell]) -> int:
    """-1: a new high that aggressive buyers did not carry; +1: a new low that aggressive sellers did not carry; else 0."""
    before = run[-1 - PARAMS["extreme"] : -1]
    if len(before) < PARAMS["extreme"] or run[-1].signed_share < PARAMS["min_signed_share"]:
        return 0
    now = run[-1]
    up, down = now.high > max(c.high for c in before), now.low < min(c.low for c in before)
    if up == down:
        return 0
    return -1 if up and now.delta <= 0 else 1 if down and now.delta >= 0 else 0


def divergence(run: Sequence[Cell], gold: Series, at: datetime) -> dict[str, float] | None:
    """How much further GC moved than XAUUSD over the last cells, in percent and in usual differences. Both prices are read at the
    same moments; a missing or old one gives None. ``gold``: completed broker bars, known when they close."""
    n = PARAMS["divergence"]
    moments = [c.end for c in run if c.end <= at]
    spot = _closes(gold, moments)
    pairs = [(c.close, s) for c, s in zip(run, spot, strict=False)]
    if len(pairs) < 2 * n + 1 or any(s is None for _, s in pairs[-2 * n - 1 :]):
        return None
    gap = [math.log(g / s) for g, s in pairs[-2 * n - 1 :] if s]
    moves = [b - a for a, b in zip(gap, gap[n:], strict=False)]
    usual = statistics.pstdev([b - a for a, b in itertools.pairwise(gap)]) * math.sqrt(n)
    return {"gc_minus_xau_pct": round(100 * moves[-1], 4), "in_usual_moves": round(moves[-1] / usual, 2) if usual > 0 else 0.0}


def _closes(gold: Series, moments: Sequence[datetime]) -> list[float | None]:
    closes = [r[0] + gold.timeframe for r in gold.rows]
    out: list[float | None] = []
    for t in moments:
        i = bisect.bisect_right(closes, t) - 1
        out.append(float(gold.rows[i][4]) if i >= 0 and t - closes[i] <= gold.timeframe else None)
    return out


# --------------------------------------------------------------------------- one decision
def view(all_cells: Sequence[Cell], at: datetime, *, delay: timedelta, window: int, gold: Series | None = None) -> dict[str, Any]:
    """Everything known at ``at`` over the last ``window`` intervals. ``status``: ok | stale | unavailable, never a guess. An interval
    without a trade is no flow; one that has not arrived yet, although a later one has, makes every sum unknown."""
    run = _run(known(all_cells, at, delay))
    if not run:
        return {"status": "unavailable", "reason": "no cell known yet"}
    step = timedelta(minutes=run[-1].minutes)
    age = at - run[-1].end
    if age > 2 * step + delay:
        return {"status": "stale", "reason": f"the last cell ended {int(age.total_seconds() // 60)} minutes ago", "as_of": run[-1].end.isoformat()}
    this = (run[-1].contract, session_date(run[-1].start))
    if any(c.end <= run[-1].end and c.known_at(delay) > at and (c.contract, session_date(c.start)) == this for c in all_cells):
        return {"status": "unavailable", "reason": "an earlier interval has not arrived yet", "as_of": run[-1].end.isoformat()}
    begin = run[-1].end - window * step
    if run[0].start > begin:
        return {"status": "unavailable", "reason": "the session or the contract is younger than the window", "as_of": run[-1].end.isoformat()}
    part = [c for c in run if c.start >= begin]
    net = imbalance(part)
    out: dict[str, Any] = {
        "status": "ok" if net is not None else "unavailable", "as_of": run[-1].end.isoformat(), "contract": run[-1].contract,
        "window_minutes": window * run[-1].minutes, "buy": sum(c.buy for c in part), "sell": sum(c.sell for c in part),
        "unnamed": sum(c.unnamed for c in part), "imbalance": None if net is None else round(net, 4),
        "session_net_volume": cvd(run)[-1], "profile": profile(run), "absorption": absorption(run), "exhaustion": exhaustion(run),
        "divergence": divergence(run, gold, at) if gold is not None else None,
    }  # fmt: skip
    if net is None:
        out["reason"] = "too much of the volume names no side"
    return out


def side(found: Mapping[str, Any]) -> int:
    """The ONE side a view stands for, fixed before any real data: the net flow, silent when it is weak or when the last cell says
    it was absorbed or exhausted against it."""
    net = found.get("imbalance")
    if found.get("status") != "ok" or net is None or abs(net) < PARAMS["signal_imbalance"]:
        return 0
    way = 1 if net > 0 else -1
    return 0 if -way in (found["absorption"], found["exhaustion"]) else way


# --------------------------------------------------------------------------- quality and clocks
def quality(trades: Sequence[Trade], *, late: timedelta = timedelta(seconds=1)) -> dict[str, Any]:
    """What is wrong with a file of trades, in the order of the file. Nothing is repaired.

    One order can trade several times at one price and size within one message: such repeated prints are trades and are only counted
    (checked against the order-book file of 2024-06-04, 2026-12-27). A duplicate is a message that comes back after another one."""
    if not trades:
        return {"trades": 0, "usable": False, "problems": ["no trades"]}
    delay = sorted((t.received - t.at).total_seconds() for t in trades)
    volume = sum(t.size for t in trades)
    keys = [(t.contract, t.sequence, t.at, t.price, t.size, t.side) for t in trades]
    messages = [k for k, _ in itertools.groupby((t.sequence, t.at) for t in trades)]  # one message can hold several contracts
    found = {
        "duplicates": len(messages) - len(set(messages)), "repeated_prints": len(keys) - len(set(keys)),
        "out_of_order": sum(b.received < a.received for a, b in itertools.pairwise(trades)),
        "received_before_event": sum(d < 0 for d in delay), "not_positive": sum(t.price <= 0 or t.size <= 0 for t in trades),
        "off_the_price_step": sum(abs(t.price / TICK - round(t.price / TICK)) > 1e-6 for t in trades),
        "late": sum(d > late.total_seconds() for d in delay),
    }  # fmt: skip
    unnamed = sum(t.size for t in trades if t.side == 0) / volume if volume > 0 else 1.0
    problems = [k for k in ("duplicates", "received_before_event", "not_positive", "off_the_price_step") if found[k]]
    if unnamed > 1 - PARAMS["min_signed_share"]:
        problems.append("unnamed_side")
    if found["late"] > 0.01 * len(trades):
        problems.append("late")
    return {"trades": len(trades), "contracts": volume, "unnamed_share": round(unnamed, 4), **found,
            "delay_ms": {"median": round(1000 * statistics.median(delay), 3), "p99": round(1000 * delay[int(0.99 * (len(delay) - 1))], 3)},
            "usable": not problems, "problems": problems}  # fmt: skip


def clock_shift(gc: Sequence[tuple[datetime, float]], xau: Sequence[tuple[datetime, float]], *, seconds: int = 10,
                reach: int = 30) -> dict[str, Any]:  # fmt: skip
    """By how many steps of ``seconds`` the broker's prices run behind (+) or ahead (-) of GC: the shift at which their returns agree
    best. One market leads the other by far less than a step, so a clear shift means a wrong clock, not an opportunity."""
    if not gc or not xau:
        return {"available": False, "reason": "no prices"}
    start, end = max(gc[0][0], xau[0][0]), min(gc[-1][0], xau[-1][0])
    count = int((end - start).total_seconds() // seconds)
    if count < 20 * reach:
        return {"available": False, "reason": "not enough common time"}

    def returns(rows: Sequence[tuple[datetime, float]]) -> list[float]:
        times, k, out = [t for t, _ in rows], 0, []
        for i in range(count + 1):
            k = bisect.bisect_right(times, start + timedelta(seconds=seconds * i), k) if i else bisect.bisect_right(times, start)
            out.append(math.log(rows[max(0, k - 1)][1]))
        return [b - a for a, b in itertools.pairwise(out)]

    a, b = returns(gc), returns(xau)
    if not any(a) or not any(b):
        return {"available": False, "reason": "a price did not move"}

    def agree(shift: int) -> float:
        x, y = (a[: len(a) - shift], b[shift:]) if shift >= 0 else (a[-shift:], b[: len(b) + shift])
        return statistics.correlation(x, y) if len(set(x)) > 1 and len(set(y)) > 1 else 0.0

    best = {s: agree(s) for s in range(-reach, reach + 1)}
    top = max(best, key=lambda s: best[s])
    return {"available": True, "shift_seconds": top * seconds, "correlation": round(best[top], 4), "correlation_unshifted": round(best[0], 4),
            "clocks_agree": abs(top) <= 1 and best[top] >= 0.3}  # fmt: skip
