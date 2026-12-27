"""One-minute cells of GC trades AND best quotes for ``comex_edge_study`` (``techi-comex-cells/1``): the maker, the file and its reader.

LAB, on the operator's computer. ``add`` reads one ``mbp-1`` file of the vendor; nothing here prints or returns a row.

* A cell holds what ARRIVED (``ts_recv``) from 5 seconds before one minute to 5 seconds before the next (``LEAD``). So all cells before a
  decision at a full minute were complete 5 seconds earlier: more than the 2 seconds ``research.comex`` assumes for the delivery.
* ``ofi`` is the order flow imbalance of the best quote (Cont, Kukanov, Stoikov 2014): size that joined the bid or left the ask, minus size
  that left the bid or joined the ask. Trade prints do not hold it.
* ``mid_at`` is the middle of the quote AT the full minute inside the cell (``start + LEAD``), the moment a bar of XAUUSD closes: the only
  figure of a cell that a decision at that minute may read before the cell is complete.
* Two contracts are never joined: the quote before a change of contract is forgotten, a minute that holds both is dropped.
"""

from __future__ import annotations

import csv
import itertools
from collections import Counter, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.features import orderflow as of

FORMAT: Final = "techi-comex-cells/1"
LEAD: Final = 5  # seconds
COLUMNS: Final = ("ts_recv", "ts_event", "instrument_id", "action", "side", "price", "size", "flags", "sequence",
                  "bid_px_00", "ask_px_00", "bid_sz_00", "ask_sz_00")  # fmt: skip
UNRELIABLE: Final = 8 | 4  # vendor's flags: bad receive time, maybe a bad book
NO_PRICE: Final = 9_223_372_036_854_775_807
STEP: Final = 100_000_000  # 0.10 USD in the vendor's 1e-9 units
NS: Final = 1_000_000_000
GRID: Final = 5  # seconds between two looks at the quote, for the clock check
REACH: Final = 30  # seconds on each side of every fifth minute
OLDEST: Final = 60  # seconds: an older quote is no quote of that moment


@dataclass(slots=True)
class Minute:
    start: int  # epoch second at which the cell begins: a full minute minus LEAD
    contract: str
    mid_open: float
    mid_high: float
    mid_low: float
    mid_close: float
    ofi: int = 0
    depth: float = 0.0  # mean size of the best bid and ask over the updates
    updates: int = 0
    buy: int = 0
    sell: int = 0
    unnamed: int = 0
    trades: int = 0
    open: float = 0.0  # of the trades; 0 without one
    high: float = 0.0
    low: float = 0.0
    close: float = 0.0
    mid_at: float = 0.0  # the last middle before the full minute start + LEAD; 0 = none of this contract in the 60 seconds before

    @property
    def cell(self) -> of.Cell:
        """The same minute as the order flow engine reads it (without a volume profile)."""
        return of.Cell(datetime.fromtimestamp(self.start, UTC), 1, self.contract, self.open, self.high, self.low, self.close,
                       self.buy, self.sell, self.unnamed, self.trades)  # fmt: skip


@dataclass
class Report:
    """What a file is like. Counts and names only."""

    rows: int = 0
    trades: int = 0
    first: int = 0  # ns, arrival
    last: int = 0
    backwards: int = 0  # arrival earlier than the row before
    before_event: int = 0  # arrival earlier than the event
    slow: int = 0  # trades that took longer than 2 seconds
    unreliable: int = 0
    crossed: int = 0
    quotes: int = 0
    duplicates: int = 0  # a message with trades that comes back after another one
    bad_trades: int = 0  # not positive, or off the price step
    volume: int = 0
    unnamed: int = 0
    wrong_contract: int = 0  # not the vendor's contract of that day
    mixed_minutes: int = 0
    contracts: list[tuple[str, int]] = field(default_factory=list)  # every change of contract with its first arrival, also a change back
    days: dict[str, list[int]] = field(default_factory=dict)  # UTC day of arrival -> rows, unreliable rows, rows that arrive before their event
    clock: dict[int, tuple[str, list[float]]] = field(default_factory=dict)  # fifth minute -> contract, the middle at -REACH .. +REACH seconds


