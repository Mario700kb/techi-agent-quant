"""LAB: one session of time-ordered market events, a signal that sees only what had arrived, and an execution that does not trust it
(``techi-event-replay/2``). Pure and deterministic; no file, no database, no network; it prints nothing and no job kind calls it.

Why it exists beside the others: ``engine`` and ``scalp_replay`` know bars only, ``tick_replay`` knows resting stop orders on one price
stream (and its bytes are bound to the R013-EV protocol), ``scalping.tick_engine`` is the live engine on its ledger. None has two markets,
arrival times or displayed sizes. The bar rules are ``engine.level_exit`` and ``engine.SpreadModel``, not copies of them.

* Two clocks. ``at`` is when something happened at its venue, ``received`` when it was captured. The SIGNAL gets an event at ``received``
  + ``Config.delivery`` of its venue and nothing earlier. The VENUE fills at its own newest price when the order gets there, also one that had
  not reached us: a price we saw may be gone. An unknown difference between the clocks of GC and of the broker belongs into ``delivery["GC"]``.
* Order of one moment: a price of the venue, what arrives, our orders, the opening of a bar.
* An order gets there ``decide`` + ``order`` after its signal. Refused, never repaired: signal expired, no whole quote, stale quote, spread too
  wide, stop inside the spread, too many positions, opposite side, no risk budget, no displayed size.
* Quotes: BUY at the ask, SELL at the bid, a stop at the price seen beyond it, a target at its level. Displayed size (GC, best level only) caps the
  entry, the rest is cancelled; an exit larger than it is marked. XAUUSD quotes show no size: ``liquidity`` says unknown.
* Bars of XAUUSD (bid): where a price lies inside a bar is unknown. An order fills at the open of the first bar that opens when it is there; a
  bar that touches stop and target is a stop and marked ``ambiguous``; the result of a bar is known at its end, also for the size of the next order.
* After a hole (``max_gap``; bars: a missing one) a target is ``gap_unresolved``: nobody saw whether the stop came first. A quiet and a lost
  feed look the same here, so both are holes.
* ``evidence`` is ``reliable`` or ``inconclusive``; never add them up as a performance. ``worst_r`` counts each win nobody can prove as a full loss.
* Costs name their venue and basis: a spread out of the venue's OWN quotes is ``measured``, one of a ``SpreadModel`` ``modelled``. Quotes of another feed
  (``quotes_of="third_party"``, HistData) are never a cost: their middle is priced with our own ``SpreadModel``, so the spread is ``modelled``; slippage is always modelled. One run
  trades ONE venue: costs of GC and of XAUUSD never meet in a sum. R = net / planned loss (stop + slippage + commission), as ``scalping.risk``.
* One session a run, so no swap, weekend or change of contract. Drawdown is marked on every price; inside a bar at its worst price.

Real files pass the same gate as every COMEX measurement (``research.comex.check_window``), each run on them is a counted trial, and its figures
stay on the operator's computer.
"""

from __future__ import annotations

import hashlib
import heapq
import itertools
import json
import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

from maq_api.features.orderflow import Trade
from maq_api.intelligence.counterfactual import check_data_access
from maq_api.research import comex
from maq_markets.sessions import session_date
from maq_risk.sizing import floor_to_step

from . import engine

FORMAT: Final = "techi-event-replay/2"  # /2 (2026-12-30): a run by quotes says whose they are; those of a third party are no cost
Venue = Literal["GC", "XAUUSD"]
Side = Literal["buy", "sell"]
Basis = Literal["measured", "modelled"]
EPS: Final = 1e-9
#: marks that make a result no evidence
UNPROVEN: Final = frozenset({"unseen_gap", "ambiguous", "exit_beyond_displayed", "late_exit", "end_of_data"})
_PRICE, _SEEN, _ORDER, _OPEN = range(4)  # the order of one moment


@dataclass(frozen=True, slots=True)
class Quote:
    venue: Venue
    at: datetime
    received: datetime
    bid: float
    ask: float
    bid_size: float | None = None  # None: the venue shows none
    ask_size: float | None = None
    contract: str = ""


@dataclass(frozen=True, slots=True)
class BarClose:
    """A completed bid bar of XAUUSD. It is an event at its END."""

    bar: engine.Bar
    minutes: int

    @property
    def end(self) -> datetime:
        return self.bar.time + timedelta(minutes=self.minutes)


