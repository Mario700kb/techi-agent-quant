"""Rule screen (``techi-rule-screen/1``): what the rules of a new candidate say about it BEFORE its first backtest.

Two questions, answered on the bars of the development window alone:

1. How many entry signals are there at all? A trade needs a signal bar, and one bar opens at most one trade, so the
   number of signal bars is an upper limit of the trades. Below the development sample (``qualification.min_trades``) the
   version cannot pass, whatever it would earn.
2. Do the signals fall on the bars of a version already evaluated? The same signals with the same exits and filters are the
   same trades under another name.

Nothing here reads a result: no profit, no price after a signal, no gate. It adds no trial and removes none: a candidate it
stops was never evaluated, one it lets through is counted as before. Only these two PROVEN cases stop a candidate; every
estimate is a warning, and a screen that cannot run says so and stops nothing.

The indicator and condition rules are the research engine's (``research_engine.engine``, not part of this image), read from
the same shared functions; ``test_generator_v9.py`` holds the two equal. The work runs in its own process with a lower
priority (``run``): the api process holds the trading engines. Its memory is bounded (``MAX_CACHED``, compact signal
lists), and when the container runs short the kernel ends this process first, never the api (``main``).
"""

from __future__ import annotations

import bisect
import contextlib
import hashlib
import itertools
import json
import math
import os
import subprocess
import sys
import time
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from maq_api.factory import indicators as ind

FORMAT: Final = "techi-rule-screen/1"
PRICES: Final = ("open", "high", "low", "close")
CROSS: Final = ("cross_above", "cross_below")
V3_KINDS: Final = frozenset({"stdev", "bollinger", "zscore", "adx", "plus_di", "minus_di", "session_high", "session_low",
                             "prev_day_high", "prev_day_low", "retest"})  # fmt: skip
V1_KINDS: Final = frozenset({"ema", "sma", "rsi", "atr", "highest", "lowest"})
#: a candidate this much of whose signals an evaluated version of the same timeframe already had is reported as a repeat
#: (a warning; set before the recorded versions were compared)
REPEAT_SHARE: Final = 0.8
NEAREST: Final = 3
#: fields of a specification that name it and decide no trade
LABELS: Final = frozenset({"format", "strategy_id", "version", "status", "type", "description", "optimisation"})
TIMEOUT_S: Final = 240
#: bars a signal may be apart to be the same event
TOLERANCE_BARS: Final = 1
#: indicator values kept between versions (8 bytes each: 96 MB); the series used longest ago go first
MAX_CACHED: Final = 12_000_000
#: signals of a candidate compared with each earlier version (every n-th of a denser rule): the shares feed warnings only,
#: equality of two versions is always decided on every signal
MAX_COMPARED: Final = 20_000


class ScreenError(ValueError):
    """The screen cannot answer (never a reason to refuse a candidate)."""


@dataclass(frozen=True)
class Frame:
    """The complete bars of one strategy timeframe, as the engine reads them (partial buckets never signal)."""

    timeframe: str
    minutes: int
    rule: str
    times: list[datetime]
    prices: dict[str, list[float]]


def frame(raw: bytes, *, sha256: str, rule: str, timeframe: str) -> Frame:
    """The bars of a registered M5 export at ``timeframe``. Refuses other bytes, and any bar outside the development
    spans (the whole file, like the research engine)."""
    from datetime import timedelta

    from maq_api.factory import mt5_export, timeframes
    from maq_api.research import spans

    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ScreenError("the dataset file does not hash to the campaign's dataset")
    export = mt5_export.parse(raw)
    bars: Sequence[Any] = timeframes.source_bars(export, rule)
    if not bars:
        raise ScreenError("the dataset holds no bar")
    try:
        spans.assert_job_window(bars[0].time, bars[-1].time + timedelta(minutes=5), purpose="development")
    except spans.SpanRefused as error:
        raise ScreenError(f"the dataset is not development data: {error}") from None
    if timeframe != "M5":
        bars = timeframes.aggregate(list(bars), timeframe, dataset_sha256=sha256, rule=rule).bars
    return Frame(timeframe=timeframe, minutes=timeframes.minutes_of(timeframe), rule=rule,
                 times=[b.time for b in bars], prices={p: [float(getattr(b, p)) for b in bars] for p in PRICES})  # fmt: skip


def _pack(series: list[float | None]) -> Any:
    """A series at a quarter of its memory (missing = NaN); one that is not numeric stays as it is."""
    try:
        return array("d", [math.nan if x is None else x for x in series])
    except TypeError:
        return series


def _unpack(kept: Any) -> list[float | None]:
    return [None if x != x else x for x in kept] if isinstance(kept, array) else kept


