"""Scalping S0 (``SQ-XAU-S0-01``): passive measurement of the quotes the monitor already reads. OFF unless ``scalping_s0`` is active.

It samples the monitor's memory; it never asks the gateway for anything and never changes the poll rate. The monitor
polls about every 2 s, so this is a sample of quotes, NOT a tick stream: changes between two polls are unknown and no
number here may be read as tick coverage. Only aggregates are stored (one append-only record per hour), no price.

The acceptance limits below were fixed before the first sample was collected (v03.24.0) and are part of the protocol's
sha256. Passing them means technical readiness only; it says nothing about a trading edge.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

SCHEMA: Final = "techi-scalping-s0/1"
GAP_SECONDS: Final = 10.0
MAX_SAMPLES: Final = 4000  # one hour at about one sample per second
EXPERIMENT: Final = "SQ-XAU-S0-01"
MAX_TRADING_DAYS: Final = 30  # then the measurement stops by itself

# A holding time of 5 to 60 minutes and a stop of at least 5 spreads: the limits follow from that horizon.
LIMITS: Final[dict[str, float]] = {
    "complete_trading_days": 10,  # UTC weekdays with at least 18 recorded market hours
    "market_hours_per_complete_day": 18,
    "hours_within_limits_share": 0.95,
    "unavailable_share_max": 0.05,  # of the polls while the market session is open
    "poll_interval_p95_s": 5.0,
    "quote_age_p95_s": 5.0,
    "quote_interval_p95_s": 10.0,
    "gap_share_max": 0.02,  # intervals over 10 s between two distinct quotes
    "spread_p95_bps": 3.0,  # checked in the europe and overlap sessions
    "trigger_delay_p95_s": 5.0,  # from the quote's market time to the local decision
    "risk_check_p95_ms": 250.0,
    "shadow_tick_p95_ms": 500.0,
    "api_memory_max_mb": 1500.0,
}
PROTOCOL: Final[dict[str, Any]] = {
    "format": "techi-measurement-protocol/1", "key": EXPERIMENT, "instrument": "XAUUSD", "limits": LIMITS,
    "source": "quotes the monitor already reads (about every 2 s); no extra gateway request; not a tick stream",
    "fills": "only an observed executable quote can fill; a missing observation never does",
    "stored": "one aggregate per hour without prices", "stops_after_trading_days": MAX_TRADING_DAYS,
    "meaning": "technical readiness only",
}  # fmt: skip


def session_of(at: datetime) -> str:
    hour = at.astimezone(UTC).hour
    return "asia" if hour < 7 else "europe" if hour < 13 else "overlap" if hour < 17 else "evening"


def quantiles(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    ordered = sorted(values)
    return {"n": len(ordered), "p50": round(statistics.median(ordered), 4),
            "p95": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 4),
            "max": round(ordered[-1], 4)}  # fmt: skip


class Collector:
    """One UTC hour of samples in memory. ``sample`` returns the finished hour's record when the hour changes."""

    def __init__(self) -> None:
        self.hour: datetime | None = None
        self._reset()
        self._last_quote: datetime | None = None
        self._last_sample: datetime | None = None

    def _reset(self) -> None:
        self.polls = self.unavailable = self.unchanged = self.gaps = self.closed = 0
        self.intervals: list[float] = []
        self.ages: list[float] = []
        self.poll_steps: list[float] = []
        self.spreads: dict[str, list[float]] = defaultdict(list)

    def sample(self, now: datetime, bid: float | None, ask: float | None,
               quote_time: datetime | None,
               market_open: bool = True) -> tuple[datetime, dict[str, Any]] | None:  # fmt: skip
        hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        finished = None
        if self.hour is not None and hour != self.hour:
            finished = (self.hour, self.record())
            self._reset()
        self.hour = hour
        if not market_open:  # the daily break and the weekend are not missing observations
            self.closed += 1
            self._last_sample = self._last_quote = None
            return finished
        if self.polls >= MAX_SAMPLES:
            return finished
        self.polls += 1
        if self._last_sample is not None and now - self._last_sample < timedelta(minutes=10):
            self.poll_steps.append((now - self._last_sample).total_seconds())
        self._last_sample = now
        if not bid or not ask or ask < bid or quote_time is None:
            self.unavailable += 1
            return finished
        self.ages.append(max((now - quote_time).total_seconds(), 0.0))
        if quote_time == self._last_quote:
            self.unchanged += 1
            return finished
        if self._last_quote is not None and quote_time > self._last_quote:
            step = (quote_time - self._last_quote).total_seconds()
            self.intervals.append(step)
            self.gaps += step > GAP_SECONDS
        self._last_quote = quote_time
        self.spreads[session_of(now)].append((ask - bid) / ((ask + bid) / 2) * 10_000)
        return finished

    def record(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "polls": self.polls, "market_closed_polls": self.closed, "unavailable": self.unavailable, "unchanged": self.unchanged,
                "gaps_over_10s": self.gaps, "poll_interval_s": quantiles(self.poll_steps),
                "distinct_quote_interval_s": quantiles(self.intervals), "quote_age_s": quantiles(self.ages),
                "spread_bps_by_session": {k: quantiles(v) for k, v in sorted(self.spreads.items())},
                "coverage": "sampled quotes, not a tick stream"}  # fmt: skip


