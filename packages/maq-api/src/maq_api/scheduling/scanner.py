"""Deterministic market scanner: events from CLOSED bars and quotes. No AI call, no broker write.

``scan(inp, state, cfg)`` is a pure function: the same input and state always give the same events
and the same new state (``tests/test_scheduler_scanner.py`` pins fixtures). The caller (``runtime``)
reads the bars and the quote from the read-only gateway and stores the state.

Closed candles only: a bar is used only when ``open_time + timeframe <= now`` (the gateway already
skips the forming bar; the scanner checks again). Events of a timeframe are computed once per newly
closed bar, on that bar (``t``) against the bar before it (``t-1``): if bars were missed (a restart),
only the latest closed bar is evaluated, never a replay. The first scan of a timeframe only records
its state (no burst of events at start-up).

Indicators are the Strategy Factory's point-in-time formulas (``factory.indicators``: EMA seeded
with the SMA of the first n values, Wilder RSI, simple-mean ATR, highest/lowest excluding the
signal bar). The scanner's own trend/momentum features need ``MIN_BARS`` bars; they describe the
market and are NOT the parity warm-up of a strategy. Strategy setups use ``factory.engine``
(``compute_indicators`` + ``condition_true``) with the spec's own warm-up: a setup is reported only
when the loaded window reaches the spec's ``ready`` index. Reporting a setup never trades.

Event kinds: ``candle_closed``, ``trend_change`` (EMA20/EMA50 cross), ``momentum_change`` (RSI14
zone change: <30, 30-45, 45-55, 55-70, >70), ``volatility_expansion`` (ATR14 crosses above
``atr_expansion_factor`` x SMA50(ATR14)), ``breakout`` (close crosses the highest high / lowest low
of the previous ``breakout_lookback`` bars), ``spread_widened`` / ``spread_normalized`` (the spread
in points against ``spread_wide_multiple`` x the median of the recent scans), ``strategy_setup``,
``context_expired`` and ``session_transition`` (UTC session label, or the market opening/closing).
"""

from __future__ import annotations

import importlib
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from maq_api.factory import indicators as ind

TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
MIN_BARS = 60  # EMA50 + one comparison bar + RSI/ATR history
SPREAD_SAMPLES = 120  # recent scans kept for the spread median (about 40 min at one scan / 20 s)
MIN_SPREAD_SAMPLES = 10
RSI_ZONES = (30.0, 45.0, 55.0, 70.0)
ZONE_NAMES = ("oversold", "bearish", "neutral", "bullish", "overbought")


@dataclass(frozen=True)
class ScanBar:
    time: datetime  # UTC open time
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    time: datetime


@dataclass(frozen=True)
class StrategyRef:
    version_id: str
    strategy_id: str
    spec: Any  # factory.spec.StrategySpec


@dataclass(frozen=True)
class ScanInput:
    symbol: str
    now: datetime
    bars: Mapping[str, Sequence[ScanBar]]
    point: float
    quote: Quote | None = None
    market_open: bool | None = None
    strategies: Sequence[StrategyRef] = ()
    context_id: str | None = None
    context_expires_at: datetime | None = None


@dataclass(frozen=True)
class ScanEvent:
    kind: str
    symbol: str
    at: datetime  # bar close time for bar events, the scan time otherwise
    timeframe: str | None = None
    bar_time: datetime | None = None  # open time of the closed bar
    direction: str | None = None  # up | down | buy | sell | None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def dedup_key(self) -> str:
        when = _iso(self.bar_time or self.at)
        extra = self.detail.get("version_id") or self.detail.get("to") or ""
        return "|".join((self.symbol, self.timeframe or "-", self.kind, when or "-",
                         self.direction or "-", str(extra)))  # fmt: skip

    def view(self) -> dict[str, Any]:
        return {"kind": self.kind, "symbol": self.symbol, "timeframe": self.timeframe,
                "at": _iso(self.at), "bar_time": _iso(self.bar_time), "direction": self.direction,
                "detail": self.detail, "dedup_key": self.dedup_key}  # fmt: skip


def _iso(when: datetime | None) -> str | None:
    return when.astimezone(UTC).isoformat().replace("+00:00", "Z") if when else None


def closed_bars(bars: Sequence[ScanBar], timeframe: str, now: datetime) -> list[ScanBar]:
    """Bars whose period has ended at ``now``, ascending by time, without duplicates."""
    step = timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    seen: dict[datetime, ScanBar] = {}
    for bar in bars:
        if bar.time + step <= now:
            seen[bar.time] = bar
    return [seen[t] for t in sorted(seen)]


def _sign(value: float | None) -> int:
    if value is None or value == 0:
        return 0
    return 1 if value > 0 else -1


def rsi_zone(value: float | None) -> int | None:
    if value is None:
        return None
    return sum(1 for edge in RSI_ZONES if value >= edge)


def session_label(now: datetime, market_open: bool | None) -> str:
    """UTC trading-session label (XAUUSD): closed, asia, london, london_ny, new_york, late."""
    if market_open is False:
        return "closed"
    hour = now.astimezone(UTC).hour
    if hour < 7:
        return "asia"
    if hour < 12:
        return "london"
    if hour < 16:
        return "london_ny"
    if hour < 21:
        return "new_york"
    return "late"


