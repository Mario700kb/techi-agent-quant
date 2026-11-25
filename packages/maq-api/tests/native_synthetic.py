"""SYNTHETIC broker data for the native-parity tests (never broker data, never written to ic-evidence).

One synthetic "minute history" of M5 bars on a broker server clock (rule ``gmt2_gmt3_us_dst``: Monday
01:00 .. Friday 23:55 server, the 00:00 server hour is the daily break) is the single source of:

* the registered-style M5 export (``techi-mt5-export/1``), from ``M5_START``;
* native M5 / M15 / H1 exports (``techi-mt5-export/2``) of the in-sample window plus a warm-up before it,
  built here by an independent server-clock aggregation, with "MT5" indicator values computed by the
  canonical engine on the WHOLE history (as a terminal computes from its own, longer history).

The window spans the 2024-03-10 US DST switch (00:00 UTC, market closed).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from maq_api.factory import indicators as ind
from maq_api.factory import market_research
from maq_api.factory import timezone as tz

RULE = "gmt2_gmt3_us_dst"
SERVER = "Synthetic-Demo"
HISTORY_START = datetime(2024, 1, 29)  # server clock: the synthetic terminal history begins here
M5_START = datetime(2024, 3, 4)  # the registered-style M5 export
M5_END = datetime(2024, 3, 30)
WARMUP_FROM = {
    "M5": datetime(2024, 2, 26),
    "M15": datetime(2024, 2, 19),
    "H1": datetime(2024, 1, 31),
}
MINUTES = {"M5": 5, "M15": 15, "H1": 60}
COLUMNS = ("time,open,high,low,close,tick_volume,spread_points,real_volume,"
           "mt5_ema20,mt5_ema50,mt5_rsi14,mt5_atr14")  # fmt: skip


@dataclass(frozen=True)
class Bar:
    server: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    spread: int


def _lcg(seed: int) -> Iterator[int]:
    state = seed
    while True:
        state = (state * 6364136223846793005 + 1442695040888963407) % 2**64
        yield state >> 33


def server_times(start: datetime, end: datetime) -> list[datetime]:
    """M5 server times Monday..Friday, 01:00..23:55 server (00:00 server = daily break)."""
    out, t = [], start
    while t < end:
        if t.weekday() < 5 and t.hour != 0:
            out.append(t)
        t += timedelta(minutes=5)
    return out


def history(drop: Callable[[datetime], bool] = lambda t: False, seed: int = 5) -> list[Bar]:
    """The synthetic M5 minute history (``drop``: server times that never traded, e.g. an early close)."""
    rnd = _lcg(seed)
    out: list[Bar] = []
    price = 2030.0
    for t in server_times(HISTORY_START, M5_END):
        o = price
        c = round(o + (next(rnd) % 201 - 100) / 100, 2)
        h = round(max(o, c) + (next(rnd) % 60) / 100, 2)
        lo = round(min(o, c) - (next(rnd) % 60) / 100, 2)
        price = c
        if drop(t):
            continue
        out.append(Bar(t, o, h, lo, c, 50 + next(rnd) % 400, 10 + next(rnd) % 30))
    return out


def aggregate_server(bars: Sequence[Bar], minutes: int) -> list[Bar]:
    """Independent server-clock aggregation (every partial bucket kept, as a terminal does)."""
    if minutes == 5:
        return list(bars)
    groups: dict[datetime, list[Bar]] = {}
    for b in bars:
        start = b.server.replace(minute=b.server.minute - b.server.minute % minutes) if minutes < 60 \
            else b.server.replace(minute=0)  # fmt: skip
        groups.setdefault(start, []).append(b)
    return [Bar(k, g[0].open, max(b.high for b in g), min(b.low for b in g), g[-1].close,
                sum(b.tick_volume for b in g), min(b.spread for b in g)) for k, g in sorted(groups.items())]  # fmt: skip


def m5_export(bars: Sequence[Bar]) -> bytes:
    """A ``techi-mt5-export/1`` file of the bars from ``M5_START`` (indicator columns: engine values)."""
    rows = [b for b in bars if b.server >= M5_START]
    close = [b.close for b in rows]
    values = _values(rows, close)
    lines = ["# format=techi-mt5-export/1", "# company=Synthetic Broker Ltd", f"# server={SERVER}",
             "# account_kind=demo", "# symbol=XAUUSD", "# timeframe=PERIOD_M5", "# digits=2",
             "# point=0.0100000000", "# contract_size=100.0000", "# tick_size=0.0100000000",
             "# tick_value=1.0000000000", "# server_minus_gmt_seconds_at_export=7200",
             "# time_basis=broker_server_time", "# timezone_status=TIMEZONE_UNVERIFIED",
             "# exporter=TechiFactoryExport 1.00", COLUMNS]  # fmt: skip
    lines += [_row(b, values, i) for i, b in enumerate(rows)]
    return ("\n".join(lines) + "\n").encode()


def _values(rows: Sequence[Bar], close: Sequence[float]) -> dict[str, list[float | None]]:
    high, low = [b.high for b in rows], [b.low for b in rows]
    return {"ema20": ind.ema(close, 20), "ema50": ind.ema(close, 50), "rsi14": ind.rsi(close, 14),
            "atr14": ind.atr(high, low, close, 14)}  # fmt: skip


def _f(v: float | None) -> str:
    return "" if v is None else f"{v:.8f}"


def _row(b: Bar, values: dict[str, list[float | None]], i: int) -> str:
    return (f"{b.server:%Y.%m.%d %H:%M:%S},{b.open:.2f},{b.high:.2f},{b.low:.2f},{b.close:.2f},{b.tick_volume},"
            f"{b.spread},0,{_f(values['ema20'][i])},{_f(values['ema50'][i])},{_f(values['rsi14'][i])},"
            f"{_f(values['atr14'][i])}")  # fmt: skip


def oos_from_server(bars: Sequence[Bar]) -> datetime:
    """Server time of the first out-of-sample M5 bar of ``m5_export(bars)`` (protocol split)."""
    rows = [b for b in bars if b.server >= M5_START]
    return rows[market_research.split(len(rows)).is_end].server


@dataclass(frozen=True)
class Native:
    bars: list[Bar]
    mt5: dict[str, list[float | None]]
    timeframe: str


def native_bars(bars: Sequence[Bar], timeframe: str, *, extra: int = 0) -> Native:
    """Native candles of ``timeframe`` from the warm-up start to the last candle ending at or before the
    out-of-sample start (``extra``: that many later candles, to test the out-of-sample refusal)."""
    minutes = MINUTES[timeframe]
    agg = aggregate_server(bars, minutes)
    mt5 = _values(agg, [b.close for b in agg])  # the "terminal" computes on its whole history
    oos = oos_from_server(bars)
    keep = [i for i, b in enumerate(agg) if b.server >= WARMUP_FROM[timeframe]
            and b.server + timedelta(minutes=minutes) <= oos]  # fmt: skip
    later = [i for i, b in enumerate(agg) if b.server + timedelta(minutes=minutes) > oos][:extra]
    idx = keep + later
    return Native(
        [agg[i] for i in idx], {k: [v[i] for i in idx] for k, v in mt5.items()}, timeframe
    )


def native_export(native: Native, *, server: str = SERVER, exported_server: str = "2026.11.23 17:46:35",
                  exported_gmt: str = "2026.11.23 15:46:35", offset: int = 7200, rows_header: int | None = None,
                  times: Sequence[datetime] | None = None) -> bytes:  # fmt: skip
    """A ``techi-mt5-export/2`` file (``times``: other server labels for the same candles)."""
    labels = list(times) if times is not None else [b.server for b in native.bars]
    bars = [replace(b, server=labels[i]) for i, b in enumerate(native.bars)]
    lines = ["# format=techi-mt5-export/2", "# company=Synthetic Broker Ltd", f"# server={server}",
             "# account_kind=demo", "# account_trade_mode=ACCOUNT_TRADE_MODE_DEMO", "# symbol=XAUUSD",
             f"# timeframe=PERIOD_{native.timeframe}", "# digits=2", "# point=0.0100000000",
             "# contract_size=100.0000", "# tick_size=0.0100000000", "# tick_value=1.0000000000",
             f"# exported_server_time={exported_server}", f"# exported_gmt={exported_gmt}",
             f"# server_minus_gmt_seconds_at_export={offset}", "# time_basis=broker_server_time",
             "# timezone_status=TIMEZONE_UNVERIFIED", "# requested_from=2024.01.31 00:00:00",
             "# requested_to=2024.03.20 00:00:00", f"# first_bar={bars[0].server:%Y.%m.%d %H:%M:%S}",
             f"# last_bar={bars[-1].server:%Y.%m.%d %H:%M:%S}",
             f"# rows={len(bars) if rows_header is None else rows_header}", "# forming_bar_excluded=true",
             "# exporter=TechiNativeExport 1.00 (SYNTHETIC TEST FIXTURE)", COLUMNS]  # fmt: skip
    lines += [_row(b, native.mt5, i) for i, b in enumerate(bars)]
    return ("\n".join(lines) + "\n").encode()


def utc_of(server: datetime) -> datetime:
    return tz.to_utc(RULE, server)


def fixed_plus2_labels(native: Native) -> list[datetime]:
    """The server labels a clock WITHOUT the DST switch would write (always UTC + 2 h)."""
    return [(utc_of(b.server) + timedelta(hours=2)).replace(tzinfo=None) for b in native.bars]


def as_utc(t: datetime) -> datetime:
    return t.replace(tzinfo=UTC)