Event = Quote | Trade | BarClose  # a ``Trade`` is one of GC


@dataclass(frozen=True)
class Intent:
    """What a signal wants. Distances count from the fill."""

    id: str
    side: Side
    stop: float
    target: float | None
    valid: timedelta  # from the signal to the fill
    hold: timedelta


Signal = Callable[[Event, datetime], Iterable[Intent]]


@dataclass(frozen=True)
class Config:
    """Every modelled number is the caller's; none has a default that looks like a measurement."""

    venue: Venue
    contract: engine.Contract
    slippage: float  # price units, each market fill
    commission_per_lot: float  # round trip
    delivery: Mapping[Venue, timedelta]  # from the capture to us
    decide: timedelta
    order: timedelta
    risk: float  # share of the balance a position may lose
    max_open_risk: float
    max_positions: int = 1
    volume_max: float = 100.0
    max_spread: float = math.inf
    max_quote_age: timedelta = timedelta(seconds=5)
    max_gap: timedelta = timedelta(seconds=10)
    spread_model: engine.SpreadModel | None = None  # bars, and quotes of a third party
    quotes_of: Literal["venue", "third_party"] | None = None  # whose quotes price the orders; no default, a run by quotes must say it
    commission_basis: Basis = "modelled"

    def __post_init__(self) -> None:
        times = (*self.delivery.values(), self.decide, self.order, self.max_quote_age, self.max_gap)
        if set(self.delivery) != {"GC", "XAUUSD"} or any(t < timedelta(0) for t in times):
            raise ValueError("a delivery delay for GC and for XAUUSD, and no negative time")
        if self.max_quote_age > self.max_gap:
            raise ValueError("an order filled at a quote older than a hole would be called reliable: max_quote_age <= max_gap")
        if not (self.slippage >= 0 and self.commission_per_lot >= 0 and 0 < self.risk <= self.max_open_risk <= 1 and self.max_positions >= 1):
            raise ValueError("costs of at least 0, 0 < risk <= max_open_risk <= 1 and at least one position")

    def view(self) -> dict[str, Any]:
        return {k: v.total_seconds() if isinstance(v, timedelta) else v for k, v in asdict(self).items()} | {
            "delivery": {k: v.total_seconds() for k, v in self.delivery.items()}, "max_spread": None if math.isinf(self.max_spread) else self.max_spread}


@dataclass
class Account:
    balance: float
    peak: float = 0.0
    drawdown: float = 0.0  # the largest so far, share of the peak

    def __post_init__(self) -> None:
        if not 0 < self.balance < math.inf:
            raise ValueError("a balance above 0")
        self.peak = max(self.peak, self.balance)

    def mark(self, equity: float) -> None:
        self.peak = max(self.peak, equity)
        self.drawdown = max(self.drawdown, (self.peak - equity) / self.peak)


@dataclass(eq=False)
class _Position:
    intent: Intent
    sign: float
    signal_at: datetime
    opened: datetime
    entry: float
    spread: float
    volume: float
    stop: float
    target: float | None
    risk: float
    due: datetime  # when the order of the time limit gets there
    marks: set[str] = field(default_factory=set)


