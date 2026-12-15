"""Scalping S0: passive measurement of the quotes the monitor already reads. OFF unless ``scalping_s0`` is active.

It samples the monitor's memory; it never asks the gateway for anything and never changes the poll rate. The monitor
polls about every 2 s, so this is a sample of quotes, NOT a tick stream: changes between two polls are unknown and no
number here may be read as tick coverage. Only aggregates are stored (one append-only record per hour), no price.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, Final

SCHEMA: Final = "techi-scalping-s0/1"
GAP_SECONDS: Final = 10.0
MAX_SAMPLES: Final = 4000  # one hour at about one sample per second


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
        self.polls = self.unavailable = self.unchanged = self.gaps = 0
        self.intervals: list[float] = []
        self.ages: list[float] = []
        self.poll_steps: list[float] = []
        self.spreads: dict[str, list[float]] = defaultdict(list)

    def sample(self, now: datetime, bid: float | None, ask: float | None,
               quote_time: datetime | None) -> tuple[datetime, dict[str, Any]] | None:  # fmt: skip
        hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        finished = None
        if self.hour is not None and hour != self.hour:
            finished = (self.hour, self.record())
            self._reset()
        self.hour = hour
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
        return {"schema": SCHEMA, "polls": self.polls, "unavailable": self.unavailable, "unchanged": self.unchanged,
                "gaps_over_10s": self.gaps, "poll_interval_s": quantiles(self.poll_steps),
                "distinct_quote_interval_s": quantiles(self.intervals), "quote_age_s": quantiles(self.ages),
                "spread_bps_by_session": {k: quantiles(v) for k, v in sorted(self.spreads.items())},
                "coverage": "sampled quotes, not a tick stream"}  # fmt: skip