def contract_of(table: Sequence[Mapping[str, str]]) -> dict[tuple[str, str], str]:
    """(instrument id, UTC day) -> contract, from the vendor's symbology."""
    out = {}
    for row in table:
        day, end = datetime.fromisoformat(row["from"]), datetime.fromisoformat(row["to"])
        while day < end:
            out[row["instrument_id"], day.date().isoformat()] = row["contract"]
            day += timedelta(days=1)
    return out


def add(lines: Iterable[str], names: Mapping[tuple[str, str], str]) -> tuple[list[Minute], Report]:
    """The minutes of one file, in the order of arrival."""
    source = iter(lines)
    head = next(source).rstrip("\n").split(",")
    missing = [c for c in COLUMNS if c not in head]
    if missing:
        raise ValueError(f"not an mbp-1 file: {', '.join(missing)} missing")
    i_recv, i_event, i_id, i_act, i_side, i_px, i_sz, i_flag, i_seq, i_bp, i_ap, i_bs, i_as = (head.index(c) for c in COLUMNS)
    r, made = Report(), []
    now: Minute | None = None
    mixed = False
    minute_ns, lead_ns = 60 * NS, LEAD * NS
    ends = day_ends = arrived = 0
    contract = instrument = ""
    bp = ap = bs = as_ = 0  # the quote before this row; bp 0 = unknown
    recent: deque[tuple[str, str]] = deque()
    seen: set[tuple[str, str]] = set()
    message = ("", "")
    mid_now, mid_time, grid = 0.0, 0, 0  # the last middle, when it arrived, and the next look at it
    at: dict[int, float] = {}
    grid_ns, oldest_ns = GRID * NS, OLDEST * NS
    today, today_ends = [0, 0, 0], 0

    def look(second: int) -> None:
        if second % 60 == 0:
            at[second] = mid_now
        place = (second + REACH) % 300
        if place <= 2 * REACH:
            r.clock.setdefault(second + REACH - place, (contract, [0.0] * (2 * REACH // GRID + 1)))[1][place // GRID] = mid_now

    def close() -> None:
        if now is None:
            return
        if mixed:
            r.mixed_minutes += 1
        else:
            now.depth = round(now.depth / now.updates, 4) if now.updates else 0.0
            now.mid_at = at.get(now.start + LEAD, 0.0)
            made.append(now)

    for line in source:
        c = line.split(",")
        t = int(c[i_recv])
        r.rows += 1
        if not r.first:
            r.first = t
        if t >= today_ends:  # a row that comes back from the day before stays with this day
            today = r.days.setdefault(datetime.fromtimestamp(t // NS, UTC).date().isoformat(), [0, 0, 0])
            today_ends = (t // (86400 * NS) + 1) * 86400 * NS
        today[0] += 1
        if int(c[i_flag]) & UNRELIABLE:
            r.unreliable += 1
            today[1] += 1
            bp = 0
            continue
        if t < arrived:
            r.backwards += 1
        else:
            arrived = t
        if t < int(c[i_event]):
            r.before_event += 1
            today[2] += 1
        if t >= grid:
            while grid <= t and mid_time and grid - mid_time <= oldest_ns:
                look(grid // NS)
                grid += grid_ns
            if grid <= t:
                grid = (t // grid_ns + 1) * grid_ns
        if t >= day_ends or c[i_id] != instrument:
            day = datetime.fromtimestamp(t // NS, UTC).date().isoformat()
            name = names.get((c[i_id], day), "")
            if not name:  # another contract of the same file: counted, and it touches nothing of the leading one
                r.wrong_contract += 1
                continue
            instrument, day_ends = c[i_id], (t // (86400 * NS) + 1) * 86400 * NS
            if name != contract:
                contract, bp, mid_time = name, 0, 0
                at.pop((t + lead_ns) // minute_ns * 60, None)  # the quote at this minute was the other contract's
                near = (t // NS + REACH) // 300 * 300
                if abs(t // NS - near) <= REACH:
                    r.clock.pop(near, None)
                r.contracts.append((name, t))
        raw_b, raw_a = c[i_bp], c[i_ap]
        nb, na = int(raw_b or NO_PRICE), int(raw_a or NO_PRICE)
        whole = nb != NO_PRICE and na != NO_PRICE and nb > 0
        if whole:
            r.quotes += 1
            if nb >= na:
                r.crossed += 1
                whole = False
        if t >= ends:
            close()
            start = (t + lead_ns) // minute_ns * minute_ns - lead_ns
            ends, now, mixed = start + minute_ns, None, False
        if whole:
            mid = (nb + na) / 2e9
            mid_now, mid_time = mid, t
            nbs, nas = int(c[i_bs]), int(c[i_as])
            if now is None:
                now = Minute((ends - minute_ns) // NS, contract, mid, mid, mid, mid)
            elif now.contract != contract:
                mixed = True
            if mid > now.mid_high:
                now.mid_high = mid
            elif mid < now.mid_low:
                now.mid_low = mid
            now.mid_close = mid
            if bp:
                now.ofi += (nbs if nb >= bp else 0) - (bs if nb <= bp else 0) - (nas if na <= ap else 0) + (as_ if na >= ap else 0)
            now.depth += (nbs + nas) / 2
            now.updates += 1
            bp, ap, bs, as_ = nb, na, nbs, nas
        else:
            bp = 0
        if c[i_act] != "T":
            continue
        size, price = int(c[i_sz]), int(c[i_px] or 0)
        r.trades += 1
        key = (c[i_seq], c[i_event])
        if key != message:  # one message can hold several trades; a message that comes back is a duplicate
            if key in seen:
                r.duplicates += 1
            message = key
            seen.add(key)
            recent.append(key)
            if len(recent) > 200_000:
                seen.discard(recent.popleft())
        if t - int(c[i_event]) > 2 * NS:
            r.slow += 1
        if size <= 0 or price <= 0 or price % STEP:
            r.bad_trades += 1
            continue
        r.volume += size
        side = c[i_side]
        if side not in ("A", "B"):
            r.unnamed += size
        if now is None:  # a trade before the first whole quote of its minute has no place
            continue
        value = price / 1e9
        if not now.trades:
            now.open = now.high = now.low = value
        now.high, now.low, now.close = max(now.high, value), min(now.low, value), value
        now.trades += 1
        if side == "B":
            now.buy += size
        elif side == "A":
            now.sell += size
        else:
            now.unnamed += size
    close()
    r.last = arrived
    return made, r


def join(parts: Iterable[Sequence[Minute]]) -> list[Minute]:
    """The files one after another. The minute two files share (each holds a part of it) is dropped."""
    everything = list(itertools.chain.from_iterable(parts))
    count = Counter(m.start for m in everything)
    out = [m for m in everything if count[m.start] == 1]
    if any(b.start <= a.start for a, b in itertools.pairwise(out)):
        raise ValueError("the files are not in the order of time")
    return out


NAMES: Final = tuple(f.name for f in fields(Minute))


def write(path: Path, minutes: Iterable[Minute]) -> None:
    with path.open("x", newline="") as handle:
        out = csv.writer(handle, lineterminator="\n")
        out.writerow(NAMES)
        out.writerows([getattr(m, n) for n in NAMES] for m in minutes)


def read(lines: Iterable[str]) -> list[Minute]:
    reader = csv.reader(lines)
    if tuple(next(reader)) != NAMES:
        raise ValueError("not a file of comex cells")
    kinds: list[Any] = [str if n == "contract" else float if n.startswith("mid") or n in ("depth", "open", "high", "low", "close") else int for n in NAMES]
    return [Minute(*(k(x) for k, x in zip(kinds, row, strict=True))) for row in reader]
