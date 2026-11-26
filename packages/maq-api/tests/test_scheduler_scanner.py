"""Deterministic market scanner (v03.5.0; scheduling.scanner): fixtures, no AI, no broker."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from maq_api.factory import indicators as ind
from maq_api.factory.spec import load as load_spec
from maq_api.scheduling.scanner import (
    Quote,
    ScanBar,
    ScanInput,
    StrategyRef,
    closed_bars,
    scan,
    session_label,
)
from maq_api.scheduling.settings import DEFAULTS

ROOT = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 11, 23, 0, 0, tzinfo=UTC)  # a Monday
M15 = timedelta(minutes=15)


def bars_from(closes: list[float], *, start: datetime = T0, step: timedelta = M15,
              spread: float = 0.5) -> list[ScanBar]:  # fmt: skip
    out, prev = [], closes[0]
    for i, close in enumerate(closes):
        high, low = max(prev, close) + spread, min(prev, close) - spread
        out.append(ScanBar(start + i * step, prev, high, low, close))
        prev = close
    return out


def wave(n: int, seed: int = 7) -> list[float]:
    rnd = random.Random(seed)
    price, out = 3500.0, []
    for i in range(n):
        price += 3.0 * math.sin(i / 9.0) + rnd.uniform(-1.0, 1.0)
        out.append(round(price, 2))
    return out


def replay(bars: list[ScanBar], tf: str = "M15", start: int = 60, **extra: Any) -> list[Any]:
    """Feed the bars one closed bar at a time, as the scheduler would."""
    state: dict[str, Any] = {}
    events: list[Any] = []
    step = timedelta(minutes={"M5": 5, "M15": 15, "H1": 60}[tf])
    for t in range(start, len(bars) + 1):
        now = bars[t - 1].time + step + timedelta(seconds=5)
        found, state = scan(
            ScanInput("XAUUSD", now, {tf: bars[:t]}, 0.01, **extra), state, DEFAULTS
        )
        events += found
    return events


def test_the_first_scan_only_records_the_state() -> None:
    bars = bars_from(wave(120))
    events, state = scan(
        ScanInput("XAUUSD", bars[-1].time + M15, {"M15": bars}, 0.01), {}, DEFAULTS
    )
    assert events == []
    assert state["last_bar"]["M15"] == "2026-11-24T05:45:00Z"
    assert state["features"]["M15"]["bars"] == 120
    assert state["features"]["M15"]["trend"] in ("up", "down", "flat")


def test_a_forming_bar_is_never_used() -> None:
    bars = bars_from(wave(70))
    now = bars[-1].time + timedelta(minutes=7)  # the last bar is still forming
    assert closed_bars(bars, "M15", now) == bars[:-1]
    _, state = scan(ScanInput("XAUUSD", now, {"M15": bars}, 0.01), {}, DEFAULTS)
    assert state["last_bar"]["M15"] == bars[-2].time.isoformat().replace("+00:00", "Z")


def test_the_replay_is_deterministic_and_every_event_is_on_its_own_closed_bar() -> None:
    bars = bars_from(wave(260))
    first, second = replay(bars), replay(bars)
    assert [e.view() for e in first] == [e.view() for e in second]
    kinds = [e.kind for e in first]
    # one candle_closed per newly closed bar after the first scan
    assert kinds.count("candle_closed") == 260 - 60
    assert {"trend_change", "momentum_change", "breakout"} <= set(kinds)
    assert len({e.dedup_key for e in first}) == len(first)  # deduplication key is unique
    close = [b.close for b in bars]
    e20, e50 = ind.ema(close, 20), ind.ema(close, 50)
    for event in (e for e in first if e.kind == "trend_change"):
        t = next(i for i, b in enumerate(bars) if b.time == event.bar_time)
        before, now = e20[t - 1] - e50[t - 1], e20[t] - e50[t]  # type: ignore[operator]
        assert (before < 0 < now and event.direction == "up") or (
            before > 0 > now and event.direction == "down"
        )
        assert event.at == bars[t].time + M15


def test_without_the_research_engine_no_setup_is_claimed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Release line (engine-only files absent): the strategy_setup trigger is inert, never an error."""
    import builtins

    from maq_api.scheduling import scanner

    real_import = builtins.__import__

    def no_engine(
        name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0
    ) -> Any:
        if name == "maq_api.factory" and fromlist and "engine" in fromlist:
            raise ImportError("engine-only file absent")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", no_engine)
    ref = scanner.StrategyRef(version_id="v" * 64, strategy_id="SF-T", spec=_m15_spec())
    bars = bars_from(wave(260))
    assert scanner._setups("XAUUSD", "M15", bars, bars[-1].time, [ref]) == []


def test_pinned_event_counts_of_the_fixture() -> None:
    counts: dict[str, int] = {}
    for event in replay(bars_from(wave(260))):
        counts[event.kind] = counts.get(event.kind, 0) + 1
    assert counts == PINNED_COUNTS


# Pinned on 2026-11-26 (v03.5.0). A change here means the scanner's events changed: review it.
PINNED_COUNTS = {"breakout": 11, "candle_closed": 200, "momentum_change": 29, "session_transition": 11,
                 "trend_change": 7, "volatility_expansion": 3}  # fmt: skip


