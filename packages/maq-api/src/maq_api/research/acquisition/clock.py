"""A6: the versioned HistData clock rule (source-local timestamp -> UTC), derived from evidence, never assumed.

``techi-histdata-clock/1`` (evidence 2026-12-03, A6_HISTORICAL_DATA.md §10; every 2018-2023 original read in row order):

* The source does NOT keep the declared "EST without daylight saving". The CME metals daily break (17:00-18:00
  New York) and Sunday open (18:00 New York) appear at these source times:
  - 2018-01 .. 2018-11: 17:00 / 18:00 all year, including the weeks where the US is on summer time and the EU is
    not -> the source clock is America/New_York (EST/EDT). The 2018-11-02 NFP (08:30 New York, US summer time)
    peaks at source 08:30.
  - 2019 .. 2023: 17:00 / 18:00 in winter and in the common summer, but 16:00 / 17:00 in the US-only summer weeks
    -> UTC-5, and UTC-4 while EU summer time is in force. The NFP of the US-only weeks (2019/2021/2022/2023-11)
    peaks at source 07:30 (= 08:30 New York).
  - The two conventions give the same offset (UTC-5) from 2018-11-04 to 2019-03-10; the segment boundary is put at
    2018-12-01 (the source's feed change: its ask-bid difference stops being constant that month). Any boundary in
    that interval converts identically.
* Transitions fall while the market is closed (EU: Sunday 01:00 UTC; US: Sunday 02:00 New York), so no tick lands in
  a repeated or missing local hour; such a tick would be AMBIGUOUS / NONEXISTENT and quarantine its partition.
* The October "rollback" (2019-2023, Sunday 19:59:59 -> 19:00:00) is an EXACT copy of the hour before it (every
  timestamp, bid and ask identical, same order). Such rows are marked ``duplicate_block`` with the rows they copy;
  they are excluded from derived bars only under that exact-identity rule and stay in the original. The March
  counterpart is a one-hour hole (Sunday 23:00-00:00 UTC): no data, nothing to convert.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import Final, NamedTuple
from zoneinfo import ZoneInfo

RULE: Final = "techi-histdata-clock/1"
#: Clock rules the operator has accepted for execution (operator decision 2026-12-03: "Accept techi-histdata-clock/1
#: as the evidence-supported normalization rule"). A dataset normalized by any other rule is not executable. A new
#: rule version needs its own recorded acceptance and a reviewed change here.
APPROVED_RULES: Final = frozenset({RULE})
NEW_YORK: Final = ZoneInfo("America/New_York")
#: (first source-local instant of the segment, segment id, description)
SEGMENTS: Final = (
    (datetime(2000, 1, 1), "new_york", "America/New_York (EST/EDT, US daylight saving)"),
    (datetime(2018, 12, 1), "est_eu", "UTC-5, UTC-4 while EU summer time is in force"),
)
DUPLICATE_WINDOW: Final = timedelta(hours=3)  # how far back an exact duplicate block is searched

OK: Final = "ok"
DUPLICATE: Final = "duplicate_block"
OUT_OF_ORDER: Final = "out_of_order"
AMBIGUOUS: Final = "ambiguous"
NONEXISTENT: Final = "nonexistent"
QUARANTINE: Final = frozenset({OUT_OF_ORDER, AMBIGUOUS, NONEXISTENT})


class NormTick(NamedTuple):
    row: int  # 1-based row of the original file (original order is never changed)
    raw: str  # the source timestamp exactly as written
    utc: datetime | None  # normalized UTC (None when ambiguous / nonexistent)
    bid: float
    ask: float
    status: str
    segment: str
    duplicate_of: int | None = None  # the original row this row copies (duplicate_block only)


def segment(local: datetime) -> str:
    seg = SEGMENTS[0][1]
    for start, key, _ in SEGMENTS:
        if local >= start:
            seg = key
    return seg


def _last_sunday(year: int, month: int) -> date:
    d = (date(year, month + 1, 1) if month < 12 else date(year + 1, 1, 1)) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() + 1) % 7)


def eu_summer(utc_naive: datetime) -> bool:
    """EU summer time in force at this UTC instant (last Sunday of March 01:00 UTC to last Sunday of October)."""
    y = utc_naive.year
    return (datetime.combine(_last_sunday(y, 3), time(1)) <= utc_naive
            < datetime.combine(_last_sunday(y, 10), time(1)))  # fmt: skip


@lru_cache(maxsize=200_000)
def _hour(local_hour: datetime) -> tuple[timedelta | None, str, str]:
    """(UTC minus local, status, segment) for one whole source-local hour (every transition is on a whole hour)."""
    seg = segment(local_hour)
    if seg == "new_york":
        a = local_hour.replace(tzinfo=NEW_YORK, fold=0).astimezone(UTC).replace(tzinfo=None)
        b = local_hour.replace(tzinfo=NEW_YORK, fold=1).astimezone(UTC).replace(tzinfo=None)
        if a == b:
            return a - local_hour, OK, seg
        back = a.replace(tzinfo=UTC).astimezone(NEW_YORK).replace(tzinfo=None)
        return None, (AMBIGUOUS if back == local_hour else NONEXISTENT), seg
    u4, u5 = local_hour + timedelta(hours=4), local_hour + timedelta(hours=5)
    valid4, valid5 = eu_summer(u4), not eu_summer(u5)
    if valid4 and valid5:
        return None, AMBIGUOUS, seg
    if valid4:
        return timedelta(hours=4), OK, seg
    if valid5:
        return timedelta(hours=5), OK, seg
    return None, NONEXISTENT, seg


def to_utc(local: datetime) -> tuple[datetime | None, str, str]:
    """(aware UTC or None, status, segment) for one source-local timestamp."""
    shift, status, seg = _hour(local.replace(minute=0, second=0, microsecond=0))
    return ((local + shift).replace(tzinfo=UTC) if shift is not None else None), status, seg


def parse_raw(raw: str) -> datetime:
    """``YYYYMMDD HHMMSSfff`` (HistData Generic ASCII tick time)."""
    if len(raw) != 18 or raw[8] != " ":
        raise ValueError(f"bad timestamp {raw!r}")
    return datetime(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]), int(raw[9:11]), int(raw[11:13]),
                    int(raw[13:15]), int(raw[15:18]) * 1000)  # fmt: skip


def normalize(rows: Iterator[tuple[int, str, str, str]]) -> Iterator[NormTick]:
    """``rows``: (row, raw time, bid text, ask text) in ORIGINAL order. Nothing is sorted, shifted or dropped: every
    row comes out once with its status. A row older than an earlier one is ``duplicate_block`` only while it and the
    rows after it repeat, field for field and in order, the rows already seen; otherwise ``out_of_order``."""
    seen: deque[tuple[datetime, str, str, str, int]] = (
        deque()
    )  # (local, raw, bid, ask, row) of accepted rows
    pending: deque[tuple[datetime, str, str, str, int]] | None = None
    newest: str | None = None
    for row, raw, bid_s, ask_s in rows:
        local = parse_raw(raw)
        key = (raw, bid_s, ask_s)
        utc, status, seg = to_utc(local)
        bid, ask = float(bid_s), float(ask_s)
        if pending:
            if pending[0][1:4] == key:
                yield NormTick(row, raw, utc, bid, ask, DUPLICATE, seg, pending.popleft()[4])
                continue
            pending = None
        elif pending is not None:
            pending = None
        if newest is not None and raw < newest:
            match = next((i for i, s in enumerate(seen) if s[1:4] == key), None)
            if match is not None:
                copy = list(seen)
                pending = deque(copy[match + 1 :])
                yield NormTick(row, raw, utc, bid, ask, DUPLICATE, seg, copy[match][4])
            else:
                yield NormTick(row, raw, utc, bid, ask, OUT_OF_ORDER, seg)
            continue
        seen.append((local, raw, bid_s, ask_s, row))
        while seen and seen[0][0] < local - DUPLICATE_WINDOW:
            seen.popleft()
        newest = raw
        yield NormTick(row, raw, utc, bid, ask, status, seg)