class _Run:
    def __init__(self, cfg: Config, account: Account, signal: Signal, bars: bool, last: datetime) -> None:
        self.cfg, self.account, self.signal, self.bars, self.last = cfg, account, signal, bars, last
        self.unit = cfg.contract.value_per_price
        self.basis: Basis = "modelled" if cfg.spread_model is not None else "measured"
        self.heap: list[tuple[datetime, int, int, str, Any]] = []
        self.pushed = 0
        self.open: list[_Position] = []
        self.waiting: list[tuple[Intent, datetime]] = []  # bars: orders that are there and wait for the next open
        self.rows: list[dict[str, Any]] = []
        self.refused: list[dict[str, str]] = []
        self.count: Counter[str] = Counter()
        self.known: set[str] = set()
        self.book: Quote | None = None  # the whole quote in force at the venue
        self.taken = {"buy": 0.0, "sell": 0.0}  # what our own orders took of it
        self.price: tuple[datetime, float, float] | None = None  # the last whole one: time, bid, ask

    def push(self, at: datetime, rank: int, kind: str, what: Any) -> None:
        self.pushed += 1
        heapq.heappush(self.heap, (at, rank, self.pushed, kind, what))

    # ------------------------------------------------------------ money
    def money(self, p: _Position, level: float) -> float:
        """What closing at ``level`` leaves: slippage and commission paid, never better than the target."""
        capped = level if p.target is None else p.sign * min(p.sign * level, p.sign * p.target)
        return (p.sign * (capped - p.entry) - self.cfg.slippage) * self.unit * p.volume - self.cfg.commission_per_lot * p.volume

    def equity(self, bid: float, ask: float) -> float:
        return self.account.balance + sum(self.money(p, bid if p.sign > 0 else ask) for p in self.open)

    def refuse(self, intent: Intent, code: str) -> None:
        self.refused.append({"id": intent.id, "code": code})

    def enter(self, intent: Intent, signal_at: datetime, now: datetime, bid: float, ask: float) -> None:
        cfg, sign, spread = self.cfg, 1.0 if intent.side == "buy" else -1.0, ask - bid
        problem = ("signal_expired" if now > signal_at + intent.valid else "spread_too_wide" if spread > cfg.max_spread + EPS
                   else "stop_inside_spread" if intent.stop <= spread + cfg.slippage + EPS else "max_positions" if len(self.open) >= cfg.max_positions
                   else "opposite_exposure" if any(p.sign != sign for p in self.open) else None)  # fmt: skip
        if problem is not None:
            return self.refuse(intent, problem)
        equity = min(self.account.balance, self.equity(bid, ask))  # a floating profit makes no order larger
        budget = min(cfg.risk * equity, cfg.max_open_risk * equity - sum(p.risk for p in self.open))
        per_lot = (intent.stop + cfg.slippage) * self.unit + cfg.commission_per_lot
        grid = cfg.contract
        volume = min(floor_to_step(budget / per_lot, grid.volume_step), cfg.volume_max) if budget > 0 else 0.0
        if volume < grid.volume_min - EPS:
            return self.refuse(intent, "no_risk_budget")
        shown = None if self.book is None else self.book.ask_size if sign > 0 else self.book.bid_size
        marks: set[str] = set()
        if shown is None:
            self.count["liquidity_unknown"] += 1
        elif volume > shown - self.taken[intent.side] + EPS:
            volume = floor_to_step(max(0.0, shown - self.taken[intent.side]), grid.volume_step)
            if volume < grid.volume_min - EPS:
                return self.refuse(intent, "no_displayed_size")
            marks.add("partial_fill")
        self.taken[intent.side] += volume
        # rounded, so that a quote AT a level reaches it whatever the last binary digit says
        entry = round((ask if sign > 0 else bid) + sign * cfg.slippage, 9)
        p = _Position(intent, sign, signal_at, now, entry, spread, volume, round(entry - sign * intent.stop, 9),
                      None if intent.target is None else round(entry + sign * intent.target, 9), per_lot * volume, now + intent.hold + cfg.order, marks)  # fmt: skip
        self.open.append(p)
        if not self.bars:
            self.push(p.due, _ORDER, "limit", p)
        return None

    def close(self, p: _Position, now: datetime, level: float, spread: float, reason: str) -> None:
        """``level``: on the paying side, before slippage. A target is a resting limit and pays none."""
        cfg, size = self.cfg, self.unit * p.volume
        away: Side = "sell" if p.sign > 0 else "buy"
        shown = None if self.book is None else self.book.bid_size if away == "sell" else self.book.ask_size
        if shown is not None and p.volume > shown - self.taken[away] + EPS:
            p.marks.add("exit_beyond_displayed")
        self.taken[away] += p.volume
        slip = 0.0 if reason in ("target", "gap_unresolved") else cfg.slippage
        price = level - p.sign * slip
        costs = {"spread": (p.spread if p.sign > 0 else spread) * size, "slippage": (cfg.slippage + slip) * size,
                 "commission": cfg.commission_per_lot * p.volume}  # fmt: skip
        net = p.sign * (price - p.entry) * size - costs["commission"]
        unproven = bool(p.marks & UNPROVEN)
        self.open.remove(p)
        self.account.balance += net
        self.rows.append({
            "id": p.intent.id, "venue": cfg.venue, "side": p.intent.side, "signal_at": p.signal_at.isoformat(), "opened": p.opened.isoformat(),
            "closed": now.isoformat(), "entry": round(p.entry, 6), "stop": round(p.stop, 6), "target": None if p.target is None else round(p.target, 6),
            "exit": round(price, 6), "reason": reason, "volume": p.volume, "planned_loss": round(p.risk, 6),
            "before_costs": round(net + sum(costs.values()), 6), "costs": {k: round(v, 6) for k, v in costs.items()},
            "basis": {"spread": self.basis, "slippage": "modelled", "commission": cfg.commission_basis}, "net": round(net, 6), "r": round(net / p.risk, 6),
            "worst_r": round(min(net / p.risk, -1.0) if unproven and net > 0 else net / p.risk, 6),
            "evidence": "inconclusive" if unproven else "reliable", "marks": sorted(p.marks)})  # fmt: skip

    # ------------------------------------------------------------ quotes
    def on_quote(self, now: datetime, q: Quote) -> None:
        if not 0 < q.bid <= q.ask < math.inf:  # also not a number: no price until the next whole quote
            self.count["broken_quotes"] += 1
            self.book = None
            return
        hole = self.price is not None and now - self.price[0] > self.cfg.max_gap
        self.book, self.price, self.taken = q, (now, q.bid, q.ask), {"buy": 0.0, "sell": 0.0}
        for p in list(self.open):
            if hole:
                p.marks.add("unseen_gap")
            level = q.bid if p.sign > 0 else q.ask
            if p.sign * (level - p.stop) <= 0:
                self.close(p, now, level, q.ask - q.bid, "stop")
            elif p.target is not None and p.sign * (level - p.target) >= 0:
                self.close(p, now, p.target, q.ask - q.bid, "gap_unresolved" if hole else "target")
            elif "late_exit" in p.marks:
                self.close(p, now, level, q.ask - q.bid, "time")
        self.account.mark(self.equity(q.bid, q.ask))

    def on_limit(self, now: datetime, p: _Position) -> None:
        """The time limit. Without a fresh quote the position waits for the next one."""
        if p not in self.open:
            return
        q = self.book
        if q is None or now - q.at > self.cfg.max_quote_age:
            p.marks.add("late_exit")
        else:
            self.close(p, now, q.bid if p.sign > 0 else q.ask, q.ask - q.bid, "time")

    def on_order(self, now: datetime, what: tuple[Intent, datetime]) -> None:
        intent, signal_at = what
        if now > self.last:
            self.refuse(intent, "no_later_price")
        elif self.bars:
            self.waiting.append(what)
        elif self.book is None:
            self.refuse(intent, "no_quote")
        elif now - self.book.at > self.cfg.max_quote_age:
            self.refuse(intent, "stale_quote")
        else:
            self.enter(intent, signal_at, now, self.book.bid, self.book.ask)

    # ------------------------------------------------------------ bars
    def spread(self, bar: engine.Bar) -> float:
        assert self.cfg.spread_model is not None
        return self.cfg.spread_model.at(bar.time)[0]

    def on_open(self, now: datetime, e: BarClose) -> None:
        """Only the opening price is known: gaps, time limits, then the waiting orders."""
        bid, spread = e.bar.open, self.spread(e.bar)
        hole = self.price is not None and now > self.price[0]
        first = engine.Bar(now, bid, bid, bid, bid, 0.0)
        for p in list(self.open):
            if hole:
                p.marks.add("unseen_gap")
            hit = engine.level_exit(p.intent.side, p.stop, p.target, first, spread, 0.0)
            if hit is not None:
                self.close(p, now, hit[0], spread, "stop" if hit[1] != "target" else "gap_unresolved" if hole else "target")
            elif now >= p.due:
                self.close(p, now, bid if p.sign > 0 else bid + spread, spread, "time")
        self.account.mark(self.equity(bid, bid + spread))
        waiting, self.waiting = self.waiting, []
        for intent, signal_at in waiting:
            self.enter(intent, signal_at, now, bid, bid + spread)

    def on_close(self, now: datetime, e: BarClose) -> None:
        bar, spread, worst = e.bar, self.spread(e.bar), self.account.balance
        hits: list[tuple[_Position, float, str]] = []
        for p in self.open:
            low, high = (bar.low, bar.high) if p.sign > 0 else (bar.high + spread, bar.low + spread)  # the worst and the best price for it
            worst += self.money(p, p.sign * max(p.sign * low, p.sign * p.stop))
            hit = engine.level_exit(p.intent.side, p.stop, p.target, bar, spread, 0.0)
            if hit is None:
                continue
            won = hit[1] == "target"
            # stop and target in one bar, or a target in the bar in which the time limit ended the position
            if (not won and p.target is not None and p.sign * (high - p.target) >= 0) or (won and p.due < now):
                p.marks.add("ambiguous")
            hits.append((p, hit[0], "target" if won else "stop"))
        if self.open:
            self.account.mark(worst)
        for p, level, reason in hits:
            self.close(p, now, level, spread, reason)
        self.price = (now, bar.close, bar.close + spread)
        self.account.mark(self.equity(bar.close, bar.close + spread))

    # ------------------------------------------------------------ the signal
    def on_seen(self, now: datetime, e: Event) -> None:
        for intent in self.signal(e, now):
            if intent.side not in ("buy", "sell") or not (0 < intent.stop < math.inf and (intent.target is None or 0 < intent.target < math.inf)):
                raise ValueError(f"intent {intent.id}: a side, a stop and a target above 0")
            self.count["signals"] += 1
            if intent.id in self.known:
                self.refuse(intent, "duplicate_signal")
                continue
            self.known.add(intent.id)
            self.push(now + self.cfg.decide + self.cfg.order, _ORDER, "order", (intent, now))

    def run(self) -> None:
        steps: dict[str, Callable[[datetime, Any], None]] = {
            "quote": self.on_quote, "close": self.on_close, "seen": self.on_seen, "order": self.on_order, "limit": self.on_limit, "open": self.on_open}  # fmt: skip
        while self.heap:
            now, _, _, kind, what = heapq.heappop(self.heap)
            if kind == "limit" and now > self.last:
                continue
            steps[kind](now, what)
        for intent, _ in self.waiting:
            self.refuse(intent, "no_later_price")
        for p in list(self.open):
            assert self.price is not None
            at, bid, ask = self.price
            p.marks.add("end_of_data")
            self.close(p, at, bid if p.sign > 0 else ask, ask - bid, "end_of_data")
        self.account.mark(self.account.balance)


