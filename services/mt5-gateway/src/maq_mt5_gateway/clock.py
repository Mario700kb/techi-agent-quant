"""The trade server's UTC offset: configured, detected, and checked against live ticks.

MetaTrader 5 reports every time in the trade server's zone as if it were UTC
(MetaQuotes-Demo and most FX brokers run on UTC+2 in winter, UTC+3 in
summer). The adapter subtracts the configured offset. A wrong offset makes
quotes look hours old or, worse, hours *in the future* -- the dashboard
classifies those as UNAVAILABLE rather than fresh, and this module explains
why:

* ``estimate_offset`` derives the offset from raw tick times of liquid
  symbols. It only answers when at least two symbols agree and the result is
  a whole half hour; on a weekend (no recent ticks) it returns None.
* ``ServerClock`` is served in ``/status``: the configured offset, where it
  came from (``manual``, ``auto``, ``auto_unverified``), and the skew of the
  most recent tick against the gateway's clock, with a suggested offset when
  ticks arrive from the future.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

#: Liquid symbols whose last tick is a good clock while the market is open.
CLOCK_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")
AGREEMENT_SECONDS = 120
MAX_RESIDUAL_SECONDS = 300
SKEW_WARNING_SECONDS = 15 * 60


def estimate_offset(raw_times: list[datetime], now: datetime) -> tuple[float | None, str]:
    """Offset in hours (half-hour steps) from raw (server-zone) tick times, or None and why."""
    if len(raw_times) < 2:
        return None, "fewer than two symbols had a tick"
    newest = sorted(raw_times, reverse=True)
    if (newest[0] - newest[1]).total_seconds() > AGREEMENT_SECONDS:
        return None, "the most recent ticks of different symbols disagree (quiet or closed market)"
    diff = (newest[0] - now).total_seconds()
    hours = round(diff / 1800) / 2
    if abs(hours) > 14:
        return None, "no recent ticks (market closed?); cannot infer the server offset"
    residual = diff - hours * 3600
    if abs(residual) > MAX_RESIDUAL_SECONDS:
        return None, f"latest tick is {residual:+.0f}s off a half-hour boundary (market quiet?)"
    return hours, f"from {len(raw_times)} symbol(s); residual {residual:+.0f}s"


@dataclass
class ServerClock:
    configured_offset_hours: float = 0.0
    source: str = "manual"  # manual | auto | auto_unverified
    detail: str | None = None
    last_skew_seconds: float | None = None
    last_symbol: str | None = None
    observed_at: datetime | None = None

    def observe(self, symbol: str, tick_time: datetime, now: datetime | None = None) -> None:
        """Record a served tick: its (offset-corrected) time minus the gateway's clock."""
        now = now or datetime.now(UTC)
        skew = (tick_time - now).total_seconds()
        self.last_skew_seconds, self.last_symbol, self.observed_at = skew, symbol, now

    def suggested_offset_hours(self) -> float | None:
        """A corrected offset when ticks arrive from the future (a sure sign of a wrong offset)."""
        skew = self.last_skew_seconds
        if skew is None or skew < SKEW_WARNING_SECONDS:
            return None
        return self.configured_offset_hours + round(skew / 1800) / 2

    def view(self) -> dict[str, Any]:
        suggestion = self.suggested_offset_hours()
        return {
            "configured_offset_hours": self.configured_offset_hours,
            "offset_source": self.source,
            "detail": self.detail,
            "last_tick_skew_seconds": (
                round(self.last_skew_seconds, 1) if self.last_skew_seconds is not None else None
            ),
            "last_tick_symbol": self.last_symbol,
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
            "suggested_offset_hours": suggestion,
            "warning": (
                f"ticks arrive {self.last_skew_seconds:.0f}s in the future: the server offset "
                f"looks wrong; restart with --server-offset-hours {suggestion:g}"
                if suggestion is not None and self.last_skew_seconds is not None
                else None
            ),
        }