def test_breakout_and_volatility_expansion_on_a_constructed_bar() -> None:
    closes = [3500.0 + (0.2 if i % 2 else 0.0) for i in range(80)] + [3509.0]
    bars = bars_from(closes, spread=0.3)
    state: dict[str, Any] = {}
    _, state = scan(
        ScanInput("XAUUSD", bars[-2].time + M15, {"M15": bars[:-1]}, 0.01), state, DEFAULTS
    )
    events, _ = scan(ScanInput("XAUUSD", bars[-1].time + M15, {"M15": bars}, 0.01), state, DEFAULTS)
    by_kind = {e.kind: e for e in events}
    assert by_kind["breakout"].direction == "up" and by_kind["breakout"].detail["level"] == 3500.5
    assert by_kind["volatility_expansion"].detail["factor"] == 1.3
    assert by_kind["candle_closed"].bar_time == bars[-1].time
    # the same bar again: nothing new
    again, _ = scan(
        ScanInput("XAUUSD", bars[-1].time + M15 * 1.5, {"M15": bars}, 0.01), _, DEFAULTS
    )
    assert [e.kind for e in again if e.timeframe == "M15"] == []


def test_spread_widening_and_normalization() -> None:
    state: dict[str, Any] = {}
    kinds = []
    spreads = [15] * 12 + [45, 46, 16, 15]
    for i, points in enumerate(spreads):
        now = T0 + timedelta(hours=8, seconds=20 * i)
        quote = Quote(3571.00, 3571.00 + points / 100, now)
        found, state = scan(ScanInput("XAUUSD", now, {}, 0.01, quote), state, DEFAULTS)
        kinds += [(e.kind, e.detail.get("spread_points")) for e in found]
    assert kinds == [("spread_widened", 45), ("spread_normalized", 16)]


def test_session_transitions_and_context_expiry_are_reported_once() -> None:
    state: dict[str, Any] = {}
    expires = T0 + timedelta(hours=7, minutes=1)
    seen = []
    for minute in (58, 59, 60, 61, 62):
        now = T0 + timedelta(hours=6, minutes=minute)
        found, state = scan(ScanInput("XAUUSD", now, {}, 0.01, market_open=True, context_id="c1",
                                      context_expires_at=expires), state, DEFAULTS)  # fmt: skip
        seen += [(e.kind, e.detail.get("to") or e.detail.get("context_id")) for e in found]
    assert seen == [("session_transition", "london"), ("context_expired", "c1")]
    assert session_label(T0 + timedelta(hours=13), True) == "london_ny"
    assert session_label(T0 + timedelta(hours=13), False) == "closed"


def _m15_spec() -> Any:
    data = yaml.safe_load((ROOT / "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml").read_text())
    return load_spec(data)


def test_a_registered_spec_setup_is_reported_on_its_closed_bar_and_never_trades() -> None:
    engine = pytest.importorskip("maq_api.factory.engine")  # absent on the release line
    spec = _m15_spec()
    rnd = random.Random(11)
    price, closes = 3600.0, []
    for i in range(700):  # a slow decline with noise and volatility bursts
        price += -0.35 + rnd.uniform(-1.6, 1.6) * (2.5 if i % 37 < 4 else 1.0)
        closes.append(round(price, 2))
    bars = bars_from(closes, spread=0.6)
    engine_bars = [engine.Bar(b.time, b.open, b.high, b.low, b.close, 0.0) for b in bars]
    values, ready = engine.compute_indicators(spec, engine_bars)
    hits = [t for t in range(ready, len(bars))
            if all(engine.condition_true(c, t, engine_bars, values) for c in spec.entries[1].all)]  # fmt: skip
    assert hits, "the fixture must contain a SELL setup"
    t = hits[0]
    ref = StrategyRef("v" * 64, spec.strategy_id, spec)
    state: dict[str, Any] = {}
    _, state = scan(ScanInput("XAUUSD", bars[t - 1].time + M15, {"M15": bars[:t]}, 0.01,
                              strategies=[ref]), state, DEFAULTS)  # fmt: skip
    events, _ = scan(ScanInput("XAUUSD", bars[t].time + M15, {"M15": bars[: t + 1]}, 0.01,
                               strategies=[ref]), state, DEFAULTS)  # fmt: skip
    (setup,) = [e for e in events if e.kind == "strategy_setup"]
    assert setup.direction == "sell" and setup.bar_time == bars[t].time
    assert setup.detail == {
        "version_id": "v" * 64,
        "strategy_id": spec.strategy_id,
        "evaluated_only": True,
    }
    # before the spec's warm-up the scanner makes no claim
    early, _ = scan(ScanInput("XAUUSD", bars[100].time + M15, {"M15": bars[:101]}, 0.01,
                              strategies=[ref]), {"last_bar": {"M15": "2000-01-01T00:00:00Z"}}, DEFAULTS)  # fmt: skip
    assert not [e for e in early if e.kind == "strategy_setup"]