def _checked(events: Sequence[Event], cfg: Config, source: str, authorization_ref: str | None) -> tuple[bool, datetime, str]:
    """Whether the venue is priced by bars, its last price and the session. Refuses what one run cannot mean."""
    quotes = [e for e in events if isinstance(e, Quote)]
    bars = [e for e in events if isinstance(e, BarClose)]
    trades = [e for e in events if isinstance(e, Trade)]
    begins = [*(e.at for e in quotes), *(e.at for e in trades), *(b.bar.time for b in bars)]
    ends = [*(max(e.at, e.received) for e in quotes), *(max(e.at, e.received) for e in trades), *(b.end for b in bars)]
    if not begins:
        raise ValueError("no events")
    first, end = min(begins), max(ends) + timedelta(microseconds=1)
    if trades or any(q.venue == "GC" for q in quotes):
        comex.check_window(first, end, source=source, authorization_ref=authorization_ref)
    else:
        check_data_access(source=source, instrument="XAUUSD", start=first, end=end, authorization_ref=authorization_ref)
    if session_date(first) != session_date(max(begins)):
        raise ValueError("one session a run: swap, the daily break and a change of contract are not modelled")
    if any(a.end > b.bar.time for a, b in itertools.pairwise(bars)) or any(b.bar.partial or b.minutes <= 0 for b in bars):
        raise ValueError("complete bars of one timeframe in the order of time")
    own = [q for q in quotes if q.venue == cfg.venue]
    by_bars = cfg.venue == "XAUUSD" and bool(bars)
    if by_bars and (own or cfg.spread_model is None):
        raise ValueError("XAUUSD is priced by its quotes, or by bars with a spread model; never by both")
    if by_bars and cfg.quotes_of is not None:
        raise ValueError("bars price this run: it has no quotes of anybody")
    if not by_bars and (not own or cfg.quotes_of is None):
        raise ValueError(f"no price of {cfg.venue}, or nobody said whose quotes these are")
    if not by_bars and (cfg.quotes_of == "third_party") != (cfg.spread_model is not None):
        raise ValueError("quotes of a third party need our own spread model, and the venue's own measured quotes take none")
    if cfg.quotes_of == "third_party" and cfg.venue != "XAUUSD":
        raise ValueError("a spread model exists for XAUUSD only")
    if len({q.contract for q in own}) > 1:
        raise ValueError("two contracts in one run: the step between them is no price move")
    return by_bars, max([b.end for b in bars] if by_bars else [q.at for q in own]), session_date(first).isoformat()