def with_load(record: dict[str, Any], durations: Mapping[str, Sequence[float]], memory_mb: float | None,
              disk_free_gb: float | None, plans_seen: int) -> dict[str, Any]:  # fmt: skip
    """The hour's record plus the local timing and resource use of the shadow engine."""
    return {**record, "trigger_delay_s": quantiles(list(durations.get("trigger_s", ()))),
            "risk_check_ms": quantiles(list(durations.get("risk_ms", ()))),
            "shadow_tick_ms": quantiles(list(durations.get("tick_ms", ()))),
            "api_memory_mb": memory_mb, "disk_free_gb": disk_free_gb, "new_plans": plans_seen}  # fmt: skip


def acceptance(hours: Sequence[tuple[datetime, Mapping[str, Any]]]) -> dict[str, Any]:
    """The recorded hours against the fixed limits. ``hours``: (UTC hour, record)."""

    def p95(record: Mapping[str, Any], name: str) -> float | None:
        value = (record.get(name) or {}).get("p95")
        return float(value) if value is not None else None

    market = [(at, r) for at, r in hours if r.get("polls")]
    by_day: dict[date, int] = defaultdict(int)
    for at, _ in market:
        if at.weekday() < 5:
            by_day[at.date()] += 1
    days = sum(n >= LIMITS["market_hours_per_complete_day"] for n in by_day.values())
    polls = sum(int(r["polls"]) for _, r in market)
    intervals = sum(int((r.get("distinct_quote_interval_s") or {}).get("n") or 0) for _, r in market)

    def share(name: str, limit: str) -> float | None:
        values = [v for v in (p95(r, name) for _, r in market) if v is not None]
        return round(sum(v <= LIMITS[limit] for v in values) / len(values), 4) if values else None

    spreads = [float(q["p95"]) for _, r in market for s, q in (r.get("spread_bps_by_session") or {}).items()
               if s in ("europe", "overlap") and q.get("p95") is not None]  # fmt: skip
    memory = [float(r["api_memory_mb"]) for _, r in market if r.get("api_memory_mb") is not None]
    need = LIMITS["hours_within_limits_share"]
    measured: dict[str, tuple[float | None, bool]] = {}

    def check(name: str, value: float | None, ok: bool) -> None:
        measured[name] = (value, value is not None and ok)

    check("complete_trading_days", float(days), days >= LIMITS["complete_trading_days"])
    unavailable = round(sum(int(r["unavailable"]) for _, r in market) / polls, 4) if polls else None
    check("unavailable_share", unavailable, (unavailable or 0) <= LIMITS["unavailable_share_max"])
    gaps = round(sum(int(r["gaps_over_10s"]) for _, r in market) / intervals, 4) if intervals else None
    check("gap_share", gaps, (gaps or 0) <= LIMITS["gap_share_max"])
    for label, name, limit in (
        ("poll_interval", "poll_interval_s", "poll_interval_p95_s"),
        ("quote_age", "quote_age_s", "quote_age_p95_s"),
        ("quote_interval", "distinct_quote_interval_s", "quote_interval_p95_s"),
        ("trigger_delay", "trigger_delay_s", "trigger_delay_p95_s"),
        ("risk_check", "risk_check_ms", "risk_check_p95_ms"),
        ("shadow_tick", "shadow_tick_ms", "shadow_tick_p95_ms"),
    ):
        value = share(name, limit)
        check(f"{label}_hours_within_limit", value, (value or 0) >= need)
    wide = round(sum(v <= LIMITS["spread_p95_bps"] for v in spreads) / len(spreads), 4) if spreads else None
    check("spread_hours_within_limit", wide, (wide or 0) >= need)
    check("api_memory_max_mb", max(memory) if memory else None, bool(memory) and max(memory) <= LIMITS["api_memory_max_mb"])
    enough = days >= LIMITS["complete_trading_days"]
    return {"complete_days": days, "hours": len(market), "status": "collecting" if not enough
            else "passed" if all(ok for _, ok in measured.values()) else "failed",
            "checks": [{"name": k, "value": v, "ok": ok} for k, (v, ok) in measured.items()]}  # fmt: skip