def features(bars: Sequence[ScanBar], lookback: int = 10,
             min_bars: int = MIN_BARS) -> dict[str, Any] | None:  # fmt: skip
    """Trend / momentum / volatility of the last closed bar (and the bar before it)."""
    if len(bars) < max(min_bars, 50):
        return None
    close = [b.close for b in bars]
    high = [b.high for b in bars]
    low = [b.low for b in bars]
    e20, e50 = ind.ema(close, 20), ind.ema(close, 50)
    r14 = ind.rsi(close, 14)
    a14 = ind.atr(high, low, close, 14)
    avg = ind.sma_series(a14, 50)
    if avg[-1] is None:  # fewer than 64 bars: compare with the mean of what is there
        defined = [v for v in a14 if v is not None]
        fallback: list[float | None] = [None] * (len(a14) - 1)
        avg = [*fallback, sum(defined) / len(defined) if defined else None]
    hh = ind.highest(high, lookback, exclude_current=True)
    ll = ind.lowest(low, lookback, exclude_current=True)
    t = len(bars) - 1
    rsi_now = r14[t]

    def diff(i: int) -> float | None:
        a, b = e20[i], e50[i]
        return None if a is None or b is None else a - b

    trend = _sign(diff(t))
    atr_now, base = a14[t], avg[t]
    ratio = atr_now / base if atr_now is not None and base else None
    return {
        "bar_time": _iso(bars[t].time), "close": close[t], "ema20": e20[t], "ema50": e50[t],
        "rsi14": r14[t], "atr14": atr_now, "atr14_avg50": base, "atr_ratio": ratio,
        "hh": hh[t], "ll": ll[t], "bars": len(bars),
        "trend": "up" if trend > 0 and close[t] > (e50[t] or 0) else
                 "down" if trend < 0 and close[t] < (e50[t] or 0) else "flat",
        "momentum": ("up" if rsi_now is not None and rsi_now >= 55 else
                     "down" if rsi_now is not None and rsi_now <= 45 else "flat"),
        "volatility": ("high" if ratio is not None and ratio >= 1.3 else
                       "low" if ratio is not None and ratio < 0.8 else "normal"),
        "rsi_zone": ZONE_NAMES[z] if (z := rsi_zone(r14[t])) is not None else None,
        "_prev": {"diff": diff(t - 1), "rsi": r14[t - 1], "atr": a14[t - 1], "avg": avg[t - 1],
                  "close": close[t - 1], "hh": hh[t - 1], "ll": ll[t - 1]},
    }  # fmt: skip


def _bar_events(symbol: str, timeframe: str, bars: list[ScanBar], cfg: Mapping[str, Any],
                strategies: Sequence[StrategyRef]) -> tuple[list[ScanEvent], dict[str, Any] | None]:  # fmt: skip
    last = bars[-1]
    at = last.time + timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    out = [ScanEvent("candle_closed", symbol, at, timeframe, last.time, None,
                     {"close": last.close})]  # fmt: skip
    feat = features(bars, int(cfg.get("breakout_lookback", 10)))
    if feat is not None:
        prev = feat["_prev"]
        now_sign, prev_sign = _sign(feat["ema20"] - feat["ema50"]), _sign(prev["diff"])
        if now_sign != 0 and prev_sign != 0 and now_sign != prev_sign:
            out.append(ScanEvent("trend_change", symbol, at, timeframe, last.time,
                                 "up" if now_sign > 0 else "down",
                                 {"ema20": feat["ema20"], "ema50": feat["ema50"]}))  # fmt: skip
        zone_now, zone_prev = rsi_zone(feat["rsi14"]), rsi_zone(prev["rsi"])
        if zone_now is not None and zone_prev is not None and zone_now != zone_prev:
            out.append(ScanEvent("momentum_change", symbol, at, timeframe, last.time,
                                 "up" if zone_now > zone_prev else "down",
                                 {"rsi14": feat["rsi14"], "from": ZONE_NAMES[zone_prev],
                                  "to": ZONE_NAMES[zone_now]}))  # fmt: skip
        factor = float(cfg.get("atr_expansion_factor", 1.3))
        if feat["atr14"] is not None and feat["atr14_avg50"]:
            expanded = feat["atr14"] > factor * feat["atr14_avg50"]
            before = (prev["atr"] is not None and prev["avg"] is not None
                      and prev["atr"] > factor * prev["avg"])  # fmt: skip
            if expanded and not before:
                out.append(ScanEvent("volatility_expansion", symbol, at, timeframe, last.time,
                                     None, {"atr14": feat["atr14"], "atr14_avg50":
                                            feat["atr14_avg50"], "factor": factor}))  # fmt: skip
        if (
            feat["hh"] is not None
            and last.close > feat["hh"]
            and not (prev["hh"] is not None and prev["close"] > prev["hh"])
        ):
            out.append(ScanEvent("breakout", symbol, at, timeframe, last.time, "up",
                                 {"close": last.close, "level": feat["hh"]}))  # fmt: skip
        if (
            feat["ll"] is not None
            and last.close < feat["ll"]
            and not (prev["ll"] is not None and prev["close"] < prev["ll"])
        ):
            out.append(ScanEvent("breakout", symbol, at, timeframe, last.time, "down",
                                 {"close": last.close, "level": feat["ll"]}))  # fmt: skip
    out.extend(_setups(symbol, timeframe, bars, at, strategies))
    return out, feat


