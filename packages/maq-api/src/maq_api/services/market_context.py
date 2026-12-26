"""Market context for the Intraday analysis of gold: sessions, the trend on M15 / H1 / H4, the dollar, silver and the
scheduled US releases (``techi-market-context/2``, 2026-12-26; /1 did not name what the calendar leaves out).

Context only. It becomes the snapshot section ``market_context`` of XAUUSD runs while ``MAQ_API_MARKET_CONTEXT=1`` and changes
no entry rule, size, vote or limit. Without the setting nothing is read and the request stays byte for byte.

Every item names its ``source`` and its ``status``: ``ok``; ``stale`` (older than the newest it could be: the values are left
out); ``unavailable`` (not offered, not read, not covered). An item that is missing is said to be missing, never filled in, and
never stops a run. Only COMPLETED bars are read, through the read-only gateway of the same terminal and account.

The definitions are the existing ones: ``research.regimes`` (trend), ``features.crossasset`` (dollar proxy, silver),
``features.multiseries.align`` (a bar counts only once it closed), ``research.econ_calendar`` (releases, no values).
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_api.features import crossasset
from maq_api.features.multiseries import Series, align
from maq_api.research import econ_calendar, regimes
from maq_api.research.econ_calendar import NEW_YORK
from maq_api.services.freshness import holiday_closure, market_session
from maq_api.services.market import resolve_symbol
from maq_core.domain import Timeframe

SCHEMA: Final = "techi-market-context/2"
#: sections of earlier requests that hold the same trend, dollar and silver items
READABLE: Final = frozenset({"techi-market-context/1", SCHEMA})
INSTRUMENT: Final = "XAUUSD"
#: appended to ``analysis.ENTRY_RULES_EPOCH``: a request with this section is another request
EPOCH: Final = "market-context/2"
MINUTES: Final[Mapping[str, int]] = {"M15": 15, "H1": 60, "H4": 240}
TREND_BARS: Final = 200  # the EMA50 has settled and the ADX is defined
CROSS_BARS: Final = crossasset.WARMUP_DECISIONS + 6
#: all reads together; what is not there by then is unavailable. The terminal answers one question at a time: after a read slower than
#: ``SLOW_SECONDS`` that failed, nothing more is asked, so the context never queues in front of the analysis
READ_SECONDS: Final = 12.0
SLOW_SECONDS: Final = 2.0
#: the quote and the account again after the context; without an answer the first quote stays and the bars are left out
CONFIRM_SECONDS: Final = 5.0
#: local trading hours: they follow the clocks of each city
SESSIONS: Final = (("asia", ZoneInfo("Asia/Tokyo"), time(9), time(18)),
                   ("london", ZoneInfo("Europe/London"), time(8), time(16, 30)),
                   ("new_york", ZoneInfo("America/New_York"), time(8), time(17)))  # fmt: skip
EVENT_NAMES: Final[Mapping[str, str]] = {
    "CPI": "US consumer prices", "NFP": "US employment report", "FOMC": "Federal Reserve decision", "PPI": "US producer prices",
    "PCE": "US personal income and PCE prices", "GDP": "US gross domestic product", "RETAIL": "US retail sales"}  # fmt: skip
COVERS: Final = {
    "releases": list(EVENT_NAMES.values()),
    "not_covered": "every other release, speeches, unscheduled news, other countries, and US holidays with a shorter session",
    "reading": "an empty list means none of these releases, never that nothing is scheduled",
}
UPCOMING, HORIZON, RECENT = 4, timedelta(days=7), timedelta(hours=6)
NOTE: Final = (
    "Context only: it changes no entry rule. Read an item only when its status is ok; stale or unavailable means it is not known. "
    "trend describes completed bars. dollar is a proxy made of four currency pairs, not the DXY; changes cover the last 24 H1 bars. "
    "events is a schedule of seven US releases only (see covers): the system knows no result, forecast or reaction. The minutes count from the snapshot's timestamp."
)

Reads = dict[str, Any]


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="seconds")


def utc_text(when: datetime) -> str:
    """A stored time (without a zone it is UTC)."""
    return _iso(when if when.tzinfo else when.replace(tzinfo=UTC))


def _missing(reason: str, status: str = "unavailable", **more: Any) -> dict[str, Any]:
    return {"status": status, "reason": reason, **more}


# --------------------------------------------------------------------------- reads
async def read(broker: Any, available: Sequence[str], symbol_map: Mapping[str, str], symbol: str) -> Reads:
    """The completed bars of every series: ``bars[(name, timeframe)]`` and ``errors``. Never raises."""
    out: Reads = {"bars": {}, "errors": {}}
    wanted = [(INSTRUMENT, "M15", TREND_BARS), (INSTRUMENT, "H1", CROSS_BARS), (INSTRUMENT, "H4", TREND_BARS)]
    wanted += [(name, "H1", CROSS_BARS) for name in crossasset.REQUIRED_SYMBOLS]

    clock = asyncio.get_running_loop().time

    async def every() -> None:
        for name, timeframe, count in wanted:
            own = symbol if name == INSTRUMENT else resolve_symbol(name, list(available), dict(symbol_map))
            if own is None:
                out["errors"][(name, timeframe)] = "not offered by the broker"
                continue
            asked = clock()
            try:
                out["bars"][(name, timeframe)] = await broker.bars(own, Timeframe(timeframe), count)
            except Exception as error:
                out["errors"][(name, timeframe)] = f"not read ({type(error).__name__})"
                if clock() - asked > SLOW_SECONDS:
                    raise TimeoutError from error

    try:
        await asyncio.wait_for(every(), READ_SECONDS)
    except TimeoutError:
        for name, timeframe, _ in wanted:
            if (name, timeframe) not in out["bars"]:
                out["errors"].setdefault((name, timeframe), "not read in time")
    return out


# --------------------------------------------------------------------------- clock
def _closure(now: datetime) -> Any:
    """Gold opens on Sunday at 18:00 New York; ``market_session`` ends every weekend at 17:00, the hour of the currencies."""
    local = now.astimezone(NEW_YORK)
    if local.weekday() == 6 and local.hour == 17:
        now -= timedelta(hours=1)
        return replace(market_session(INSTRUMENT, now), opens_at=local.replace(hour=18, minute=0, second=0, microsecond=0).astimezone(UTC))
    session = market_session(INSTRUMENT, now)
    return session if session.reason == "weekend" else holiday_closure(INSTRUMENT, now) or session


def open_minutes(since: datetime, now: datetime, step: int = 15) -> int:
    """Minutes the gold market was open between two times, to ``step`` minutes."""
    count, at = 0, since + timedelta(minutes=step / 2)
    while at < now:
        count += _closure(at).state == "open"
        at += timedelta(minutes=step)
    return count * step


def sessions(now: datetime) -> dict[str, Any]:
    active, coming = {}, []
    for name, zone, opens, closes in SESSIONS:
        local = now.astimezone(zone)
        for ahead in range(6):
            day = local.date() + timedelta(days=ahead)
            start, end = (datetime.combine(day, t, zone).astimezone(UTC) for t in (opens, closes))
            if day.weekday() >= 5 or now >= end:
                continue
            if start <= now:
                active[name] = {"minutes_since_open": _minutes(now - start), "minutes_to_close": _minutes(end - now)}
                continue
            if _closure(start).state != "open":  # a holiday
                continue
            coming.append((start, name))
            break
    market = _closure(now)
    out: dict[str, Any] = {"status": "ok", "source": "clock of each city", "as_of": _iso(now),
                           "active": active if market.state == "open" else {}, "market": market.state}  # fmt: skip
    if coming:
        start, name = min(coming)
        out["next"] = {"session": name, "opens_in_minutes": _minutes(start - now)}
    if market.state == "open":
        out["market_closes"] = _next_close(now)
    else:
        out["closed_for"] = market.reason
    return out


def _minutes(span: timedelta) -> int:
    return int(span.total_seconds() // 60)


def _next_close(now: datetime) -> dict[str, Any] | None:
    """The next break of the market, found on the calendar in steps of 15 minutes."""
    at = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    for _ in range(4 * 26):
        at += timedelta(minutes=15)
        if (found := _closure(at)).state != "open":
            return {"in_minutes": _minutes(at - now), "for": found.reason}
    return None


# --------------------------------------------------------------------------- bars
def _rows(bars: Sequence[Any], minutes: int, now: datetime) -> list[Any]:
    """Completed bars only, in time order, whatever the reader handed over."""
    done = {b.time: b for b in bars if b.time + timedelta(minutes=minutes) <= now}
    return [done[t] for t in sorted(done)]


def _age(rows: Sequence[Any], minutes: int, now: datetime) -> tuple[datetime | None, str | None]:
    """When the newest bar closed, and why it is too old (None = it is the newest there can be; the next one has about seven minutes
    to arrive)."""
    if not rows:
        return None, "no completed bars"
    closed: datetime = rows[-1].time + timedelta(minutes=minutes)
    gone = open_minutes(closed, now)
    return closed, None if gone <= minutes else f"the market was open for {gone} minutes since the last bar"


def trend(rows: Sequence[Any], timeframe: str, now: datetime, error: str | None) -> dict[str, Any]:
    if error:
        return _missing(error)
    closed, old = _age(rows, MINUTES[timeframe], now)
    if closed is None:
        return _missing(str(old))
    if old:
        return _missing(old, "stale", as_of=_iso(closed))
    f = regimes.causal_features(regimes.Bars([b.time for b in rows], [b.open for b in rows], [b.high for b in rows],
                                             [b.low for b in rows], [b.close for b in rows]))  # fmt: skip
    state, slope, adx = f.trend_state[-1], f.ema_slope_atr[-1], f.adx[-1]
    if state == "warmup" or slope is None or adx is None:
        return _missing("not enough bars", as_of=_iso(closed))
    efficiency, percentile = f.efficiency[-1], f.volatility_percentile[-1]
    return {"status": "ok", "as_of": _iso(closed), "state": state, "ema50_slope_atr": round(slope, 2), "adx14": round(adx, 1),
            "efficiency_20": None if efficiency is None else round(efficiency, 2),
            "volatility": f.volatility_state[-1] if percentile is not None else None}  # fmt: skip


def cross(bars: Mapping[str, Sequence[Any]], errors: Mapping[str, str], now: datetime) -> dict[str, Any]:
    """The dollar proxy and silver at the last completed H1 bar of gold (``techi-features-crossasset/1``)."""
    gold = bars.get(INSTRUMENT) or []
    closed, old = _age(gold, 60, now)
    if closed is None or old:
        why = _missing(f"gold H1: {errors.get(INSTRUMENT) or old}", "stale" if closed else "unavailable")
        return {"dollar": why, "silver": dict(why)}
    decisions = [b.time + timedelta(hours=1) for b in gold]
    aligned: dict[str, Sequence[float | None]] = {}
    for name in crossasset.REQUIRED_SYMBOLS:
        rows = tuple((b.time, b.open, b.high, b.low, b.close) for b in bars.get(name) or [])
        aligned[name] = align(decisions, Series(name, 60, rows), max_staleness=timedelta(hours=1)) if rows else [None] * len(gold)
    last = {k: v[-1] for k, v in crossasset.compute(decisions, [b.close for b in gold], aligned).items()}

    def item(names: Sequence[str], key: str, values: Mapping[str, Any]) -> dict[str, Any]:
        gone = {n: errors.get(n) or "no completed bars" for n in names if not bars.get(n)}
        late = [n for n in names if n not in gone and bars[n][-1].time + timedelta(hours=1) < closed]
        if gone:
            return _missing("; ".join(f"{n}: {why}" for n, why in gone.items()))
        if late:
            return _missing(f"no bar at the last hour: {', '.join(late)}", "stale")
        if last[key] is None:
            return _missing("not enough bars")
        return {"status": "ok", "as_of": _iso(closed), **values}

    def percent(value: float | None) -> float | None:
        return None if value is None else round((math.exp(value) - 1) * 100, 3)

    def plain(value: float | None) -> float | None:
        return None if value is None else round(value, 2)

    dollar = item(crossasset.PROXY_SYMBOLS, "usd_ret_24", {
        "source": f"{crossasset.PROXY_FORMAT} from {', '.join(crossasset.PROXY_SYMBOLS)} H1",
        "change_24_bars_pct": percent(last["usd_ret_24"]), "change_in_usual_changes": plain(last["usd_ret_z"])})  # fmt: skip
    silver = item((crossasset.SILVER,), "xag_ret_24", {
        "source": "XAGUSD H1 of the same broker", "change_24_bars_pct": percent(last["xag_ret_24"]),
        "gold_minus_silver_pct": percent(last["xau_xag_rel_24"]), "correlation_120_bars": plain(last["xau_xag_corr_120"])})  # fmt: skip
    return {"dollar": dollar, "silver": silver}


# --------------------------------------------------------------------------- events
def events(now: datetime) -> dict[str, Any]:
    """The seven scheduled US releases around ``now``. Outside the covered dates: unavailable, never "none". The day is the trading
    day, which starts in the evening before (17:00 New York). ``covers`` says in every state what the list can hold."""
    try:
        calendar = econ_calendar.live()
    except (OSError, ValueError) as error:
        return _missing(f"the calendar cannot be read ({type(error).__name__})", covers=COVERS)
    day = (now.astimezone(NEW_YORK) + timedelta(hours=7)).date()
    about = {"source": "official release dates", "collected_at": calendar["collected_at"], "covers": COVERS}
    if not date.fromisoformat(calendar["covers_from"]) <= day < date.fromisoformat(calendar["covers_until"]):
        return _missing("the calendar does not cover this date", **about)
    checked = (day - date.fromisoformat(calendar["collected_at"])).days
    upcoming, recent = [], []
    for e in calendar["events"]:
        at = datetime.fromisoformat(e["utc"])
        row: dict[str, Any] = {"kind": e["kind"], "name": EVENT_NAMES[e["kind"]], "at": _iso(at)}
        if e["kind"] == "FOMC":  # the Fed confirms a date at the meeting before it
            row["tentative"] = True
        if now < at <= now + HORIZON:
            upcoming.append({**row, "in_minutes": _minutes(at - now)})
        elif now - RECENT <= at <= now:
            recent.append({**row, "minutes_ago": _minutes(now - at)})
    until = min(now + HORIZON, datetime.combine(date.fromisoformat(calendar["covers_until"]), time(), NEW_YORK))
    out = {"status": "ok", "as_of": _iso(now), **about, "covers_until": _iso(until), "upcoming": upcoming[:UPCOMING],
           "recent": recent}  # fmt: skip
    if checked > econ_calendar.LIVE_REVIEW_DAYS:
        out["warning"] = f"the dates were last compared with the agencies {checked} days ago and may have moved"
    return out


# --------------------------------------------------------------------------- the section
def _guard(make: Any, *args: Any) -> Any:
    """A fault of one item leaves that item out, never the run."""
    try:
        return make(*args)
    except Exception as error:
        return _missing(f"not computed ({type(error).__name__})")


def build(reads: Reads, now: datetime) -> dict[str, Any]:
    bars, errors = reads["bars"], reads["errors"]
    rows: dict[tuple[str, str], list[Any]] = {}
    errors = dict(errors)
    for (name, tf), b in bars.items():
        try:
            rows[(name, tf)] = _rows(b, MINUTES[tf], now)
        except Exception as error:
            rows[(name, tf)], errors[(name, tf)] = [], f"not readable ({type(error).__name__})"
    hourly = {name: b for (name, tf), b in rows.items() if tf == "H1"}
    both = _guard(cross, hourly, {name: why for (name, tf), why in errors.items() if tf == "H1"}, now)
    if "dollar" not in both:
        both = {"dollar": both, "silver": dict(both)}
    return {
        "schema": SCHEMA, "note": NOTE, "sessions": _guard(sessions, now),
        "trend": {tf: _guard(trend, rows.get((INSTRUMENT, tf), []), tf, now, errors.get((INSTRUMENT, tf))) for tf in MINUTES},
        **both, "events": _guard(events, now),
    }  # fmt: skip


def statuses(section: Mapping[str, Any]) -> dict[str, str]:
    """``item -> status``: what the provenance and the dashboard show at a glance."""
    out = {k: str(section[k]["status"]) for k in ("sessions", "dollar", "silver", "events")}
    return out | {f"trend_{tf}": str(v["status"]) for tf, v in section["trend"].items()}
