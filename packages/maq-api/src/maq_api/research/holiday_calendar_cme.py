"""CME Globex metals closures 2010-01 .. 2017-11 for the HistData XAUUSD development spans
(``techi-xau-cme-closures-candidate/1``): STAGED, not applied by the research engine.

The engine calendar (``research_engine/holidays.py``, part of the engine identity) covers IC Markets exports only; a
third-party feed keeps the plain CME week, so a position held across a US holiday rejects the whole run
(``gap_open_position``). IC Markets notices do not describe another feed in 2010-2017. The reference is the exchange:
CME Group's own Globex holiday schedules, NYMEX / COMEX (later "Energy, Metals") row, one document per holiday, read on
2026-12-23 from their public archive copies (cmegroup.com no longer serves them). The sha256 of every file read is in
docs/evidence/a6/HOLIDAY_CLOSURES_CME_2010_2017.json. Rules, as for the engine calendar:

* an entry exists only for a documented closure; its times are the PUBLISHED ones (Central Time, converted), never the
  feed's. The reopen is the printed 17:00 CT / 18:00 ET open;
* ``closed``: from the last regular close before it (17:15 ET until 2015-09-18, 17:00 ET after it), or, for a closed
  Monday, from the Sunday 18:00 ET open that did not happen;
* nothing is interpolated and no undocumented gap is excused. 15 of the 151 gaps of 30 minutes or more stay unsupported
  (``UNDOCUMENTED_GAPS``), the largest on 2014-06-02 (21 h);
* HistData is a dealer feed: on several holidays before 2013 it kept quoting after the exchange closed. Those bars stay as
  data; the calendar only says that missing minutes inside a closure are not missing data.

The metals market closed at 17:15 ET, not 17:00, until 2015-09-18. The engine's daily break stays 17:00-18:00 ET: the
extra quarter of an hour is never a gap, and the trading day still ends at 17:00.

Adoption is a reviewed engine-calendar version (it changes the engine identity), together with the release of 2010-2017 to
development (``spans.DEVELOPMENT_2010_ACTIVATED``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

FORMAT: Final = "techi-xau-cme-closures-candidate/1"
STATUS: Final = "staged"  # never applied by the engine
COVERS: Final = ("2010-01-01", "2017-11-30")
SOURCE: Final = "CME Group, CME Globex holiday schedules, NYMEX / COMEX and Energy / Metals rows (public archive copies)"
KINDS: Final = ("trading_halt", "early_close", "closed")

#: (session date, holiday, kind, published text, closed_from UTC, reopen UTC, archive copy: timestamp/file[!member])
ENTRIES: Final[tuple[tuple[str, str, str, str, str, str, str], ...]] = (
    ("2010-01-15", "Martin Luther King Jr. Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-01-15T21:15:00Z", "2010-01-17T23:00:00Z", "20100331064226/2010-martin-luther-king.pdf"),
    ("2010-01-18", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2010-01-18T18:15:00Z", "2010-01-18T23:00:00Z", "20100331064226/2010-martin-luther-king.pdf"),
    ("2010-02-12", "Presidents' Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-02-12T21:15:00Z", "2010-02-14T23:00:00Z", "20100215064641/2010-presidents-day.pdf"),
    ("2010-02-15", "Presidents' Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2010-02-15T18:15:00Z", "2010-02-15T23:00:00Z", "20100215064641/2010-presidents-day.pdf"),
    ("2010-04-02", "Good Friday", "closed", "CME Globex closed", "2010-04-01T21:15:00Z", "2010-04-04T22:00:00Z", "20100601111916/2010-good-friday.pdf"),
    ("2010-05-28", "Memorial Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-05-28T20:15:00Z", "2010-05-30T22:00:00Z", "20100601094225/2010-memorial-day.pdf"),
    ("2010-05-31", "Memorial Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2010-05-31T17:15:00Z", "2010-05-31T22:00:00Z", "20100601094225/2010-memorial-day.pdf"),
    ("2010-07-02", "Independence Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-07-02T20:15:00Z", "2010-07-04T22:00:00Z", "20100602005637/2010-4th-of-july.pdf"),
    ("2010-07-05", "Independence Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2010-07-05T17:15:00Z", "2010-07-05T22:00:00Z", "20100602005637/2010-4th-of-july.pdf"),
    ("2010-09-03", "Labor Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-09-03T20:15:00Z", "2010-09-05T22:00:00Z", "20100602005641/2010-labor-day.pdf"),
    ("2010-09-06", "Labor Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2010-09-06T17:15:00Z", "2010-09-06T22:00:00Z", "20100602005641/2010-labor-day.pdf"),
    ("2010-10-08", "Columbus Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-10-08T20:15:00Z", "2010-10-10T22:00:00Z", "20100821133122/2010-columbus-day.pdf"),
    ("2010-11-25", "Thanksgiving Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2010-11-25T18:15:00Z", "2010-11-25T23:00:00Z", "20101122094012/2010-thanksgiving.pdf"),
    ("2010-11-26", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2010-11-26T18:45:00Z", "2010-11-28T23:00:00Z", "20101122094012/2010-thanksgiving.pdf"),
    ("2010-12-24", "Christmas", "closed", "CME Globex closed", "2010-12-23T22:15:00Z", "2010-12-26T23:00:00Z", "20101214061238/2010-christmas.pdf"),
    ("2010-12-31", "New Year's Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2010-12-31T21:15:00Z", "2011-01-02T23:00:00Z", "20101214061245/2011-new-years.pdf"),
    ("2011-01-14", "Martin Luther King Jr. Day", "early_close", "Early close 15:15 CT / 16:15 ET", "2011-01-14T21:15:00Z", "2011-01-16T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-martin-luther-king-done.pdf"),
    ("2011-01-17", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2011-01-17T18:15:00Z", "2011-01-17T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-martin-luther-king-done.pdf"),
    ("2011-02-21", "Presidents' Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2011-02-21T18:15:00Z", "2011-02-21T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-presidents-day-done.pdf"),
    ("2011-04-22", "Good Friday", "closed", "CME Globex closed", "2011-04-21T21:15:00Z", "2011-04-24T22:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-good-friday-done.pdf"),
    ("2011-05-30", "Memorial Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2011-05-30T17:15:00Z", "2011-05-30T22:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-memorial-day-done.pdf"),
    ("2011-07-04", "Independence Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2011-07-04T17:15:00Z", "2011-07-04T22:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-4th-of-july-done.pdf"),
    ("2011-09-05", "Labor Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2011-09-05T17:15:00Z", "2011-09-05T22:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-labor-day-done.pdf"),
    ("2011-11-24", "Thanksgiving Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2011-11-24T18:15:00Z", "2011-11-24T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-thanksgiving-done.pdf"),
    ("2011-11-25", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2011-11-25T18:45:00Z", "2011-11-27T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-thanksgiving-done.pdf"),
    ("2011-12-26", "Christmas", "closed", "CME Globex closed", "2011-12-25T23:00:00Z", "2011-12-26T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2011-christmas  (2).pdf"),
    ("2012-01-02", "New Year's Day", "closed", "CME Globex closed", "2012-01-01T23:00:00Z", "2012-01-02T23:00:00Z", "20130309115411/2011-holiday-calendars.zip!2012-new-years.pdf"),
    ("2012-01-16", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2012-01-16T18:15:00Z", "2012-01-16T23:00:00Z", "20120105160459/2012-martin-luther-king.pdf"),
    ("2012-02-20", "Presidents' Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2012-02-20T18:15:00Z", "2012-02-20T23:00:00Z", "20120107064434/2012-presidents-day.pdf"),
    ("2012-04-06", "Good Friday", "closed", "CME Globex closed", "2012-04-05T21:15:00Z", "2012-04-08T22:00:00Z", "20120107070731/2012-good-friday.pdf"),
    ("2012-05-28", "Memorial Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2012-05-28T17:15:00Z", "2012-05-28T22:00:00Z", "20120915003402/2012-4th-of-july.xls"),
    ("2012-07-04", "Independence Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2012-07-04T17:15:00Z", "2012-07-04T22:00:00Z", "20120915003402/2012-4th-of-july.xls"),
    ("2012-09-03", "Labor Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2012-09-03T17:15:00Z", "2012-09-03T22:00:00Z", "20120915003609/2012-labor-day.xls"),
    ("2012-11-22", "Thanksgiving Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2012-11-22T18:15:00Z", "2012-11-22T23:00:00Z", "20111125001004/2012-thanksgiving.pdf"),
    ("2012-11-23", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2012-11-23T18:45:00Z", "2012-11-25T23:00:00Z", "20111125001004/2012-thanksgiving.pdf"),
    ("2012-12-24", "Christmas", "early_close", "Early close 12:45 CT / 13:45 ET", "2012-12-24T18:45:00Z", "2012-12-24T23:00:00Z", "20120107060254/2012-christmas.pdf"),
    ("2012-12-25", "Christmas", "closed", "CME Globex closed", "2012-12-24T22:15:00Z", "2012-12-25T23:00:00Z", "20120107060254/2012-christmas.pdf"),
    ("2013-01-01", "New Year's Day", "closed", "CME Globex closed", "2012-12-31T22:15:00Z", "2013-01-01T23:00:00Z", "20130309115301/2013-martin-luther-king.xls"),
    ("2013-01-21", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2013-01-21T18:15:00Z", "2013-01-21T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-martin-luther-king.pdf"),
    ("2013-02-18", "Presidents' Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2013-02-18T18:15:00Z", "2013-02-18T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-presidents-day.pdf"),
    ("2013-03-29", "Good Friday", "closed", "CME Globex closed", "2013-03-28T21:15:00Z", "2013-03-31T22:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-good-friday.pdf"),
    ("2013-05-27", "Memorial Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2013-05-27T17:15:00Z", "2013-05-27T22:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-memorial-day.xls"),
    ("2013-07-04", "Independence Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2013-07-04T17:15:00Z", "2013-07-04T22:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-4th-july.xls"),
    ("2013-09-02", "Labor Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2013-09-02T17:15:00Z", "2013-09-02T22:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-labor-day.xls"),
    ("2013-11-28", "Thanksgiving Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2013-11-28T18:15:00Z", "2013-11-28T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-thanksgiving.xls"),
    ("2013-11-29", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2013-11-29T18:45:00Z", "2013-12-01T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-thanksgiving.xls"),
    ("2013-12-24", "Christmas", "early_close", "Early close 12:45 CT / 13:45 ET", "2013-12-24T18:45:00Z", "2013-12-24T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-christmas-new-year-holidays.xls"),
    ("2013-12-25", "Christmas", "closed", "CME Globex closed", "2013-12-24T22:15:00Z", "2013-12-25T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-christmas-new-year-holidays.xls"),
    ("2014-01-01", "New Year's Day", "closed", "CME Globex closed", "2013-12-31T22:15:00Z", "2014-01-01T23:00:00Z", "20140326193052/2013-holiday-calendars.zip!2013-christmas-new-year-holidays.xls"),
    ("2014-01-20", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2014-01-20T18:15:00Z", "2014-01-20T23:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-martin-luther-king-holiday-schedule.xls"),
    ("2014-02-17", "Presidents' Day", "trading_halt", "Trading halt 12:15 CT / 13:15 ET", "2014-02-17T18:15:00Z", "2014-02-17T23:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-presidents-day-holiday-schedule.xls"),
    ("2014-04-18", "Good Friday", "closed", "CME Globex closed", "2014-04-17T21:15:00Z", "2014-04-20T22:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-good-friday-holiday-schedule.xls"),
    ("2014-05-26", "Memorial Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2014-05-26T17:00:00Z", "2014-05-26T22:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-memorial-day-holiday-schedule.xls"),
    ("2014-07-04", "Independence Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2014-07-04T17:00:00Z", "2014-07-06T22:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-4th-of-july-holiday-schedule.xls"),
    ("2014-09-01", "Labor Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2014-09-01T17:00:00Z", "2014-09-01T22:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-labor-day-holiday-schedule.xls"),
    ("2014-11-27", "Thanksgiving Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2014-11-27T18:00:00Z", "2014-11-27T23:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-thanksgiving-holiday-schedule.xls"),
    ("2014-11-28", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2014-11-28T18:45:00Z", "2014-11-30T23:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-thanksgiving-holiday-schedule.xls"),
    ("2014-12-24", "Christmas", "early_close", "Early close 12:45 CT / 13:45 ET", "2014-12-24T18:45:00Z", "2014-12-24T23:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-christmas-holiday-schedule.xls"),
    ("2014-12-25", "Christmas", "closed", "CME Globex closed", "2014-12-24T22:15:00Z", "2014-12-25T23:00:00Z", "20150326121739/2014-holiday-calendars.zip!2014-christmas-holiday-schedule.xls"),
    ("2015-01-01", "New Year's Day", "closed", "CME Globex closed", "2014-12-31T22:15:00Z", "2015-01-01T23:00:00Z", "20140326160333/2015-new-years-holiday-schedule.xls"),
    ("2015-01-19", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2015-01-19T18:00:00Z", "2015-01-19T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-martin-luther-king-holiday-schedule.xls"),
    ("2015-02-16", "Presidents' Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2015-02-16T18:00:00Z", "2015-02-16T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-presidents-day-holiday-schedule.xls"),
    ("2015-04-03", "Good Friday", "closed", "CME Globex closed", "2015-04-02T21:15:00Z", "2015-04-05T22:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-good-friday-holiday-schedule.xls"),
    ("2015-05-25", "Memorial Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2015-05-25T17:00:00Z", "2015-05-25T22:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-memorial-day-holiday-schedule.xls"),
    ("2015-07-03", "Independence Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2015-07-03T17:00:00Z", "2015-07-05T22:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-4th-of-july-holiday-schedule.xls"),
    ("2015-09-07", "Labor Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2015-09-07T17:00:00Z", "2015-09-07T22:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-labor-day-holiday-schedule.xls"),
    ("2015-11-26", "Thanksgiving Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2015-11-26T18:00:00Z", "2015-11-26T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-thanksgiving-holiday-schedule.xls"),
    ("2015-11-27", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2015-11-27T18:45:00Z", "2015-11-29T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-thanksgiving-holiday-schedule.xls"),
    ("2015-12-24", "Christmas", "early_close", "Early close 12:45 CT / 13:45 ET", "2015-12-24T18:45:00Z", "2015-12-24T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-christmas-holiday-schedule.xls"),
    ("2015-12-25", "Christmas", "closed", "CME Globex closed", "2015-12-24T22:00:00Z", "2015-12-27T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2015-christmas-holiday-schedule.xls"),
    ("2016-01-01", "New Year's Day", "closed", "CME Globex closed", "2015-12-31T22:00:00Z", "2016-01-03T23:00:00Z", "20160808150227/2015-holiday-calendars.zip!2016-new-years-holiday-schedule.xls"),
    ("2016-01-18", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2016-01-18T18:00:00Z", "2016-01-18T23:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-martin-luther-king-holiday-schedule.xls"),
    ("2016-02-15", "Presidents' Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2016-02-15T18:00:00Z", "2016-02-15T23:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-presidents-day-holiday-schedule.xls"),
    ("2016-03-25", "Good Friday", "closed", "CME Globex closed", "2016-03-24T21:00:00Z", "2016-03-27T22:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-good-friday-holiday-schedule.xls"),
    ("2016-05-30", "Memorial Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2016-05-30T17:00:00Z", "2016-05-30T22:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-memorial-day-holiday-schedule.xls"),
    ("2016-07-04", "Independence Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2016-07-04T17:00:00Z", "2016-07-04T22:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-4th-of-july-holiday-schedule.xls"),
    ("2016-09-05", "Labor Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2016-09-05T17:00:00Z", "2016-09-05T22:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-labor-day-holiday-schedule.xls"),
    ("2016-11-24", "Thanksgiving Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2016-11-24T18:00:00Z", "2016-11-24T23:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-thanksgiving-holiday-schedule.xls"),
    ("2016-11-25", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2016-11-25T18:45:00Z", "2016-11-27T23:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-thanksgiving-holiday-schedule.xls"),
    ("2016-12-26", "Christmas", "closed", "CME Globex closed", "2016-12-25T23:00:00Z", "2016-12-26T23:00:00Z", "20170628115819/2016-holiday-calendars.zip!2016-christmas-holiday-schedule.xls"),
    ("2017-01-02", "New Year's Day", "closed", "CME Globex closed", "2017-01-01T23:00:00Z", "2017-01-02T23:00:00Z", "20170628115819/2016-holiday-calendars.zip!2017-new-years-holiday-schedule.xls"),
    ("2017-01-16", "Martin Luther King Jr. Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2017-01-16T18:00:00Z", "2017-01-16T23:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-martin-luther-king-holiday-schedule.xls"),
    ("2017-02-20", "Presidents' Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2017-02-20T18:00:00Z", "2017-02-20T23:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-presidents-day-holiday-schedule.xls"),
    ("2017-04-14", "Good Friday", "closed", "CME Globex closed", "2017-04-13T21:00:00Z", "2017-04-16T22:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-good-friday-holiday-schedule.xls"),
    ("2017-05-29", "Memorial Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2017-05-29T17:00:00Z", "2017-05-29T22:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-memorial-day-holiday-schedule.xls"),
    ("2017-07-04", "Independence Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2017-07-04T17:00:00Z", "2017-07-04T22:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-4th-of-july-holiday-schedule.xls"),
    ("2017-09-04", "Labor Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2017-09-04T17:00:00Z", "2017-09-04T22:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-labor-day-holiday-schedule.xls"),
    ("2017-11-23", "Thanksgiving Day", "trading_halt", "Trading halt 12:00 CT / 13:00 ET", "2017-11-23T18:00:00Z", "2017-11-23T23:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-thanksgiving-holiday-schedule.xls"),
    ("2017-11-24", "Day after Thanksgiving", "early_close", "Early close 12:45 CT / 13:45 ET", "2017-11-24T18:45:00Z", "2017-11-26T23:00:00Z", "20210126094835/2017-holiday-calendars.zip!2017-thanksgiving-holiday-schedule.xls"),
)  # fmt: skip

#: the measured gaps no document explains: (first missing open minute, missing open minutes). They stay unsupported (fail closed)
UNDOCUMENTED_GAPS: Final[tuple[tuple[str, int], ...]] = (
    ("2010-07-05T22:31:00Z", 52),
    ("2010-08-12T22:00:00Z", 40),
    ("2010-12-31T20:00:00Z", 75),
    ("2012-12-25T23:00:00Z", 720),
    ("2013-04-11T23:11:00Z", 35),
    ("2013-12-25T23:00:00Z", 729),
    ("2013-12-31T21:01:00Z", 63),
    ("2014-06-01T22:00:00Z", 1262),
    ("2014-08-24T22:00:00Z", 242),
    ("2015-05-17T22:02:00Z", 38),
    ("2015-06-30T22:02:00Z", 167),
    ("2015-08-21T17:17:00Z", 40),
    ("2016-11-03T22:02:00Z", 48),
    ("2017-03-12T22:02:00Z", 63),
    ("2017-06-08T00:58:00Z", 49),
)


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def closures() -> list[tuple[datetime, datetime]]:
    """The documented closures (UTC, half-open)."""
    return [(_utc(e[4]), _utc(e[5])) for e in ENTRIES]
