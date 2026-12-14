"""MCI (2026-12-14): OPTIONAL tick execution adapter ``techi-tick-replay/1``. Synthetic acceptance only.

The bar engine (``engine.run``) is unchanged and remains the engine of every existing strategy; this module is NOT in
``runner.ENGINE_FILES`` (no recorded identity changes) and no job kind calls it yet. It replays ordered bid/ask ticks
against stop orders, OCO groups and brackets with explicit, deterministic semantics:

* Ticks are processed in the given order (``seq``); identical timestamps keep that order and are counted.
* An order is ACTIVE from the first tick at or after ``placed_at + latency``.
* Buy stop: triggers on ``ask >= trigger``; fill = max(trigger, ask) + slippage (a gap-through fills at the worse
  ask). Sell stop: ``bid <= trigger``; fill = min(trigger, bid) - slippage.
* OCO: when one leg fills at time t, its siblings are cancelled only at ``t + cancel_latency``. A sibling that
  triggers before the cancellation takes effect FILLS too (``oco_race``, recorded). A single tick that triggers both
  legs (spread straddling both triggers) fills both (``ambiguous_double_trigger``, recorded): the conservative
  outcome, never "the better leg".
* Brackets: absolute levels, or distances anchored on the actual fill (``stop_distance`` / ``target_distance``:
  a gap-through entry keeps its risk and reward distances). Exits are checked from the tick AFTER the entry tick (the entry tick's price is the fill). Long: stop on
  ``bid <= sl`` (fill min(sl, bid) - slippage), target on ``bid >= tp`` (fill exactly tp, no price improvement);
  short mirrored on the ask. A time exit fills at the first tick at or after ``exit_at`` at the touch price minus
  slippage. Positions still open at the end of the data close at the last tick (``end_of_data``).
* Slippage = ``slippage_points * point + slippage_spread_frac * spread`` against the trader on every market fill.
* Spread stress: ``spread_multiplier`` widens every tick around its mid; ``spread_windows`` add points inside
  [start, end) (e.g. around an announcement). Commission ``commission_per_side`` (price units per unit volume).
* Gaps: a pause longer than ``gap_threshold`` while an order or position is live is recorded (``gap``); the next tick
  fills gap-through.
* Evidence: every event in order and the sha256 of its canonical JSON (``digest``): identical inputs give identical
  digests.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

FORMAT: Final = "techi-tick-replay/1"
Side = Literal["buy", "sell"]


@dataclass(frozen=True)
class Tick:
    time: datetime
    bid: float
    ask: float
    seq: int = 0


@dataclass(frozen=True)
class ExecConfig:
    point: float = 0.01
    latency: timedelta = timedelta(milliseconds=250)
    cancel_latency: timedelta = timedelta(milliseconds=500)
    slippage_points: float = 0.0
    slippage_spread_frac: float = 0.0
    spread_multiplier: float = 1.0
    spread_windows: tuple[tuple[datetime, datetime, float], ...] = ()  # (start, end, extra points)
    commission_per_side: float = 0.0
    gap_threshold: timedelta = timedelta(minutes=5)

    def view(self) -> dict[str, Any]:
        out = asdict(self)
        for k in ("latency", "cancel_latency", "gap_threshold"):
            out[k] = out[k].total_seconds()
        out["spread_windows"] = [[a.isoformat(), b.isoformat(), p] for a, b, p in self.spread_windows]
        return out


@dataclass(frozen=True)
class StopOrder:
    id: str
    side: Side
    trigger: float
    stop_loss: float
    take_profit: float | None
    placed_at: datetime
    expires_at: datetime | None = None
    exit_at: datetime | None = None  # time exit of the position this order opens
    group: str | None = None  # OCO group id
    volume: float = 1.0
    #: when set, the bracket is anchored on the ACTUAL fill (a gap-through fill keeps its risk and reward distances);
    #: otherwise ``stop_loss`` / ``take_profit`` are absolute prices
    stop_distance: float | None = None
    target_distance: float | None = None

    def levels(self, fill: float) -> tuple[float, float | None]:
        sign = 1.0 if self.side == "buy" else -1.0
        sl = self.stop_loss if self.stop_distance is None else fill - sign * self.stop_distance
        if self.target_distance is not None:
            return sl, fill + sign * self.target_distance
        return sl, self.take_profit


@dataclass
class Fill:
    order: str
    side: Side
    entry_time: datetime
    entry: float
    stop_loss: float
    take_profit: float | None
    exit_at: datetime | None
    volume: float
    exit_time: datetime | None = None
    exit: float | None = None
    reason: str | None = None
    flags: list[str] = field(default_factory=list)

    def r_multiple(self, commission: float) -> float | None:
        if self.exit is None:
            return None
        risk = abs(self.entry - self.stop_loss)
        if risk <= 0:
            return None
        sign = 1.0 if self.side == "buy" else -1.0
        return (sign * (self.exit - self.entry) - 2 * commission) / risk


def _stress(tick: Tick, cfg: ExecConfig) -> tuple[float, float, float]:
    mid = (tick.bid + tick.ask) / 2
    half = (tick.ask - tick.bid) / 2 * cfg.spread_multiplier
    for start, end, extra in cfg.spread_windows:
        if start <= tick.time < end:
            half += extra * cfg.point / 2
    return mid - half, mid + half, 2 * half


def replay(ticks: Iterable[Tick], orders: Sequence[StopOrder], cfg: ExecConfig) -> dict[str, Any]:
    """Run the orders over the ticks; returns fills, events, counters and the evidence digest."""
    pending = {o.id: o for o in orders}
    cancel_at: dict[str, datetime] = {}  # order id -> time its OCO cancellation takes effect
    open_fills: list[Fill] = []
    fills: list[Fill] = []
    events: list[dict[str, Any]] = []
    last: Tick | None = None
    same_time = 0

    def log(kind: str, tick: Tick, **data: Any) -> None:
        events.append({"kind": kind, "time": tick.time.isoformat(), "seq": tick.seq, **data})

    for tick in ticks:
        bid, ask, spread = _stress(tick, cfg)
        slip = cfg.slippage_points * cfg.point + cfg.slippage_spread_frac * spread
        if last is not None:
            if tick.time < last.time:
                raise ValueError(f"ticks out of order at seq {tick.seq}")
            if tick.time == last.time:
                same_time += 1
            if tick.time - last.time > cfg.gap_threshold and (pending or open_fills):
                log("gap", tick, minutes=round((tick.time - last.time).total_seconds() / 60, 3))
        # 1. exits of positions opened on EARLIER ticks
        for f in list(open_fills):
            exit_px, reason = None, None
            if f.side == "buy":
                if bid <= f.stop_loss:
                    exit_px, reason = min(f.stop_loss, bid) - slip, "stop_loss"
                elif f.take_profit is not None and bid >= f.take_profit:
                    exit_px, reason = f.take_profit, "take_profit"
            else:
                if ask >= f.stop_loss:
                    exit_px, reason = max(f.stop_loss, ask) + slip, "stop_loss"
                elif f.take_profit is not None and ask <= f.take_profit:
                    exit_px, reason = f.take_profit, "take_profit"
            if exit_px is None and f.exit_at is not None and tick.time >= f.exit_at:
                exit_px, reason = (bid - slip, "time_exit") if f.side == "buy" else (ask + slip, "time_exit")
            if exit_px is not None:
                f.exit_time, f.exit, f.reason = tick.time, round(exit_px, 10), reason
                open_fills.remove(f)
                log("exit", tick, order=f.order, price=f.exit, reason=reason)
        # 2. OCO cancellations that have taken effect, then expiries
        for oid in [o for o, at in cancel_at.items() if tick.time >= at and o in pending]:
            del pending[oid]
            log("cancelled", tick, order=oid, reason="oco")
        for oid in [o.id for o in pending.values() if o.expires_at is not None and tick.time >= o.expires_at]:
            del pending[oid]
            log("cancelled", tick, order=oid, reason="expired")
        # 3. triggers (every active order is checked on the same tick before any cancellation is scheduled)
        triggered: list[tuple[StopOrder, float]] = []
        for o in sorted(pending.values(), key=lambda o: o.id):
            if tick.time < o.placed_at + cfg.latency:
                continue
            if o.side == "buy" and ask >= o.trigger:
                triggered.append((o, max(o.trigger, ask) + slip))
            elif o.side == "sell" and bid <= o.trigger:
                triggered.append((o, min(o.trigger, bid) - slip))
        groups_this_tick: dict[str, int] = {}
        for o, px in triggered:
            del pending[o.id]
            flags = ["entry_tick"]
            if o.group is not None:
                groups_this_tick[o.group] = groups_this_tick.get(o.group, 0) + 1
                if groups_this_tick[o.group] > 1:
                    flags.append("ambiguous_double_trigger")
                if o.id in cancel_at:
                    flags.append("oco_race")
            sl, tp = o.levels(round(px, 10))
            fill = Fill(o.id, o.side, tick.time, round(px, 10), sl, tp, o.exit_at, o.volume, flags=flags)
            fills.append(fill)
            open_fills.append(fill)
            log("fill", tick, order=o.id, side=o.side, price=fill.entry, flags=flags)
            if o.group is not None:
                for sib in pending.values():
                    if sib.group == o.group and sib.id not in cancel_at:
                        cancel_at[sib.id] = tick.time + cfg.cancel_latency
        last = tick
    if last is not None:
        for f in open_fills:
            bid, ask, spread = _stress(last, cfg)
            slip = cfg.slippage_points * cfg.point + cfg.slippage_spread_frac * spread
            f.exit_time, f.exit, f.reason = last.time, round((bid - slip) if f.side == "buy" else (ask + slip), 10), "end_of_data"
            events.append({"kind": "exit", "time": last.time.isoformat(), "seq": last.seq, "order": f.order,
                           "price": f.exit, "reason": "end_of_data"})  # fmt: skip
    for f in fills:
        if "entry_tick" in f.flags:
            f.flags.remove("entry_tick")
    trades = [{"order": f.order, "side": f.side, "entry_time": f.entry_time.isoformat(), "entry": f.entry,
               "exit_time": None if f.exit_time is None else f.exit_time.isoformat(), "exit": f.exit,
               "reason": f.reason, "stop_loss": f.stop_loss, "take_profit": f.take_profit, "volume": f.volume,
               "r": None if (r := f.r_multiple(cfg.commission_per_side)) is None else round(r, 10),
               "flags": f.flags} for f in fills]  # fmt: skip
    counters = {"same_timestamp_ticks": same_time, "oco_races": sum("oco_race" in f.flags for f in fills),
                "ambiguous_double_triggers": sum("ambiguous_double_trigger" in f.flags for f in fills),
                "gaps": sum(e["kind"] == "gap" for e in events)}  # fmt: skip
    body: dict[str, Any] = {"format": FORMAT, "config": cfg.view(), "orders": [_order_view(o) for o in orders],
                            "trades": trades, "events": events, "counters": counters}  # fmt: skip
    body["digest"] = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return body


def _order_view(o: StopOrder) -> dict[str, Any]:
    out = asdict(o)
    for k in ("placed_at", "expires_at", "exit_at"):
        out[k] = None if out[k] is None else out[k].isoformat()
    return out
