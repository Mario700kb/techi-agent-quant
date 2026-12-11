"""WS-C SYNTHETIC bar fixtures (tests only; never market data, never registered, never a cost or a price source).

Bars follow the ``xau-ny17-schedule/1`` trading schedule (Sunday 18:00 -> Friday 17:00 New York, daily break 17:00-18:00
New York) with a deterministic price path; MT5 exports are written on the broker server clock of a D-SF-9 rule.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.research.dataset_profile import in_schedule

FMT = "%Y.%m.%d %H:%M:%S"
RULE = "gmt2_gmt3_us_dst"


def schedule_times(
    start: datetime, n: int, minutes: int = 5, skip: Collection[int] = ()
) -> list[datetime]:
    """``n`` UTC bar times on the trading schedule from ``start``; ``skip`` = schedule slot numbers left missing."""
    out: list[datetime] = []
    t, slot = start, 0
    step = timedelta(minutes=minutes)
    while len(out) < n:
        if in_schedule(t):
            if slot not in skip:
                out.append(t)
            slot += 1
        t += step
    return out


def price_path(n: int, *, drift: float = 0.0, seed: int = 5, wave: float = 0.0, period: int = 288,
               noise: float = 0.6) -> list[tuple[float, float, float, float]]:  # fmt: skip
    """SYNTHETIC OHLC: a random walk with ``drift`` per bar plus an optional sine ``wave`` of ``period`` bars."""
    rng = random.Random(seed)
    out = []
    level = 2000.0
    for i in range(n):
        o = level
        level = level + drift + rng.uniform(-noise, noise)
        c = level + wave * math.sin(2 * math.pi * i / period)
        h, lo = max(o, c) + rng.uniform(0, 0.4), min(o, c) - rng.uniform(0, 0.4)
        out.append((round(o, 2), round(h, 2), round(lo, 2), round(c, 2)))
        level = c
    return out


def mt5_bytes(times_utc: list[datetime], *, rule: str = RULE, drift: float = 0.0, wave: float = 0.0,
              seed: int = 5, spread: int | Callable[[int], int] = 20, header_last: str | None = None,
              path: list[tuple[float, float, float, float]] | None = None) -> bytes:  # fmt: skip
    """A SYNTHETIC ``techi-mt5-export/1`` file (DEMO account, server clock of ``rule``)."""
    ohlc = path or price_path(len(times_utc), drift=drift, wave=wave, seed=seed)
    server = [tz.to_server(rule, t) for t in times_utc]
    head = ["# format=techi-mt5-export/1", "# company=Synthetic Broker", "# server=Synthetic-Demo",
            "# account_kind=demo", "# symbol=XAUUSD", "# timeframe=PERIOD_M5", "# digits=2", "# point=0.01",
            "# contract_size=100", "# tick_size=0.01", "# tick_value=1", "# server_minus_gmt_seconds_at_export=7200",
            "# time_basis=broker_server_time", f"# requested_from={server[0].strftime(FMT)}",
            f"# requested_to={header_last or server[-1].strftime(FMT)}", f"# first_bar={server[0].strftime(FMT)}",
            f"# last_bar={header_last or server[-1].strftime(FMT)}", "# exporter=synthetic-ws-c",
            ",".join(mt5_export.COLUMNS)]  # fmt: skip
    rows = []
    for i, (t, (o, h, lo, c)) in enumerate(zip(server, ohlc, strict=True)):
        s = spread(i) if callable(spread) else spread
        rows.append(f"{t.strftime(FMT)},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},10,{s},0,,,,")
    return ("\n".join(head + rows) + "\n").encode()


def thirdparty_bytes(times_utc: list[datetime], *, drift: float = 0.0, seed: int = 9) -> bytes:
    """SYNTHETIC ``techi-thirdparty-bars/1`` M1 bars (UTC by a named clock rule)."""
    ohlc = price_path(len(times_utc), drift=drift, seed=seed)
    head = {"format": "techi-thirdparty-bars/1", "source": "synthetic", "source_kind": "third_party",
            "source_sha256": "a" * 64, "partition": "synthetic", "symbol": "XAUUSD", "timeframe": "PERIOD_M1",
            "digits": "2", "point": "0.01", "time_basis": "utc_rule_normalized", "clock_rule": "synthetic-clock/1",
            "timezone_derivation": "synthetic-clock/1: synthetic", "excluded_duplicate_rows": "0",
            "price_basis": "bid (synthetic)", "requested_from": times_utc[0].strftime(FMT),
            "requested_to": times_utc[-1].strftime(FMT), "first_bar": times_utc[0].strftime(FMT),
            "last_bar": times_utc[-1].strftime(FMT), "rows": str(len(times_utc)), "exporter": "synthetic-ws-c"}  # fmt: skip
    lines = [f"# {k}={v}" for k, v in head.items()] + [",".join(mt5_export.COLUMNS)]
    for t, (o, h, lo, c) in zip(times_utc, ohlc, strict=True):
        lines.append(f"{t.strftime(FMT)},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},12,30,0,,,,")
    return ("\n".join(lines) + "\n").encode()


#: Monday 2024-03-04 00:00 UTC: inside the registered D span ``xauusd-factory-is`` (synthetic prices only)
D_START = datetime(2024, 3, 4, 0, 0, tzinfo=UTC)