class _Indicators:
    """Indicator series over one frame, computed once per definition (the catalog is shared by most versions)."""

    def __init__(self, bars: Frame) -> None:
        self.bars = bars
        self.cache: dict[str, tuple[Any, int]] = {}
        self.regimes: dict[str, Any] = {}

    def of(self, spec: Any) -> tuple[dict[str, list[float | None]], int]:
        """``engine.compute_indicators`` of a specification: name -> series, and the first index a signal may use."""
        values: dict[str, list[float | None]] = {}
        ready: dict[str, int] = {}
        for name in spec.indicators:
            self._build(spec, name, values, ready)
        floor = int(getattr(spec, "min_history_bars", None) or 0)
        return values, max(max(ready.values(), default=0), floor)

    def _identity(self, spec: Any, name: str) -> str:
        one = spec.indicators[name]
        refs = {}
        for attr in ("source", "sources", "left", "right", "of", "minuend", "subtrahend", "series", "level"):
            value = getattr(one, attr, None)
            for item in value if isinstance(value, list | tuple) else [value]:
                if isinstance(item, str) and item in spec.indicators and item != name:
                    refs[item] = self._identity(spec, item)
        return json.dumps([one.model_dump(mode="json"), refs], sort_keys=True, default=str)

    def _build(self, spec: Any, name: str, values: dict[str, list[float | None]], ready: dict[str, int]) -> None:
        if name in values:
            return
        key = self._identity(spec, name)
        kept = self.cache.pop(key, None)
        if kept is None:
            values[name], ready[name] = self._compute(spec, name, values, ready)
            kept = (_pack(values[name]), ready[name])
        else:
            values[name], ready[name] = _unpack(kept[0]), kept[1]
        self.cache[key] = kept  # the most recently used last
        while len(self.cache) > 1 and len(self.cache) * len(self.bars.times) > MAX_CACHED:
            del self.cache[next(iter(self.cache))]

    def _compute(self, spec: Any, name: str, values: dict[str, list[float | None]],
                 ready: dict[str, int]) -> tuple[list[float | None], int]:  # fmt: skip
        one, b = spec.indicators[name], self.bars
        kind, px = one.kind, b.prices
        if kind == "external":
            raise ScreenError(f"{name} reads another instrument, which the screen does not load")
        if kind == "regime":
            from maq_api.factory import indicators_regime

            series, first = indicators_regime.compute(one, b.times, px, self.regimes)
            return list(series), int(first)
        if kind in V3_KINDS:
            from maq_api.factory import indicators_ext

            if getattr(one, "level", None) is not None:
                self._build(spec, one.level, values, ready)
            series, first = indicators_ext.compute(one, b.times, px, values, b.rule, b.minutes)
            return list(series), int(first)
        if kind not in V1_KINDS or getattr(one, "timeframe", None) is not None:
            from maq_api.factory import primitives

            for attr in ("source", "sources", "left", "right", "of", "minuend", "subtrahend", "series"):
                value = getattr(one, attr, None)
                for item in value if isinstance(value, list | tuple) else [value]:
                    if isinstance(item, str) and item in spec.indicators and item != name:
                        self._build(spec, item, values, ready)
            series, first = primitives.compute_indicator(one, b.times, px, values, b.rule, bar_minutes=b.minutes,
                                                         ready=ready)  # fmt: skip
            return list(series), int(first)
        n, src = one.period, one.source
        if kind == "atr":
            return list(ind.atr(px["high"], px["low"], px["close"], n)), ind.ready_from("atr", n)
        if src in PRICES:
            made: Any = (ind.ema(px[src], n) if kind == "ema" else ind.rsi(px[src], n) if kind == "rsi"
                         else ind.sma_series(list(px[src]), n) if kind == "sma"
                         else ind.highest(px[src], n, one.exclude_current) if kind == "highest"
                         else ind.lowest(px[src], n, one.exclude_current))  # fmt: skip
            return list(made), ind.ready_from(kind, n) + (1 if one.exclude_current else 0)
        self._build(spec, src, values, ready)
        if kind != "sma":
            raise ScreenError(f"{name}: {kind} of a derived series is not supported")
        return list(ind.sma_series(values[src], n)), ready[src] + n - 1


def _column(value: Any, bars: Frame, values: Mapping[str, list[float | None]]) -> Any:
    """An operand as a function of the bar index."""
    if isinstance(value, int | float):
        number = float(value)
        return lambda t: number
    if isinstance(value, str):
        series: Sequence[float | None] = bars.prices[value] if value in PRICES else values[value]
        return series.__getitem__
    base, factor = _column(value.of, bars, values), value.factor

    def scaled(t: int) -> float | None:
        x = base(t)
        return None if x is None else factor * x

    return scaled


