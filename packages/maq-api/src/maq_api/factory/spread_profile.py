"""Strategy Factory SF-2C: the execution-spread profile of one broker server and account type.

Built from an MT5 tick export (Symbols -> Ticks -> Export) or a live quote log in the same format
(``tools/mt5/TechiSpreadLogger.mq5``), read **line by line** (never loaded whole): a week of gold
ticks is ~7 million lines, and the host command streams it from stdin into the api container.

Everything is in the broker **server clock** (the file's own clock): the buckets are the server
hours, plus two windows around the daily break measured from the data itself (the last tick before
and the first tick after each daily gap). Each quote is weighted by how long it stood (until the
next tick, at most ``GAP_SECONDS``; breaks and weekends are not counted). The hour statistics
exclude the window minutes, so a 20-minute rollover does not inflate the whole hour.

The profile is a frozen table (``profile_sha256``): the engine reads it as a cost assumption; it
is never a signal or a filter input. Nothing here writes anything.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

GAP_SECONDS = 300  # an older quote is not the current spread (break, weekend, outage)
DAILY_GAP_SECONDS = 1800  # a gap of 30 min .. 24 h on a weekday is the daily break
HEADER_KEYS = (b"<DATE>", b"<TIME>", b"<BID>", b"<ASK>")
EPOCH = datetime(1970, 1, 1)
MAX_MALFORMED_SHARE = 0.0  # any malformed row fails the profile (the file is machine-written)


class ProfileError(ValueError):
    pass


def _quantile(counter: Counter[int], p: float) -> int:
    total = sum(counter.values())
    acc, target = 0.0, p * total
    for key in sorted(counter):
        acc += counter[key]
        if acc >= target:
            return key
    return max(counter)


def _stats(counter: Counter[int]) -> dict[str, float] | None:
    """Time-weighted statistics of spreads in points (1/100 of the price unit for 2-digit gold)."""
    total = sum(counter.values())
    if not total:
        return None
    return {"minutes": round(total / 60_000, 1),
            "p50": _quantile(counter, 0.5) / 100, "p95": _quantile(counter, 0.95) / 100,
            "p99": _quantile(counter, 0.99) / 100, "max": max(counter) / 100,
            "mean": round(sum(k * v for k, v in counter.items()) / total / 100, 5)}  # fmt: skip


def _mode(values: list[int]) -> int | None:
    return Counter(values).most_common(1)[0][0] if values else None


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def build(lines: Iterable[bytes], *, pre_break_minutes: int, post_open_minutes: int,
          min_trading_days: int = 5, min_minutes_per_hour: int = 55,
          price_digits: int = 2) -> dict[str, Any]:  # fmt: skip
    """Stream an MT5 tick file (bytes lines, header first) into a profile with its checks."""
    scale = 10**price_digits
    sha = hashlib.sha256()
    it = iter(lines)
    try:
        header = next(it)
    except StopIteration:
        raise ProfileError("empty tick file") from None
    sha.update(header)
    cols = [c.strip() for c in header.strip().split(b"\t")]
    if not all(k in cols for k in HEADER_KEYS):
        raise ProfileError("tick columns must include <DATE> <TIME> <BID> <ASK> (MT5 tick format)")
    di, ti, bi, ai = (cols.index(k) for k in HEADER_KEYS)
    need = max(di, ti, bi, ai)

    rows = malformed = out_of_order = one_sided = nonpositive = negative = zero = 0
    bid = ask = None
    prev_ts: float | None = None
    state_ts: float | None = None
    state_minute = state_sp = 0
    by_minute: dict[int, Counter[int]] = defaultdict(
        Counter
    )  # minute of day -> spread -> milliseconds
    minutes_seen: dict[tuple[date, int], set[int]] = defaultdict(set)
    hours_seen: dict[date, set[int]] = defaultdict(set)
    closes: list[int] = []
    opens: list[int] = []
    first = last = None
    last_dt: datetime | None = None
    for raw in it:
        sha.update(raw)
        line = raw.rstrip(b"\r\n")
        if not line:
            continue
        rows += 1
        p = line.split(b"\t")
        try:
            if len(p) <= need:
                raise ValueError
            d, t = p[di], p[ti]
            if len(d) != 10 or d[4:5] != b"." or d[7:8] != b"." or t[2:3] != b":" or t[5:6] != b":":
                raise ValueError
            year, month, day = int(d[0:4]), int(d[5:7]), int(d[8:10])
            hour, minute, second = int(t[0:2]), int(t[3:5]), int(t[6:8])
            milli = int(t[9:12]) if len(t) > 9 else 0
            nb = float(p[bi]) if p[bi] else None
            na = float(p[ai]) if p[ai] else None
            dt = datetime(year, month, day, hour, minute, second, milli * 1000)
        except ValueError:
            malformed += 1
            continue
        ts = (dt - EPOCH).total_seconds()  # server-clock seconds, independent of the host zone
        if prev_ts is not None and ts < prev_ts:
            out_of_order += 1
            continue
        if nb is None and na is None:
            continue
        if nb is None or na is None:
            one_sided += 1
        bid = nb if nb is not None else bid
        ask = na if na is not None else ask
        if bid is None or ask is None:
            continue
        if bid <= 0 or ask <= 0:
            nonpositive += 1
            continue
        sp = round((ask - bid) * scale)
        negative += sp < 0
        zero += sp == 0
        if state_ts is not None:
            dur = ts - state_ts
            if 0 < dur <= GAP_SECONDS:
                by_minute[state_minute][state_sp] += round(dur * 1000)  # milliseconds
            elif (
                dur >= DAILY_GAP_SECONDS
                and last_dt is not None
                and dur < 86_400
                and dt.weekday() < 5
            ):
                closes.append(last_dt.hour * 60 + last_dt.minute + 1)  # first minute without ticks
                opens.append(dt.hour * 60 + dt.minute)
        state_ts, state_minute, state_sp = ts, hour * 60 + minute, sp
        prev_ts, last_dt = ts, dt
        first = first or dt
        last = dt
        minutes_seen[(dt.date(), hour)].add(minute)
        hours_seen[dt.date()].add(hour)

    if rows == 0 or first is None or last is None:
        raise ProfileError("no ticks with both bid and ask")
    close, open_ = _mode(closes), _mode(opens)
    pre = set(range(close - pre_break_minutes, close)) if close is not None else set()
    post = set(range(open_, open_ + post_open_minutes)) if open_ is not None else set()
    hour_counts: dict[int, Counter[int]] = defaultdict(Counter)
    pre_c: Counter[int] = Counter()
    post_c: Counter[int] = Counter()
    overall: Counter[int] = Counter()
    for minute, counter in by_minute.items():
        overall.update(counter)
        if minute in pre:
            pre_c.update(counter)
        elif minute in post:
            post_c.update(counter)
        else:
            hour_counts[minute // 60].update(counter)
    trading_days = sorted(
        d.isoformat() for d, hs in hours_seen.items() if d.weekday() < 5 and len(hs) >= 20
    )
    covered_days = {h: sum(1 for (d, hh), m in minutes_seen.items() if hh == h and d.weekday() < 5
                           and len(m) >= min_minutes_per_hour) for h in range(24)}  # fmt: skip
    open_hours = sorted({h for (_, h) in minutes_seen})
    hours = {f"{h:02d}": {**(_stats(hour_counts[h]) or {}), "covered_days": covered_days[h]}
             for h in open_hours if hour_counts[h]}  # fmt: skip
    # an hour with ticks is missing when too few weekdays cover it for min_minutes_per_hour
    missing = [f"{h:02d}" for h in open_hours if covered_days[h] < min_trading_days]
    profile = {
        "clock": "broker_server", "unit": "price", "statistic": "time_weighted",
        "break": {"close": _hhmm(close) if close is not None else None,
                  "open": _hhmm(open_) if open_ is not None else None,
                  "close_minute": close, "open_minute": open_},
        # window_minutes: the window's length; minutes (in the statistics): the time observed in it
        "windows": {"pre_break": {"window_minutes": pre_break_minutes, **(_stats(pre_c) or {})},
                    "post_open": {"window_minutes": post_open_minutes, **(_stats(post_c) or {})}},
        "hours": hours,
        "missing_hours": missing,
    }  # fmt: skip
    profile_sha = hashlib.sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    integrity = {"rows": rows, "malformed": malformed, "out_of_order": out_of_order,
                 "one_sided_rows": one_sided, "non_positive_price": nonpositive,
                 "negative_spread": negative, "zero_spread": zero,
                 "daily_breaks": len(closes)}  # fmt: skip
    problems = []
    if malformed > MAX_MALFORMED_SHARE * rows:
        problems.append(f"{malformed} malformed rows")
    if out_of_order:
        problems.append(f"{out_of_order} rows out of order")
    if negative:
        problems.append(f"{negative} negative spreads")
    if len(trading_days) < min_trading_days:
        problems.append(f"{len(trading_days)} trading days (needs {min_trading_days})")
    if missing:
        problems.append(f"hours without enough coverage: {', '.join(missing)}")
    if close is None or open_ is None:
        problems.append("no daily break observed")
    return {"sha256": sha.hexdigest(), "first": first.isoformat(sep=" "), "last": last.isoformat(sep=" "),
            "trading_days": trading_days, "integrity": integrity, "overall": _stats(overall),
            "profile": profile, "profile_sha256": profile_sha,
            "criteria": {"min_trading_days": min_trading_days, "min_minutes_per_hour": min_minutes_per_hour},
            "problems": problems, "complete": not problems}  # fmt: skip


def _quotes(lines: Iterable[bytes], scale: int) -> Iterable[tuple[int, int, int]]:
    """(server-clock milliseconds, bid points, spread points) of each quote, forward-filled."""
    it = iter(lines)
    header = next(it, b"")
    cols = [c.strip() for c in header.strip().split(b"\t")]
    if not all(k in cols for k in HEADER_KEYS):
        raise ProfileError("tick columns must include <DATE> <TIME> <BID> <ASK> (MT5 tick format)")
    di, ti, bi, ai = (cols.index(k) for k in HEADER_KEYS)
    bid = ask = None
    for raw in it:
        p = raw.rstrip(b"\r\n").split(b"\t")
        if len(p) <= max(di, ti, bi, ai):
            continue
        try:
            d, t = p[di], p[ti]
            dt = datetime(int(d[0:4]), int(d[5:7]), int(d[8:10]), int(t[0:2]), int(t[3:5]), int(t[6:8]),
                          (int(t[9:12]) if len(t) > 9 else 0) * 1000)  # fmt: skip
            bid = round(float(p[bi]) * scale) if p[bi] else bid
            ask = round(float(p[ai]) * scale) if p[ai] else ask
        except ValueError:
            continue
        if bid is not None and ask is not None:
            yield int((dt - EPOCH).total_seconds() * 1000), bid, ask - bid


def compare(
    live: Iterable[bytes], history: Iterable[bytes], *, price_digits: int = 2
) -> dict[str, Any]:
    """C-16 representativeness: the live quotes this account received (TechiSpreadLogger) against
    the tick history exported for the same period from the same terminal. A live quote matches when
    the history has a tick at the same millisecond with the same bid; for matches the spreads are
    compared. Equal spreads: the history is the account's executable price. A constant positive
    difference: the account type's markup, measured."""
    scale = 10**price_digits
    wanted: dict[int, tuple[int, int]] = {}
    for ms, bid, sp in _quotes(live, scale):
        wanted.setdefault(ms, (bid, sp))
    lo, hi = (min(wanted), max(wanted)) if wanted else (0, -1)
    diffs: Counter[int] = Counter()
    matched = 0
    for ms, bid, sp in _quotes(history, scale):
        if ms < lo or ms > hi:
            continue
        hit = wanted.get(ms)
        if hit is not None and hit[0] == bid:
            matched += 1
            diffs[hit[1] - sp] += 1
            del wanted[ms]
    live_n = matched + len(wanted)
    return {"live_quotes": live_n, "matched": matched,
            "matched_share": round(matched / live_n, 6) if live_n else 0.0,
            "spread_diff_points": dict(sorted(diffs.items())),
            "equal_spread_share": round(diffs.get(0, 0) / matched, 6) if matched else None,
            "median_diff": _quantile(diffs, 0.5) / scale if matched else None}  # fmt: skip


