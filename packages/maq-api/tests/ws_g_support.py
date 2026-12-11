"""WS-G (2026-12-11) support for the end-to-end lifecycle acceptance test: SYNTHETIC data only, never financial evidence.

``pattern_export`` writes a SYNTHETIC MT5 M5 export (``techi-mt5-export/1``, server = UTC + 2 h) whose bars follow a
designed, deterministic M15 pattern: an impulse candle that breaks the 20-bar high, two continuation candles, a
shallow pullback and a flat stretch (and, every fifth cycle, a failed impulse). It exists so that a breakout candidate
trades the development stage's G5 sample with a genuine, positive edge through the REAL research engine and the REAL,
unaltered gates; the bars are invented and labelled ``source="synthetic"``. They prove nothing about a market.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from maq_api.factory import indicators, mt5_export
from research_engine import engine

SERVER = "ICMarketsSC-Demo"
OFFSET = timedelta(hours=2)  # broker server time = UTC + 2 h (registered with the fixed_+02 rule)
STEP = timedelta(minutes=5)
#: one M15 cycle: impulse (breaks the 20-bar high), two continuations, a pullback, a flat stretch (net +4 per cycle)
CYCLE = (4.0, 1.5, 1.5, -1.0, -1.0, -1.0, 0.0, 0.0, 0.0)
#: every fifth cycle the impulse fails (a losing breakout) and the price recovers partly (net +3)
FAILED = (4.0, -1.5, -1.5, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0)


def _open(utc: datetime) -> bool:
    return not any(a <= utc < b for a, b in engine._closed_intervals(utc, utc + STEP))


def pattern_export(first_utc: datetime, n: int, *, seed: int, start_price: float = 3600.0) -> bytes:
    """``n`` M5 bars on open-market minutes from ``first_utc`` (UTC), as a synthetic broker export (bid bars)."""
    rng = random.Random(seed)
    times: list[datetime] = []
    t = first_utc
    while len(times) < n:
        if _open(t):
            times.append(t)
        t += STEP
    opens, highs, lows, closes = [], [], [], []
    close, bucket, seq = start_price, None, -1
    for when in times:
        key = when.replace(minute=when.minute // 15 * 15)
        if key != bucket:
            bucket, seq = key, seq + 1
        cycle, pos = divmod(seq, len(CYCLE))
        move = (FAILED if cycle % 5 == 4 else CYCLE)[pos]
        o = close
        close = round(o + move / 3 + rng.uniform(-0.04, 0.04), 2)
        opens.append(o)
        closes.append(close)
        highs.append(round(max(o, close) + rng.uniform(0.0, 0.08), 2))
        lows.append(round(min(o, close) - rng.uniform(0.0, 0.08), 2))
    e20, e50 = indicators.ema(closes, 20), indicators.ema(closes, 50)
    r14, a14 = indicators.rsi(closes, 14), indicators.atr(highs, lows, closes, 14)
    first, last = (
        (times[0] + OFFSET).strftime("%Y.%m.%d %H:%M:%S"),
        (times[-1] + OFFSET).strftime("%Y.%m.%d %H:%M:%S"),
    )
    lines = ["# format=techi-mt5-export/1", "# company=Test Broker", f"# server={SERVER}", "# account_kind=demo",
             "# symbol=XAUUSD", "# timeframe=PERIOD_M5", "# digits=2", "# point=0.01", "# contract_size=100",
             "# tick_size=0.01", "# tick_value=1", "# volume_min=0.01", "# volume_step=0.01", "# currency_profit=USD",
             "# swap_mode=1", "# swap_long=-45.5", "# swap_short=12.25", "# swap_rollover3days=3",
             f"# server_minus_gmt_seconds_at_export={int(OFFSET.total_seconds())}",
             "# time_basis=broker_server_time", "# timezone_status=TIMEZONE_UNVERIFIED", f"# requested_from={first}",
             f"# requested_to={last}", f"# last_bar={last}", "# terminal_build=4755",
             "# exporter=TechiFactoryExport 1.00 (WS-G SYNTHETIC pattern, not market data)",
             ",".join(mt5_export.COLUMNS)]  # fmt: skip

    def f(v: float | None) -> str:
        return "" if v is None else f"{v:.8f}"

    for i, when in enumerate(times):
        server = (when + OFFSET).strftime("%Y.%m.%d %H:%M:%S")
        lines.append(f"{server},{opens[i]:.2f},{highs[i]:.2f},{lows[i]:.2f},{closes[i]:.2f},10,23,0,"
                     f"{f(e20[i])},{f(e50[i])},{f(r14[i])},{f(a14[i])}")  # fmt: skip
    return ("\n".join(lines) + "\n").encode()


def first_utc(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, tzinfo=UTC)


def summary(run: dict[str, Any]) -> dict[str, Any]:
    """The fields of one evaluated development run a test reads (diagnostic printing helper)."""
    keys = ("role", "scenario", "trades", "net", "gross", "benchmark_median", "benchmark_p95", "max_drawdown",
            "gates")  # fmt: skip
    return {k: run.get(k) for k in keys}