def _hold(cond: Any, at: list[int], bars: Frame, values: Mapping[str, list[float | None]]) -> list[int]:
    """The bars of ``at`` where the condition is true (``engine.condition_true``)."""
    left = _column(cond.left, bars, values)
    if cond.op == "between":
        lo, hi, closed = cond.low, cond.high, cond.bounds == "inclusive"
        found = ((t, left(t)) for t in at)
        return [t for t, x in found if x is not None and (lo <= x <= hi if closed else lo < x < hi)]
    right = _column(cond.right, bars, values)
    out = []
    if cond.op in CROSS:
        up = cond.op == "cross_above"
        for t in at:
            if t < 1:
                continue
            a, b, c, d = left(t), right(t), left(t - 1), right(t - 1)
            if a is None or b is None or c is None or d is None:
                continue
            if (c <= d and a > b) if up else (c >= d and a < b):
                out.append(t)
        return out
    op = cond.op
    for t in at:
        a, b = left(t), right(t)
        if a is None or b is None:
            continue
        if (a > b) if op == "gt" else (a < b) if op == "lt" else (a >= b) if op == "ge" else (a <= b):
            out.append(t)
    return out


def signals(spec: Any, bars: Frame, indicators: _Indicators, start: datetime, end: datetime) -> dict[int, str]:
    """Signal bar -> side: every bar of the window at whose close an entry holds and whose fill bar (the next one) lies in
    the entry hours. The other filters, the open position and the risk limits only take entries away: the number of
    signal bars is an upper limit of the trades."""
    from maq_api.factory import primitives

    values, ready = indicators.of(spec)
    first = max(bisect.bisect_left(bars.times, start) - 1, ready, 0)
    last = min(bisect.bisect_left(bars.times, end), len(bars.times)) - 1  # the fill bar lies before the end
    window = getattr(spec.filters, "time_window", None) if spec.filters is not None else None
    base = list(range(first, last))
    found: dict[int, str] = {}
    both = set()
    for entry in spec.entries:
        at = base
        for cond in sorted(entry.all, key=lambda c: c.op not in CROSS):
            at = _hold(cond, at, bars, values)
        for t in at:
            if t in found:
                both.add(t)
            else:
                found[t] = str(entry.side)
    if getattr(spec, "entry_conflict", None) == "abstain":
        for t in both:
            del found[t]
    if window is not None:
        found = {t: s for t, s in found.items() if primitives.time_window_open(window, bars.times[t + 1], bars.rule)}
    return dict(sorted(found.items()))


# --------------------------------------------------------------------------- comparison
def _share(a: Mapping[int, str], b: Mapping[str, array[int]], shift: int = 0) -> float:
    """The share of the signals of ``a`` with one of ``b`` on the same side at most ``TOLERANCE_BARS`` away."""
    if not a:
        return 0.0
    hit = 0
    for t, side in a.items():
        rows = b.get(side) or ()
        i = bisect.bisect_left(rows, t + shift - TOLERANCE_BARS)
        hit += i < len(rows) and rows[i] <= t + shift + TOLERANCE_BARS
    return hit / len(a)


def _by_side(found: Mapping[int, str]) -> dict[str, array[int]]:
    out: dict[str, array[int]] = {}
    for t, side in found.items():
        out.setdefault(side, array("i")).append(t)
    return out


def _rest(spec: Mapping[str, Any]) -> str:
    """Everything besides the entry signals that may decide the trades, exactly as written: the whole specification but its
    names and entry conditions, with the indicators the rest reads. A field nobody listed here makes two versions differ."""
    kept = {k: v for k, v in spec.items() if k not in LABELS and k not in ("indicators", "entries")}
    kept["once_per"] = sorted((str(e.get("side")), str(e["once_per"])) for e in spec.get("entries") or [] if e.get("once_per"))
    text = json.dumps(kept, sort_keys=True, default=str)
    used = {k: v for k, v in (spec.get("indicators") or {}).items() if f'"{k}"' in text or f"'{k}'" in text}
    return json.dumps([kept, used], sort_keys=True, default=str)


def not_overlapping(found: Mapping[int, str], hold: int | None) -> int | None:
    """Trades if every one of them lasted its whole time limit: what is left of the signals when one position at a time is
    held as long as it may be. An estimate from below, never a proof."""
    if not hold:
        return None
    count, free = 0, -1
    for t in found:
        if t >= free:
            count, free = count + 1, t + hold
    return count