# --------------------------------------------------------------------------- measured markup (C-16)
MARKUP_MIN_JOINED = 10_000  # live quotes joined to the history
MARKUP_MIN_SHARE = 0.999  # the bid and the ask difference must be one constant value this often
MARKUP_MAX_AGE_MS = 2_000  # a history state older than this is not "the same moment"


def measure_markup(
    live: Iterable[bytes], history: Iterable[bytes], *, price_digits: int = 2
) -> dict[str, Any]:
    """The account type's markup, MEASURED: for every live quote (TechiSpreadLogger of the account)
    the history state at the same instant (forward-filled, at most 2 s old) of the same server;
    the bid and ask differences must each be one constant value (>= 99.9 % of >= 10 000 joined
    quotes). Operator decision 2026-11-24: IC Markets Standard = history bid - 0.05, ask + 0.05."""
    scale = 10**price_digits
    hist = list(_quotes(history, scale))  # (ms, bid points, spread points): the overlap is short
    times = [h[0] for h in hist]
    import bisect

    bid_d: Counter[int] = Counter()
    ask_d: Counter[int] = Counter()
    joined = 0
    for ms, bid, sp in _quotes(live, scale):
        i = bisect.bisect_right(times, ms) - 1
        if i < 0 or ms - times[i] > MARKUP_MAX_AGE_MS or ms > times[-1]:
            continue
        _, hb, hs = hist[i]
        joined += 1
        bid_d[bid - hb] += 1
        ask_d[(bid + sp) - (hb + hs)] += 1
    if not joined:
        raise ProfileError("the live log and the history do not overlap")
    (b, nb), (a, na) = bid_d.most_common(1)[0], ask_d.most_common(1)[0]
    result = {"joined": joined, "bid_adjust": b / scale, "ask_adjust": a / scale, "spread_adjust": (a - b) / scale,
              "bid_share": round(nb / joined, 6), "ask_share": round(na / joined, 6),
              "criteria": {"min_joined": MARKUP_MIN_JOINED, "min_share": MARKUP_MIN_SHARE,
                           "max_age_ms": MARKUP_MAX_AGE_MS}}  # fmt: skip
    problems = []
    if joined < MARKUP_MIN_JOINED:
        problems.append(f"{joined} joined quotes (needs {MARKUP_MIN_JOINED})")
    if nb / joined < MARKUP_MIN_SHARE or na / joined < MARKUP_MIN_SHARE:
        problems.append("the bid or ask difference is not one constant value")
    if a - b < 0:
        problems.append("the measured spread difference is negative")
    return {**result, "problems": problems, "constant": not problems}