def _setups(symbol: str, timeframe: str, bars: list[ScanBar], at: datetime,
            strategies: Sequence[StrategyRef]) -> list[ScanEvent]:  # fmt: skip
    """Entry predicates of the registered specs on the last closed bar (never a trade). The
    release image ships without the research engine (engine-only files): then no setup is claimed."""
    try:  # by name: the release build type-checks without the engine-only file
        engine = importlib.import_module("maq_api.factory.engine")
    except ImportError:  # release line: no factory.engine -> the strategy_setup trigger is inert
        return []

    out: list[ScanEvent] = []
    for ref in strategies:
        spec = ref.spec
        if spec.timeframe != timeframe or spec.instrument != symbol:
            continue
        engine_bars = [engine.Bar(b.time, b.open, b.high, b.low, b.close, 0.0) for b in bars]
        values, ready = engine.compute_indicators(spec, engine_bars)
        t = len(engine_bars) - 1
        if t < ready:
            continue  # the spec's warm-up is not reached in the loaded window: no claim
        for entry in spec.entries:
            if all(engine.condition_true(c, t, engine_bars, values) for c in entry.all):
                out.append(ScanEvent("strategy_setup", symbol, at, timeframe, bars[-1].time,
                                     entry.side, {"version_id": ref.version_id,
                                                  "strategy_id": ref.strategy_id,
                                                  "evaluated_only": True}))  # fmt: skip
                break  # the engine takes the first matching side
    return out


def scan(inp: ScanInput, state: Mapping[str, Any],
         cfg: Mapping[str, Any]) -> tuple[list[ScanEvent], dict[str, Any]]:  # fmt: skip
    """Events since ``state`` and the new state (JSON-serializable)."""
    new: dict[str, Any] = {k: (dict(v) if isinstance(v, dict) else v) for k, v in state.items()}
    last_bars: dict[str, str] = dict(new.get("last_bar") or {})
    feats: dict[str, Any] = dict(new.get("features") or {})
    events: list[ScanEvent] = []
    for timeframe in sorted(inp.bars, key=lambda tf: TIMEFRAME_MINUTES[tf]):
        bars = closed_bars(inp.bars[timeframe], timeframe, inp.now)
        if not bars:
            continue
        stamp = _iso(bars[-1].time)
        assert stamp is not None
        previous = last_bars.get(timeframe)
        if previous is not None and stamp <= previous:
            continue  # no newly closed bar (or an older window): nothing to evaluate
        found, feat = _bar_events(inp.symbol, timeframe, bars, cfg, inp.strategies)
        last_bars[timeframe] = stamp
        if feat is not None:
            feats[timeframe] = {k: v for k, v in feat.items() if k != "_prev"}
        if previous is not None:  # the first observation only records the state
            events.extend(found)
    new["last_bar"], new["features"] = last_bars, feats
    events.extend(_quote_events(inp, new, cfg))
    label = session_label(inp.now, inp.market_open)
    if new.get("session") is not None and new["session"] != label:
        events.append(ScanEvent("session_transition", inp.symbol, inp.now, None, None, None,
                                {"from": new["session"], "to": label}))  # fmt: skip
    new["session"] = label
    if (inp.context_id and inp.context_expires_at is not None
            and inp.now >= inp.context_expires_at
            and new.get("expired_context") != inp.context_id):  # fmt: skip
        events.append(ScanEvent("context_expired", inp.symbol, inp.now, None, None, None,
                                {"context_id": inp.context_id,
                                 "expires_at": _iso(inp.context_expires_at)}))  # fmt: skip
        new["expired_context"] = inp.context_id
    new["scanned_at"] = _iso(inp.now)
    return events, new


def _quote_events(inp: ScanInput, new: dict[str, Any], cfg: Mapping[str, Any]) -> list[ScanEvent]:
    quote = inp.quote
    if quote is None or not inp.point > 0 or quote.ask < quote.bid:
        return []
    points = round((quote.ask - quote.bid) / inp.point)
    samples = [*[int(s) for s in new.get("spreads") or []][-(SPREAD_SAMPLES - 1) :], points]
    new["spreads"] = samples
    if len(samples) < MIN_SPREAD_SAMPLES:
        return []
    median = statistics.median(samples)
    wide = points > float(cfg.get("spread_wide_multiple", 2.0)) * max(median, 1.0)
    was = bool(new.get("spread_wide"))
    new["spread_wide"] = wide
    detail = {"spread_points": points, "median_points": median}
    if wide and not was:
        return [ScanEvent("spread_widened", inp.symbol, inp.now, None, None, None, detail)]
    if was and not wide:
        return [ScanEvent("spread_normalized", inp.symbol, inp.now, None, None, None, detail)]
    return []