def screen(request: Mapping[str, Any], raw: bytes) -> dict[str, Any]:
    """``request``: dataset sha256, clock rule, timeframe, ``min_trades``, the candidates and the versions already
    evaluated ({id, spec, window: [start, end]}); ``rest``: seconds idle per second of work. One entry per candidate;
    candidates are compared with each other too (in order: a later one repeats an earlier one)."""
    from maq_api.factory.spec import load

    bars = frame(raw, sha256=str(request["dataset"]), rule=str(request["rule"]), timeframe=str(request["timeframe"]))
    indicators = _Indicators(bars)
    need, idle = int(request["min_trades"]), float(request.get("rest") or 0)

    def read(item: Mapping[str, Any]) -> dict[int, str]:
        start, end = (datetime.fromisoformat(str(x)) for x in item["window"])
        began = time.monotonic()
        try:
            return signals(load(dict(item["spec"])), bars, indicators, start, end)
        finally:
            if idle:  # the api container shares its processor limit with the trading engines: give part of it back
                time.sleep(min(idle * (time.monotonic() - began), 5.0))

    known: list[tuple[str, dict[str, array[int]], str, int]] = []
    unread = 0
    for item in request.get("earlier") or []:
        try:
            found = read(item)
        except (ScreenError, ValueError, KeyError, TypeError, NotImplementedError):
            unread += 1  # a version the screen cannot read is not compared (never a reason to refuse)
            continue
        known.append((str(item["id"]), _by_side(found), _rest(item["spec"]), len(found)))
    week = max(1, 5 * 24 * 60 // bars.minutes)
    out: list[dict[str, Any]] = []
    for item in request["candidates"]:
        try:
            found = read(item)
        except (ScreenError, ValueError, KeyError, TypeError, NotImplementedError) as error:
            out.append({"id": item["id"], "checked": False, "reason": f"{type(error).__name__}: {str(error)[:200]}"})
            continue
        sides, rest, began = _by_side(found), _rest(item["spec"]), time.monotonic()
        step = math.ceil(len(found) / MAX_COMPARED) or 1
        some = dict(itertools.islice(found.items(), 0, None, step))
        near: list[dict[str, Any]] = []
        for name, other, other_rest, size in known:
            share = _share(some, other)
            near.append({"id": name, "share": round(share, 4), "signals": size,
                         "chance": round(sum(_share(some, other, s * week) for s in (-2, -1, 1, 2)) / 4, 4)
                         if share >= 0.3 else None,
                         "same_trades": bool(found) and rest == other_rest and sides == other})  # fmt: skip
        near.sort(key=lambda x: (not x["same_trades"], -x["share"], x["id"]))
        hold = (item["spec"].get("exits") or {}).get("max_bars")
        out.append({"id": item["id"], "checked": True, "signals": len(found),
                    "by_side": {k: len(v) for k, v in sorted(sides.items())}, "needed": need,
                    "enough_possible": len(found) >= need,
                    "without_overlap": not_overlapping(found, int(hold) if hold else None),
                    "same_as": [x["id"] for x in near if x["same_trades"]], "nearest": near[:NEAREST], "repeat": bool(near) and near[0]["share"] >= REPEAT_SHARE})  # fmt: skip
        known.append((str(item["id"]), sides, rest, len(found)))
        if idle:
            time.sleep(min(idle * (time.monotonic() - began), 5.0))
    return {"format": FORMAT, "timeframe": bars.timeframe, "bars": len(bars.times), "compared": len(known) - len(out),
            "not_compared": unread, "repeat_share": REPEAT_SHARE, "candidates": out,
            "reads": "development bars and rules only; no result, no price after a signal"}  # fmt: skip


# --------------------------------------------------------------------------- its own process
def run(request: Mapping[str, Any], path: Path, *, timeout: float = TIMEOUT_S) -> dict[str, Any]:
    """``screen`` in a child process at the lowest priority. Raises ``ScreenError`` on any failure (the caller reports "not
    checked")."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "PYTHONPATH", "LANG", "LC_ALL", "TZ", "PYTHONHOME",
                                                        "PYTHONDONTWRITEBYTECODE", "VIRTUAL_ENV")}  # fmt: skip
    try:
        done = subprocess.run([  # noqa: S603  (a fixed argv: this interpreter, this module, the dataset path)
                               sys.executable, "-m", "maq_api.research.rule_screen", str(path)],
                              input=json.dumps(request, default=str).encode(), capture_output=True, timeout=timeout,
                              env=env, check=False)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ScreenError(f"the screen did not finish ({type(error).__name__})") from None
    if done.returncode != 0:
        last = done.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["no message"]
        raise ScreenError(f"the screen stopped: {last[0][:200]}")
    answer = json.loads(done.stdout)
    if not isinstance(answer, dict) or answer.get("format") != FORMAT:
        raise ScreenError("the screen gave no answer")
    return answer


def main(argv: Sequence[str]) -> int:
    if hasattr(os, "nice"):
        os.nice(19)
    with contextlib.suppress(OSError):  # Linux: short of memory, the kernel ends this process, not the trading engines
        Path("/proc/self/oom_score_adj").write_text("1000")
    request = json.loads(sys.stdin.buffer.read())
    json.dump(screen(request, Path(argv[0]).read_bytes()), sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
