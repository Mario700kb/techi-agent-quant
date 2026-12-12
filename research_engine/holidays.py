"""Documented holiday closures of IC Markets XAUUSD (``techi-xau-holiday-closures/3``), one reviewed constant.

The research engine's data-gap rule (``engine.UNSUPPORTED_GAP_MINUTES``) knows the CME daily break and the weekend
closure only. A broker's scheduled holiday closures (an early close on a US holiday, Good Friday, Christmas, New
Year) were therefore counted as missing open-market data, and a position held across one rejected the whole run
(``gap_open_position``; B3 campaign rc-0002, 2026-12-04: 2024-05-27 Memorial Day, 150 "missing" minutes).

This module lists the closures that IC Markets published for XAU/USD in its own holiday trading notices, for the
period of the registered IS development dataset (``XAUUSD_M5_ICMarketsSC-Demo_IS_2024-01-02_2025-09-25``). Rules:

* An entry exists only for a DOCUMENTED closure: the notice (``notice``, ``url``) gives the XAU/USD early close or
  "Closed" in platform time (GMT+2 winter / GMT+3 US summer time, the recorded ``gmt2_gmt3_us_dst`` rule); the UTC
  interval is that time converted by the rule. ``reopen_utc`` is the next normal open: 18:00 New York (the daily
  reopen after the CME break, platform 01:00), or the weekly open on Sunday 18:00 New York after a Friday closure.
* Every entry was checked against the registered IS dataset: its bars stop at ``closed_from_utc`` and resume at
  ``reopen_utc`` exactly (docs/evidence/b3/HOLIDAY_CLOSURES_ICMARKETS_2024_2025.json).
* The calendar applies ONLY to MT5 exports of an IC Markets server (``SERVER_PREFIX``). Third-party data (HistData)
  and any other broker keep the plain CME rule: a gap the calendar does not document stays an unsupported gap
  (fail closed). Nothing is interpolated, no candle is created, and no fill becomes more favourable: a position held
  across a documented closure is priced at the reopening bar exactly as across a weekend (a stop the open gaps
  through fills at that open, ``stop_gap``).
* A change is a new calendar version (new ``FORMAT``); the calendar's sha256 is recorded in every result that used it,
  and this file is part of the engine identity (``runner.ENGINE_FILES``).

Version 2 (operator authorization 2026-12-07, H9 derivative ``XAUUSD_M5_ICMarketsSC-Demo_D_2019-01-10_2020-12-01``)
adds the closures of 2019-01-10 .. 2020-12-01; the 2024-2025 entries are unchanged. Every 2019-2020 entry was read on
IC Markets' own notice (the page, or the table image it carries) and checked against the derivative's bars
(docs/evidence/h9/HOLIDAY_CLOSURES_ICMARKETS_2019_2020.json). Two recorded differences from version 1:

* Some 2019 notices name the "Metals" / "Precious Metals" group, not the XAU/USD row (``scope`` "metals_group");
  IC Markets lists XAU/USD among its precious metals, and the bars confirm each closure.
* On five early closes (2019-01-21, 2019-02-18, 2019-05-27, 2019-07-04, 2020-07-03) the last bar OPENS at the published
  close time (one bar more than on the other dates): the published time is kept as ``closed_from_utc`` (the gap rule
  counts missing time from the end of the last bar, so this bar is never excused and nothing is invented).
* (version 2 only) Not listed (stayed an unsupported gap, fail closed): 2020-01-20 (Martin Luther King Jr. Day): the notice says
  "Early Close at 20:00" but the bars continue to 20:10; the data contradict the notice.

Version 3 (operator decision 2026-12-08, full-system audit F-02 / AQ #29 follow-up) adds 2020-01-20 (Martin Luther
King Jr. Day) as a documented early close: IC Markets' notice names XAU/USD ("Early Close at 20:00", GMT+2), the
reopen is the normal 18:00 New York open, and the recorded data difference is kept visible: the bars continue to
20:10 server (two bars after the published close; the five version-2 early closes above have one). As for every
entry, ``closed_from_utc`` is the PUBLISHED time; the gap rule counts missing time from the end of the last bar, so
the two observed bars are kept as data and nothing is invented. Every other entry is unchanged.

Version 4 (operator authorization 2026-12-12, final validation closure) adds the 16 XAU/USD closures of the candidate
validation windows V1 [2022-01-03, 2023-02-01) and V2 [2023-08-02, 2024-01-01): each was read on IC Markets' own notice
(the notices' tables are images) and checked against the IC Markets M5 and H1 bars acquired through the read-only
gateway export (13 stop before the published close; on 2022-02-21, 2022-09-05 and 2023-09-04 the last bar OPENS at the
published close, as on the five version-2 dates; every next bar is exactly the reopen). The covered period 2022-01-03 ..
2023-12-31 lists closures inside V1 / V2 only (2023-02 .. 2023-07 lies in the coverage exclusion and is not executable).
No earlier entry changed; no registered development dataset has bars in 2022-2023, so earlier results keep their
semantics (their recorded calendar identity is the version they ran with).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Final

FORMAT: Final = "techi-xau-holiday-closures/4"
VENUE: Final = "IC Markets (ICMarketsSC) XAUUSD"
SERVER_PREFIX: Final = "ICMarketsSC"
SOURCE: Final = "IC Markets holiday trading notices (https://www.ic.com/blog/), precious metals table, row XAU/USD"
COVERS: Final = (
    "2019-01-10",
    "2020-12-01",
    "2022-01-03",
    "2023-12-31",
    "2024-01-01",
    "2025-09-30",
)  # two periods: (from, to) pairs
_IC = "https://www.ic.com/blog/"

#: (session date, holiday, kind, published XAU/USD platform time, platform offset, closed_from UTC, reopen UTC, notice)
ENTRIES: Final[tuple[tuple[str, str, str, str, str, str, str, str], ...]] = (
    # version 2: 2019-01-10 .. 2020-12-01 (H9 derivative period); "[metals group]" marks a notice row naming the group
    ("2019-01-21", "Martin Luther King Jr. Day", "early_close", "XAUUSD: Early Close at 20:00", "GMT+2",
     "2019-01-21T18:00:00Z", "2019-01-21T23:00:00Z", "martin-luther-king-day-schedule-2019"),
    ("2019-02-18", "Presidents' Day", "early_close", "[metals group] Precious Metals: Early Close 20:00", "GMT+2",
     "2019-02-18T18:00:00Z", "2019-02-18T23:00:00Z", "presidents-day-schedule-2019"),
    ("2019-04-19", "Good Friday", "closed", "[metals group] Metals: Trading Closed", "GMT+3",
     "2019-04-18T21:00:00Z", "2019-04-21T22:00:00Z", "easter-holidays-schedule-2019"),
    ("2019-05-27", "Memorial Day", "early_close", "[metals group] Metals: Early Close at 20:00", "GMT+3",
     "2019-05-27T17:00:00Z", "2019-05-27T22:00:00Z", "uk-spring-bank-us-memorial-day-schedule-holidays-2019"),
    ("2019-07-04", "Independence Day", "early_close", "[metals group] Metals: Early Close at 20:00", "GMT+3",
     "2019-07-04T17:00:00Z", "2019-07-04T22:00:00Z", "us-independence-day-holiday-schedule-2019"),
    ("2019-09-02", "Labor Day", "early_close", "[metals group] Precious Metals: Early Close at 20:00", "GMT+3",
     "2019-09-02T17:00:00Z", "2019-09-02T22:00:00Z", "us-labour-day-trading-schedule-2019"),
    ("2019-11-28", "Thanksgiving Day", "early_close", "XAUUSD: Early Close at 20:00", "GMT+2",
     "2019-11-28T18:00:00Z", "2019-11-28T23:00:00Z", "us-thanksgiving-holiday-schedule-2019"),
    ("2019-11-29", "Day after Thanksgiving", "early_close", "XAUUSD: Early Close at 20:45", "GMT+2",
     "2019-11-29T18:45:00Z", "2019-12-01T23:00:00Z", "us-thanksgiving-holiday-schedule-2019"),
    ("2019-12-24", "Christmas Eve / Christmas Day", "early_close",
     "XAUUSD: Early Close at 20:45 (24 Dec); No Trading (25 Dec)", "GMT+2",
     "2019-12-24T18:45:00Z", "2019-12-25T23:00:00Z", "holiday-trading-schedule-dec-2019-jan-2020"),
    ("2020-01-01", "New Year's Eve / New Year's Day", "early_close",
     "XAUUSD: Early Close at 21:00 (31 Dec); No Trading (1 Jan)", "GMT+2",
     "2019-12-31T19:00:00Z", "2020-01-01T23:00:00Z", "holiday-trading-schedule-dec-2019-jan-2020"),
    ("2020-01-20", "Martin Luther King Jr. Day", "early_close",
     "XAUUSD: Early Close at 20:00 (version 3; bars observed to 20:10 server)", "GMT+2",
     "2020-01-20T18:00:00Z", "2020-01-20T23:00:00Z", "martin-luther-king-day-trading-schedule-2020"),
    ("2020-02-17", "Presidents' Day", "early_close", "XAUUSD (Precious Metals row): Early Close at 20:00", "GMT+2",
     "2020-02-17T18:00:00Z", "2020-02-17T23:00:00Z", "presidents-day-trading-hours-2020"),
    ("2020-04-10", "Good Friday", "closed", "XAUUSD: No Trading", "GMT+3",
     "2020-04-09T21:00:00Z", "2020-04-12T22:00:00Z", "easter-holidays-trading-schedule-2020"),
    ("2020-05-25", "Memorial Day", "early_close", "XAUUSD: Early Close 20:00", "GMT+3",
     "2020-05-25T17:00:00Z", "2020-05-25T22:00:00Z", "us-memorial-day-holiday-schedule-2020"),
    ("2020-07-03", "Independence Day (observed)", "early_close", "XAUUSD: Early close 20:00", "GMT+3",
     "2020-07-03T17:00:00Z", "2020-07-05T22:00:00Z",
     "hong-kong-sar-establishment-day-us-independence-day-holiday-trading-schedule"),
    ("2020-09-07", "Labor Day", "early_close", "XAUUSD: Early Close at 20:00", "GMT+3",
     "2020-09-07T17:00:00Z", "2020-09-07T22:00:00Z", "us-labour-day-trading-schedule-2020"),
    ("2020-11-26", "Thanksgiving Day", "early_close", "XAUUSD: Early Close at 20:00", "GMT+2",
     "2020-11-26T18:00:00Z", "2020-11-26T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2020"),
    ("2020-11-27", "Day after Thanksgiving", "early_close", "XAUUSD: Early Close at 20:45", "GMT+2",
     "2020-11-27T18:45:00Z", "2020-11-29T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2020"),
    # version 4: 2022-01-03 .. 2023-12-31 (candidate validation windows V1 / V2); each entry checked on IC Markets M5 and H1
    # bars acquired 2026-12-12 (docs/evidence/a6/V_ACQUISITION_2026-12-12.json)
    ("2022-01-17", "Martin Luther King Jr. Day", "early_close", "XAU/USD: Early close 21:30 (the notice writes 21.30)", "GMT+2",
     "2022-01-17T19:30:00Z", "2022-01-17T23:00:00Z", "martin-luther-king-day-trading-schedule-2022"),
    ("2022-02-21", "Presidents' Day", "early_close", "XAU/USD 21st February: Early close 21:30 (GMT+2)", "GMT+2",
     "2022-02-21T19:30:00Z", "2022-02-21T23:00:00Z", "presidents-day-trading-schedule-2022"),
    ("2022-04-15", "Good Friday", "closed", "XAU/USD: Closed (14 and 18 April: normal hours)", "GMT+3",
     "2022-04-14T21:00:00Z", "2022-04-17T22:00:00Z", "easter-holidays-trading-schedule-2022"),
    ("2022-05-30", "Memorial Day", "early_close", "XAU/USD 30th May: Early close 21:30", "GMT+3",
     "2022-05-30T18:30:00Z", "2022-05-30T22:00:00Z", "memorial-day-holiday-trading-schedule-2022"),
    ("2022-06-20", "Juneteenth (observed)", "early_close", "XAU/USD 20th June: Early Close 21:30", "GMT+3",
     "2022-06-20T18:30:00Z", "2022-06-20T22:00:00Z", "juneteenth-day-holiday-trading-schedule-2022"),
    ("2022-07-04", "Independence Day", "early_close", "XAU/USD: Early close 21:30 (5 July: normal hours)", "GMT+3",
     "2022-07-04T18:30:00Z", "2022-07-04T22:00:00Z", "us-independence-day-holiday-trading-schedule-2022"),
    ("2022-09-05", "Labor Day", "early_close", "XAU/USD 05th September: Early Close 21:30", "GMT+3",
     "2022-09-05T18:30:00Z", "2022-09-05T22:00:00Z", "us-labor-day-trading-schedule-2022"),
    ("2022-11-24", "Thanksgiving Day", "early_close", "XAU/USD 24th November: Early Close 21:30", "GMT+2",
     "2022-11-24T19:30:00Z", "2022-11-24T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2022"),
    ("2022-11-25", "Day after Thanksgiving", "early_close", "XAU/USD 25th November: Early Close 20:45", "GMT+2",
     "2022-11-25T18:45:00Z", "2022-11-27T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2022"),
    ("2022-12-26", "Christmas (observed)", "closed", "XAU/USD: Closed (23 and 27 Dec: normal hours)", "GMT+2",
     "2022-12-25T22:00:00Z", "2022-12-26T23:00:00Z", "holiday-trading-schedule-dec-2022-jan-2023"),
    ("2023-01-02", "New Year's Day (observed)", "closed", "XAU/USD: Closed (3 Jan: normal hours)", "GMT+2",
     "2023-01-01T22:00:00Z", "2023-01-02T23:00:00Z", "holiday-trading-schedule-dec-2022-jan-2023"),
    ("2023-01-16", "Martin Luther King Jr. Day", "early_close", "XAU/USD 16th Jan: Early Close 21:30", "GMT+2",
     "2023-01-16T19:30:00Z", "2023-01-16T23:00:00Z", "martin-luther-king-day-trading-schedule-2023"),
    ("2023-09-04", "Labor Day", "early_close", "XAUUSD: Early close 21:30", "GMT+3",
     "2023-09-04T18:30:00Z", "2023-09-04T22:00:00Z", "us-labor-day-trading-schedule-2023"),
    ("2023-11-23", "Thanksgiving Day", "early_close", "XAUUSD 23rd November: Early close 21:30", "GMT+2",
     "2023-11-23T19:30:00Z", "2023-11-23T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2023"),
    ("2023-11-24", "Day after Thanksgiving", "early_close", "XAUUSD 24th November: Early close 20:45", "GMT+2",
     "2023-11-24T18:45:00Z", "2023-11-26T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2023"),
    ("2023-12-25", "Christmas Day", "closed", "XAUUSD: Closed (22 and 26 Dec: normal hours)", "GMT+2",
     "2023-12-24T22:00:00Z", "2023-12-25T23:00:00Z", "holiday-trading-schedule-dec-2023-jan-2024"),
    # version 1: 2024-01 .. 2025-09 (unchanged)
    ("2024-01-15", "Martin Luther King Jr. Day", "early_close", "Early Close 21:30", "GMT+2",
     "2024-01-15T19:30:00Z", "2024-01-15T23:00:00Z", "martin-luther-king-jr-day-trading-schedule-2024"),
    ("2024-02-19", "Presidents' Day", "early_close", "Early close at 21:30", "GMT+2",
     "2024-02-19T19:30:00Z", "2024-02-19T23:00:00Z", "presidents-day-trading-schedule-2024"),
    ("2024-03-29", "Good Friday", "closed", "Closed", "GMT+3",
     "2024-03-28T21:00:00Z", "2024-03-31T22:00:00Z", "easter-holidays-trading-schedule-2024"),
    ("2024-05-27", "Memorial Day", "early_close", "Early close@21:30", "GMT+3",
     "2024-05-27T18:30:00Z", "2024-05-27T22:00:00Z", "memorial-day-holiday-trading-schedule-2024"),
    ("2024-06-19", "Juneteenth", "early_close", "Early Close 21:30", "GMT+3",
     "2024-06-19T18:30:00Z", "2024-06-19T22:00:00Z", "juneteenth-day-holiday-trading-schedule-2024"),
    ("2024-07-04", "Independence Day", "early_close", "Early Close - 21:30", "GMT+3",
     "2024-07-04T18:30:00Z", "2024-07-04T22:00:00Z", "us-independence-day-holiday-trading-schedule-2024"),
    ("2024-09-02", "Labor Day", "early_close", "Early close - 21:30", "GMT+3",
     "2024-09-02T18:30:00Z", "2024-09-02T22:00:00Z", "us-labor-day-trading-schedule-2024"),
    ("2024-11-28", "Thanksgiving Day", "early_close", "Early close - 21:30", "GMT+2",
     "2024-11-28T19:30:00Z", "2024-11-28T23:00:00Z", "us-thanksgiving-day-trading-schedule-2024"),
    ("2024-11-29", "Day after Thanksgiving", "early_close", "Early close - 21:45", "GMT+2",
     "2024-11-29T19:45:00Z", "2024-12-01T23:00:00Z", "us-thanksgiving-day-trading-schedule-2024"),
    ("2024-12-24", "Christmas Eve / Christmas Day", "early_close", "Early close - 20:45 (24 Dec); Closed (25 Dec)",
     "GMT+2", "2024-12-24T18:45:00Z", "2024-12-25T23:00:00Z", "holiday-trading-schedule-dec-2024-jan-2025"),
    ("2025-01-01", "New Year's Day", "closed", "Closed", "GMT+2",
     "2024-12-31T22:00:00Z", "2025-01-01T23:00:00Z", "holiday-trading-schedule-dec-2024-jan-2025"),
    ("2025-01-20", "Martin Luther King Jr. Day", "early_close", "Early close - 21:30", "GMT+2",
     "2025-01-20T19:30:00Z", "2025-01-20T23:00:00Z", "martin-luther-king-day-trading-schedule-2025"),
    ("2025-02-17", "Presidents' Day", "early_close", "Early close - 21:30", "GMT+2",
     "2025-02-17T19:30:00Z", "2025-02-17T23:00:00Z", "usa-presidents-day-holiday-trading-schedule-2025"),
    ("2025-04-18", "Good Friday", "closed", "CLOSED", "GMT+3",
     "2025-04-17T21:00:00Z", "2025-04-20T22:00:00Z", "easter-holidays-trading-schedule-2025"),
    ("2025-05-26", "Memorial Day", "early_close", "Early Closed - 21:29", "GMT+3",
     "2025-05-26T18:30:00Z", "2025-05-26T22:00:00Z", "memorial-day-holiday-trading-schedule-2025"),
    ("2025-06-19", "Juneteenth", "early_close", "Early Close 21:30", "GMT+3",
     "2025-06-19T18:30:00Z", "2025-06-19T22:00:00Z", "juneteenth-day-holiday-trading-schedule-2025"),
    ("2025-07-04", "Independence Day", "early_close", "Early closed - 19:59", "GMT+3",
     "2025-07-04T17:00:00Z", "2025-07-06T22:00:00Z", "us-independence-day-holiday-trading-schedule-2025"),
    ("2025-09-01", "Labor Day", "early_close", "Early Close - 21:30", "GMT+3",
     "2025-09-01T18:30:00Z", "2025-09-01T22:00:00Z", "us-labor-day-trading-schedule-2025"),
)  # fmt: skip


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def document() -> dict[str, Any]:
    """The calendar as a closed, canonical document (its sha256 is the calendar identity)."""
    return {"format": FORMAT, "venue": VENUE, "server_prefix": SERVER_PREFIX, "source": SOURCE,
            "covers": list(COVERS), "status": "documented",
            "entries": [{"session_date": d, "holiday": h, "kind": k, "published": p, "platform_offset": o,
                         "closed_from_utc": a, "reopen_utc": b, "notice": _IC + n + "/"}
                        for d, h, k, p, o, a, b, n in ENTRIES]}  # fmt: skip


def sha256() -> str:
    return hashlib.sha256(
        json.dumps(document(), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def applies_to(server: str | None) -> bool:
    return bool(server) and str(server).startswith(SERVER_PREFIX)


def closures(server: str | None) -> list[tuple[datetime, datetime]]:
    """The documented closures (UTC, half-open) for an export of ``server``; none for any other source."""
    if not applies_to(server):
        return []
    return [(_utc(a), _utc(b)) for _, _, _, _, _, a, b, _ in ENTRIES]


def summary(server: str | None, used: Sequence[tuple[datetime, datetime]]) -> dict[str, Any] | None:
    """What a result records: the calendar identity and how many entries lay inside the bars read."""
    if not applies_to(server):
        return None
    return {"format": FORMAT, "sha256": sha256(), "venue": VENUE, "entries": len(ENTRIES),
            "entries_in_range": len(used), "status": "documented"}  # fmt: skip
