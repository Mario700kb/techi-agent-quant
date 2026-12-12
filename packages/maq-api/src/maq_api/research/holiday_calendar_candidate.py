"""Candidate IC Markets XAUUSD holiday closures for 2022-2023 (``techi-xau-holiday-closures-candidate/4``): STAGED, not
applied by the research engine.

The engine calendar (``research_engine/holidays.py``, part of the engine identity) accepts only closures that IC Markets
documented AND that were checked against the bars of a registered IC Markets export. No IC Markets export of 2022-2023
exists yet (the gateway serves only the latest bars; an export needs the operator's terminal), so these entries stay
staged: an undocumented 2022-2023 gap keeps failing closed (``gap_open_position``) until the export is registered, every
entry is checked against its bars, and a reviewed engine-calendar version adopts them.

Sources: IC Markets holiday trading notices (https://www.ic.com/blog/<notice>/, the "Precious Metals" table row
XAU/USD; the tables are images, read on 2026-12-12). Platform time GMT+2 (winter) / GMT+3 (US summer time); UTC =
platform time minus the offset; the reopen is the normal 18:00 New York open (no notice states another). A Monday
"Closed" day starts at platform 00:00 Monday (before the Sunday open, which therefore does not happen).

``verification``:
* ``icm_bars_verified``: checked against the IC Markets H1 bars acquired 2026-12-12 through the read-only gateway export
  (V1 / V2 datasets ``ds-84d863f180916fc0`` / ``ds-85511e4ed3a061b0``): the bars stop in the hour that contains the
  published close and resume exactly at the reopen;
* ``histdata_gap_match``: the HistData feed (a different venue; clock ``techi-histdata-clock/1``) has its last tick
  within two minutes before the published close and a gap of the published length (210 minutes), read from the
  partition quality metadata only (no bar was re-read);
* ``notice_only``: read on the notice; not yet confirmed by bars (HistData's gap list does not show it, or the
  venues' holiday hours differ).
Not listed because the notices give normal hours for XAU/USD: 2022-01-03, 2022-12-23, 2023-07-03, 2023-12-22, 2023-12-29;
UK bank holidays have no metals row. 2021-12-31 (early close 21:00 GMT+2) lies in the embargo and is excluded.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final

FORMAT: Final = "techi-xau-holiday-closures-candidate/4"
STATUS: Final = "staged"  # never applied by the engine; adoption is a reviewed engine-calendar version
COVERS: Final = ("2022-01-03", "2023-12-31")
SOURCE: Final = "IC Markets holiday trading notices (https://www.ic.com/blog/), Precious Metals table, row XAU/USD"
VERIFICATIONS: Final = ("icm_bars_verified", "histdata_gap_match", "notice_only")

#: (session date, holiday, kind, published XAU/USD text, platform offset, closed_from UTC, reopen UTC, notice, verification)
ENTRIES: Final[tuple[tuple[str, str, str, str, str, str, str, str, str], ...]] = (
    ("2022-01-17", "Martin Luther King Jr. Day", "early_close", "XAU/USD 17th January: Early close 21.30 (GMT+2)", "GMT+2", "2022-01-17T19:30:00Z", "2022-01-17T23:00:00Z", "martin-luther-king-day-trading-schedule-2022", "icm_bars_verified"),
    ("2022-02-21", "Presidents' Day", "early_close", "XAU/USD 21st February: Early close 21:30 (GMT+2)", "GMT+2", "2022-02-21T19:30:00Z", "2022-02-21T23:00:00Z", "presidents-day-trading-schedule-2022", "icm_bars_verified"),
    ("2022-04-15", "Good Friday", "closed", "XAU/USD 15th April: Closed (14th April and 18th April: Normal Trading Hours)", "GMT+3", "2022-04-14T21:00:00Z", "2022-04-17T22:00:00Z", "easter-holidays-trading-schedule-2022", "icm_bars_verified"),
    ("2022-05-30", "Memorial Day", "early_close", "XAU/USD 30th May: Early close 21:30", "GMT+3", "2022-05-30T18:30:00Z", "2022-05-30T22:00:00Z", "memorial-day-holiday-trading-schedule-2022", "icm_bars_verified"),
    ("2022-06-20", "Juneteenth (observed)", "early_close", "XAU/USD 20th June: Early Close 21:30", "GMT+3", "2022-06-20T18:30:00Z", "2022-06-20T22:00:00Z", "juneteenth-day-holiday-trading-schedule-2022", "icm_bars_verified"),
    ("2022-07-04", "Independence Day", "early_close", "XAU/USD 04th July: Early close 21:30 (05th July: Normal Trading Hours)", "GMT+3", "2022-07-04T18:30:00Z", "2022-07-04T22:00:00Z", "us-independence-day-holiday-trading-schedule-2022", "icm_bars_verified"),
    ("2022-09-05", "Labor Day", "early_close", "XAU/USD 05th September: Early Close 21:30", "GMT+3", "2022-09-05T18:30:00Z", "2022-09-05T22:00:00Z", "us-labor-day-trading-schedule-2022", "icm_bars_verified"),
    ("2022-11-24", "Thanksgiving Day", "early_close", "XAU/USD 24th November: Early Close 21:30", "GMT+2", "2022-11-24T19:30:00Z", "2022-11-24T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2022", "icm_bars_verified"),
    ("2022-11-25", "Day after Thanksgiving", "early_close", "XAU/USD 25th November: Early Close 20:45", "GMT+2", "2022-11-25T18:45:00Z", "2022-11-27T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2022", "icm_bars_verified"),
    ("2022-12-26", "Christmas (observed)", "closed", "XAU/USD 26th DEC: Closed (23rd DEC: Normal Trading Hours; 27th DEC: Normal Trading Hours)", "GMT+2", "2022-12-25T22:00:00Z", "2022-12-26T23:00:00Z", "holiday-trading-schedule-dec-2022-jan-2023", "icm_bars_verified"),
    ("2023-01-02", "New Year's Day (observed)", "closed", "XAU/USD 02nd JAN: Closed (03rd JAN: Normal Trading Hours)", "GMT+2", "2023-01-01T22:00:00Z", "2023-01-02T23:00:00Z", "holiday-trading-schedule-dec-2022-jan-2023", "icm_bars_verified"),
    ("2023-01-16", "Martin Luther King Jr. Day", "early_close", "XAU/USD 16th Jan: Early Close 21:30", "GMT+2", "2023-01-16T19:30:00Z", "2023-01-16T23:00:00Z", "martin-luther-king-day-trading-schedule-2023", "icm_bars_verified"),
    ("2023-02-20", "Presidents' Day", "early_close", "XAU/USD 20th February: Early close at 21:30", "GMT+2", "2023-02-20T19:30:00Z", "2023-02-20T23:00:00Z", "presidents-day-trading-schedule-2023", "histdata_gap_match"),
    ("2023-04-07", "Good Friday", "closed", "XAU/USD 07th April: Closed (10th April: Normal Trading Hours)", "GMT+3", "2023-04-06T21:00:00Z", "2023-04-09T22:00:00Z", "easter-holidays-trading-schedule-2023", "notice_only"),
    ("2023-05-29", "Memorial Day", "early_close", "XAU/USD 29th May: Early Close 21:30", "GMT+3", "2023-05-29T18:30:00Z", "2023-05-29T22:00:00Z", "memorial-day-holiday-trading-schedule-2023", "histdata_gap_match"),
    ("2023-06-19", "Juneteenth", "early_close", "XAUUSD Trading Hours: Early Close 21:30 (notice text: Juneteenth Day Holiday on Monday, 19", "GMT+3", "2023-06-19T18:30:00Z", "2023-06-19T22:00:00Z", "juneteenth-day-holiday-trading-schedule-2023", "notice_only"),
    ("2023-07-04", "Independence Day", "early_close", "XAUUSD 04th July: Early Close 21:30 (03rd July: Normal Trading Hours; 05th July: Normal Tr", "GMT+3", "2023-07-04T18:30:00Z", "2023-07-04T22:00:00Z", "us-independence-day-holiday-trading-schedule-2023", "notice_only"),
    ("2023-09-04", "Labor Day", "early_close", "XAUUSD Trading Hours: Early close 21:30 (notice text: US Labor Day Holiday on Monday, 04th", "GMT+3", "2023-09-04T18:30:00Z", "2023-09-04T22:00:00Z", "us-labor-day-trading-schedule-2023", "icm_bars_verified"),
    ("2023-11-23", "Thanksgiving Day", "early_close", "XAUUSD 23rd November: Early close 21:30", "GMT+2", "2023-11-23T19:30:00Z", "2023-11-23T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2023", "icm_bars_verified"),
    ("2023-11-24", "Day after Thanksgiving", "early_close", "XAUUSD 24th November: Early close 20:45", "GMT+2", "2023-11-24T18:45:00Z", "2023-11-26T23:00:00Z", "us-thanksgiving-holiday-trading-schedule-2023", "icm_bars_verified"),
    ("2023-12-25", "Christmas Day", "closed", "XAUUSD 25th Dec: Closed (22nd Dec: Normal Trading Hours; 26th Dec: Normal Trading Hours)", "GMT+2", "2023-12-24T22:00:00Z", "2023-12-25T23:00:00Z", "holiday-trading-schedule-dec-2023-jan-2024", "icm_bars_verified"),
    ("2024-01-01", "New Year's Day", "closed", "XAUUSD 01st Jan: Closed (29th Dec: Normal Trading Hours; 02nd Jan: Normal Trading Hours)", "GMT+2", "2023-12-31T22:00:00Z", "2024-01-01T23:00:00Z", "holiday-trading-schedule-dec-2023-jan-2024", "notice_only"),
)  # fmt: skip


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def problems() -> list[str]:
    """Structural checks of the staged entries (no market data): kinds, offsets, order, reopen after close, the UTC
    close equal to the published platform time minus the offset for early closes, and coverage bounds."""
    out: list[str] = []
    last = ""
    for date, _holiday, kind, published, offset, closed, reopen, notice, verification in ENTRIES:
        if kind not in ("early_close", "closed") or offset not in ("GMT+2", "GMT+3") or not notice:
            out.append(f"{date}: kind / offset / notice")
        if verification not in VERIFICATIONS:
            out.append(f"{date}: verification {verification}")
        if not COVERS[0] <= date <= COVERS[1] and not (kind == "closed" and date == "2024-01-01"):
            out.append(f"{date}: outside {COVERS}")
        if date <= last:
            out.append(f"{date}: not in order")
        last = date
        a, b = _utc(closed), _utc(reopen)
        if not a < b:
            out.append(f"{date}: reopen before close")
        if kind == "early_close":
            hours = 2 if offset == "GMT+2" else 3
            platform = a + timedelta(hours=hours)
            hhmm = platform.strftime("%H:%M")
            if hhmm.replace(":", "") not in published.replace(":", "").replace(".", "").replace("@", ""):
                out.append(f"{date}: published time does not give {hhmm} platform")
    return out
