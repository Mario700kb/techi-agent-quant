"""Python reference simulation of the native research interpreter (techi-spec-interpreter/1, TechiSpecResearchEA).

It mirrors the MQL5 code structure, not the research engine's: incremental indicator series that start at the first
loaded bar (``Series.mqh``), the warm-up block, the per-new-bar procedure of ``Interpreter.mqh`` (append the closed bar
t, decide at t only when no position was open at the end of t, roll the UTC day, time exit, entry at the open of
t + 1) and the tester's exits during the bar. The tester is modelled at bar level with ``fills``:

* ``"engine"``: the research engine's bar conventions (stop first inside a bar, a target crossed by a gap fills at the
  target, the position open at the end closes at the last close) - used to prove the state machine equals
  ``research_engine.engine.run`` trade for trade;
* ``"tester"``: the documented native differences that a bar model can show (a target crossed by a gap fills at the
  first price, the bar open; the position open at the end is closed by the tester, ``end_of_test``).

Test helper only (synthetic bars); it never claims what a real Strategy Tester run produces.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from maq_api.factory.spec import PRICE_FIELDS, Scaled, StrategySpec

DAY = 86_400


class Series:
    """``Series.mqh``: closed bars and incremental indicator values from the first loaded bar."""

    def __init__(self, spec: StrategySpec) -> None:
        self.spec = spec
        self.o: list[float] = []
        self.h: list[float] = []
        self.l: list[float] = []
        self.c: list[float] = []
        self.tr: list[float | None] = []
        self.v: dict[str, list[float | None]] = {k: [] for k in spec.indicators}
        self.state: dict[str, dict[str, float]] = {k: {"ema": 0.0, "gain": 0.0, "loss": 0.0, "sum": 0.0, "cnt": 0}
                                                   for k in spec.indicators}  # fmt: skip
        self.order = self._order()
        self.ready = max(self._ready(k) for k in spec.indicators)

    def _order(self) -> list[str]:
        out: list[str] = []
        while len(out) < len(self.spec.indicators):
            for name, ind in self.spec.indicators.items():
                src = (
                    ind.source if ind.kind != "atr" and ind.source in self.spec.indicators else None
                )
                if name not in out and (src is None or src in out):
                    out.append(name)
        return out

    def _ready(self, name: str) -> int:
        ind = self.spec.indicators[name]
        if ind.kind == "atr":
            return ind.period
        if ind.source in self.spec.indicators:
            return self._ready(ind.source) + ind.period - 1
        base = {"ema": 10 * ind.period - 1, "rsi": 10 * ind.period}.get(ind.kind, ind.period - 1)
        return base + (1 if ind.exclude_current else 0)

    def price(self, field_name: str) -> list[float]:
        return {"open": self.o, "high": self.h, "low": self.l, "close": self.c}[field_name]

    def append(self, o: float, h: float, l: float, c: float) -> None:  # noqa: E741
        t = len(self.c)
        self.o.append(o)
        self.h.append(h)
        self.l.append(l)
        self.c.append(c)
        if t >= 1:
            prev = self.c[t - 1]
            tr = h - l
            up, down = abs(h - prev), abs(l - prev)
            tr = up if up > tr else tr
            tr = down if down > tr else tr
            self.tr.append(tr)
        else:
            self.tr.append(None)
        for name in self.order:
            self.v[name].append(self._step(name, t))

    def _sma(self, name: str, source: list[float | None], n: int, t: int) -> float | None:
        st = self.state[name]
        if source[t] is not None:
            st["sum"] += source[t]  # type: ignore[operator]
            st["cnt"] += 1
        if t >= n and source[t - n] is not None:
            st["sum"] -= source[t - n]  # type: ignore[operator]
            st["cnt"] -= 1
        return st["sum"] / n if t >= n - 1 and st["cnt"] == n else None

    def _step(self, name: str, t: int) -> float | None:
        ind = self.spec.indicators[name]
        n, st = ind.period, self.state[name]
        if ind.kind == "atr":
            return self._sma(name, self.tr, n, t)
        if ind.source in self.spec.indicators:
            return self._sma(name, self.v[ind.source], n, t)
        x = self.price(ind.source)
        if ind.kind == "sma":
            return self._sma(name, list(x), n, t)
        if ind.kind == "ema":
            if t < n - 1:
                return None
            if t == n - 1:
                current = 0.0
                for j in range(n):
                    current += x[j]
                st["ema"] = current / n
            else:
                alpha = 2.0 / (n + 1.0)
                st["ema"] = alpha * x[t] + (1.0 - alpha) * st["ema"]
            return st["ema"]
        if ind.kind == "rsi":
            if t < n:
                return None
            if t == n:
                gains = losses = 0.0
                for j in range(1, n + 1):
                    gains += max(x[j] - x[j - 1], 0.0)
                    losses += max(x[j - 1] - x[j], 0.0)
                st["gain"], st["loss"] = gains / n, losses / n
            else:
                change = x[t] - x[t - 1]
                st["gain"] = (st["gain"] * (n - 1) + max(change, 0.0)) / n
                st["loss"] = (st["loss"] * (n - 1) + max(-change, 0.0)) / n
            if st["loss"] == 0.0:
                return 50.0 if st["gain"] == 0.0 else 100.0
            return 100.0 - 100.0 / (1.0 + st["gain"] / st["loss"])
        end = t - (1 if ind.exclude_current else 0)
        start = end - n + 1
        if start < 0:
            return None
        window = x[start : end + 1]
        return max(window) if ind.kind == "highest" else min(window)

    def operand(self, value: Any, t: int) -> float | None:
        if value is None:
            return None
        if isinstance(value, Scaled):
            base = self.operand(value.of, t)
            return None if base is None else value.factor * base
        if isinstance(value, float | int):
            return float(value)
        if value in PRICE_FIELDS:
            return self.price(value)[t]
        return self.v[value][t]

    def signal(self, t: int) -> int:
        for entry in self.spec.entries:
            ok = True
            for cond in entry.all:
                left = self.operand(cond.left, t)
                if left is None:
                    ok = False
                elif cond.op == "between":
                    assert cond.low is not None and cond.high is not None
                    ok = (
                        cond.low <= left <= cond.high
                        if cond.bounds == "inclusive"
                        else cond.low < left < cond.high
                    )
                else:
                    right = self.operand(cond.right, t)
                    ok = right is not None and {"gt": left > right, "lt": left < right, "ge": left >= right,
                                                "le": left <= right}[cond.op]  # fmt: skip
                if not ok:
                    break
            if ok:
                return 1 if entry.side == "buy" else -1
        return 0


@dataclass
class RefTrade:
    side: str
    signal_index: int
    entry_index: int
    entry_price: float
    volume: float
    stop: float
    target: float | None
    exit_index: int | None = None
    exit_price: float | None = None
    reason: str | None = None
    net: float = 0.0


@dataclass
class RefResult:
    trades: list[RefTrade]
    skipped: dict[str, int] = field(default_factory=dict)
    signals: int = 0


def _weekday(utc: int) -> int:  # Python weekday of a UTC epoch second: Monday = 0
    return (utc // DAY + 3) % 7


class Trailing:
    """``Trailing.mqh``: index-based trailing bar-spread statistics (sorted per UTC hour and overall)."""

    def __init__(self, utc: list[int], spread: list[float], days: int) -> None:
        self.utc, self.spread, self.window = utc, spread, days * DAY
        self.hour: list[list[float]] = [[] for _ in range(24)]
        self.all: list[float] = []
        self.head = self.added = 0

    def add(self, i: int) -> None:
        if i != self.added:
            return
        bisect.insort(self.hour[(self.utc[i] % DAY) // 3600], self.spread[i])
        bisect.insort(self.all, self.spread[i])
        self.added = i + 1

    def advance(self, now: int) -> None:
        while self.head < self.added and self.utc[self.head] < now - self.window:
            h = self.hour[(self.utc[self.head] % DAY) // 3600]
            del h[bisect.bisect_left(h, self.spread[self.head])]
            del self.all[bisect.bisect_left(self.all, self.spread[self.head])]
            self.head += 1

    def p95(self, hour: int) -> float | None:
        values = self.hour[hour]
        if not values:
            return None
        return values[min(len(values) - 1, max(0, math.ceil(0.95 * len(values)) - 1))]

    @staticmethod
    def _median(values: list[float]) -> float:
        n = len(values)
        return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2

    def rollover(self, hour: int, multiple: float) -> bool | None:
        if not self.hour[hour] or not self.all:
            return None
        return self._median(self.hour[hour]) > multiple * self._median(self.all)


def _ny_offset(utc: int) -> int:
    """``TsrNewYorkOffset``: EDT from the second Sunday of March 07:00 UTC to the first Sunday of November 06:00 UTC."""
    year = datetime.fromtimestamp(utc, UTC).year

    def nth_sunday(month: int, n: int) -> int:
        first = datetime(year, month, 1, tzinfo=UTC)
        return int(first.timestamp()) + ((6 - first.weekday()) % 7) * DAY + (n - 1) * 7 * DAY

    return (
        -4 * 3600
        if nth_sunday(3, 2) + 7 * 3600 <= utc < nth_sunday(11, 1) + 6 * 3600
        else -5 * 3600
    )


def run(spec: StrategySpec, bars: Sequence[Any], *, tick_size: float, tick_value: float, volume_min: float,
        volume_step: float, warmup: int, first: int = 0, commission_per_lot: float = 0.0,
        balance: float = 10_000.0, fills: str = "engine", fill_spread: Callable[[int], float] | None = None,
        session: tuple[str, int, int] | None = None, timezone_rule: str = "") -> RefResult:  # fmt: skip
    """Bars ``first .. first + warmup - 1`` are the warm-up (series seeded at ``first``); the test starts at bar
    ``first + warmup`` (its first tick: no decision). ``bars`` carry UTC ``time`` (aware), OHLC (bid) and ``spread``."""
    utc = [int(b.time.timestamp()) for b in bars]
    step = {"M5": 300, "M15": 900, "H1": 3600}[spec.timeframe]
    s = Series(spec)
    vpp = tick_value / tick_size
    risk, ex, filters = spec.risk, spec.exits, spec.filters
    weekend = None if filters is None else filters.weekend_close_buffer_minutes
    rollover = None if filters is None else filters.rollover
    gate = None if filters is None else filters.spread_gate
    stats = spec.costs.spread_statistics
    trailing = Trailing(utc, [b.spread for b in bars], stats.trailing_days if stats else 28)
    trailing.head = trailing.added = first
    friday_close: int | None = None

    def fspread(
        i: int,
    ) -> float:  # the spread a fill / exit-side price pays (the tester's own, natively)
        return bars[i].spread if fill_spread is None else fill_spread(i)

    def session_block(at: int) -> bool:
        from maq_api.factory import timezone as tz

        assert session is not None and rollover is not None
        clock, close_minute, open_minute = session
        if clock == "server":
            server = tz.to_server(timezone_rule, datetime.fromtimestamp(at, UTC))
            minute = server.hour * 60 + server.minute
            return (
                close_minute - rollover.before_break_minutes <= minute
                or minute < open_minute + rollover.after_open_minutes
            )  # type: ignore[union-attr]
        minute = ((at + _ny_offset(at)) % DAY) // 60
        return (
            close_minute - rollover.before_break_minutes
            <= minute
            < open_minute + rollover.after_open_minutes
        )  # type: ignore[union-attr]

    def filters_block(t: int, i: int) -> str:
        hour = (utc[i] % DAY) // 3600
        if rollover is not None and rollover.rule == "server_session_window":
            if session_block(utc[i]):
                return "rollover_window"
        elif rollover is not None:
            roll = trailing.rollover(hour, rollover.multiple)  # type: ignore[union-attr]
            if roll is None:
                return "no_spread_statistics"
            if roll:
                return "rollover_hour"
        if weekend is not None and _weekday(utc[i]) == 4:
            if friday_close is None:
                return "weekend_close_unknown"
            if utc[i] >= (utc[i] // DAY) * DAY + friday_close - weekend * 60:
                return "weekend_buffer"
        if gate is not None:
            p95 = trailing.p95(hour)
            if p95 is None:
                return "no_spread_statistics"
            if bars[i - 1].spread > p95:
                return "spread_gate"
        return ""

    skipped: dict[str, int] = {}
    trades: list[RefTrade] = []
    pos: RefTrade | None = None
    last_tick_pos = False
    cooldown_until = -1
    day, day_start, day_realised, day_entries = -1, balance, 0.0, 0
    signals = 0

    def skip(name: str) -> None:
        skipped[name] = skipped.get(name, 0) + 1

    def local(i: int) -> int:  # the reference's own bar index (0 = the first loaded bar)
        return i - first

    def append(i: int) -> None:
        nonlocal friday_close
        b = bars[i]
        s.append(b.open, b.high, b.low, b.close)
        t = local(i)
        if t >= 1 and utc[i] - utc[i - 1] >= DAY and _weekday(utc[i - 1]) == 4:
            friday_close = (utc[i - 1] + step) % DAY
        if t >= 1:
            trailing.add(i - 1)
        trailing.advance(utc[i])

    def close(i: int, price: float, reason: str) -> None:
        nonlocal pos, balance, day_realised, cooldown_until
        assert pos is not None
        sign = 1.0 if pos.side == "buy" else -1.0
        pos.exit_index, pos.exit_price, pos.reason = i, price, reason
        pos.net = (
            sign * (price - pos.entry_price) * vpp * pos.volume - commission_per_lot * pos.volume
        )
        balance += pos.net
        day_realised += pos.net
        cooldown_until = local(i) + risk.cooldown_bars
        pos = None

    for i in range(first, first + warmup):
        append(i)
    start = first + warmup
    day = utc[start] // DAY  # TsrDayRoll at the first bar
    day_start = balance
    for i in range(start, len(bars)):
        b = bars[i]
        pending = 0
        if i > start:  # a new bar: the procedure of TsrTick
            append(i - 1)
            t = local(i - 1)
            if not last_tick_pos and t >= s.ready:
                side = s.signal(t)
                if side:
                    signals += 1
                    outcome = ""
                    if t <= cooldown_until:
                        outcome = "cooldown"
                    elif (risk.max_trades_per_day is not None and day_entries >= risk.max_trades_per_day
                          and utc[i] // DAY == utc[i - 1] // DAY):  # fmt: skip
                        outcome = "max_trades_per_day"
                    elif (
                        risk.max_daily_loss is not None
                        and day_realised <= -risk.max_daily_loss * day_start
                    ):
                        outcome = "daily_loss"
                    else:
                        outcome = filters_block(t, i)
                    if outcome:
                        skip(outcome)
                    else:
                        pending = side
            if utc[i] // DAY != day:
                day, day_start, day_realised, day_entries = utc[i] // DAY, balance, 0.0, 0
            if (
                pos is not None
                and ex.max_bars is not None
                and local(i) - local(pos.entry_index) >= ex.max_bars
            ):
                close(i, b.open if pos.side == "buy" else b.open + fspread(i), "time")
            if pending and pos is None:
                t = local(i - 1)
                fill = b.open + fspread(i) if pending > 0 else b.open
                a = s.v[ex.atr][t]
                assert a is not None
                dist = ex.stop_loss_atr * a
                stop = fill - dist if pending > 0 else fill + dist
                target = None
                if ex.take_profit_atr is not None:
                    tp = ex.take_profit_atr * a
                    target = fill + tp if pending > 0 else fill - tp
                per_lot = dist * vpp + commission_per_lot
                volume = (
                    math.floor(risk.risk_per_trade * balance / per_lot / volume_step + 1e-9)
                    * volume_step
                )
                if volume + 1e-12 < volume_min:
                    skip("below_min_volume")
                else:
                    pos = RefTrade(
                        "buy" if pending > 0 else "sell",
                        i - 1,
                        i,
                        fill,
                        round(volume, 8),
                        stop,
                        target,
                    )
                    trades.append(pos)
                    day_entries += 1
        # the tester's exits during bar i (bar model)
        if pos is not None:
            if pos.side == "buy":
                if b.open <= pos.stop:
                    close(i, b.open, "stop_gap")
                elif pos.target is not None and b.open >= pos.target:
                    close(i, pos.target if fills == "engine" else b.open, "target")
                elif b.low <= pos.stop:
                    close(i, pos.stop, "stop")
                elif pos.target is not None and b.high >= pos.target:
                    close(i, pos.target, "target")
            else:
                sp = fspread(i)
                ask_open, ask_high, ask_low = b.open + sp, b.high + sp, b.low + sp
                if ask_open >= pos.stop:
                    close(i, ask_open, "stop_gap")
                elif pos.target is not None and ask_open <= pos.target:
                    close(i, pos.target if fills == "engine" else ask_open, "target")
                elif ask_high >= pos.stop:
                    close(i, pos.stop, "stop")
                elif pos.target is not None and ask_low <= pos.target:
                    close(i, pos.target, "target")
        if pos is not None and i == len(bars) - 1:
            close(i, b.close if pos.side == "buy" else b.close + fspread(i),
                  "boundary" if fills == "engine" else "end_of_test")  # fmt: skip
        last_tick_pos = pos is not None
    return RefResult(trades=trades, skipped=dict(sorted(skipped.items())), signals=signals)