def _priced(q: Quote, cfg: Config) -> Quote:
    """The quote an order meets. Of a third party only the middle counts, with our own spread around it and without its displayed size.
    The signal still sees the quote as it came."""
    if cfg.quotes_of != "third_party" or not 0 < q.bid <= q.ask < math.inf:  # a broken quote stays broken: ``on_quote`` refuses it
        return q
    assert cfg.spread_model is not None
    middle, half = (q.bid + q.ask) / 2, cfg.spread_model.at(q.at)[0] / 2
    return replace(q, bid=middle - half, ask=middle + half, bid_size=None, ask_size=None)


def replay(events: Iterable[Event], signal: Signal, cfg: Config, account: Account, *, source: str = "synthetic",
           authorization_ref: str | None = None) -> dict[str, Any]:  # fmt: skip
    """One session. ``account`` goes on from where it stands (``replay_sessions``). The same input gives the same ``digest``."""
    found = list(events)
    by_bars, last, session = _checked(found, cfg, source, authorization_ref)
    begin = asdict(account)
    run = _Run(cfg, account, signal, by_bars, last)
    for e in found:
        if isinstance(e, BarClose):
            if by_bars:
                run.push(e.bar.time, _OPEN, "open", e)
                run.push(e.end, _PRICE, "close", e)
            run.push(e.end + cfg.delivery["XAUUSD"], _SEEN, "seen", e)
            continue
        venue: Venue = e.venue if isinstance(e, Quote) else "GC"
        run.count["received_before_event"] += e.received < e.at
        run.push(max(e.at, e.received) + cfg.delivery[venue], _SEEN, "seen", e)
        if isinstance(e, Quote) and venue == cfg.venue:
            run.push(e.at, _PRICE, "quote", _priced(e, cfg))
    run.run()
    body = {"format": FORMAT, "identity": identity(), "config": cfg.view(), "session": session, "begin": begin, "events": len(found), "priced_by": "bars" if by_bars else "quotes",
            "counts": dict(sorted((k, n) for k, n in run.count.items() if n)), "refused": run.refused, "trades": run.rows,
            "summary": summary(run.rows), "end": asdict(account)}  # fmt: skip
    return {**body, "digest": hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()}


