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
  came from (``manual``, ``auto``, ``auto_unverified``, ``server_rule``), and the skew of the
  most recent tick against the gateway's clock, with a suggested offset when
  ticks arrive from the future.
* v03.5.0: the offset is re-detected after every successful admin login (another account can be
  on another server, with another DST rule), not only at start-up. ``KNOWN_SERVER_RULES`` names
  the DST rule of the known DEMO servers (ICMarketsSC-Demo: US dates, MetaQuotes-Demo: EU dates;
  between the US and the EU switch, e.g. 2027-03-14 .. 2027-03-28, they differ by one hour). The
  rule's offset is reported next to the detected one (a mismatch is a warning) and is the
  fallback, flagged ``server_rule``, when ticks cannot prove the offset (a closed market).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

#: Liquid symbols whose last tick is a good clock while the market is open.
CLOCK_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")
AGREEMENT_SECONDS = 120
MAX_RESIDUAL_SECONDS = 300
SKEW_WARNING_SECONDS = 15 * 60
#: The DST rule of known DEMO trade servers (the same rule names as maq_api.factory.timezone).
KNOWN_SERVER_RULES = {
    "ICMarketsSC-Demo": "gmt2_gmt3_us_dst",
    "MetaQuotes-Demo": "gmt2_gmt3_eu_dst",
}


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7, weeks=n - 1)


def _last_sunday(year: int, month: int) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - 6) % 7)


def rule_offset_hours(rule: str, utc: datetime) -> float:
    """GMT+3 inside the rule's DST period, GMT+2 outside (switch at 00:00 UTC of the Sunday)."""
    if rule == "gmt2_gmt3_us_dst":
        start, end = _nth_sunday(utc.year, 3, 2), _nth_sunday(utc.year, 11, 1)
    elif rule == "gmt2_gmt3_eu_dst":
        start, end = _last_sunday(utc.year, 3), _last_sunday(utc.year, 10)
    else:
        raise ValueError(f"unknown DST rule {rule!r}")
    day = utc.astimezone(UTC).date()
    return 3.0 if start <= day < end else 2.0


def expected_offset_hours(server: str | None, utc: datetime) -> float | None:
    """The offset the known server's rule gives at ``utc`` (None: the server is not known)."""
    rule = KNOWN_SERVER_RULES.get(server or "")
    return rule_offset_hours(rule, utc) if rule else None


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
    server: str | None = None  # the trade server the offset was determined for
    detected_at: datetime | None = None
    trigger: str | None = None  # startup | admin_login
    detections: int = 0

    def calibrate(self, detected: float | None, why: str, *, trigger: str, server: str | None,
                  now: datetime | None = None) -> float | None:  # fmt: skip
        """Record a detection; the offset to apply, or None to keep the current one.

        A tick-proven offset wins. Without one, a known server's rule gives the offset (flagged
        ``server_rule``); otherwise the current offset stays and is flagged ``auto_unverified``
        (it may belong to the previous account's server)."""
        now = now or datetime.now(UTC)
        self.server, self.detected_at, self.trigger = server, now, trigger
        self.detections += 1
        self.last_skew_seconds = None  # the skew belonged to the previous offset
        if detected is not None:
            self.configured_offset_hours, self.source, self.detail = detected, "auto", why
            return detected
        expected = expected_offset_hours(server, now)
        if expected is not None:
            self.configured_offset_hours, self.source = expected, "server_rule"
            self.detail = (f"{why}; using the {KNOWN_SERVER_RULES[server or '']} rule of {server} "
                           "(not verified by ticks)")  # fmt: skip
            return expected
        self.source, self.detail = "auto_unverified", why
        return None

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

    def view(self, now: datetime | None = None) -> dict[str, Any]:
        suggestion = self.suggested_offset_hours()
        expected = expected_offset_hours(self.server, now or datetime.now(UTC))
        mismatch = expected is not None and expected != self.configured_offset_hours
        return {
            "server": self.server,
            "server_rule": KNOWN_SERVER_RULES.get(self.server or ""),
            "rule_offset_hours": expected,
            "rule_mismatch": mismatch,
            "detected_at": self.detected_at.isoformat() if self.detected_at else None,
            "detection_trigger": self.trigger,
            "detections": self.detections,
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
                else f"the offset UTC{self.configured_offset_hours:+g} differs from the "
                f"{KNOWN_SERVER_RULES.get(self.server or '')} rule of {self.server} "
                f"(UTC{expected:+g})"
                if mismatch and expected is not None
                else None
            ),
        }
