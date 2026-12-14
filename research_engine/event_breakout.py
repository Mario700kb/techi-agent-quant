"""MCI (2026-12-14): R013-EV technical readiness ``techi-r013ev/1`` (macro-event OCO breakout). SYNTHETIC data only.

Never executed on historical data here: the confirmatory run needs the frozen protocol, an approved G4-C claim and a
separate operator approval (operator decision update, item 14). This module only turns ONE event's ticks into ONE
event outcome with fixed, causal rules, on top of ``tick_replay``:

* ATR: average true range of the last ``atr_bars`` complete M5 bid bars that CLOSE at or before the placement time
  (bars built from the ticks before placement only; a forming bar is never used).
* Placement at ``event - lead``: a buy stop at mid + k * ATR and a sell stop at mid - k * ATR in ONE OCO group, mid =
  the last tick before placement; stops at the ACTUAL fill -/+ ``sl_atr`` * ATR, targets at ``tp_atr`` * ATR from the fill (None = time
  exit only; a gap-through fill keeps its distances); unfilled orders expire at ``event + expiry``; every position closes at ``event + hold`` (time exit).
* One trade per event: the event's outcome is the SUM of the R of its fills (an OCO race that fills both legs counts
  both, never "the better one"); an event without a fill is R = 0 (recorded, counted in the sample).
* Refusals (fail closed, recorded): fewer than ``atr_bars`` complete bars, no tick before placement, a data gap
  longer than ``max_gap`` inside [placement, event + hold].
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from .tick_replay import ExecConfig, StopOrder, Tick, replay

FORMAT: Final = "techi-r013ev/1"


@dataclass(frozen=True)
class EventParams:
    lead: timedelta = timedelta(minutes=2)
    atr_bars: int = 14
    bar_minutes: int = 5
    entry_k: float = 0.5
    sl_atr: float = 1.0
    tp_atr: float | None = 2.0
    expiry: timedelta = timedelta(minutes=5)
    hold: timedelta = timedelta(minutes=30)
    max_gap: timedelta = timedelta(minutes=3)

    def view(self) -> dict[str, Any]:
        out = asdict(self)
        for k in ("lead", "expiry", "hold", "max_gap"):
            out[k] = out[k].total_seconds()
        return out


def m5_bars(ticks: Sequence[Tick], until: datetime, minutes: int) -> list[tuple[datetime, float, float, float, float]]:
    """Complete bid bars (start, o, h, l, c) whose END is at or before ``until`` (causal; the forming bar dropped)."""
    bars: dict[datetime, list[float]] = {}
    step = timedelta(minutes=minutes)
    for t in ticks:
        if t.time >= until:
            break
        start = t.time.replace(second=0, microsecond=0) - timedelta(minutes=t.time.minute % minutes)
        b = bars.setdefault(start, [t.bid, t.bid, t.bid, t.bid])
        b[1], b[2], b[3] = max(b[1], t.bid), min(b[2], t.bid), t.bid
    return [(s, *v) for s, v in sorted(bars.items()) if s + step <= until]  # type: ignore[misc]


def causal_atr(ticks: Sequence[Tick], until: datetime, p: EventParams) -> float | None:
    bars = m5_bars(ticks, until, p.bar_minutes)
    if len(bars) < p.atr_bars + 1:
        return None
    trs = [max(h, pc) - min(lo, pc) for (_, _, h, lo, _), (_, _, _, _, pc) in zip(bars[1:], bars[:-1], strict=True)]
    return sum(trs[-p.atr_bars :]) / p.atr_bars


def run_event(event: datetime, ticks: Sequence[Tick], p: EventParams, cfg: ExecConfig, *,
              event_id: str) -> dict[str, Any]:  # fmt: skip
    place = event - p.lead
    before = [t for t in ticks if t.time < place]
    out: dict[str, Any] = {"format": FORMAT, "event": event_id, "event_time": event.isoformat(),
                           "params": p.view(), "r": None, "status": "refused"}  # fmt: skip
    if not before:
        return {**out, "reason": "no_tick_before_placement"}
    atr = causal_atr(ticks, place, p)
    if atr is None or atr <= 0:
        return {**out, "reason": "insufficient_bars_for_atr"}
    window = [t for t in ticks if place <= t.time <= event + p.hold]
    edges = [before[-1], *window]
    gaps = [(b.time - a.time) for a, b in itertools.pairwise(edges) if b.time - a.time > p.max_gap]
    if gaps:
        return {**out, "reason": "data_gap", "gap_minutes": round(max(gaps).total_seconds() / 60, 3)}
    mid = (before[-1].bid + before[-1].ask) / 2
    up, down = mid + p.entry_k * atr, mid - p.entry_k * atr
    tp = None if p.tp_atr is None else p.tp_atr * atr
    orders = [
        StopOrder("buy", "buy", up, up - p.sl_atr * atr, None, place, expires_at=event + p.expiry,
                  exit_at=event + p.hold, group=event_id, stop_distance=p.sl_atr * atr, target_distance=tp),
        StopOrder("sell", "sell", down, down + p.sl_atr * atr, None, place, expires_at=event + p.expiry,
                  exit_at=event + p.hold, group=event_id, stop_distance=p.sl_atr * atr, target_distance=tp),
    ]  # fmt: skip
    rep = replay(window, orders, cfg)
    rs = [t["r"] for t in rep["trades"] if t["r"] is not None]
    return {**out, "status": "evaluated", "atr": atr, "mid": mid, "trades": rep["trades"], "fills": len(rep["trades"]),
            "r": sum(rs) if rs else 0.0, "counters": rep["counters"], "replay_digest": rep["digest"]}  # fmt: skip


def run_events(events: Sequence[tuple[str, datetime]], ticks_of: Any, p: EventParams,
               cfg: ExecConfig) -> dict[str, Any]:  # fmt: skip
    """One outcome per event, in event order; ``ticks_of(event_time)`` supplies that event's ticks. Refused events
    are listed (never silently dropped) and excluded from the endpoint sample with their reason."""
    seen: set[str] = set()
    rows = []
    for event_id, when in events:
        if event_id in seen:
            raise ValueError(f"event {event_id} twice: one trade per event")
        seen.add(event_id)
        rows.append(run_event(when, ticks_of(when), p, cfg, event_id=event_id))
    sample = [r["r"] for r in rows if r["status"] == "evaluated"]
    return {"format": FORMAT, "events": rows, "endpoint": "mean_r_per_event", "sample": sample,
            "evaluated": len(sample), "refused": [{"event": r["event"], "reason": r["reason"]}
                                                  for r in rows if r["status"] == "refused"]}  # fmt: skip