def replay_sessions(sessions: Iterable[Iterable[Event]], signal: Signal, cfg: Config, balance: float, *, source: str = "synthetic",
                    authorization_ref: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Session after session on one account; only one is held in memory. The signal keeps its own state from one to the next."""
    account, digests, day = Account(balance), [], ""
    rows: list[dict[str, Any]] = []
    for events in sessions:
        out = replay(events, signal, cfg, account, source=source, authorization_ref=authorization_ref)
        if out["session"] <= day:
            raise ValueError("the sessions are not in the order of time")
        day = out["session"]
        rows += out["trades"]
        digests.append(out["digest"])
    return {"format": FORMAT, "sessions": digests, "trades": rows, "summary": summary(rows), "end": asdict(account)}


def summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts and sums per class of evidence, and the costs per venue and basis."""
    costs: dict[str, dict[str, dict[str, float]]] = {}
    for r in rows:
        for name, value in r["costs"].items():
            part = costs.setdefault(r["venue"], {}).setdefault(r["basis"][name], {})
            part[name] = round(part.get(name, 0.0) + value, 6)

    def of(kind: str) -> dict[str, Any]:
        rs = [r["r"] for r in rows if r["evidence"] == kind]
        return {"trades": len(rs), "r": round(sum(rs), 6), "wins": sum(x > 0 for x in rs)}

    return {"reliable": of("reliable"), "inconclusive": of("inconclusive"), "worst_r": round(sum(r["worst_r"] for r in rows), 6), "costs": costs}


def identity() -> str:
    """This file and the bar rules it uses."""
    here = Path(__file__).resolve()
    return hashlib.sha256(b"\0".join(p.read_bytes() for p in (here, here.with_name("engine.py")))).hexdigest()
