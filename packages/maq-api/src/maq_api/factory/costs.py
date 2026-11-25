"""Strategy Factory SF-1: the spread profile of an instrument from our own recorded quotes.

Input: ``market_snapshots`` (bid/ask read from the MT5 gateway every few seconds). A quote that
repeats the previous broker tick time (a closed market, a quiet second) is counted once, so a
weekend of frozen quotes does not look like thousands of samples. The profile is per UTC hour:
count, median, p75, p95 and max of ask - bid in price units. ``representative`` needs ticks
on at least five distinct weekdays; before that the profile is shown but marked as not
representative. Nothing here is a cost decision: SF-2 reads a stored profile by its id.

v03.4.8 (F-02): a profile is of ONE broker server. Only quotes whose recorded provenance
(``market_snapshots.broker_server``, migration 0013) is that server count; rows of unknown
provenance (NULL: recorded before 0013) and rows of other servers are excluded and only counted
(``excluded``). Without a server there is no profile. Profiles stored before v03.4.8 keep their
content and id (append-only); they carry no ``server`` and are of unknown provenance.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryCostProfile, MarketSnapshot
from maq_api.market_provenance import server_clause

SOURCE = "mt5-gateway"
MIN_WEEKDAYS = 5


def _q(values: list[float], k: int) -> float:
    """The k-th 20-quantile (k=19 -> p95); exact for small samples."""
    if len(values) < 2:
        return values[0]
    return statistics.quantiles(values, n=20, method="inclusive")[k - 1]


def _stats(values: list[float]) -> dict[str, float | int]:
    return {"n": len(values), "median": round(statistics.median(values), 6),
            "p75": round(statistics.quantiles(values, n=4, method="inclusive")[2] if len(values) > 1
                         else values[0], 6),
            "p95": round(_q(values, 19), 6), "max": round(max(values), 6)}  # fmt: skip


def _window(query: Any, instrument: str, since: datetime | None,
            until: datetime | None) -> Any:  # fmt: skip
    query = query.where(MarketSnapshot.instrument == instrument, MarketSnapshot.source == SOURCE)
    if since is not None:
        query = query.where(MarketSnapshot.observed_at >= since)
    if until is not None:
        query = query.where(MarketSnapshot.observed_at <= until)
    return query


def profile(session: Session, instrument: str, since: datetime | None = None,
            until: datetime | None = None, *, server: str | None) -> dict[str, Any]:  # fmt: skip
    """The spread profile of ``instrument`` on broker ``server`` (read only)."""
    # the window uses observed_at (index ix_snapshots_instrument_server_observed); a frozen quote
    # repeats its broker tick time in observation order and counts once
    query = _window(select(MarketSnapshot.quote_time, MarketSnapshot.bid, MarketSnapshot.ask),
                    instrument, since, until)  # fmt: skip
    query = query.where(server_clause(server)).order_by(MarketSnapshot.observed_at,
                                                        MarketSnapshot.id)  # fmt: skip
    counts = dict(session.execute(_window(
        select(MarketSnapshot.broker_server, func.count()), instrument, since, until)
        .group_by(MarketSnapshot.broker_server)).all())  # fmt: skip
    excluded = {"unknown_provenance": int(counts.get(None, 0)),
                "other_servers": sum(int(n) for k, n in counts.items()
                                     if k is not None and k != server)}  # fmt: skip
    by_hour: dict[int, list[float]] = defaultdict(list)
    seen_time = None
    days: set[str] = set()
    weekdays: set[int] = set()
    first = last = None
    rows = repeats = invalid = 0
    for quote_time, bid, ask in session.execute(query):
        rows += 1
        if quote_time == seen_time:
            repeats += 1
            continue
        seen_time = quote_time
        if bid is None or ask is None or ask < bid or bid <= 0:
            invalid += 1
            continue
        by_hour[quote_time.hour].append(ask - bid)
        days.add(quote_time.date().isoformat())
        weekdays.add(quote_time.weekday())
        first = first or quote_time
        last = quote_time
    values = [v for vs in by_hour.values() for v in vs]
    trading_weekdays = sorted(d for d in weekdays if d < 5)
    return {
        "instrument": instrument, "source": SOURCE, "unit": "price (ask - bid)",
        "server": server, "provenance": "market_snapshots.broker_server", "excluded": excluded,
        "window_start": first.isoformat() if first else None,
        "window_end": last.isoformat() if last else None,
        "rows_read": rows, "repeated_ticks": repeats, "invalid": invalid, "samples": len(values),
        "days": len(days), "weekdays": trading_weekdays,
        "representative": len(trading_weekdays) >= MIN_WEEKDAYS,
        "overall": _stats(values) if values else None,
        "by_hour": {f"{h:02d}": _stats(vs) for h, vs in sorted(by_hour.items())},
    }  # fmt: skip


def store(session: Session, instrument: str, operator: str | None,
          since: datetime | None = None, *, server: str | None) -> FactoryCostProfile:  # fmt: skip
    """Store the current profile of ``server``; the id is the SHA-256 of its content."""
    if not server:
        raise ValueError("no broker server: activate a DEMO account or name the server")
    data = profile(session, instrument, since=since, server=server)
    if not data["samples"]:
        raise ValueError(f"no recorded quotes of server {server!r} for {instrument}")
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    existing = session.get(FactoryCostProfile, digest)
    if existing is not None:
        return existing
    row = FactoryCostProfile(
        id=digest, instrument=instrument, source=SOURCE,
        window_start=datetime.fromisoformat(data["window_start"]),
        window_end=datetime.fromisoformat(data["window_end"]),
        samples=data["samples"], profile=data, created_by=operator,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row


def stored(session: Session, instrument: str | None = None) -> list[dict[str, Any]]:
    query = select(FactoryCostProfile).order_by(FactoryCostProfile.created_at.desc()).limit(50)
    if instrument:
        query = query.where(FactoryCostProfile.instrument == instrument)
    return [{"id": r.id, "instrument": r.instrument, "window_start": r.window_start.isoformat(),
             "window_end": r.window_end.isoformat(), "samples": r.samples,
             "representative": bool((r.profile or {}).get("representative")),
             "server": (r.profile or {}).get("server"),  # None: stored before v03.4.8 (unknown)
             "median": ((r.profile or {}).get("overall") or {}).get("median"),
             "created_at": r.created_at.isoformat(), "created_by": r.created_by}
            for r in session.scalars(query)]  # fmt: skip