def apply_markup(built: dict[str, Any], markup: dict[str, Any]) -> dict[str, Any]:
    """The account type's profile = the base profile with the measured spread difference added to
    every statistic (a constant markup shifts the whole distribution); the base stays in the
    record with its hash. Refuses a markup that is not constant."""
    if not markup.get("constant"):
        raise ProfileError(
            "the markup is not a measured constant: " + "; ".join(markup.get("problems", []))
        )
    add = float(markup["spread_adjust"])
    keys = ("p50", "p95", "p99", "max", "mean")

    def shifted(stats: dict[str, Any] | None) -> dict[str, Any] | None:
        if stats is None:
            return None
        return {
            k: (round(v + add, 5) if k in keys and isinstance(v, int | float) else v)
            for k, v in stats.items()
        }

    base = built["profile"]
    profile = {**base, "hours": {h: shifted(v) for h, v in base["hours"].items()},
               "windows": {w: shifted(v) for w, v in base["windows"].items()},
               "modeled": {"from_profile_sha256": built["profile_sha256"], "spread_adjust": add,
                           "bid_adjust": markup["bid_adjust"], "ask_adjust": markup["ask_adjust"]}}  # fmt: skip
    profile_sha = hashlib.sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {**built, "base_profile": base, "base_profile_sha256": built["profile_sha256"],
            "profile": profile, "profile_sha256": profile_sha, "overall": shifted(built["overall"]),
            "markup": markup}  # fmt: skip
